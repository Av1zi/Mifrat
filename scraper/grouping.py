"""Which listings are one product.

`match_listings` runs the tiers below, in order. Every tier reads and changes
the same `_Grouping`: listing key -> product id, plus what is known about each
product id. The questions a tier asks (what is this listing's model code, do
these two contradict each other) live in scraper/matching.py and
scraper/identity.py; this module only decides who joins whom, and in what
order.

`python scripts/check_identity_merge.py --self-test` and
scripts/check_identity_connectivity.py hold the rules.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from scraper import identity
from scraper.image_score import pick_image
from scraper.image_urls import candidate_urls
from scraper.matching import (
    offer_condition,
    _MODEL_CODE_BRANDS,
    ACCESSORY_CATEGORIES,
    DEAL_PHRASE_RE,
    _auto_resolution,
    _confirmed_cpu_packaging,
    _dominant_code,
    _identity_qr_case,
    _identity_token,
    _identity_values,
    _listing_eans,
    _model_token_conflict,
    _offer_model_tokens,
    _pid_rank,
    _proven_same_part,
    _split_packaging_subgroups,
    _strip_gv_prefix,
    adopt_title_part_numbers,
    best_name,
    bridge_board_title_codes,
    build_description,
    choose_best_offer,
    collapse_vendor_twins,
    complete_gigabyte_mpn,
    critical_conflict,
    enrich_products_with_pckombo,
    identity_pid_suffix,
    is_conditional_offer,
    load_manual,
    manufacturer_model_code,
    merge_offer_attributes,
    model_code_key,
    mpn_part_key,
    name_from_attributes,
    normalize_cpu_legacy_attrs,
    normalize_sku,
    offer_from_listing,
    order_split_clusters,
    slug,
    strip_colour_word_mpns,
    title_category,
)
from scraper.specs.witness import listing_title_packaging, part_number_packaging

UNCATEGORIZED = ("other", "", None)
COOLING_CATEGORIES = ("case_fan", "cooler_air", "aio", "accessories", "cooling_other")


def match_listings(
    enriched_listings: list[dict],
    manual_path: Path | str | None = None,
    previous_assignments: dict[str, str] | None = None,
) -> dict:
    """Build the canonical products.

    `previous_assignments` (listing key -> pid of the last build) only orders
    split clusters so the one that held a bare pid keeps it.
    """
    grouping = _Grouping(enriched_listings, manual_path, previous_assignments or {})
    grouping.repair_part_numbers()

    grouping.apply_manual_merges()
    grouping.join_curated_part_numbers()
    grouping.join_by_identity()
    grouping.join_by_mpn()
    grouping.join_by_vendor_sku()
    grouping.unite_mpn_and_sku_twins()
    grouping.split_contradicting_members()
    grouping.reconcile_with_identity()
    grouping.add_singletons()
    # Last, so a product that already has a name keeps it.
    grouping.unite_by_barcode()
    grouping.unite_by_model_code()

    grouping.flag_packaging_conflicts()
    grouping.flag_weak_packaging()

    products, product_sizes = grouping.build_products()
    return {
        "products": products,
        "assignments": grouping.assignments,
        "product_sizes": product_sizes,
        # Old pid -> surviving pid, so product URLs, the saved-build rows
        # (insert-only) and the price-history series keep resolving.
        "pid_aliases": grouping.pid_aliases,
        # Identity decisions worth a human look (identity_merge,
        # variant_conflict, split_candidate, packaging_conflict).
        "identity_cases": grouping.identity_cases,
    }


class _Links:
    """Union-find over listing keys; the smallest key names its component."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, key: str) -> None:
        self.parent.setdefault(key, key)

    def root(self, key: str) -> str:
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def join(self, a: str, b: str) -> None:
        root_a, root_b = self.root(a), self.root(b)
        if root_a != root_b:
            self.parent[max(root_a, root_b)] = min(root_a, root_b)


class _Members:
    """Product id -> its listings, as one tier sees and changes them.

    Built from the assignments when a tier starts. Within the tier every join
    and merge goes through here, so both directions stay in step.
    """

    def __init__(self, grouping: _Grouping) -> None:
        self.grouping = grouping
        self.keys: dict[str, list[str]] = {}
        for key, pid in grouping.assignments.items():
            self.keys.setdefault(pid, []).append(key)

    def __contains__(self, pid: str) -> bool:
        return pid in self.keys

    def of(self, pid: str) -> list[dict]:
        return [self.grouping.by_key[key] for key in self.keys.get(pid, [])]

    def join(self, listing: dict, pid: str) -> bool:
        """Put an unassigned listing on `pid`, unless a human said not to."""
        if self.grouping.blocked([listing], self.of(pid)):
            return False
        self.grouping.assignments[listing["listing_key"]] = pid
        self.keys.setdefault(pid, []).append(listing["listing_key"])
        return True

    def merge(self, pid: str, survivor: str) -> bool:
        """Move every listing of `pid` onto `survivor` and retire `pid`,
        unless a human not_match verdict stands between them."""
        if self.grouping.blocked(self.of(pid), self.of(survivor)):
            return False
        for key in self.keys.pop(pid, []):
            self.grouping.assignments[key] = survivor
            self.keys.setdefault(survivor, []).append(key)
        self.grouping.meta.pop(pid, None)
        return True


class _Grouping:
    def __init__(self, listings: list[dict], manual_path: Path | str | None,
                 previous_assignments: dict[str, str]) -> None:
        self.listings = listings
        self.by_key = {listing["listing_key"]: listing for listing in listings}
        self.previous_assignments = previous_assignments
        self.manual_key_to_pid, self.manual_products, self.blocked_pairs = load_manual(manual_path)

        self.assignments: dict[str, str] = {}   # listing key -> pid
        self.meta: dict[str, dict] = {}         # pid -> how it was made, curated values
        self.pid_aliases: dict[str, str] = {}   # retired pid -> survivor
        self.identity_info: dict[str, dict] = {}  # model: pid -> code, axes, part numbers
        self.naming_flagged: dict[str, list[str]] = {}  # pid -> titles that disagree
        self.identity_cases: list[dict] = []

    # --- shared helpers ----------------------------------------------------

    def blocked(self, left: Iterable[dict], right: Iterable[dict]) -> bool:
        """Human not_match verdict: these listings must never share a product.
        Only an explicit manual merge wins over it."""
        if not self.blocked_pairs:
            return False
        right = list(right)
        return any(frozenset((a["listing_key"], b["listing_key"])) in self.blocked_pairs
                   for a in left for b in right if a["listing_key"] != b["listing_key"])

    def unassigned(self) -> Iterable[dict]:
        return (e for e in self.listings if e["listing_key"] not in self.assignments)

    def pids_of(self, listings: Iterable[dict]) -> list[str]:
        """The products these listings are on right now, in listing order."""
        return list(dict.fromkeys(self.assignments[e["listing_key"]] for e in listings))

    def matched_by(self, pid: str) -> str | None:
        return (self.meta.get(pid) or {}).get("matched_by")

    def add_meta(self, pid: str, matched_by: str, **extra) -> None:
        self.meta.setdefault(pid, {"product_id": pid, "matched_by": matched_by, **extra})

    def maker_part_numbers(self, category, listings: Iterable[dict]) -> list[str | None]:
        """Each listing's part number when the manufacturer printed it, else None."""
        shared = self.shared_pns.get(str(category), frozenset())
        return [identity.part_number_key(e.get("mpn"))
                if identity.part_number_class(e.get("mpn"), e, shared) == "manufacturer" else None
                for e in listings]

    # --- 0. part numbers ---------------------------------------------------

    def repair_part_numbers(self) -> None:
        """Every tier reads `mpn`, so repairs come first: Gigabyte's missing
        tail, a part number only the title prints, a colour word on the end."""
        for listing in self.listings:
            complete_gigabyte_mpn(listing)
        adopt_title_part_numbers(self.listings, identity.shared_part_numbers(self.listings))
        strip_colour_word_mpns(self.listings)
        # Codes several vendors print in a category are maker part numbers
        # whatever their shape.
        self.shared_pns = identity.shared_part_numbers(self.listings)

        # Verified manufacturer model codes (unite_by_model_code, and the spec
        # build's part_numbers). Set only where found.
        for listing in self.listings:
            listing.pop("model_code", None)
            if code := manufacturer_model_code(listing):
                listing["model_code"] = code

    # --- 1. curated products -----------------------------------------------

    def apply_manual_merges(self) -> None:
        for listing in self.listings:
            pid = self.manual_key_to_pid.get(listing["listing_key"])
            if not pid:
                continue
            self.assignments[listing["listing_key"]] = pid
            self.meta.setdefault(pid, {"product_id": pid, "matched_by": "manual",
                                       **self.manual_products.get(pid, {})})

    def join_curated_part_numbers(self) -> None:
        """A listing printing the exact part number of one curated product's
        listing is that product.

        The curator merged by hand what the tiers could not, so another
        vendor's copy of the same code would otherwise land on a second
        product beside it. The code must name exactly one curated product of
        the category. A CPU whose packaging label disagrees with the curated
        product's stays where the tiers put it (box and tray are two products)
        and is flagged.
        """
        members: dict[str, list[dict]] = {}
        owners_of: dict[tuple[str, str], set[str]] = {}
        for listing in self.listings:
            pid = self.assignments.get(listing["listing_key"])
            if not pid:
                continue
            members.setdefault(pid, []).append(listing)
            category = str(listing.get("category_normalized") or "")
            code = identity.part_number_key(listing.get("mpn"))
            if category in identity.IDENTITY_CATEGORIES and code:
                owners_of.setdefault((category, code), set()).add(pid)

        for listing in self.unassigned():
            category = str(listing.get("category_normalized") or "")
            code = identity.part_number_key(listing.get("mpn"))
            if len(code) < 6 or not re.search(r"[A-Z]", code) or not re.search(r"\d", code):
                continue
            owners = owners_of.get((category, code)) or set()
            if len(owners) != 1:
                continue
            pid = next(iter(owners))
            if self.blocked([listing], members[pid]):
                continue
            # A listing with no packaging evidence of its own takes the curated one.
            own_pack = identity.stated_packaging(listing) if category == "cpu" else None
            if own_pack and any(identity.stated_packaging(m) not in (None, own_pack)
                                for m in members[pid]):
                self.identity_cases.append(_identity_qr_case(
                    category, members[pid] + [listing],
                    kind="packaging_conflict", pid=pid,
                    extra={
                        "vendor": listing.get("vendor_id"),
                        "model_code": identity.model_code(category, listing),
                        "resolved": False,
                        "reason": "same part number as a curated product",
                    },
                ))
                continue
            self.assignments[listing["listing_key"]] = pid
            members[pid].append(listing)

        # A board title that spells another vendor's code once its platform
        # words go joins that code (KSP prints no part number or model row).
        bridge_board_title_codes(self.listings, skip=self.assignments)

    # --- 2. identity -------------------------------------------------------

    def join_by_identity(self) -> None:
        """Group by what the part is: (category, model code, variant axes).

        Vendors sell one part under different SKUs and ids, so MPN and SKU
        matching can never link them. Guarded so the wrong thing never merges:

        - every known-but-different variant axis splits (Box/Tray, DDR
          generation, capacity, colour, ...); an unknown value rides along;
        - two different manufacturer part numbers are two variants;
        - a human not_match verdict wins;
        - every surviving subgroup gets a pid, one-member ones included, so
          the only boxed listing of a chip has a name that isn't one vendor's.
        """
        evidence = self._identity_evidence()
        links = _Links()
        for keys in evidence.values():
            for key in keys:
                links.add(key)
        for keys in evidence.values():
            for other in keys[1:]:
                links.join(keys[0], other)
        components: dict[str, list[dict]] = {}
        for listing in self.listings:
            if listing["listing_key"] in links.parent:
                components.setdefault(links.root(listing["listing_key"]), []).append(listing)

        # A component can carry several codes (a part number pulled two
        # spellings together). Components whose codes share a slug are one
        # group: "O11 Vision Compact" and "o11-vision-compact" are one part,
        # and grouping by the slug keeps one pid.
        groups: dict[tuple[str, str], list[dict]] = {}
        for _, members in sorted(components.items()):
            category = str(members[0].get("category_normalized") or "")
            if code := _dominant_code(category, members):
                groups.setdefault((category, identity.code_slug(code) or code), []).extend(
                    sorted(members, key=lambda e: str(e["listing_key"])))

        evidence_of: dict[str, list[tuple]] = {}
        for proof, keys in evidence.items():
            for key in keys:
                evidence_of.setdefault(key, []).append(proof)
        for (category, code_slug), group in sorted(groups.items()):
            if code_slug:
                self._name_identity_group(category, code_slug, group, evidence_of)

    def _identity_evidence(self) -> dict[tuple[str, str, str], list[str]]:
        """(kind, category, code) -> the listings that carry it.

        A listing joins through its model code AND its part number: one vendor
        prints "RT7", another the whole "RT7-BK-3FC7R-1FC7" model row, and only
        the shared maker part number proves they are one product.
        """
        # Part numbers each vendor PRINTS as `mpn`. A letters-only code
        # ("FLUX-PRO", "ERA-ITX-BU") fails sku_part_number_key's shape test;
        # another vendor printing it as the maker's number is the
        # corroboration that a SKU spelled that way is a part number.
        printed_by: dict[tuple[str, str], set] = {}
        for listing in self.listings:
            if listing.get("mpn"):
                printed_by.setdefault(
                    (str(listing.get("category_normalized") or ""),
                     identity.part_number_key(listing["mpn"])), set()).add(listing.get("vendor_id"))

        evidence: dict[tuple[str, str, str], list[str]] = {}
        for listing in self.unassigned():
            category = str(listing.get("category_normalized") or "")
            if category not in identity.IDENTITY_CATEGORIES:
                continue
            keys: list[tuple[str, str, str]] = []
            if code := identity.model_code(category, listing):
                keys.append(("code", category, code))
            mpn = listing.get("mpn")
            if mpn:
                # Any printed part number joins its own listings: a retailer
                # does not reuse its catalogue code for a different product.
                # Whether the maker printed it only decides which merges
                # count as evidence later.
                keys.append(("pn", category, identity.part_number_key(mpn)))
            sku_key = identity.sku_part_number_key(listing.get("vendor_sku"), listing)
            if not sku_key:
                letters = identity.part_number_key(listing.get("vendor_sku"))
                if (len(letters) >= 6 and letters.isalpha()
                        and printed_by.get((category, letters), set()) - {listing.get("vendor_id")}):
                    sku_key = letters
            if sku_key and ("pn", category, identity.part_number_key(mpn)) not in keys:
                # A vendor SKU that IS a part number ("GB760DS3HDDR4", an EAN)
                # joins the product reached through that part number.
                keys.append(("pn", category, sku_key))
            if white := identity.white_part_number(category, listing):
                keys.append(("pn-white", category, white))
            for key in keys:
                evidence.setdefault(key, []).append(listing["listing_key"])
        return evidence

    def _name_identity_group(self, category: str, code_slug: str, group: list[dict],
                             evidence_of: dict[str, list[tuple]]) -> None:
        """Split one model code's listings into products and give each a pid."""
        code = _dominant_code(category, group) or code_slug
        # One code under two makers is two parts.
        by_brand = identity.brand_subgroups(category, group)
        subgroups = [sub for brand_group in by_brand
                     for sub in identity.variant_subgroups(category, brand_group)]
        if len(by_brand) > 1:
            # Keep the order the subgroups had before the brand split, so the
            # one that held the bare pid keeps it (no pid swap between makers).
            rank = {e["listing_key"]: index for index, e in enumerate(
                e for sub in identity.variant_subgroups(category, group) for e in sub)}
            subgroups.sort(key=lambda sub: min(rank.get(e["listing_key"], len(rank)) for e in sub))

        for sub in subgroups:
            clusters = identity.part_number_subgroups(
                list(sub), self.shared_pns.get(category, frozenset()))
            clusters = [connected for cluster in clusters
                        for connected in _still_connected(cluster, evidence_of)]
            clusters = order_split_clusters(category, code_slug, clusters,
                                            self.previous_assignments)
            made: list[tuple[str, list[dict]]] = []
            for cluster in clusters:
                # Vetoed listings fall through to the MPN/SKU tiers.
                accepted: list[dict] = []
                for listing in cluster:
                    if not self.blocked([listing], accepted):
                        accepted.append(listing)
                if not accepted:
                    continue
                # A split cluster is named after its OWN code when it has one:
                # 1PC "3240T" and TMS "3240" shared the copied code C3240T-P;
                # split by packaging, the 3240T side must not take the "3240"
                # slug. CPU only: there the code is the full model with its
                # letter suffix; other categories keep the group slug.
                pid_slug = code_slug
                if category == "cpu" and (len(clusters) > 1 or len(subgroups) > 1):
                    own = _dominant_code(category, accepted)
                    pid_slug = (identity.code_slug(own) or own) if own else code_slug
                pid = self._free_identity_pid(category, pid_slug, accepted, len(by_brand) > 1)
                self._add_identity_product(pid, category, code, accepted)
                made.append((pid, accepted))

            # Two different manufacturer part numbers inside one axis subgroup
            # are two variants of the model: they stay apart, publicly.
            if len(made) > 1:
                # A refurbished copy beside the new part is meant to stay apart.
                used = [{bool(offer_condition(e.get("title_raw"))) for e in accepted} for _, accepted in made]
                refurb = (_auto_resolution("distinct_products", "refurbished_copy_kept_apart")
                          if sorted(map(sorted, used)) == [[False], [True]] else {})
                for pid, accepted in made:
                    self.identity_cases.append(_identity_qr_case(
                        category, accepted, kind="variant_conflict", pid=pid,
                        extra={
                            "model_code": code,
                            "manufacturer_pn": sorted(self.identity_info[pid]["manufacturer_pns"]),
                            **refurb,
                        },
                    ))

    def _free_identity_pid(self, category: str, pid_slug: str, accepted: list[dict],
                           split_by_brand: bool) -> str:
        """The pid for a cluster. Two clusters of one code only collide when
        they split on something the pid doesn't show (socket, generation,
        maker): add the first differing value, then an index."""
        pid = f"model:{category}:{pid_slug}{identity_pid_suffix(category, accepted)}"
        if pid not in self.identity_info:
            return pid
        values, taken = _identity_values(category, accepted), self.identity_info[pid]["values"]
        token = next(
            (found for axis in sorted(identity.variant_axes(category))
             if values.get(axis) != taken.get(axis)
             and (found := _identity_token(axis, values.get(axis) or ""))), "")
        if not token and split_by_brand:
            family = next((f for f in (identity.listing_brand_family(category, e)
                                       for e in accepted) if f), None)
            token = (identity.code_slug(family) or "") if family else ""
        base = f"{pid}-{token}" if token else pid
        candidate, index = base, 2
        while candidate in self.identity_info:
            candidate = f"{base}-{index}"
            index += 1
        return candidate

    def _add_identity_product(self, pid: str, category: str, code: str,
                              accepted: list[dict]) -> None:
        for listing in accepted:
            self.assignments[listing["listing_key"]] = pid
        maker_pns = {pn for pn in self.maker_part_numbers(category, accepted) if pn is not None}
        self.identity_info[pid] = {
            "category": category,
            "code": code,
            "values": _identity_values(category, accepted),
            "manufacturer_pns": maker_pns,
        }
        self.add_meta(pid, "identity")
        # A merge across vendors held together only by the model code is the
        # weakest kind this tier makes, so it is public on the QA page.
        if not maker_pns and len({e.get("vendor_id") for e in accepted}) > 1:
            self.identity_cases.append(_identity_qr_case(
                category, accepted, kind="identity_merge", pid=pid,
                extra={"model_code": code, **_same_part_resolution(category, accepted)},
            ))

    # --- 3 and 4. printed numbers ------------------------------------------

    def join_by_mpn(self) -> None:
        """Exact part numbers, compared without dashes, spaces or Gigabyte's
        "GV-" prefix: 1PC's detail page prints "AK-H81MEL-VS" where a SKU
        reads "AKH81MELVS"."""
        groups: dict[str, list[dict]] = {}
        for listing in self.unassigned():
            category = listing.get("category_normalized")
            if listing.get("mpn") and category not in UNCATEGORIZED:
                groups.setdefault(f"mpn:{category}:{mpn_part_key(listing['mpn'])}", []).append(listing)
        self._join_printed_numbers(groups, "mpn")

    def join_by_vendor_sku(self) -> None:
        """Exact vendor SKUs, for vendors that use the maker's code as their
        own (Lian Li O11DMIV2W)."""
        groups: dict[str, list[dict]] = {}
        for listing in self.unassigned():
            category = listing.get("category_normalized")
            sku = normalize_sku(listing.get("vendor_sku"))
            if category in UNCATEGORIZED or not sku or len(sku) < 5:
                continue
            # Short all-digit ids (1PC's "217314") are database keys, not part
            # numbers. Long ones are barcodes used as the SKU (Antec's
            # "0-761345-10090-8"), so those may join.
            if sku.isdigit() and len(sku) < 12:
                continue
            groups.setdefault(f"sku:{category}:{_strip_gv_prefix(sku.lower())}", []).append(listing)
        self._join_printed_numbers(groups, "sku")

    def _join_printed_numbers(self, groups: dict[str, list[dict]], matched_by: str) -> None:
        members = _Members(self)
        for base_pid, group in groups.items():
            # Box and Tray are never one product, even under one number. Box
            # keeps the base pid, being the unmarked default.
            for packaging, sub in _split_packaging_subgroups(group):
                pid = f"{base_pid}-tray" if packaging == "Tray" else base_pid
                for listing in sub:
                    members.join(listing, pid)
                self.add_meta(pid, matched_by)

    def unite_mpn_and_sku_twins(self) -> None:
        """`mpn:x:y` and `sku:x:y` are one part number reached two ways.

        One vendor's MPN is another's SKU, and an identical number in the same
        category is as strong as a match within either tier. The `mpn:` pid
        survives, for stable URLs and history.
        """
        twins: dict[str, list[str]] = {}
        for pid in self.meta:
            if found := re.match(r"^(?:mpn|sku):([^:]+:.+)$", pid):
                twins.setdefault(found[1], []).append(pid)
        members = _Members(self)
        for pids in twins.values():
            survivor = min(pids, key=lambda p: (not p.startswith("mpn:"), p))
            for pid in pids:
                if pid != survivor:
                    members.merge(pid, survivor)

    def split_contradicting_members(self) -> None:
        """Look again at what the MPN and SKU tiers joined.

        - Listings with different part numbers AND a critical conflict (board
          size letter, WiFi) leave, and become singletons.
        - Listings with one part number whose titles disagree on a model token
          (1PC "B850-F" against TMS/Ivory "B850M-F" on 90MB1N90-M0EAY0) stay
          merged, by owner decision, and are flagged as a naming conflict.
        """
        members = _Members(self)
        for pid in list(members.keys):
            group = members.of(pid)
            if self.matched_by(pid) not in ("mpn", "sku") or len(group) < 2:
                continue
            leaving: set[str] = set()
            for index, a in enumerate(group):
                for b in group[index + 1:]:
                    if (a.get("mpn") and b.get("mpn")
                            and mpn_part_key(a["mpn"]) != mpn_part_key(b["mpn"])
                            and critical_conflict(a, b)):
                        leaving |= {a["listing_key"], b["listing_key"]}
            for key in leaving:
                del self.assignments[key]
            staying = [e for e in group if e["listing_key"] not in leaving]
            if not staying:
                self.meta.pop(pid, None)
                continue
            if len({mpn_part_key(e["mpn"]) for e in staying if e.get("mpn")}) != 1:
                continue
            tokens = [found for e in staying if (found := _offer_model_tokens(e))]
            if len(tokens) >= 2 and _model_token_conflict(tokens):
                self.naming_flagged[pid] = sorted({
                    title for e in staying if (title := str(e.get("title_raw") or "").strip())})

    # --- 4d. identity against the rest -------------------------------------

    def reconcile_with_identity(self) -> None:
        """Bring `model:` products together with the others that are the same part.

        The identity tier mints `model:` pids and the number tiers `mpn:` and
        `sku:` ones, so `model:cpu:245kf-tray` and
        `mpn:cpu:at8076806414-tray`, one Intel chip, could never meet. The
        `model:` pid survives: the model code is the identity, a part number
        only evidence about it. Pairs that contradict each other stay apart
        and are public as `split_candidate`.
        """
        if not self.identity_info:
            return
        members = _Members(self)
        self._merge_curated_twins(members)

        by_code: dict[tuple[str, str], list[str]] = {}
        for pid, info in self.identity_info.items():
            by_code.setdefault((info["category"], info["code"]), []).append(pid)
        for pid in list(self.meta):
            if pid in self.meta and pid not in self.identity_info and members.of(pid):
                self._reconcile_product(pid, members, by_code)

    def _absorb(self, members: _Members, pid: str, survivor: str) -> bool:
        if not members.merge(pid, survivor):
            return False
        self.pid_aliases[pid] = survivor
        return True

    def _merge_curated_twins(self, members: _Members) -> None:
        """Two curated groups made at different times for one part number
        (Kingston SNV3S-1000G: a KSP+TMS group and a 1PC+Ivory one) are one
        product. Both keep the curator's grouping; only the split goes."""
        curated: dict[tuple[str, str], list[str]] = {}
        for pid in self.meta:
            group = members.of(pid)
            if self.matched_by(pid) != "manual" or not group:
                continue
            category = str(group[0].get("category_normalized"))
            numbers = set(self.maker_part_numbers(category, group))
            if len(numbers) == 1 and (number := next(iter(numbers))):
                curated.setdefault((category, number), []).append(pid)
        for (category, _), pids in sorted(curated.items()):
            survivor = min(pids, key=lambda p: (-len(members.keys[p]), p))
            for pid in sorted(pids):
                if pid != survivor and not any(identity.variant_conflict(category, a, b)
                                               for a in members.of(pid)
                                               for b in members.of(survivor)):
                    self._absorb(members, pid, survivor)

    def _reconcile_product(self, pid: str, members: _Members,
                           by_code: dict[tuple[str, str], list[str]]) -> None:
        group = members.of(pid)
        category = group[0].get("category_normalized")
        if category not in identity.IDENTITY_CATEGORIES:
            return
        # A vendor's model text is not stable ("O11 Dynamic V2" and "O11
        # Dynamic V2 Tower Case"), so a product can carry more than one code,
        # and each is a way to meet its identity.
        codes = {code for e in group if (code := identity.model_code(category, e)) is not None}
        targets = sorted({target for code in codes for target in by_code.get((category, code), [])})
        if not targets:
            return

        # A curated product keeps its pid (URL, history, saved builds); the
        # identity pid is the newcomer and moves onto it.
        curated = self.matched_by(pid) == "manual"
        for target in targets:
            other = members.of(target)
            if target not in self.identity_info or not other:
                continue
            if any(identity.variant_conflict(category, a, b) for a in group for b in other):
                continue
            if identity.brands_conflict(category, group, other):
                continue
            numbers = {pn for pn in self.maker_part_numbers(category, group + other) if pn is not None}
            if len(numbers) > 1:
                continue
            survivor, absorbed = (pid, target) if curated else (target, pid)
            if not self._absorb(members, absorbed, survivor):
                continue
            if curated:
                # The curated pid now holds the identity product; re-key its
                # facts so later loose pids can meet it.
                for code in codes:
                    bucket = by_code.setdefault((category, code), [])
                    if survivor not in bucket:
                        bucket.append(survivor)
                self.identity_info[survivor] = self.identity_info.pop(target)
            if not numbers:
                self.identity_cases.append(_identity_qr_case(
                    category, group + other, kind="identity_merge", pid=survivor,
                    extra={
                        "model_code": _dominant_code(category, group + other),
                        "merged_from": absorbed,
                        **_same_part_resolution(category, group + other),
                    },
                ))
            return

        # Same code, evidence that can't be reconciled: both products stay,
        # and the pair is worth a human look.
        extra: dict[str, object] = {"model_code": min(codes)}
        def apart(a, b):
            if identity.variant_conflict(category, a, b):
                return True
            # A Wi-Fi board and its plain twin print their own part numbers.
            numbers = self.maker_part_numbers(category, [a, b])
            wifi = [bool(identity.variant_values(category, e).get("wireless")) for e in (a, b)]
            return (category == "motherboard" and None not in numbers and numbers[0] != numbers[1]
                    and wifi[0] != wifi[1])

        if all(apart(a, b) for target in targets for b in members.of(target) for a in group):
            # A 500GB and a 1TB drive of one series share the series code and
            # nothing else to reconcile.
            extra.update(_auto_resolution("distinct_products", "every_listing_states_another_variant"))
        if category == "cpu" and {_confirmed_cpu_packaging(group),
                                  _confirmed_cpu_packaging(members.of(targets[0]))} == {"boxed", "tray"}:
            extra.update(_distinct_cpu_packages("titles_and_ordering_codes_confirm_box_tray_split"))
        self.identity_cases.append(_identity_qr_case(
            category, group, kind="split_candidate", pid=targets[0], extra=extra))

    # --- 5. the rest -------------------------------------------------------

    def add_singletons(self) -> None:
        for listing in self.listings:
            if listing["listing_key"] in self.assignments:
                continue
            category = listing.get("category_normalized", "other")
            pid = f"{category}:{listing.get('vendor_id', 'unknown')}:{slug(listing['listing_key'])}"
            self.assignments[listing["listing_key"]] = pid
            self.add_meta(pid, "singleton", category=category)

    def unite_by_barcode(self) -> None:
        """Products that share an EAN/UPC/GTIN are one product.

        Their SKUs and MPNs can share nothing: 1PC stores as its MPN the
        number that is another vendor's barcode or SKU. A curated or
        MPN-derived pid survives.
        """
        by_barcode: dict[str, list[dict]] = {}
        for listing in self.listings:
            category = listing.get("category_normalized")
            if category not in UNCATEGORIZED:
                for ean in sorted(_listing_eans(listing)):
                    by_barcode.setdefault(f"{category}|{ean}", []).append(listing)

        members = _Members(self)
        for listings in by_barcode.values():
            pids = self.pids_of(listings)
            survivor = min(pids, key=_pid_rank)
            for pid in pids:
                # A shared barcode with contradictory facts is a vendor data
                # error, not a link to trust.
                if pid != survivor and not any(
                        critical_conflict(a, b)
                        for a in members.of(pid) for b in members.of(survivor)):
                    members.merge(pid, survivor)

    def unite_by_model_code(self) -> None:
        """One Gigabyte board sells under three distributor codes: TMS/1PC
        "GB850AORUSELITEWIFI7", Ivory "B850AELITEWF7", Yahav
        "B850-AORUS-ELITE-WIFI7". The verified model code (read verbatim from
        vendor text, see manufacturer_model_code) is what they share.

        A curated pid survives, else the one with the most vendors (its URL
        and history are the ones people use). Curated products never merge.
        """
        by_code: dict[str, list[dict]] = {}
        for listing in self.listings:
            code, category = listing.get("model_code"), listing.get("category_normalized")
            if code and category not in UNCATEGORIZED:
                by_code.setdefault(
                    f"{category}|{listing.get('brand')}|{model_code_key(code)}", []).append(listing)
        # A listing whose own part number IS a verified code (Yahav's
        # "B760-DS3H-DDR4" where TMS verified "B760 DS3H DDR4") has that
        # identity too. It joins a code another listing verified and never
        # seeds one.
        for listing in self.listings:
            if (listing.get("model_code") or not listing.get("mpn")
                    or listing.get("brand") not in _MODEL_CODE_BRANDS):
                continue
            verified = by_code.get(f"{listing.get('category_normalized')}|{listing.get('brand')}"
                                   f"|{mpn_part_key(listing['mpn'])}")
            if verified is not None:
                verified.append(listing)

        members = _Members(self)
        for listings in by_code.values():
            pids = self.pids_of(listings)
            survivor = min(pids, key=lambda p: (
                self.matched_by(p) != "manual",
                -len({e.get("vendor_id") for e in members.of(p)}), _pid_rank(p)))
            for pid in pids:
                if pid == survivor or self.matched_by(pid) == "manual":
                    continue
                pairs = [(a, b) for a in members.of(pid) for b in members.of(survivor)]
                if any(critical_conflict(
                        a, b, title_wifi=not (a.get("model_code") and b.get("model_code")))
                       for a, b in pairs):
                    continue
                # Two verified codes that disagree are two boards.
                if len({model_code_key(e["model_code"])
                        for e in members.of(pid) + members.of(survivor) if e.get("model_code")}) > 1:
                    continue
                members.merge(pid, survivor)

    # --- 6. CPU packaging, flag only ---------------------------------------

    def flag_packaging_conflicts(self) -> None:
        """One vendor sometimes lists a part twice and labels one copy Box and
        the other Tray (KSP 340400/340404, both 690 NIS, identical tags).

        Box and Tray are two products, and an offer sits where its own
        vendor's label puts it (owner decision). Equal price and tags, or one
        shared maker part number, only make the pair suspect: it goes to the
        QA page and nothing moves.
        """
        by_vendor_code: dict[tuple[str, str], list[dict]] = {}
        for listing in self.listings:
            if (listing.get("category_normalized") == "cpu"
                    and (code := identity.model_code("cpu", listing))):
                by_vendor_code.setdefault((str(listing.get("vendor_id")), code), []).append(listing)

        for (vendor, code), items in sorted(by_vendor_code.items()):
            for index, left in enumerate(items):
                for right in items[index + 1:]:
                    packs = [identity.variant_values("cpu", e).get("packaging") for e in (left, right)]
                    if not all(packs) or packs[0] == packs[1]:
                        continue
                    if self.assignments[left["listing_key"]] == self.assignments[right["listing_key"]]:
                        continue
                    self._flag_box_tray_pair(vendor, code, left, right)

    def _flag_box_tray_pair(self, vendor: str, code: str, left: dict, right: dict) -> None:
        left_pn, right_pn = self.maker_part_numbers("cpu", (left, right))
        both_known = left_pn is not None and right_pn is not None
        shared_pn = both_known and left_pn == right_pn
        codes = sorted(identity.part_number_key(e.get("mpn")) for e in (left, right))
        if codes[0][:-1] == codes[1][:-1] and [c[-1:] for c in codes] == ["B", "T"]:
            # The importer's codes spell it (owner, 2026-12-31): two packages.
            return
        same_price = (left.get("price_ils") is not None
                      and left.get("price_ils") == right.get("price_ils"))
        tags = _tags_without_packaging(left)
        suspect = shared_pn or (same_price and tags is not None
                                and tags == _tags_without_packaging(right))
        if both_known and not shared_pn:
            reason = "different manufacturer part numbers"
        elif suspect:
            reason = ("same part number" if shared_pn else "same price and spec tags") + (
                ": one label may be wrong; each stays where its own label puts it")
        else:
            reason = "price/spec tags disagree"
        # Kept even when resolved, so its case id stays in the review history.
        settled = not suspect and all(_title_states_packaging(e) for e in (left, right))
        self.identity_cases.append(_identity_qr_case(
            "cpu", [left, right], kind="packaging_conflict",
            pid=self.assignments[left["listing_key"]],
            extra={
                "vendor": vendor,
                "model_code": code,
                "resolved": False,
                "reason": reason,
                **(_distinct_cpu_packages("explicit_box_and_tray_titles") if settled else {}),
            },
        ))

    def flag_weak_packaging(self) -> None:
        """A CPU placed as Box or Tray on weak evidence is public too, one
        case per product."""
        weak_basis = {
            "title_over_attribute": "the title beats its own vendor attribute",
            "default": "no packaging stated: Box by default",
        }
        cpus = [e for e in self.listings if e.get("category_normalized") == "cpu"]
        weak_by_pid: dict[str, list[dict]] = {}
        for listing in cpus:
            if listing.get("packaging_basis") in weak_basis:
                weak_by_pid.setdefault(self.assignments[listing["listing_key"]], []).append(listing)
        # Box by default only places a listing; the product still publishes
        # "not stated". The guess matters only when another listing of the
        # processor does state Box or Tray and this one could belong there.
        stated_codes = {identity.model_code("cpu", e) for e in cpus if identity.stated_packaging(e)}
        stated = {(identity.part_number_key(e.get("mpn")), identity.stated_packaging(e)) for e in cpus}

        def confirmed_box(listing):
            """Another shop sells this very importer code as Box."""
            code = identity.part_number_key(listing.get("mpn"))
            return (listing["packaging_basis"] == "default" and code.endswith("B")
                    and (code, "box") in stated and (code, "tray") not in stated)

        for pid, weak in sorted(weak_by_pid.items()):
            weak = [e for e in weak if not confirmed_box(e)]
            if all(e["packaging_basis"] == "default" and not e.get("packaging_retailer_code")
                   and identity.model_code("cpu", e) not in stated_codes for e in weak):
                continue
            self.identity_cases.append(_identity_qr_case(
                "cpu", weak, kind="packaging_conflict", pid=pid,
                extra={
                    "model_code": identity.model_code("cpu", weak[0]) or pid.rsplit(":", 1)[-1],
                    "resolved": False,
                    "reason": "; ".join(
                        f"{e['listing_key']}: {weak_basis[e['packaging_basis']]}"
                        + (f" (retailer code {e['packaging_retailer_code']} not read as packaging)"
                           if e.get("packaging_retailer_code") else "")
                        for e in weak),
                    "packaging_basis": {e["listing_key"]: e["packaging_basis"] for e in weak},
                },
            ))

    # --- products ----------------------------------------------------------

    def build_products(self) -> tuple[list[dict], dict[str, int]]:
        members = _Members(self)
        groups = {pid: members.of(pid) for pid in self.meta}
        products = [self._build_product(pid, group) for pid, group in groups.items() if group]
        # Reference specs are merged later, in specs/build.py.
        enrich_products_with_pckombo(products)
        products.sort(key=lambda p: p.get("product_id", ""))
        return products, {pid: len(group) for pid, group in groups.items()}

    def _build_product(self, pid: str, group: list[dict]) -> dict:
        meta = self.meta[pid]
        offers = [offer_from_listing(e) for e in group]
        offers.sort(key=lambda o: (
            o.get("vendor_id", ""),
            o.get("price_ils") is None,
            o.get("price_ils") if o.get("price_ils") is not None else 0,
        ))
        category = _voted_category(
            meta.get("category") or group[0].get("category_normalized", "other"), group)

        merged_attributes, attribute_conflicts = merge_offer_attributes(group)
        mpn = _display_mpn({e["mpn"] for e in group if e.get("mpn")})
        if mpn is not None:
            merged_attributes["mpn"] = mpn
        if any(e.get("bundle_only") for e in group):
            merged_attributes["bundle_only"] = True
        attributes = {**merged_attributes, **meta.get("attributes", {})}
        normalize_cpu_legacy_attrs(attributes)

        canonical_name = (meta.get("canonical_name")
                          or name_from_attributes(category, merged_attributes, group)
                          or best_name(group))
        # Vendor spec prose (Plonter's dash-dump titles) is kept only when it
        # adds something beyond the name.
        description = build_description(group)
        if description and len(description) <= len(canonical_name or "") + 30:
            description = None

        product = {
            "product_id": meta.get("product_id", pid),
            "canonical_name": canonical_name,
            "description": description,
            "category": category,
            "brand": meta.get("brand") or next((e["brand"] for e in group if e.get("brand")), None),
            "model": _display_model(meta.get("model") or merged_attributes.get("model"), mpn),
            "attributes": attributes,
            "matched_by": meta.get("matched_by", "auto"),
            "vendor_count": len({o.get("vendor_id") for o in offers if o.get("vendor_id")}),
            "offers": offers,
        }
        if image_url := _cover_url(group, category):
            product["image_url"] = image_url

        if pid in self.naming_flagged:
            attribute_conflicts.setdefault("model_titles", self.naming_flagged[pid])
        if attribute_conflicts:
            product["attribute_conflicts"] = attribute_conflicts

        # Changes `offers` in place, so the flags below read what is left.
        collapse_vendor_twins(offers, category)
        if duplicate_vendors := _duplicate_vendors(offers):
            product["duplicate_vendors"] = duplicate_vendors
        if pid in self.naming_flagged:
            product["naming_conflict"] = True
        unflagged = sorted(str(o.get("listing_key")) for o in offers
                           if not is_conditional_offer(o)
                           and DEAL_PHRASE_RE.search(str(o.get("title_raw") or "")))
        if unflagged:
            product["unflagged_deals"] = unflagged
        product["best_offer"] = choose_best_offer(offers)
        return product


def _still_connected(cluster: list[dict], evidence_of: dict[str, list[tuple]]) -> list[list[dict]]:
    """Split a cluster whose listings were only joined through one that left.

    The full component may have been connected through another colour or part
    number. Only evidence the remaining listings carry can still join them.
    """
    links = _Links()
    first: dict[tuple, str] = {}
    for listing in cluster:
        key = listing["listing_key"]
        links.add(key)
        for proof in evidence_of.get(key, []):
            links.join(key, first.setdefault(proof, key))
    groups: dict[str, list[dict]] = {}
    for listing in cluster:
        groups.setdefault(links.root(listing["listing_key"]), []).append(listing)
    return list(groups.values())


def _same_part_resolution(category: str, listings: list[dict]) -> dict:
    reason = _proven_same_part(category, listings)
    return _auto_resolution("same_part", reason) if reason else {}


def _distinct_cpu_packages(reason: str) -> dict:
    return {"auto_resolved": True, "resolution": {
        "state": "auto_resolved", "reason": reason, "rule": "distinct_cpu_packages"}}


def _tags_without_packaging(listing: dict) -> tuple | None:
    """The vendor's own spec tags, minus the ones that name packaging."""
    tags = (listing.get("vendor_meta") or {}).get("tags")
    if not isinstance(tags, dict):
        return None
    packaging = ("תכונות", "אריזה", "אריזת מעבד", "packaging", "box", "package", "type")
    return tuple(sorted((str(key), str(value)) for key, value in tags.items()
                        if str(key).strip().lower() not in packaging)) or None


def _title_states_packaging(listing: dict) -> bool:
    """The title names Box or Tray and no code of the listing disagrees."""
    if listing.get("packaging_basis") != "title":
        return False
    stated = listing_title_packaging(listing.get("title_raw") or "")
    return all(part_number_packaging(listing.get(key)) in (None, stated)
               for key in ("mpn", "vendor_sku"))


def _voted_category(category: str, group: list[dict]) -> str:
    """The cooling family every title agrees on beats a stale vendor bucket.

    Titles only: SKUs name whole model lines that collide across families
    (Thermalright Frozen is liquid, ID-Cooling Frozn is air). Mixed groups
    keep the matched category.
    """
    if category not in COOLING_CATEGORIES:
        return category
    titles = {title_category(e.get("title_raw", "")) for e in group}
    voted = {"accessories" if found in ACCESSORY_CATEGORIES else found for found in titles if found}
    if len(voted) == 1:
        only = next(iter(voted))
        return only if only in COOLING_CATEGORIES else category
    if category in ("case_fan", "cooling_other"):
        return next((family for family in ("aio", "cooler_air", "case_fan") if family in titles),
                    category)
    return category


def _display_mpn(mpns: set[str]) -> str | None:
    """One spelling when every offer prints the same number: dashed first
    ("90MB1N90-M0EAY0"), then longest, then alphabetical."""
    if len({mpn_part_key(mpn) for mpn in mpns}) != 1:
        return None
    return min(mpns, key=lambda mpn: ("-" not in mpn, -len(mpn), mpn))


def _display_model(model, mpn: str | None):
    """The model line shown on the site; the part number when titles give
    none, so it reads "AK-H81MEL-VS" and not a vendor's internal id."""
    model = model or mpn
    if not isinstance(model, str):
        return model
    # A barcode is an identifier, not a model name.
    if re.fullmatch(r"\d{8}|\d{12,14}", model.strip()):
        return None
    # Nor is a Hebrew title fragment; the spec merge rejects those too.
    return mpn if re.search(r"[֐-׿]", model) else model


def _cover_url(group: list[dict], category: str) -> str | None:
    """The best photo across the offers (scraper/image_score.py), not the
    first: listing tiles are 228px where the product page has 1500px. Scored
    from the URLs alone, because the download step runs after this."""
    best = pick_image([
        {"url": url, "vendor": e.get("vendor_id"), "in_stock": bool(e.get("in_stock"))}
        for e in group for url in candidate_urls(str(e.get("image_url") or ""))
    ], category=str(category))
    return best["url"] if best else None


def _duplicate_vendors(offers: list[dict]) -> list[str]:
    """Vendors selling this product under two or more different SKUs."""
    skus: dict[str, set[str]] = {}
    for offer in offers:
        if vendor := str(offer.get("vendor_id") or ""):
            skus.setdefault(vendor, set()).add(str(offer.get("vendor_sku") or "").strip())
    return sorted(vendor for vendor, found in skus.items() if len(found) > 1)
