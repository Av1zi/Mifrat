"""
specs/report.py — the accuracy dashboard for one normalize run.

Per category x field it tracks how many products got a value and which tier
supplied it, plus every conflict, dropped-invalid value and cross-field issue
the merge produced. This is what makes silent degradation visible: if Tier 0
(reference data) is missing, `ref` collapses to 0% and the summary says so.

`to_dict()` output lands in data/site/spec_report.json (for humans debugging a
run and for strict CI gates); conflicts also become `spec_conflict` QA cases
for the public #/qa page (site_data.py reads them from the catalog).
"""

from __future__ import annotations

import json
import re

from . import schema
from .schema import CHIPSET_INFO
from .merge import (TIER_CATALOG, TIER_MANUFACTURER, TIER_REFERENCE, TIER_TITLE,
                    TIER_VENDOR, same_value)
from .ports import (board_storage_subset, compatible_board_storage,
                    compatible_storage_description, includes_usb_facets, same_port_list,
                    same_slot_widths, usb_facets_compatible, video_port_counts, video_port_kinds)
from .resolution import (CASE_CLEARANCES, FAN_FIELDS, case_clearance_resolution,
                         fan_resolution, memory_profile_resolution)
from .validate import NO_SERIES_CLAIM, SERIES_GENERIC, storage_series_words
from .values import looks_like_part_number

# "M.2 2280 (S3-M)": card size, component sides and height, connector key M.
_M2_MODULE = re.compile(r"M\.2 (\d{4,5}) \([SD]\d-M\)")
# Boards on these chipsets route their USB-C DisplayPort output through USB4.
_USB4_CHIPSETS = re.compile(r"(?:x870e?|b850|b860|z890|b760)\b")

CORE_FIELDS = ("socket", "chipset", "memory_type", "wattage_w", "form_factor")


class CoverageReport:
    def __init__(self) -> None:
        self.total = 0
        self.per_category: dict[str, dict] = {}
        self.conflicts: list[dict] = []
        self.invalid: list[dict] = []
        self.issues: list[dict] = []
        self.selected_evidence: dict[str, dict] = {}
        self.reference: dict[str, int] = {"exact-name": 0, "fuzzy+anchor": 0,
                                          "identity+anchor": 0,
                                          "other": 0, "unmatched": 0}
        self.derived = 0
        self.source_distribution: dict[str, int] = {}
        self.unknown: list[dict] = []
        self.core_gaps: list[dict] = []
        # (category, vendor label) -> {count, sample product ids}: vendor
        # vocabulary that mapped to no schema field. This is the queue for
        # specs/labels.py, kept in the report so growth is evidence-driven.
        self.label_gaps: dict[tuple[str, str], dict] = {}
        # Vendor values an enum refused (vendor_struct.SCHEMA_MISSES).
        self.schema_misses: list[dict] = []

    # -- collection --------------------------------------------------------

    def add_product(self, *, product_id: str, category: str | None, specs: dict,
                    sources: dict, conflicts: list[dict], invalid: list[dict],
                    reference: dict, issues: list[dict],
                    label_gaps: list[dict] | None = None,
                    identity_uncertain: bool = False,
                    selected_evidence: dict | None = None,
                    listing_identifiers: dict[str, set[str]] | None = None) -> None:
        self.total += 1
        if selected_evidence:
            self.selected_evidence[product_id] = selected_evidence
        category = category or ""
        bucket = self.per_category.setdefault(
            category, {"products": 0, "fields": {}, "tier0": 0, "core": {},
                       "source_distribution": {}, "derived": 0, "unknown": 0})

        bucket["products"] += 1
        if reference.get("matched"):
            bucket["tier0"] += 1
            method = reference.get("method") or "other"
            self.reference[method if method in self.reference else "other"] += 1
        else:
            self.reference["unmatched"] += 1

        # A title fragment that names no product line made no claim, so it
        # leaves nothing uncertain about the field.
        invalid_fields = {str(item.get("field")) for item in invalid
                          if not str(item.get("reason") or "").endswith(NO_SERIES_CLAIM)}
        issue_fields = {str(item.get("field")) for item in issues if item.get("field")}
        for field in schema.field_names(category):
            if schema.answered(category, field, specs):
                continue
            slot = bucket["fields"].setdefault(
                field, {"filled": 0, "null": 0, "tier0": 0, "inapplicable": 0,
                        "source_distribution": {}, "unknown_reasons": {}})
            if not schema.applies(category, field, specs):
                slot["inapplicable"] += 1
                continue
            source = sources.get(field)
            if specs.get(field) is None:
                slot["null"] += 1
                bucket["unknown"] += 1
                reason = ("invalid" if field in invalid_fields else
                          "consistency" if field in issue_fields else
                          "reference_unmatched" if not reference.get("matched")
                          else "no_source")
                slot["unknown_reasons"][reason] = (
                    slot["unknown_reasons"].get(reason, 0) + 1)
                self.unknown.append({"product_id": product_id, "category": category,
                                     "field": field, "reason": reason})
                if field in CORE_FIELDS:
                    self.core_gaps.append({"product_id": product_id,
                                           "category": category, "field": field,
                                           "reason": reason})
                continue
            slot["filled"] += 1
            source_group = ("derived" if str(source or "").startswith("derived:")
                            else source or "unknown")
            slot["source_distribution"][source_group] = (
                slot["source_distribution"].get(source_group, 0) + 1)
            bucket["source_distribution"][source_group] = (
                bucket["source_distribution"].get(source_group, 0) + 1)
            if source == "reference":
                slot["tier0"] += 1
            if str(source or "").startswith("derived"):
                self.derived += 1
                bucket["derived"] += 1
            self.source_distribution[source_group] = (
                self.source_distribution.get(source_group, 0) + 1)
        for field in CORE_FIELDS:
            if schema.applies(category, field, specs) and specs.get(field) is not None:
                bucket["core"][field] = bucket["core"].get(field, 0) + 1

        for gap in label_gaps or []:
            label = str(gap.get("label") or "").strip()
            if not label:
                continue
            slot = self.label_gaps.setdefault(
                (category, label),
                {"category": category, "label": label, "count": 0, "products": []})
            slot["count"] += int(gap.get("count") or 0)
            if len(slot["products"]) < 5 and product_id not in slot["products"]:
                slot["products"].append(product_id)

        decisions: dict[str, dict] = {}
        by_field: dict[str, list[dict]] = {}
        for conflict in conflicts:
            by_field.setdefault(str(conflict.get("field") or ""), []).append(conflict)
        for name, claims in by_field.items():
            if category == "memory":
                decision = memory_profile_resolution(
                    category, name, specs.get(name), sources.get(name), claims,
                    memory_type=specs.get("memory_type"),
                    uncertain=identity_uncertain or name in invalid_fields or name in issue_fields)
            else:
                resolve = case_clearance_resolution if category == "case" else fan_resolution
                decision = resolve(category, name, specs.get(name), sources.get(name), claims,
                                   uncertain=identity_uncertain or name in invalid_fields or name in issue_fields)
            if decision:
                decisions[name] = decision

        for conflict in conflicts:
            payload = {"product_id": product_id, "category": category, **conflict}
            payload.pop("fixed", None)
            payload.pop("auto_resolved", None)
            payload.pop("resolution", None)
            payload.pop("audit_only", None)
            field = conflict.get("field")
            if field == "model" and _same_model_without_brand(
                    specs.get("manufacturer"), _bare_value(conflict.get("kept")),
                    _bare_value(conflict.get("dropped"))):
                payload["wording_only"] = True
            if (sources.get(field) == "override" and specs.get(field) is not None
                    and same_value(specs[field], _bare_value(conflict.get("kept")), field=field)):
                payload["fixed"] = True
            elif field in decisions:
                payload["resolution"] = decisions[field]
                if decisions[field]["state"] == "auto_resolved":
                    payload["auto_resolved"] = True
            else:
                reason = _audit_reason(
                    category, field, conflict, by_field.get(str(field or ""), []),
                    specs.get(field), sources.get(field),
                    specs=specs,
                    listing_identifiers=listing_identifiers,
                    review_required=identity_uncertain or field in invalid_fields or field in issue_fields,
                    identity_uncertain=identity_uncertain,
                )
                if reason:
                    payload["audit_only"] = reason
            self.conflicts.append(payload)
        for dropped in invalid:
            self.invalid.append({"product_id": product_id, "category": category,
                                 **dropped})
        for issue in issues:
            payload = {"product_id": product_id, "category": category, **issue}
            if issue.get("kept_field"):
                # Cross-checks may drop a value before evidence-backed
                # inference fills it. Report the actual final field answer,
                # not the supporting field's name or value as that answer.
                payload["kept"] = specs.get(issue.get("field"))
            payload.pop("fixed", None)
            field = issue.get("field")
            if (sources.get(field) == "override" and specs.get(field) is not None
                    and same_value(specs[field], payload.get("kept"), field=field)):
                payload["fixed"] = True
            self.issues.append(payload)

    # -- output ------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "products": self.total,
            "categories": self.per_category,
            "reference": dict(self.reference),
            "derived": self.derived,
            "source_distribution": dict(self.source_distribution),
            "unknown": self.unknown,
            "core_gaps": self.core_gaps,
            "conflicts": self.conflicts,
            "invalid": self.invalid,
            "issues": self.issues,
            "selected_evidence": self.selected_evidence,
            "label_gaps": sorted(self.label_gaps.values(),
                                 key=lambda slot: -slot["count"]),
            "schema_misses": self.schema_misses,
        }

    def core_coverage(self) -> dict[str, float]:
        """% of products per core field, across all categories."""
        totals: dict[str, int] = {}
        filled: dict[str, int] = {}
        for category, bucket in self.per_category.items():
            for field in CORE_FIELDS:
                if field not in schema.field_names(category):
                    continue
                totals[field] = totals.get(field, 0) + bucket["products"]
                filled[field] = filled.get(field, 0) + (
                    bucket.get("fields", {}).get(field, {}).get("filled", 0))
        return {field: (filled.get(field, 0) / totals[field])
                for field in totals if totals[field]}

    def print_summary(self) -> None:
        if not self.total:
            print("[specs] no products to report")
            return
        print(f"[specs] {self.total} products; reference matches: "
              f"{self.reference.get('exact-name', 0)} exact-name, "
              f"{self.reference.get('fuzzy+anchor', 0)} fuzzy+anchor, "
              f"{self.reference.get('identity+anchor', 0)} identity+anchor, "
              f"{self.reference.get('unmatched', 0)} none")
        for category in sorted(self.per_category):
            bucket = self.per_category[category]
            products = bucket["products"] or 1
            lines = []
            for name, slot in sorted(bucket["fields"].items()):
                percent = slot["filled"] * 100 // products
                if percent >= 60:
                    lines.append(f"{name}={percent}%")
            print(f"  {category:<14} n={bucket['products']:<5} "
                  f"ref={bucket['tier0'] * 100 // products:>3}% "
                  f"unknown={bucket.get('unknown', 0):<4} "
                  f"derived={bucket.get('derived', 0):<4} "
                  + " ".join(lines[:8]))
        core = self.core_coverage()
        if core:
            print("[specs] core compat coverage: " + "  ".join(
                f"{field}={value * 100:.0f}%" for field, value in sorted(core.items())))
        if self.label_gaps:
            top = sorted(self.label_gaps.values(), key=lambda slot: -slot["count"])[:8]
            print("[specs] unmapped vendor labels (candidates for specs/labels.py): "
                  + "  ".join(f"{slot['category']}:{slot['label']}={slot['count']}"
                              for slot in top))
        print(f"[specs] conflicts={len(self.conflicts)} "
              f"invalid={len(self.invalid)} issues={len(self.issues)} "
              f"unknown={len(self.unknown)} core_gaps={len(self.core_gaps)} "
              f"derived={self.derived}")


def _bare_value(payload):
    """Merge-conflict payloads carry provenance ({value, tier, source}); the
    QA page shows the value itself, so unwrap it."""
    if isinstance(payload, dict) and "value" in payload:
        return payload.get("value")
    return payload


_STRUCTURED_LISTING_SOURCES = frozenset({"vendor:detail", "vendor:meta"})


def _retailer_claim(fact: dict) -> str:
    """Only a stated vendor field can corroborate an alternative here."""
    if fact.get("rank") == TIER_VENDOR and fact.get("source") in _STRUCTURED_LISTING_SOURCES:
        return str(fact.get("listing_key") or "").partition(":")[0]
    return ""


_AMD_OPN = re.compile(r"100-?\d(\d{8})(?:WOF|BOX|MPK|TRAY)?", re.I)
_HYBRID_CPU = re.compile(r"\bcore\s+(?:ultra\s+[3579]\s+\d{3}|i[3579][\s-]*1[2-4]\d{3})", re.I)
_AMI_UEFI = re.compile(r"uefi\s+ami(?:\s+bios)?", re.I)
_AMI_ROM = re.compile(r"\d[\d()+x ]*mb(?:it)?(?:\s*\(\d+\s*mb(?:it)?\))?\s+flash\s+rom,?\s+uefi\s+ami\s+bios"
                      r"(?:\s*\(text-based\))?", re.I)
_RADEON_GRAPHICS = re.compile(r"(?:amd\s+)?radeon(?:\s+graphics)?"
                             r"(?:\s+(?:rx\s+)?(vega(?:\s+\d+)?|\d{3,4}m))?(?:\s+graphics)?", re.I)
_INTEL_GRAPHICS = re.compile(r"intel(?:\s+(hd|uhd|iris(?:\s+xe)?|xe)(?:\s+graphics)?"
                            r"(?:\s+(\d{3,4}))?|\s+graphics)", re.I)
_MEMORY_MODEL_DETAIL = re.compile(
    r"(.+?)\s+(\d{1,2})\s*[x×]\s*(\d{1,3})\s*gb\s+(\d{4,5})(?:\s*(?:mhz|mt/s))?"
    r"\s+cl\s*(\d{1,3})(?:\s+(?:xmp|expo)(?:\s+\d(?:\.\d)?)?)?", re.I)
_CASE_BOARD_SIZE = frozenset({"atx", "e-atx", "micro atx", "mini itx", "mini-itx", "xl-atx", "flex atx"})
_CASE_ENCLOSURE = frozenset({"mini tower", "small tower", "mid tower", "full tower", "super tower", "rackmount",
                             "1u", "2u", "3u", "4u", "5u"})
_APU_CODENAME = re.compile(r",\s*(?:raven ridge|picasso|renoir|lucienne|cezanne|barcelo|rembrandt|phoenix|"
                           r"raphael|granite ridge|hawk point)\s*$", re.I)
_LAN_NAMES = re.compile(r"(?:realtek(?:®)?|intel)\s+((?:rtl)?\d{4}[a-z0-9]*|i\d{3}[a-z0-9-]*)", re.I)
_LAN_MEASURED = re.compile(
    r"(?:(?:realtek(?:®)?|intel)\s+)?(?:((?:rtl)?\d{4}[a-z0-9]*|i\d{3}[a-z0-9-]*)\s+)?"
    r"(?:lan\s+)?(?:(1|2\.5|5|10)\s*(?:gb/s|gbps|gbe|gb|g(?![a-z])|gigabit)|(gigabit))(?:\s+(?:lan|ethernet))?", re.I)


def _compatible_wired_network(left: str, right: str) -> bool:
    def normalize(value: str) -> str:
        text = re.sub(r"\(?\b(?:10\s*/\s*)?100\s*/\s*1000\s*mb(?:it)?\b\)?", "1 Gb/s",
                      value.strip().casefold()).strip()
        text = re.sub(r"\([^)]*\)", "", text)
        text = re.sub(r"^\d+\s*x\s*", "", text).strip()
        return re.sub(r"\s+chip$", "", text).strip()

    left, right = normalize(left), normalize(right)
    for summary, explicit in ((left, right), (right, left)):
        if summary in {"yes", "ethernet"} and (_LAN_NAMES.fullmatch(explicit) or _LAN_MEASURED.fullmatch(explicit)):
            return True
        if summary in {"yes", "ethernet"} and any(word in explicit for word in
                                                  ("ethernet", "gbe", "gbps", "gb/s", "gigabit")):
            return True
    def chip_core(name: str) -> str:
        return re.sub(r"\D", "", name) or name.casefold()

    def parse(value: str):
        if re.fullmatch(r"gbe|gb ethernet|gigabit ethernet", value):
            return None, "1"
        measured = _LAN_MEASURED.fullmatch(value)
        if measured:
            return measured[1], measured[2] or ("1" if measured[3] else None)
        chip = _LAN_NAMES.fullmatch(value)
        return (chip[1], None) if chip else (None, None)

    left_chip, left_speed = parse(left)
    right_chip, right_speed = parse(right)
    if (left_chip or left_speed) and (right_chip or right_speed):
        speeds_ok = not left_speed or not right_speed or left_speed == right_speed
        chips_ok = (not left_chip or not right_chip or left_chip == right_chip
                    or chip_core(left_chip) == chip_core(right_chip))
        return speeds_ok and chips_ok
    return False


def _compatible_graphics(kept: str, dropped: str) -> bool:
    kept, dropped = (_APU_CODENAME.sub("", value.replace("™", "")) for value in (kept, dropped))
    ryzen = re.compile(r"ryzen\s+\d{4}\s+graphics", re.I)
    if (ryzen.fullmatch(kept.strip()) and _RADEON_GRAPHICS.fullmatch(dropped.strip())
            or ryzen.fullmatch(dropped.strip()) and _RADEON_GRAPHICS.fullmatch(kept.strip())):
        return True
    for family in (_RADEON_GRAPHICS, _INTEL_GRAPHICS):
        left, right = family.fullmatch(kept.casefold()), family.fullmatch(dropped.casefold())
        if left and right:
            return all(not a or not b or a == b for a, b in zip(left.groups(), right.groups()))
    return False


def _compatible_description(category: str, field: str | None, kept, dropped) -> str | None:
    if category == "storage" and field == "capacity_gb":
        if isinstance(kept, (int, float)) and isinstance(dropped, (int, float)) and min(kept, dropped) >= 240 \
                and max(kept, dropped) / min(kept, dropped) <= 1.07:
            return "compatible_capacity"
        return None
    if field == "airflow_cfm" and isinstance(kept, (int, float)) and isinstance(dropped, (int, float)) \
            and min(kept, dropped) > 0:
        # European listings state m³/h where the catalog stores CFM; the
        # exact 1.699 conversion ratio identifies the unit, not a new fan.
        if abs(max(kept, dropped) / min(kept, dropped) - 1.699) <= 0.0085:
            return "compatible_airflow_units"
        return None
    if category == "storage" and field == "nand" and isinstance(kept, str) and isinstance(dropped, str):
        def parts(value: str):
            text = value.casefold()
            arch = "3d" in text or "v-nand" in text or "v nand" in text
            cells = {cell for cell in ("tlc", "mlc", "qlc", "slc") if re.search(rf"\b{cell}\b", text)}
            return arch, cells

        arch_a, cells_a = parts(kept)
        arch_b, cells_b = parts(dropped)
        if (arch_a or arch_b) and not (cells_a and cells_b and cells_a.isdisjoint(cells_b)):
            return "compatible_nand"
        return None
    if category == "motherboard" and field == "storage_interface" and (
            compatible_board_storage(kept, dropped) or board_storage_subset(kept, dropped)):
        return "compatible_storage"
    if field == "sockets" and isinstance(kept, list) and isinstance(dropped, list):
        def socket_set(values) -> set[str]:
            out: set[str] = set()
            for value in values:
                token = str(value).strip().casefold()
                if token == "lga115x":
                    out.update({"lga1150", "lga1151", "lga1155", "lga1156"})
                elif token:
                    out.add(token)
            return out

        kept_sockets, dropped_sockets = socket_set(kept), socket_set(dropped)
        if kept_sockets and dropped_sockets and (
                kept_sockets <= dropped_sockets or dropped_sockets <= kept_sockets):
            return "compatible_sockets"
    if field == "chipset_support" and isinstance(kept, list) and isinstance(dropped, list):
        def chipset_set(values) -> set[str]:
            return {" ".join(str(value).casefold().split()) for value in values if str(value).strip()}

        kept_chipsets, dropped_chipsets = chipset_set(kept), chipset_set(dropped)
        # A derived single-chipset answer beside a vendor's full socket
        # compatibility list (or the reverse) is one claim at two depths.
        if kept_chipsets and dropped_chipsets and (
                kept_chipsets <= dropped_chipsets or dropped_chipsets <= kept_chipsets):
            return "compatible_chipset_support"
    if field == "mb_form_factors" and isinstance(kept, list) and isinstance(dropped, list):
        kept_roles = {str(value).strip().casefold() for value in kept}
        dropped_roles = {str(value).strip().casefold() for value in dropped}
        if kept_roles and dropped_roles and (kept_roles <= dropped_roles
                                             or dropped_roles <= kept_roles):
            return "compatible_case_roles"
    if field == "memory_speeds" and isinstance(kept, list) and isinstance(dropped, list):
        def speed_numbers(values) -> set[int]:
            numbers: set[int] = set()
            for value in values:
                numbers.update(int(number) for number in re.findall(r"\d{4,5}", str(value)))
            return numbers

        kept_speeds, dropped_speeds = speed_numbers(kept), speed_numbers(dropped)
        # Vendor filter lists sample the maker's supported-speed ladder
        # (every 200 MT/s, or one headline speed); a generation-only entry
        # ("DDR5") makes no speed claim at all. Lists that share a speed —
        # or where one side names no speed — are partial claims about one
        # ladder, not two ladders. Disjoint numeric lists stay a fight.
        if not kept_speeds or not dropped_speeds or kept_speeds & dropped_speeds:
            return "compatible_speeds"
    if field == "front_usb" and usb_facets_compatible(kept, dropped):
        return "compatible_usb"
    if not isinstance(kept, str) or not isinstance(dropped, str):
        return None
    if category == "case" and field in {"fan_side", "fan_bottom", "fan_rear"}:
        def single_mount(value: str) -> tuple[int, int, str] | None:
            match = re.fullmatch(r"(?:(\d+)\s*x\s*)?(\d+)\s*mm(?:\s+([a-z][a-z0-9]*(?:\s+[a-z][a-z0-9]*)*))?",
                                 value.strip(), re.I)
            if not match:
                return None
            return (int(match[1]) if match[1] else 1, int(match[2]),
                    (match[3] or "").casefold())

        left, right = single_mount(kept), single_mount(dropped)
        if left and right:
            # One isolated mount can omit "1 x" or add the RGB suffix. Any
            # other count, size or wording stays a reviewable difference.
            if (left[:2] == right[:2]
                    and left[0] > 0 and left[1] > 0
                    and right[0] > 0 and right[1] > 0
                    and (left[2], right[2]) in {("", ""), ("", "rgb"), ("rgb", ""), ("rgb", "rgb"),
                                                ("", "argb"), ("argb", ""), ("argb", "argb")}):
                return "compatible_fan_detail"
            return None
    if category == "motherboard" and field == "audio":
        channels = re.compile(r"2\s*/\s*4\s*/\s*5\.1\s*/\s*7\.1")
        ports = re.compile(r"(?:[1-9]\d*\s+ports?|(?:realtek\s+hd\s+audio,\s*)?[1-9]\d*\s*[×x]\s*3\.5\s*mm)", re.I)
        # Channel-mode lists and physical jack summaries describe separate
        # audio facets, never competing counts or modes.
        if ((channels.fullmatch(kept.strip()) and ports.fullmatch(dropped.strip()))
                or (channels.fullmatch(dropped.strip()) and ports.fullmatch(kept.strip()))):
            return "compatible_audio_scope"
    if category == "storage" and field in {"interface", "form_factor"}:
        if compatible_storage_description(field, kept, dropped):
            return "compatible_storage"
    if category == "motherboard" and field == "bios":
        if any(_AMI_UEFI.fullmatch(short) and _AMI_ROM.fullmatch(long)
               for short, long in ((kept.strip(), dropped.strip()), (dropped.strip(), kept.strip()))):
            return "compatible_bios"
    if field == "directx":
        def dx_level(value: str) -> str | None:
            match = re.search(r"directx\s*(\d+)", value.casefold()) \
                or re.search(r"\b(\d+)\s*ultimate\b", value.casefold())
            return match.group(1) if match else None

        # "DirectX 12 API" and "12 Ultimate" name the same feature level.
        if dx_level(kept) and dx_level(kept) == dx_level(dropped):
            return "compatible_directx"
    if category == "cpu" and field == "integrated_graphics" and _compatible_graphics(kept, dropped):
        return "compatible_graphics"
    if category == "motherboard" and field == "ethernet" and _compatible_wired_network(kept, dropped):
        return "compatible_ethernet"
    if field == "generation":
        def gen_tokens(value: str) -> set[str]:
            # "Ultra"/"Core" are lineup prefixes, not a different generation:
            # a vendor's "Series 2" is the derived "Ultra Series 2".
            return {re.sub(r"(\d+)(?:st|nd|rd|th)$", r"\1", token)
                    for token in re.findall(r"[a-z0-9]+", value.casefold())
                    if token not in {"generation", "gen", "ultra", "core"}}

        if gen_tokens(kept) and gen_tokens(kept) == gen_tokens(dropped):
            return "compatible_generation"
    if field == "dimensions_mm":
        def dims(value: str) -> list[float] | None:
            numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", value)]
            return numbers if len(numbers) == 3 else None

        kept_dims, dropped_dims = dims(kept), dims(dropped)
        if kept_dims and dropped_dims and all(
                abs(a - b) <= 1.0 for a, b in zip(sorted(kept_dims), sorted(dropped_dims))):
            return "compatible_dimensions"
    if field in {"usb_ports", "front_usb"} and usb_facets_compatible(kept, dropped):
        return "compatible_usb"
    if field in {"lighting", "led"}:
        def light_tokens(value: str) -> set[str]:
            return {token.strip().casefold() for token in value.split("|") if token.strip()}

        kept_tokens, dropped_tokens = light_tokens(kept), light_tokens(dropped)
        if category == "memory" and {frozenset(kept_tokens), frozenset(dropped_tokens)} == {
                frozenset({"rgb"}), frozenset({"argb"})}:
            # A module's lighting has no header of its own: a shop's "RGB"
            # facet is the coarser name. On fans the two are different plugs.
            return "compatible_lighting"
        allowed = {"rgb", "argb", "lcd", "led"}
        if (kept_tokens and dropped_tokens and kept_tokens <= allowed
                and dropped_tokens <= allowed
                and (kept_tokens <= dropped_tokens or dropped_tokens <= kept_tokens)):
            return "compatible_lighting"
    if field in {"fan_top", "fan_front", "fan_rear"}:
        def mounts(value: str) -> dict[int, int]:
            found: dict[int, int] = {}
            for match in re.finditer(r"(\d+)\s*x\s*(\d+)\s*mm", value.casefold()):
                size = int(match[2])
                found[size] = found.get(size, 0) + int(match[1])
            return found

        kept_mounts, dropped_mounts = mounts(kept), mounts(dropped)
        sizes = set(kept_mounts) | set(dropped_mounts)
        if kept_mounts and dropped_mounts and (
                all(kept_mounts.get(size, 0) <= dropped_mounts.get(size, 0) for size in sizes)
                or all(dropped_mounts.get(size, 0) <= kept_mounts.get(size, 0) for size in sizes)):
            return "compatible_filter"
    if category == "gpu" and field == "interface":
        kept_bus = _PCIE_INTERFACE.fullmatch(kept.strip())
        dropped_bus = _PCIE_INTERFACE.fullmatch(dropped.strip())
        if kept_bus and dropped_bus and all(
                a is None or b is None or a == b
                for a, b in zip(kept_bus.groups(), dropped_bus.groups())):
            return "compatible_filter"
    if field == "expansion_slots":
        def slot_tokens(value: str) -> set[str]:
            return {" ".join(token.casefold().split())
                    for token in re.split(r"[|,]", value) if token.strip()}

        kept_slots, dropped_slots = slot_tokens(kept), slot_tokens(dropped)
        if kept_slots and dropped_slots and (kept_slots <= dropped_slots
                                             or dropped_slots <= kept_slots):
            return "compatible_expansion"
        if same_slot_widths(kept, dropped):
            return "compatible_expansion"
    if category == "case" and field == "type":
        left = " ".join(kept.casefold().replace("-", " ").split())
        right = " ".join(dropped.casefold().replace("-", " ").split())
        if left == right:
            return "compatible_case_roles"
        if ((left in _CASE_BOARD_SIZE and right in _CASE_ENCLOSURE)
                or (right in _CASE_BOARD_SIZE and left in _CASE_ENCLOSURE)):
            return "compatible_case_roles"

        def role_parts(value: str) -> set[str]:
            return {part.strip() for part in value.casefold().split("|")}

        mini_itx_roles = {"mini itx", "mini-itx", "mini itx tower", "mini tower"}
        left_parts, right_parts = role_parts(kept), role_parts(dropped)
        if (("sff" in left_parts and right_parts and right_parts <= mini_itx_roles)
                or ("sff" in right_parts and left_parts and left_parts <= mini_itx_roles)):
            return "compatible_case_roles"
    if category == "case" and field == "side_panel":
        if {kept.strip().casefold(), dropped.strip().casefold()} in (
                {"windowed", "tempered glass"}, {"includes screen", "windowed"},
                {"includes screen", "tempered glass"}):
            return "compatible_side_panel"
    if field == "manufacturer":
        def brand_key(value: str) -> str:
            key = " ".join(value.strip().casefold().split()).removesuffix("®")
            return {"lancool": "lian li", "lianli": "lian li",
                    "western digital wd": "western digital",
                    "ivory gaming": "ivory", "ivory hardware": "ivory"}.get(key, key)

        if brand_key(kept) == brand_key(dropped):
            return "compatible_manufacturer"
    if field == "cpu_support":
        def entries(value: str) -> list[str]:
            return [entry.strip().casefold().removesuffix(" series").replace("™", "").strip()
                    for entry in value.split("/")]

        kept_key = kept.casefold().replace("™", "").strip().removesuffix(" series").strip()
        if kept_key in entries(dropped):
            return "compatible_cpu_support"
        kept_tokens = {token for token in re.findall(r"[a-z0-9]+", kept.casefold()) if token != "series"}
        dropped_tokens = {token for token in re.findall(r"[a-z0-9]+", dropped.casefold()) if token != "series"}
        if "ryzen" in kept_tokens and kept_tokens <= dropped_tokens:
            return "compatible_cpu_support"
    if category == "case" and field == "color":
        accents = {"wood", "multi"}
        pair = [value.strip().casefold() for value in (kept, dropped)]
        # A wood front or an RGB panel sits on a painted chassis: a shop's
        # finish facet beside the chassis colour is a second fact, while two
        # paint colours still conflict.
        if len(set(pair) & accents) == 1:
            return "compatible_color"
    if category == "motherboard" and field == "color":
        def colours(value: str) -> set[str]:
            return {token.strip().casefold() for token in value.split("/") if token.strip()}

        def mapped(values: set[str]) -> set[str]:
            return {"white" if token in {"white", "silver"} else token for token in values}

        kept_colours, dropped_colours = colours(kept), colours(dropped)
        # Maker pages name PCB plus heatsink accents ("Black / Silver");
        # retailer filters name the dominant PCB colour, and silver-tone
        # heatsinks are sold as white. A subset claim, or equality once
        # silver reads as white, is one cosmetic naming at two depths.
        # Disjoint colourways (Brown/Silver vs Black, Black vs Gray) stay open.
        if kept_colours and dropped_colours and (
                kept_colours <= dropped_colours or dropped_colours <= kept_colours
                or mapped(kept_colours) == mapped(dropped_colours)):
            return "compatible_color"
    return None


def _series_tokens(value: str, manufacturer: str | None) -> list[str]:
    brand = set(re.findall(r"[a-z0-9]+", (manufacturer or "").casefold()))
    return [token for token in storage_series_words(value) if token not in brand]


def _same_series(left: str, right: str, manufacturer: str | None) -> bool:
    values = [" ".join(value.strip().casefold().split()) for value in (left, right)]
    if values[0] == values[1]:
        return True
    prefixes = []
    if manufacturer:
        prefixes.append(" ".join(manufacturer.strip().casefold().split()))
        prefixes[-1] = prefixes[-1].removesuffix("®")
    prefixes.append("core")
    for prefix in prefixes:
        head = prefix + " "
        if values[0].removeprefix(head) == values[1] and values[0].startswith(head):
            return True
        if values[1].removeprefix(head) == values[0] and values[1].startswith(head):
            return True
    # Title fragments parsed as a series (“Series 500GB”, “III 256MB”) carry no
    # series claim; an abbreviated real name is a subset of the fuller one.
    kept_tokens = _series_tokens(left, manufacturer)
    dropped_tokens = _series_tokens(right, manufacturer)
    if set(dropped_tokens) <= set(kept_tokens):
        return True
    return "".join(dropped_tokens) == "".join(kept_tokens) and bool(kept_tokens)


def _pn_abbreviation(short: str, long: str) -> bool:
    """A retailer-abbreviated Gigabyte code keeps the maker's code in order."""
    def variants(key: str) -> set[str]:
        out = {key}
        if key.startswith("gv") and len(key) > 4:
            out.add(key[2:])
        if key.startswith("g") and len(key) > 8 and key[1].isalpha():
            out.add(key[1:])
        # A board code after Gigabyte's G, with the shop's doubled letter
        # ("GBB760MDS3HD4" for GB760MDS3HDDR4).
        out.update({key[match.end():] for match in [re.match(r"gb?(?=[abhqxz]\d{3})", key)] if match})
        return out

    def subsequence(needle: str, haystack: str) -> bool:
        chars = iter(haystack)
        return all(char in chars for char in needle)

    if variants(short) & variants(long) and re.match(r"g?[abhqxz]\d{3}", short):
        return True
    return any(len(short_variant) >= 8 and len(short_variant) <= len(long_variant)
               and subsequence(short_variant, long_variant)
               for short_variant in variants(short) for long_variant in variants(long))


def _pn_variant_word(first: str, second: str, specs: dict) -> bool:
    """One code spells out what the other abbreviates to an initial.

    ``CX700ARGBW`` / ``CX700ARGBWHITE`` and ``AX20E`` / ``AX20ELITE``: same
    base, and the longer word is this product's own colour or model name.
    """
    short, long = sorted((first, second), key=len)
    words = set(re.findall(r"[a-z]{4,}", f"{specs.get('color') or ''} {specs.get('model') or ''}".casefold()))
    return any(long.endswith(word) and short == long[:-len(word)] + word[0]
               and re.search(r"\d", short) for word in words)


# An EAN/UPC barcode, or Noctua's article number (FNT1-FN1-0116).
_SHOP_ARTICLE_RE = re.compile(r"\d{12,14}|fnt1[a-z]{2}\d{5}(?:\d{2})?")
_PCIE_LANES_RE = re.compile(r"(?:m\.2\s*)?(?:pcie\s*)?(?:gen\s*)?(\d)(?:\.0)?\s*x\s*(\d+)", re.I)


def _code_spells_it(field, value, specs) -> bool:
    """A letter the code states outright, which beats a maker's family page."""
    if field == "lighting":
        return value == "No"
    letter = {"White": "W", "Black": "K"}.get(value) if field == "color" else None
    return bool(letter) and any(str(code).upper().endswith(letter)
                                for code in specs.get("part_numbers") or [])


def _model_padding(final_value, dropped, category) -> bool:
    """Two names that differ only by words that name no other model."""
    if category == "cpu":
        # The importer's B / T ordering letter is packaging, not the model.
        return str(dropped) == f"{final_value}B" or str(dropped) == f"{final_value}T"
    if category not in {"cooler_air", "case", "case_fan"}:
        return False
    padding = {"120", "140", "ram", "mid", "tower", "noctua", "corsair"}
    words = [set(re.findall(r"[a-z0-9]+", str(value).casefold())) - padding
             for value in (final_value, dropped)]
    return bool(words[0]) and words[0] == words[1]


def _part_number_key(value: str) -> str:
    compact = re.sub(r"[^A-Z0-9]", "", value).upper()
    if compact.startswith("GV") and len(compact) > 5:
        compact = compact[2:]
    return compact.casefold()


def _memory_model_subset(kept: str, dropped: str, specs: dict) -> bool:
    """The short name omits only metrics already verified for this kit."""
    def tokens(value: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", value.casefold())

    kept_tokens, dropped_tokens = tokens(kept), tokens(dropped)
    lighting = str(specs.get("lighting") or "").casefold()
    dropped_extra = set(dropped_tokens) - set(kept_tokens)
    if not dropped_tokens or dropped_extra - {"rgb", "argb"}:
        return False
    if dropped_extra and not any(token in lighting for token in dropped_extra):
        return False
    allowed: set[str] = {"xmp", "expo", "ram", "memory", "dimm", "udimm", "sodimm", "mt", "s", "mhz"}
    if "xmp" in kept_tokens or "expo" in kept_tokens:
        allowed.update({"3", "0"})
    manufacturer = str(specs.get("manufacturer") or "")
    allowed.update(re.findall(r"[a-z0-9]+", manufacturer.casefold()))
    for field in ("module_count", "module_size_gb", "total_gb", "speed_mhz", "cas_latency"):
        if specs.get(field) is not None:
            allowed.add(str(specs[field]).casefold())
    count, size = specs.get("module_count"), specs.get("module_size_gb")
    if count is not None and size is not None:
        allowed.update({f"{count}x{size}gb", f"{count}x{size}g", f"{size}gx{count}",
                        f"{size}gbx{count}", f"{size}x{count}", f"{size}x{count}gb", f"{size}x{count}g"})
    if specs.get("module_size_gb") is not None:
        allowed.update({f"{specs['module_size_gb']}gb", f"{specs['module_size_gb']}g"})
    if specs.get("total_gb") is not None:
        allowed.update({f"{specs['total_gb']}gb", f"{specs['total_gb']}g"})
    if specs.get("speed_mhz") is not None:
        allowed.update({f"{specs['speed_mhz']}mhz", f"{specs['speed_mhz']}mt"})
    if specs.get("cas_latency") is not None:
        allowed.update({f"cl{specs['cas_latency']}", "cl"})
    if specs.get("memory_type"):
        allowed.add(str(specs["memory_type"]).casefold())
    return all(token in allowed for token in kept_tokens if token not in set(dropped_tokens))


def _memory_model_tokens(value: str, specs: dict) -> set[str]:
    """Model-name tokens left after verified kit facts are removed."""
    def tokens(text) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", str(text or "").casefold()))

    found = tokens(value)
    remove = {"ddr4", "ddr5", "ram", "memory", "gaming", "oc", "edition", "bulk",
              "amd", "intel", "xmp", "expo", "mt", "mhz", "cl"}
    remove.update(tokens(specs.get("manufacturer")))
    remove.update(tokens(specs.get("form_factor")))
    remove.update(tokens(specs.get("color")))
    for part in specs.get("part_numbers") or []:
        remove.update(tokens(part))
    for field in ("module_count", "module_size_gb", "total_gb", "speed_mhz", "cas_latency"):
        if specs.get(field) is not None:
            remove.update({str(specs[field]).casefold(), f"{specs[field]}gb",
                           f"{specs[field]}g", f"cl{specs[field]}",
                           f"{specs[field]}mt", f"{specs[field]}mhz"})
    # "6000MT s" tokenizes as a speed token plus a stray "s"; neither is
    # part of the kit name once the speed itself is verified.
    if any(re.fullmatch(r"\d+mt", token) for token in found):
        remove.add("s")
    count, size = specs.get("module_count"), specs.get("module_size_gb")
    if count is not None and size is not None:
        remove.update({f"{count}x{size}gb", f"{count}x{size}g", f"{size}gbx{count}",
                       f"{size}x{count}", f"{size}x{count}gb"})
    if "xmp" in found or "expo" in found:
        remove.update({"3", "0"})
    lighting = str(specs.get("lighting") or "").casefold()
    if lighting and lighting not in {"no", "none"}:
        remove.update(tokens(lighting) & {"rgb", "argb", "lcd", "led"})
        remove.update({"rgb", "argb"})
        if "rgb" in lighting:
            remove.add("rg")
    return found - remove


def _storage_model_tokens(value: str, specs: dict) -> set[str]:
    """Name tokens left after generic drive descriptors are removed."""
    def tokens(text) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", str(text or "").casefold()))

    found = tokens(value)
    remove = set(SERIES_GENERIC)
    remove.update(tokens(specs.get("manufacturer")))
    for part in specs.get("part_numbers") or []:
        remove.update(tokens(part))
    return {token for token in found
            if token not in remove
            and not token.isdigit()
            and not re.fullmatch(r"\d+(gbps|gb|tb|mb|rpm|g|k)", token)}


def _dl_one_apart(left: str, right: str) -> bool:
    """True when two tokens differ by one insertion, deletion, substitution
    or adjacent transposition (a vendor typo, not a different word)."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        diffs = [index for index, (a, b) in enumerate(zip(left, right)) if a != b]
        if len(diffs) == 1:
            return True
        return (len(diffs) == 2 and diffs[1] == diffs[0] + 1
                and left[diffs[0]] == right[diffs[1]] and left[diffs[1]] == right[diffs[0]])
    short, long = (left, right) if len(left) < len(right) else (right, left)
    return any(long[:index] + long[index + 1:] == short for index in range(len(long)))


def _memory_tokens_match(left: set[str], right: set[str]) -> bool:
    """Equal-sized family token sets whose words match as typos or truncations."""
    def related(first: str, second: str) -> bool:
        if first == second:
            return True
        if len(first) >= 4 and len(second) >= 4 and (first.startswith(second)
                                                     or second.startswith(first)):
            return True
        return len(first) >= 5 and len(second) >= 5 and _dl_one_apart(first, second)

    left_list, right_list = sorted(left), sorted(right)

    def assign(index: int, used: frozenset[int]) -> bool:
        if index == len(left_list):
            return True
        return any(related(left_list[index], right_list[choice])
                   and assign(index + 1, used | {choice})
                   for choice in range(len(right_list)) if choice not in used)

    return assign(0, frozenset())


def _model_description(kept, dropped, specs: dict, category: str) -> str | None:
    if not isinstance(kept, str) or not isinstance(dropped, str):
        return None
    part_numbers = specs.get("part_numbers") or []
    known_keys = {_part_number_key(part) for part in part_numbers}
    dropped_key = _part_number_key(dropped)
    candidates = {dropped_key} | {dropped_key.removesuffix(suffix)
                                  for suffix in ("wof", "tray", "box")
                                  if dropped_key.endswith(suffix)}
    if (looks_like_part_number(dropped) and not looks_like_part_number(kept)
            and candidates & known_keys):
        return "part_number_label"
    if category == "cpu" and (opn := _AMD_OPN.fullmatch(dropped.strip())):
        # AMD prints one processor's number in its tray and boxed codes
        # (100-000001404 / 100-100001404WOF).
        if any((own := _AMD_OPN.fullmatch(str(part).strip())) and own[1] == opn[1] for part in part_numbers):
            return "part_number_label"
    if category in {"cooler_air", "aio"}:
        sockets = {"1150", "1151", "1155", "1156", "1200", "1700", "1851", "115x", "am4", "am5"}

        def cooler_tokens(value: str) -> set[str]:
            return set(re.findall(r"[a-z0-9]+", value.casefold())) - sockets

        left_tokens, right_tokens = cooler_tokens(kept), cooler_tokens(dropped)
        if any(re.search(r"\d", token) for token in left_tokens) and left_tokens <= right_tokens \
                and all(not re.search(r"\d", token) for token in right_tokens - left_tokens) \
                and right_tokens - left_tokens <= set(re.findall(
                    r"[a-z0-9]+", f"{specs.get('manufacturer') or ''} {specs.get('series') or ''} alpine freezer".casefold())):
            return "compatible_model"
    if category == "psu":
        def model_tokens(value: str) -> list[str]:
            return re.findall(r"[a-z0-9]+", value.casefold())

        first, second = model_tokens(kept), model_tokens(dropped)
        long, short = (first, second) if len(first) >= len(second) else (second, first)
        if set(short) <= set(long):
            allowed: set[str] = set()
            if specs.get("wattage_w") is not None:
                allowed.update({str(specs["wattage_w"]), f"{specs['wattage_w']}w"})
            allowed.update(model_tokens(str(specs.get("color") or "")))
            if all(token in allowed for token in long if token not in set(short)):
                return "model_repeats_specs"

        def psu_tokens(value: str) -> set[str]:
            out: set[str] = set()
            for token in re.findall(r"[a-z0-9]+", value.casefold()):
                if token.isdigit():
                    continue
                stripped = re.sub(r"\d+", "", token)
                if stripped:
                    out.add(stripped)
            remove = {"series"}
            remove.update(re.findall(r"[a-z0-9]+", str(specs.get("manufacturer") or "").casefold()))
            remove.update(re.findall(r"[a-z0-9]+", str(specs.get("color") or "").casefold()))
            if specs.get("wattage_w") is not None:
                remove.add("w")
            if "3" in str(specs.get("atx_version") or ""):
                remove.add("pcie")
            return out - remove

        left_tokens, right_tokens = psu_tokens(kept), psu_tokens(dropped)
        if left_tokens and right_tokens and (left_tokens <= right_tokens
                                             or right_tokens <= left_tokens):
            return "model_repeats_specs"
    if category == "memory":
        for long, short in ((kept, dropped), (dropped, kept)):
            match = _MEMORY_MODEL_DETAIL.fullmatch(long)
            metrics = ("module_count", "module_size_gb", "speed_mhz", "cas_latency")
            if (match and same_value(match[1], short, field="model")
                    and all(specs.get(field) == int(value) for field, value in zip(metrics, match.groups()[1:]))):
                return "model_repeats_kit_specs"
        if _memory_model_subset(kept, dropped, specs):
            return "model_repeats_kit_specs"
        left = _memory_model_tokens(kept, specs)
        right = _memory_model_tokens(dropped, specs)
        # The dropped name may abbreviate the kept one; extra words only on
        # the dropped side (an edition the kept name lacks) stay a fight,
        # unless the kept side is nothing but a verified part number.
        if right <= left or not left:
            return "model_repeats_kit_specs"
        if left and len(left) == len(right) and _memory_tokens_match(left, right):
            return "model_repeats_kit_specs"
    if category == "gpu":
        def gpu_tokens(value: str) -> set[str]:
            return set(re.findall(r"[a-z0-9]+", value.casefold())) - {"nvidia", "amd", "intel"}

        dropped_joined = "".join(re.findall(r"[a-z0-9]+", dropped.casefold()))
        for part in specs.get("part_numbers") or []:
            key = _part_number_key(str(part))
            if key and (key in dropped_joined or key in kept.casefold().replace("-", "").replace(" ", "")):
                return "compatible_model"
        left_tokens, right_tokens = gpu_tokens(kept), gpu_tokens(dropped)
        if left_tokens and right_tokens and (left_tokens <= right_tokens
                                             or right_tokens <= left_tokens):
            return "compatible_model"
    if category == "cpu":
        def cpu_name_tokens(value: str) -> set[str]:
            return set(re.findall(r"[a-z0-9]+", value.casefold())) - {"intel", "amd", "processor"}

        left_tokens, right_tokens = cpu_name_tokens(kept), cpu_name_tokens(dropped)
        if left_tokens and right_tokens and (left_tokens <= right_tokens
                                             or right_tokens <= left_tokens):
            return "compatible_model"
    if category == "storage":
        left = _storage_model_tokens(kept, specs)
        right = _storage_model_tokens(dropped, specs)
        if right <= left or not left:
            return "compatible_model"
    return None


def _qualified_key(fact: dict, category: str, field: str | None) -> str | None:
    proof = fact.get("evidence")
    metric = schema.field_map(category).get(field) if field is not None else None
    if not isinstance(proof, dict) or metric is None:
        return None
    key, sku_keys = proof.get("matched_key"), proof.get("sku_keys")
    if (proof.get("complete") is True and proof.get("match_method") in {"exact_key", "barcode"}
            and isinstance(key, str) and key and isinstance(sku_keys, (list, tuple)) and key in sku_keys
            and proof.get("meaning") == field and proof.get("unit") == metric.unit
            and str(proof.get("source_url") or "").startswith("https://")
            and re.fullmatch(r"[0-9a-f]{64}", str(proof.get("fingerprint") or ""))):
        return key.casefold()
    return None


def _exclusive_primary_source(category: str, field: str | None, kept: dict, rivals: list[dict]) -> bool:
    if (kept.get("rank") != TIER_MANUFACTURER or not str(kept.get("source") or "").startswith("manufacturer:")
            or (kept.get("evidence") or {}).get("match_method") != "exact_key"
            or field in {"model", "series", "manufacturer", "part_numbers"}):
        return False
    return all(isinstance(rival.get("rank"), (int, float)) and rival["rank"] > TIER_MANUFACTURER
               for rival in rivals)


def _video_kinds(value: str, *, presence_only: bool = False) -> set[str]:
    """Connector kinds with VGA/D-Sub and the DVI variants folded together."""
    value = re.sub(r"(?<![\w-])DP(?![\w-])", "DisplayPort", value.replace(",", "|"))
    if presence_only:
        value = re.sub(r"\s*\((?:with\s+|supports?\s+)?display\s*port[^)]*\)", "", value, flags=re.I)
        value = re.sub(r"thunderbolt(?:\s*\d)?(?:\s*\(type-c\))?", "USB Type-C", value, flags=re.I)
        value = re.sub(r"usb4\s+type-c", "USB Type-C", value, flags=re.I)
    kinds = video_port_kinds(value, presence_only=presence_only)
    return {{"vga": "vga", "d-sub": "vga", "dvi": "dvi", "dvi-d": "dvi",
             "dvi-i": "dvi"}.get(kind, kind) for kind in kinds}


def _compatible_video_scope(kept: dict, dropped: dict) -> bool:
    for scope, detailed in ((kept, dropped), (dropped, kept)):
        metric = (scope.get("evidence") or {}).get("metric")
        scoped_value, detailed_value = scope.get("value"), detailed.get("value")
        if not isinstance(scoped_value, str) or not isinstance(detailed_value, str):
            continue
        detailed_kinds = _video_kinds(detailed_value)
        if metric == "video_port_presence":
            stated = _video_kinds(scoped_value, presence_only=True)
            if stated and detailed_kinds and (stated <= detailed_kinds
                                              or detailed_kinds <= stated):
                return True
        if metric == "graphics_device" and detailed_kinds:
            if re.fullmatch(r"(?:amd\s+(?:apu|radeon(?:\s+graphics)?)|intel\s+(?:uhd|hd)\s+graphics)",
                            scoped_value.strip(), re.I):
                return True
    return False


def _storage_lists_compatible(first, second) -> bool:
    return bool(compatible_board_storage(first, second)
                or board_storage_subset(first, second))


def _cpu_support_partial(partial: str, fuller: str) -> bool:
    def tokens(value: str) -> set[str]:
        return {re.sub(r"(\d+)g$", r"\1", token)
                for token in re.findall(r"[a-z0-9]+", value.casefold())} - {"series"}

    partial_tokens = tokens(partial)
    if "ryzen" in partial_tokens and partial_tokens <= tokens(fuller):
        return True
    # A socket-only claim ("Socket AM5") beside a CPU list whose named
    # generations exist only on that socket (Ryzen 8000/9000 are AM5-only)
    # scopes the same platform; an AM4-era list does not.
    return (partial_tokens in ({"socket", "am5"}, {"am5"})
            and bool(tokens(fuller) & {"8000", "9000"}))


def _evidence_is_bbox(evidence) -> bool:
    if not isinstance(evidence, dict):
        return False
    if evidence.get("metric") == "bounding_box_volume":
        return True
    return any(isinstance(item, dict)
               and (item.get("metric") == "bounding_box_volume"
                    or (isinstance(item.get("evidence"), dict)
                        and item["evidence"].get("metric") == "bounding_box_volume"))
               for item in evidence.get("inputs") or [])


def _core_cluster_figure(field: str, chip, stated, specs: dict) -> bool:
    """A hybrid Intel CPU's row that states one core cluster, not the chip.

    Shops print the E-core base (14900KS: 2.4 beside the P-core 3.2), the
    E-core count (16 of 24) or the all-P-core turbo under the favoured-core
    one (265K: 5.4 beside 5.5). Each is lower than the chip's own figure; a
    higher one is still a contradiction.
    """
    if not (isinstance(chip, (int, float)) and isinstance(stated, (int, float)) and 0 < stated < chip):
        return False
    if not _HYBRID_CPU.search(f"Core {specs.get('series') or ''} {specs.get('model') or ''}".replace("Core Core", "Core")):
        return False
    if field == "core_count":
        return stated % 4 == 0 and chip - stated in {2, 4, 6, 8}
    if field == "boost_clock_ghz":
        return chip - stated <= 0.2001
    return 0.5 <= stated / chip


def _audit_reason(category: str, field: str | None, conflict: dict, field_conflicts: list[dict], final_value, final_source,
                  *, review_required: bool, specs: dict | None = None,
                  listing_identifiers: dict[str, set[str]] | None = None,
                  identity_uncertain: bool = False) -> str | None:
    """Identify comparisons that add no unresolved claim to the review queue."""
    kept, dropped = conflict.get("kept"), conflict.get("dropped")
    if not isinstance(kept, dict) or not isinstance(dropped, dict):
        return None
    if dropped.get("source") == "matching:computed":
        if not dropped.get("listing_key"):
            # The original facts already competed in the merge. A projection
            # cannot add a vote, even when its conversion changes the value.
            return "matching_projection"
        if field == "model":
            # This source's listing-level model is generated by removing words
            # from the title. Preserve direct models and identity review flags.
            return "inferred_model"
    if field == "part_numbers" and not review_required and isinstance(final_value, list) \
            and isinstance(dropped.get("value"), list):
        final_keys = {_part_number_key(part) for part in final_value}
        dropped_keys = {_part_number_key(part) for part in dropped["value"]}
        if dropped_keys and dropped_keys <= final_keys:
            return "part_number_spelling"
        if dropped_keys and final_keys and all(
                any(_pn_abbreviation(dropped_key, final_key) for final_key in final_keys)
                for dropped_key in dropped_keys):
            return "part_number_spelling"
        if dropped_keys and final_keys and all(
                any(_pn_variant_word(dropped_key, final_key, specs or {}) for final_key in final_keys)
                for dropped_key in dropped_keys):
            return "part_number_spelling"
        articles = [{bool(_SHOP_ARTICLE_RE.fullmatch(key)) for key in keys}
                    for keys in (dropped_keys, final_keys)]
        if sorted(map(sorted, articles)) == [[False], [True]]:
            # A barcode or Noctua article number and the maker's model code are
            # two identifier systems; two different barcodes still conflict.
            return "listing_identifiers"
        if (category == "cpu" and kept.get("source") == "matching:computed"
                and dropped.get("source") == "matching:computed"
                and isinstance(dropped.get("value"), list) and dropped["value"]
                and all(isinstance(code, str)
                        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{4,}", code.strip())
                        for code in dropped["value"])):
            # Retailer codes and maker ordering codes name the same grouped
            # CPU in different identifier systems; identity already decided
            # the grouping, so both codes stay as audit evidence.
            return "listing_identifiers"
    if (field == "form_factor" and not review_required
            and str(dropped.get("source") or "").startswith("weak:")):
        return "ranked_source"
    if (field == "interface" and not review_required and re.fullmatch(
            r"\d{2,3}-bit", str(dropped.get("value") or "").strip(), re.I)):
        # A memory-bus width written into the interface column is no bus claim.
        return "compatible_filter"
    if (category == "motherboard" and field == "storage_interface" and not identity_uncertain
            and isinstance(final_value, list) and isinstance(kept.get("value"), list)
            and isinstance(dropped.get("value"), list)
            and _storage_lists_compatible(kept["value"], dropped["value"])
            and (_storage_lists_compatible(final_value, kept["value"])
                 or _storage_lists_compatible(final_value, dropped["value"]))):
        # The winning list may be a third listing's fuller or shorter row;
        # compatible partial lists describe one set of interfaces either way.
        # Unrelated invalid rear-I/O rows on this field do not veto: they
        # never entered the merge, and the invalid list still reports them.
        return "compatible_storage"
    if (category == "motherboard" and field == "cpu_support" and not review_required
            and isinstance(final_value, str) and isinstance(dropped.get("value"), str)
            and _cpu_support_partial(final_value, dropped["value"])
            and _cpu_support_partial(str(kept.get("value") or ""), dropped["value"])):
        # A derived chipset-table value and a vendor partial entry both sit
        # inside the fuller vendor support list; neither contradicts it.
        return "compatible_cpu_support"
    if (category == "case_fan" and field == "airflow_cfm"
            and _compatible_description(category, field, final_value, dropped.get("value"))
            == "compatible_airflow_units"):
        # Unit conversion is arithmetic identity, not a value proof: it
        # applies even when the winning fact's tier differs from the
        # loser's, where the general gate below would stop the audit.
        return "compatible_airflow_units"
    if (category == "motherboard" and field == "manufacturer"
            and isinstance(final_value, str) and isinstance(kept.get("value"), str)
            and isinstance(dropped.get("value"), str)):
        pair = {str(kept["value"]).casefold(), str(dropped["value"]).casefold()}
        if (len(pair) == 2 and len(pair & {"amd", "intel"}) == 1
                and final_value.casefold() in pair):
            # A listing's chip-platform facet (AMD/Intel) beside the board
            # maker names the same board's two roles, like the GPU rule.
            # Either side may win the merge; the published brand is
            # resolved downstream from the product's grouped listings.
            return "compatible_manufacturer"
    if not review_required and not identity_uncertain and final_value is not None:
        seen = (kept.get("value"), dropped.get("value"))
        if (final_source == "part_number"
                and field in {"color", "ecc", "form_factor", "total_gb", "lighting", "speed_mhz"}
                and (not str(dropped.get("source") or "").startswith(("manufacturer:", "override"))
                     or _code_spells_it(field, final_value, specs or {}))):
            # The maker spells it in this kit's own part number.
            return "maker_part_code"
        if field == "part_numbers" and isinstance(final_value, list) and isinstance(dropped.get("value"), list):
            # Gigabyte ends some shop copies of a card code with the "GD" of GDDR.
            final_keys = {_part_number_key(part).removesuffix("gd") for part in final_value}
            if dropped["value"] and all(_part_number_key(part).removesuffix("gd") in final_keys
                                        for part in dropped["value"]):
                return "part_number_spelling"
        if field == "model" and _model_padding(final_value, dropped.get("value"), category):
            return "compatible_model"
        if (field == "series" and dropped.get("source") == "title"
                and set(re.findall(r"\d{3,}", str(dropped.get("value")))) <= set(re.findall(r"\d{3,}", str(final_value)))
                and re.search(r"\d{3,}", str(dropped.get("value")))):
            return "compatible_series"
        if field == "speed" and re.sub(r"^DDR\d-", "", str(final_value)) == str(dropped.get("value")):
            return "compatible_speed"
        if field == "length_mm" and category == "gpu" and all(isinstance(v, (int, float)) for v in seen) \
                and abs(seen[0] - seen[1]) <= 1:
            return "compatible_dimensions"
        if (field == "chipset_support" and isinstance(final_value, list)
                and all(isinstance(value, list) and set(value) <= set(final_value) for value in seen)):
            # Shops list some of the chipsets the socket table already holds.
            return "compatible_chipset_support"
        if category == "gpu" and field == "interface":
            # The chip table states the link; shops name its generation.
            gens = {m[1] if (m := re.search(r"pcie\s*(\d)", str(value), re.I)) else None
                    for value in (final_value, *seen)}
            if len(gens) == 1 and None not in gens:
                return "compatible_interface"
        if category == "gpu" and field == "directx":
            if all(re.fullmatch(r"12(?:\.0)?(?: ultimate)?", str(value).strip(), re.I) for value in seen):
                return "compatible_directx"
        if category == "storage" and field == "interface":
            lanes = [_PCIE_LANES_RE.fullmatch(str(value).strip()) for value in (final_value, dropped.get("value"))]
            if all(lanes) and lanes[0].groups() == lanes[1].groups():
                return "compatible_storage"
        if category == "motherboard" and field == "socket":
            chipset = str((specs or {}).get("chipset") or "").upper()
            socket = CHIPSET_INFO.get(chipset, (None, None))[0]
            if socket and final_value == socket and dropped.get("value") != socket:
                return "contradicts_chipset"
        if (category == "cooler_air" and field == "tdp_w"
                and str((specs or {}).get("manufacturer") or "").casefold() == "noctua"):
            # Noctua rates no TDP (NSPR instead), so no shop figure can be checked.
            return "maker_publishes_no_rating"
    if (review_required or final_value is None or final_source != kept.get("tier")
            or not same_value(final_value, kept.get("value"), field=field)):
        return None

    if (category == "case_fan" and field == "connector"
            and (specs or {}).get("pwm") is True
            and isinstance(final_value, str) and isinstance(dropped.get("value"), str)):
        # One fan can carry several connector roles at once: 4-pin PWM power,
        # a 3-pin ARGB lighting lead, and a 6-pin iCUE LINK system cable are
        # different cables, not competing claims about one connector.
        maker = str((specs or {}).get("manufacturer") or "").strip().casefold()
        maker = maker.replace("®", "").strip()

        def connector_role(value: str) -> str | None:
            text = " ".join(value.casefold().replace("–", "-").replace("—", "-").split())
            text = re.sub(r"\b([346])\s*[- ]?\s*pins?\b", r"\1-pin", text)
            text = " ".join(text.split())
            if re.fullmatch(r"(?:pwm )?4-pin(?: pwm(?: power)?)?", text):
                return "pwm"
            if re.fullmatch(r"(?:5v )?3-pin(?: (?:5v )?argb(?: lighting)?)?", text):
                return "argb"
            if (re.fullmatch(r"(?:6-pin )?(?:icue )?link(?: 6-pin)?(?: (?:system )?cable)?", text)
                    or (text == "6-pin" and maker == "corsair")):
                return "link"
            return None

        roles = {connector_role(final_value), connector_role(str(dropped["value"]))}
        if roles in ({"pwm", "argb"}, {"pwm", "link"}):
            return "compatible_connector_roles"

    if (category == "storage" and field == "interface"
            and not review_required and not identity_uncertain
            and kept.get("value") == final_value
            and re.fullmatch(r"PCIe Gen \d\.0 x4", str(final_value))
            and (module := _M2_MODULE.fullmatch(str(dropped.get("value") or "")))
            and kept.get("source") == "vendor:detail"
            and dropped.get("source") == "vendor:detail"
            and isinstance(kept.get("listing_key"), str) and kept["listing_key"]
            and kept["listing_key"] == dropped.get("listing_key")
            and (specs or {}).get("form_factor") == f"M.2-{module[1]}"):
        # The same listing's M.2 module designation (card size, component
        # sides, key) says nothing about the bus, so it can't contradict it.
        return "compatible_storage"
    if reason := _compatible_description(category, field, final_value, dropped.get("value")):
        return reason
    if category == "gpu" and field == "manufacturer":
        chip = str((specs or {}).get("chip_manufacturer") or "").casefold()
        makers = {str(final_value).casefold(), str(dropped.get("value") or "").casefold()}
        if chip and chip in makers and len(makers) == 2:
            # Chip maker beside board maker names the same card's two roles.
            return "compatible_manufacturer"
    if (field in {"lighting", "led"}
            and str((specs or {}).get("manufacturer") or "").casefold()
            in {"corsair", "be quiet!", "lian li", "gigabyte"}
            and {str(final_value).casefold(), str(dropped.get("value") or "").casefold()}
            == {"rgb", "argb"}):
        # These makers sell addressable fans under their own plain RGB name.
        return "compatible_lighting"
    if (field in {"lighting", "led"}
            and str((specs or {}).get("manufacturer") or "").casefold()
            in {"corsair", "be quiet!", "lian li", "gigabyte"}
            and isinstance(final_value, str) and isinstance(dropped.get("value"), str)):
        final_tokens = {token.strip().casefold() for token in final_value.split("|")}
        dropped_tokens = {token.strip().casefold() for token in dropped["value"].split("|")}
        if (dropped_tokens == {"rgb"} and "argb" in final_tokens
                and final_tokens <= {"argb", "lcd", "led", "rgb"}):
            # The plain-RGB spelling of an addressable list that also
            # carries an LCD (or LED) element names the same lighting.
            return "compatible_lighting"
    if field == "color" and isinstance(final_value, str) and isinstance(dropped.get("value"), str):
        kept_colours = {token.strip().casefold() for token in final_value.split("/")}
        dropped_colours = {token.strip().casefold() for token in dropped["value"].split("/")}
        def derived_fact(fact: dict) -> bool:
            return str(fact.get("source") or "").startswith(
                ("title", "matching:computed", "xref:", "ivory:cut-label"))

        if (kept_colours and dropped_colours
                and (kept_colours <= dropped_colours or dropped_colours <= kept_colours)
                and (derived_fact(kept) or derived_fact(dropped))):
            return "compatible_color"

    if field == "integrated_graphics" and dropped.get("source") == "ivory:cut-label":
        maker = str((specs or {}).get("manufacturer") or "").casefold()
        value = str(dropped.get("value") or "").casefold()
        if (maker == "amd" and "intel" in value) or (maker == "intel" and ("radeon" in value or "amd" in value)):
            return "wrong_brand_filter"
    if (field == "ethernet" and kept.get("listing_key") and kept.get("listing_key") == dropped.get("listing_key")):
        values = [str(kept.get("value") or ""), str(dropped.get("value") or "")]
        chip = next((value for value in values if _LAN_NAMES.fullmatch(value.strip())), None)
        summary = next((value for value in values if value is not chip), "")
        if chip and summary.strip().casefold() in {"yes", "ethernet", "gigabit ethernet", "lan 1 gb/s"}:
            return "compatible_ethernet"
    if category == "motherboard" and field == "onboard_video" and _compatible_video_scope(kept, dropped):
        return "compatible_video_scope"
    if field == "model" and (reason := _model_description(final_value, dropped.get("value"), specs or {}, category)):
        return reason
    if field == "series" and isinstance(final_value, str) and isinstance(dropped.get("value"), str):
        if _same_series(final_value, dropped["value"], (specs or {}).get("manufacturer")):
            return "compatible_series"
    if field == "part_numbers" and isinstance(final_value, list) and isinstance(dropped.get("value"), list):
        final_keys = {_part_number_key(part) for part in final_value}
        dropped_keys = {_part_number_key(part) for part in dropped["value"]}
        if dropped_keys and dropped_keys <= final_keys:
            return "part_number_spelling"
    detail = dropped.get("evidence") or {}
    if (field in {"lighting", "led"} and dropped.get("source") == "title"
            and detail.get("metric") == "lighting_presence" and final_value in ("ARGB", "ARGB | LCD")):
        return "compatible_lighting"
    if (field == "volume_l" and detail.get("metric") == "bounding_box_volume"
            and not _evidence_is_bbox(kept.get("evidence"))
            and kept.get("source") != "matching:computed"):
        return "calculated_volume"
    if (field == "volume_l" and _evidence_is_bbox(kept.get("evidence"))
            and dropped.get("source") in {"title", "vendor:detail"}):
        # A stated volume and the bounding box of the outer dimensions are
        # different definitions, not two measurements of one quantity.
        return "calculated_volume"
    if field == "height_mm" and dropped.get("source") == "ivory:cut-label" \
            and kept.get("source") == "matching:computed":
        def listing_key(fact: dict) -> str:
            if fact.get("listing_key"):
                return str(fact["listing_key"])
            origin = str((fact.get("evidence") or {}).get("origin") or "")
            return ":".join(origin.split(":")[:2]) if origin.count(":") >= 2 else ""

        dropped_key = listing_key(dropped)
        inputs = (kept.get("evidence") or {}).get("inputs") or []
        if dropped_key and any(
                claim.get("source") == "vendor:detail" and listing_key(claim) == dropped_key
                and same_value(claim.get("value"), final_value, field=field)
                for claim in inputs if isinstance(claim, dict)):
            return "estimated_filter"

    # The explicit proof rules still own these families, including shadow mode
    # and cases whose evidence failed a proof requirement.
    if (category == "case_fan" and field in FAN_FIELDS) or (category == "case" and field in CASE_CLEARANCES):
        return None

    if dropped.get("source") == "ivory:cut-label":
        observed = dropped.get("value")
        if (category, field) in {("case", "front_usb"), ("motherboard", "usb_ports")}:
            if includes_usb_facets(final_value, observed):
                return "compatible_filter"
        if (category == "motherboard" and field == "onboard_video"
                and (kept.get("source") in _STRUCTURED_LISTING_SOURCES
                     or str(kept.get("source") or "").startswith("manufacturer:"))
                and isinstance(final_value, str) and isinstance(observed, str)):
            selected = {part.strip() for part in final_value.split("|")}
            facets = {part.strip() for part in observed.split("|")}
            if facets <= {"HDMI", "DisplayPort", "USB Type-C"} and facets <= selected:
                return "compatible_filter"
            facet_kinds = _video_kinds(observed, presence_only=True)
            final_kinds = _video_kinds(final_value)
            if facet_kinds and facet_kinds <= final_kinds:
                return "compatible_filter"
            alt_evidence = bool(
                re.search(r"usb[ -]?4|type-c|thunderbolt",
                          str((specs or {}).get("usb_ports") or ""), re.I)
                or _USB4_CHIPSETS.match(str((specs or {}).get("chipset") or "").casefold()))
            if (facet_kinds == final_kinds | {"usb-c"} and alt_evidence):
                # The filter's extra Type-C facet is the board's own rear
                # USB4/Thunderbolt port, which carries DisplayPort.
                return "compatible_filter"
            if ("usb-c" in facet_kinds and "displayport" in final_kinds
                    and facet_kinds - {"usb-c"} <= final_kinds and alt_evidence):
                # The filter names the rear USB-C video facet while the
                # selected list calls the same USB4/Thunderbolt DisplayPort
                # output by its signal kind.
                return "compatible_filter"

    if (category == "motherboard" and field == "onboard_video"
            and dropped.get("source") != "ivory:cut-label"
            and isinstance(final_value, str)):
        kept_counts = video_port_counts(final_value)
        dropped_counts = video_port_counts(str(dropped.get("value") or ""))

        def dp_alt_counts(counts):
            # A rear USB4/Thunderbolt Type-C port carries DisplayPort: when
            # the board evidence shows such a port, one side may name it
            # "USB Type-C" where the other says "DisplayPort". Merge the
            # usb-c count into displayport only when no explicit count on
            # the other spelling contradicts it.
            if "usb-c" not in counts:
                return counts
            merged = dict(counts)
            usb_count = merged.pop("usb-c")
            displayport = merged.get("displayport")
            if displayport is None:
                merged["displayport"] = usb_count
            elif usb_count is not None and displayport != usb_count:
                return counts
            return merged

        alt_evidence = bool(
            re.search(r"usb[ -]?4|thunderbolt|display\s*port\s+alt|dp[ -]?alt",
                      str((specs or {}).get("usb_ports") or ""), re.I)
            or _USB4_CHIPSETS.match(str((specs or {}).get("chipset") or "").casefold())
            or re.search(r"display\s*port\s+alt|dp[ -]?alt",
                         f"{final_value} {dropped.get('value') or ''}", re.I))
        if alt_evidence and kept_counts and dropped_counts:
            kept_counts = dp_alt_counts(kept_counts)
            dropped_counts = dp_alt_counts(dropped_counts)
        if kept_counts and dropped_counts:
            kept_kinds, dropped_kinds = set(kept_counts), set(dropped_counts)
            if kept_kinds <= dropped_kinds or dropped_kinds <= kept_kinds:
                if all(kept_counts[kind] is None or dropped_counts[kind] is None
                       or kept_counts[kind] == dropped_counts[kind]
                       for kind in kept_kinds & dropped_kinds):
                    return "compatible_video_scope"

    if (category == "cpu" and field in {"base_clock_ghz", "boost_clock_ghz", "core_count"}
            and kept.get("rank") == TIER_REFERENCE and _core_cluster_figure(
                field, final_value, dropped.get("value"), specs or {})):
        return "compatible_core_scope"

    rank, losing_rank = kept.get("rank"), dropped.get("rank")
    if (conflict.get("kind") != "cross_tier" or not isinstance(rank, (int, float))
            or not isinstance(losing_rank, (int, float)) or not rank < losing_rank):
        return None
    if (rank == TIER_VENDOR and losing_rank > TIER_VENDOR and kept.get("listing_key")
            and kept["listing_key"] == dropped.get("listing_key")
            and kept.get("source") in _STRUCTURED_LISTING_SOURCES):
        # An explicit field outranks a parser reading the same listing. The
        # title-witness pass can still raise a separate consistency issue.
        return "ranked_source"
    if rank == TIER_REFERENCE and losing_rank >= TIER_TITLE:
        # A reference value already outranks title fragments and weak
        # inferences; a manufacturer rival below vendor tier stays a fight.
        return "ranked_source"
    if rank == TIER_REFERENCE and field == "form_factor" and losing_rank > TIER_MANUFACTURER:
        return "ranked_source"
    if (rank == TIER_REFERENCE and field in {"base_clock_ghz", "boost_clock_ghz", "length_mm"}
            and dropped.get("source") == "matching:computed"):
        # Title-derived clocks mix base and boost (and P/E-core bases); the
        # reference row already decided this measurement.
        return "ranked_source"
    if rank not in {TIER_MANUFACTURER, TIER_CATALOG}:
        return None
    key = _qualified_key(kept, category, field)
    if key is None:
        return None
    rivals = [row["dropped"] for row in field_conflicts if isinstance(row.get("dropped"), dict)]
    identifiers = listing_identifiers or {}
    if losing_rank < TIER_VENDOR:
        # Icecat syndicates the brand's information. On the same printed SKU,
        # prefer the brand's own copy when no equally authoritative clash exists.
        issuer = kept["source"].partition(":")[2]
        if (losing_rank == TIER_CATALOG and dropped.get("source") == f"catalog:icecat:{issuer}"
                and _qualified_key(dropped, category, field) == key
                and any(key in codes for codes in identifiers.values())
                and _exclusive_primary_source(category, field, kept, rivals)):
            return "exact_primary_source"
        return None
    competing = [rival for rival in rivals if _retailer_claim(rival)
                 and same_value(rival.get("value"), dropped.get("value"), field=field)]
    if len({_retailer_claim(claim) for claim in competing}) > 1:
        if (_exclusive_primary_source(category, field, kept, rivals)
                and all(key in identifiers.get(claim.get("listing_key"), set()) for claim in competing)):
            return "exact_primary_source"
        return None
    return "ranked_source"


# A conflict against one of these is the product echoing a value it already
# computed (the matching bridge, a listing title, a cut label). It stays in the
# merge report as evidence, but it is not an independent source disagreeing and
# must not fill the public triage sample.
_DERIVED_SOURCE_PREFIXES = ("matching:computed", "title", "ivory:cut-label",
                            "weak:", "extracted:", "derived:")


def _derived_source(payload) -> bool:
    return (isinstance(payload, dict)
            and str(payload.get("source") or "").startswith(_DERIVED_SOURCE_PREFIXES))


# Name-like fields compare representations, never arbitrary token subsets:
# suffixes, editions, colours and numbers may distinguish physical SKUs.
_WORDY_FIELDS = frozenset({"model", "series", "lighting", "color"})


def _tokens(value) -> frozenset:
    return frozenset(re.findall(r"[a-z0-9]+", str(value).lower()))


_USB_PORT = re.compile(
    r"(?:\d+\s*x\s*)?usb(?:\s+\d(?:\.\d)?(?:\s+gen\s+\d(?:x\d)?)?)?"
    r"(?:[ -]+type[ -][ac])?"
)


def _usb_port_list(value: str) -> list[str] | None:
    """Accept plain, explicit descriptions without positional annotations."""
    entries = [" ".join(part.casefold().split()) for part in re.split(r"[|,]", value)]
    if len(entries) < 2 or not all(_USB_PORT.fullmatch(entry) for entry in entries):
        return None
    return sorted(entries)


def _same_model_without_brand(brand, kept, dropped) -> bool:
    """A recorded manufacturer prefix can repeat the same model text."""
    if not all(isinstance(value, str) and value.strip() for value in (brand, kept, dropped)):
        return False
    prefix = " ".join(brand.casefold().split()) + " "

    def bare_model(value):
        text = " ".join(value.casefold().split())
        return text.removeprefix(prefix)

    left, right = bare_model(kept), bare_model(dropped)
    return (bool(re.search(r"\d", left)) and left == right
            and kept.casefold() != dropped.casefold())


_WIFI_STANDARD = re.compile(r"wi-fi (?:[4-7]|6e)", re.I)
_LAN_SPEED = re.compile(r"lan (?:10|5|2\.5|1) gb/s", re.I)
_PCIE_INTERFACE = re.compile(r"pci(?:[ -]?e|\s+express)(?:\s+(\d\.\d))?(?:\s+x(1|2|4|8|16|32))?", re.I)
_AUDIO_CODEC = re.compile(r"\b(?:codec|realtek\s+alc\d+[a-z]*)\b", re.I)
_AUDIO_PORT_COUNT = re.compile(r"\d+ ports?(?:\s*\+\s*s/pdif)?", re.I)
_NO_AUDIO = re.compile(r"\b(?:no|none|without)\b", re.I)
_MODEL_LABELS = {
    "case": re.compile(r"^case\s+|\s+case$", re.I),
    "aio": re.compile(r"\s+liquid (?:cpu )?cooler$", re.I),
    "cooler_air": re.compile(r"\s+cpu cooler$", re.I),
}


def _same_model_without_category_label(category: str, kept, dropped) -> bool:
    label = _MODEL_LABELS.get(category)
    if label is None or not isinstance(kept, str) or not isinstance(dropped, str):
        return False
    left, right = (label.sub("", value.strip()).strip() for value in (kept, dropped))
    return bool(re.search(r"\d", left) and same_value(left, right, field="model"))


def _wording_only(field, kept, dropped) -> bool:
    if field == "usb_ports" and isinstance(kept, str) and isinstance(dropped, str):
        ports = _usb_port_list(kept)
        return ports is not None and ports == _usb_port_list(dropped)
    if field == "wireless" and isinstance(kept, str) and isinstance(dropped, str):
        return bool(_WIFI_STANDARD.fullmatch(kept.strip())) and dropped.strip().casefold() == "yes"
    if field == "bluetooth" and isinstance(kept, str) and isinstance(dropped, str):
        for presence, specific in ((kept, dropped), (dropped, kept)):
            if (presence.strip().casefold() == "yes"
                    and re.fullmatch(r"(?:bluetooth\s*)?\d\.\d", specific.strip(), re.I)):
                return True
    if field == "ethernet" and isinstance(kept, str) and isinstance(dropped, str):
        return (bool(_LAN_SPEED.fullmatch(kept.strip()))
                and dropped.strip().casefold() in {"yes", "ethernet"})
    if field in ("onboard_video", "expansion_slots") and isinstance(kept, str) and isinstance(dropped, str):
        return same_port_list(field, kept, dropped)
    if field == "interface" and isinstance(kept, str) and isinstance(dropped, str):
        left, right = (_PCIE_INTERFACE.fullmatch(value.strip()) for value in (kept, dropped))
        return bool(left and right and all(b is None or a == b for a, b in zip(left.groups(), right.groups())))
    if field == "audio" and isinstance(kept, str) and isinstance(dropped, str):
        for codec_side, port_side in ((kept, dropped), (dropped, kept)):
            if not _AUDIO_PORT_COUNT.fullmatch(port_side.strip()) or _NO_AUDIO.search(codec_side):
                continue
            if _AUDIO_CODEC.search(codec_side):
                return True
            if re.search(r"\b(?:supremefx|alc\d+|[a-z]\d{3,4}[a-z]*)\b", codec_side, re.I) \
                    and re.search(r"\d", codec_side):
                return True
        return False
    if field in ("lighting", "led") and isinstance(kept, str) and isinstance(dropped, str):
        # Presence and an explicit positive lighting type are compatible,
        # not two competing standards. Full source conflicts stay in the
        # spec report; real RGB/ARGB and positive/negative fights stay in QA.
        for presence, specific in ((kept, dropped), (dropped, kept)):
            tokens = _tokens(specific)
            if presence.strip().lower() == "yes" and tokens and tokens <= {"rgb", "argb", "lcd", "led"}:
                return True
    if field not in _WORDY_FIELDS or not isinstance(kept, str) or not isinstance(dropped, str):
        return False
    return same_value(kept, dropped, field=field)


def _case_key(case: dict) -> str:
    return json.dumps([case.get("kind"), case.get("product_id"), case.get("field"),
                       case.get("kept"), case.get("dropped"), case.get("detail")],
                      sort_keys=True, ensure_ascii=False, default=str)


def case_id(case: dict) -> str:
    """The key `data/matching/qa_dismissed.json` stores a case under."""
    return f"{case.get('kind')}|{case.get('product_id')}|{case.get('field') or case.get('review_id') or case.get('vendor') or ''}"


def qa_cases(report_dict: dict, limit: int | None = 200,
             per_category: int | None = None,
             dismissed: frozenset | set | None = None) -> list[dict]:
    """spec_conflict + core_gap cases for data/site/qa.json (public #/qa page).

    One case per distinct (product, field, kept, dropped): the merge records a
    conflict per losing fact, so one disagreement arrives once per source.
    `per_category` caps the merge conflicts of each category, so a cap cannot
    fill up with the alphabetically first category. `limit=None` returns every
    case; a finite `limit` caps open cases after the category sort. Audit-only
    comparisons keep their evidence but do not count against either cap. A case whose
    `case_id` is in `dismissed` is kept but flagged `dismissed`, and no cap
    counts it: the local QA tool still lists it (to reopen it), the public
    page and the counts skip it."""
    dismissed = dismissed or frozenset()
    cases: list[dict] = []
    seen: set[str] = set()
    taken: dict[str, int] = {}

    def add(case: dict) -> None:
        key = _case_key(case)
        if key in seen:
            return
        seen.add(key)
        cases.append(case)

    # If a projection and a direct observation produce the same pair, keep
    # the direct observation regardless of which came first in the merge.
    for conflict in sorted(report_dict.get("conflicts", []), key=lambda row: bool(row.get("audit_only"))):
        kept, dropped = _bare_value(conflict.get("kept")), _bare_value(conflict.get("dropped"))
        category = str(conflict.get("category") or "")
        case = {
            "kind": "spec_conflict",
            "product_id": conflict.get("product_id"),
            "category": conflict.get("category"),
            "vendor": "",
            "field": conflict.get("field"),
            "titles": [],
            "kept": kept,
            "dropped": dropped,
            "offers": [],
            "derived": (_derived_source(conflict.get("kept"))
                        or _derived_source(conflict.get("dropped"))),
            **({"fixed": True} if conflict.get("fixed") else {}),
            **({"auto_resolved": True} if conflict.get("auto_resolved") else {}),
            **({"resolution": conflict["resolution"]} if conflict.get("resolution") else {}),
            **({"audit_only": conflict["audit_only"]} if conflict.get("audit_only") else {}),
        }
        dismissed_case = case_id(case) in dismissed
        if not dismissed_case and (conflict.get("wording_only")
                                   or (case["field"] == "model"
                                       and _same_model_without_category_label(category, kept, dropped))
                                   or _wording_only(conflict.get("field"), kept, dropped)):
            continue
        if _case_key(case) in seen:
            continue
        if dismissed_case:
            add({**case, "dismissed": True})
            continue
        if case.get("fixed") or case.get("auto_resolved") or case.get("audit_only"):
            add(case)
            continue
        if per_category is not None and taken.get(category, 0) >= per_category:
            continue
        taken[category] = taken.get(category, 0) + 1
        add(case)
    for issue in report_dict.get("issues", []):
        if issue.get("kind") != "spec_conflict":
            continue
        case = {
            "kind": "spec_conflict",
            "product_id": issue.get("product_id"),
            "category": issue.get("category"),
            "vendor": "",
            "field": issue.get("field"),
            "titles": [],
            "kept": issue.get("kept"),
            "dropped": issue.get("dropped"),
            "detail": issue.get("detail"),
            "offers": [],
            **({"fixed": True} if issue.get("fixed") else {}),
            **({"rule": issue["rule"]} if issue.get("rule") else {}),
            # The rule already threw out the SPD default; nothing is left to ask.
            **({"audit_only": "rejected_memory_default"}
               if " is the default, not the DDR" in str(issue.get("detail")) else {}),
            **({"kept_field": issue["kept_field"], "kept_value": issue.get("kept_value")}
               if issue.get("kept_field") else {}),
        }
        if case_id(case) in dismissed:
            case["dismissed"] = True
        add(case)

    # Core-compatibility gaps (plan todo #7): one case per product, listing
    # every missing core field. These are the products that cannot answer
    # "will it fit/work with the rest of my build" — the ones a human should
    # look at first, ahead of value conflicts.
    by_product: dict[tuple, dict] = {}
    for gap in report_dict.get("core_gaps", []):
        key = (str(gap.get("product_id") or ""), str(gap.get("category") or ""))
        slot = by_product.setdefault(key, {
            "kind": "core_gap",
            "product_id": gap.get("product_id"),
            "category": gap.get("category"),
            "vendor": "",
            "titles": [],
            "fields": [],
            "offers": [],
        })
        field = str(gap.get("field") or "")
        if field and field not in slot["fields"]:
            slot["fields"].append(field)
    for gap_case in by_product.values():
        if case_id(gap_case) in dismissed:
            gap_case["dismissed"] = True
        cases.append(gap_case)

    cases.sort(key=lambda c: (str(c.get("category") or ""),
                              str(c.get("product_id") or "")))
    if limit is None:
        return cases
    # History is not open work, even when it sorts first. Category and global
    # caps both count only unresolved cases.
    visible: list[dict] = []
    open_taken = 0
    for case in cases:
        if case.get("dismissed") or case.get("fixed") or case.get("auto_resolved") or case.get("audit_only"):
            visible.append(case)
        elif open_taken < limit:
            visible.append(case)
            open_taken += 1
    return visible
