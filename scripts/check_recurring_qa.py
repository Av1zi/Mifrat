"""Reviewed decisions outlive shop churn, and the parser bugs behind the
Dec 2026 recurring QA cases stay fixed.

    python scripts/check_recurring_qa.py

Every fixture is a row a shop really printed; each rule has the near miss it
must refuse beside it.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import check_ledgers  # noqa: E402

from scraper import decision_memory, identity, matching  # noqa: E402
from scraper import qa_reporting as qa  # noqa: E402
from scraper.specs import build, labels, ports, report, validate, witness  # noqa: E402
from scraper.specs.merge import (TIER_MANUFACTURER, TIER_OVERRIDE, TIER_REFERENCE,  # noqa: E402
                                 TIER_TITLE, TIER_VENDOR, Fact, merge_facts)
from scraper.specs.resolvers import reference, vendor_struct  # noqa: E402
from scraper.specs.schema import field_map  # noqa: E402


def product(pid, *keys, category="case", **specs):
    return {"product_id": pid, "category": category, "specs": specs,
            "offers": [{"listing_key": key} for key in keys]}


def catalog(*products, aliases=None, **extra):
    return {"products": list(products), "pid_aliases": aliases or {}, "generated_at": "2026-12-29T00:00:00+00:00",
            "listings": [offer for p in products for offer in p["offers"]], **extra}


def case(pid, field, kept, dropped, **extra):
    return {"kind": "spec_conflict", "product_id": pid, "category": "case", "field": field,
            "kept": kept, "dropped": dropped, **extra}


class DecisionMemory(unittest.TestCase):
    KEY = "spec_conflict|old|type"

    def memory(self, *keys, settled=None):
        return {"products": {"old": {"category": "case", "listing_keys": list(keys)}}, "settled": settled or {}}

    def test_a_returning_listing_brings_its_decision_back(self):
        found = decision_memory.reattach(self.memory("tms:a", "yahav:b"), [product("new", "tms:a")], {})
        self.assertEqual(found, {"old": "new"})

    def test_no_successor_is_guessed(self):
        memory = self.memory("tms:a", "yahav:b")
        for products in ([product("x", "tms:a"), product("y", "yahav:b")],   # split
                         [product("x", "tms:a", category="psu")],           # another part
                         [product("x", "ivory:z")]):                         # never reviewed
            self.assertEqual(decision_memory.reattach(memory, products, {}), {})
        self.assertEqual(decision_memory.reattach(memory, [product("old", "tms:a")], {}), {})

    def test_dormant_decisions_are_kept_and_removed_ones_forgotten(self):
        memory = self.memory("yahav:b")
        kept = decision_memory.update(memory, catalog(product("x", "tms:a")), [], pids={"old"})
        self.assertEqual(kept["products"], memory["products"])
        self.assertEqual(decision_memory.update(memory, catalog(), [], pids=set())["products"], {})

    def test_a_quiet_dismissal_does_not_close_a_different_dispute(self):
        dismissed = frozenset({self.KEY})
        before = catalog(product("old", "tms:a", type="Mid Tower"))
        memory = decision_memory.update(self.memory("tms:a"), before, [], pids={"old"}, dismissed=dismissed)
        self.assertIn(self.KEY, memory["settled"])
        self.assertEqual(decision_memory.outdated(memory, before, dismissed), frozenset())
        after = catalog(product("old", "tms:a", type="Mini Tower"))
        self.assertEqual(decision_memory.outdated(memory, after, dismissed), dismissed)

    def test_an_open_dispute_is_never_recorded_as_quiet(self):
        now = catalog(product("old", "tms:a", type="Mid Tower"))
        memory = decision_memory.update(self.memory("tms:a"), now, [case("old", "type", "Mid Tower", "ATX")],
                                        pids={"old"}, dismissed=frozenset({self.KEY}))
        self.assertEqual(memory["settled"], {})

    def test_ledger_calls_only_absent_products_dormant(self):
        memory = self.memory("tms:a", "yahav:b")
        gone = catalog(product("x", "ivory:z"), decision_memory=memory)
        self.assertEqual(check_ledgers.dormant_pids(gone), {"old"})
        self.assertEqual(check_ledgers.split_resting([self.KEY, "spec_conflict|lost|type"], gone),
                         (["spec_conflict|lost|type"], [self.KEY]))
        for present in (catalog(product("x", "tms:a"), decision_memory=memory),
                        catalog(product("x"), decision_memory=memory, source_listing_keys=["yahav:b"])):
            self.assertEqual(check_ledgers.dormant_pids(present), set())

    def test_a_pin_added_after_its_product_sold_out_is_remembered(self):
        keys = {"model:case:old": ["tms:a"], "psu:msi:p1": ["ivory:b"], "mpn:case:1": ["tms:a"]}
        memory = decision_memory.load(None, {}, keys)
        self.assertEqual(memory["products"], {"model:case:old": {"category": "case", "listing_keys": ["tms:a"]},
                                              "psu:msi:p1": {"category": "psu", "listing_keys": ["ivory:b"]}})
        self.assertEqual(decision_memory.reattach(memory, [product("new", "tms:a")], {}), {"model:case:old": "new"})
        # What a build saw on sale is newer than what the pin was written for.
        carried = {"decision_memory": {"products": {"model:case:old": {"category": "case", "listing_keys": ["tms:z"]}}}}
        self.assertEqual(decision_memory.load(carried, {}, keys)["products"]["model:case:old"]["listing_keys"], ["tms:z"])

    def test_a_grouping_rests_only_when_its_listings_were_published_and_are_gone(self):
        groups = [{"product_id": pid, "listing_keys": keys} for pid, keys in (
            ("sold-out", ["tms:a", "ivory:b"]), ("mistyped", ["tms:a", "tms:typo"]),
            ("still-listed", ["tms:c"]), ("empty", []))]
        split = check_ledgers.split_resting_manual(
            catalog(product("x", "ivory:z"), source_listing_keys=["tms:c"]), [g["product_id"] for g in groups],
            groups, {"tms:a", "ivory:b", "tms:c"})
        self.assertEqual(split, (["mistyped", "still-listed", "empty"], ["sold-out"]))

    def test_a_pin_its_sources_confirm_is_not_a_ledger_failure(self):
        def findings(**details):
            return check_ledgers.check_override_effect(
                {"p": {"winner": {"key": "p"}, "fields": {"type": {"qa": {}, **details}}}})
        self.assertEqual(findings(effect="provenance_only"), [])
        self.assertEqual(findings(effect="review_only", qa={"gained": [["a", "b"]], "lost": []}), [])
        # A pin that creates a dispute, or does nothing, still needs a look.
        self.assertTrue(findings(effect="review_only", qa={"gained": [], "lost": [["a", "b"]]}))
        self.assertTrue(findings(effect="no_effect"))


class VerifiedAnswers(unittest.TestCase):
    ANSWER = {"scope": "answer", "case_id": "spec_conflict|old|type", "category": "case", "metric": "type",
              "value": "Mini Tower", "listing_keys": ["tms:a", "yahav:b"]}

    def test_the_answer_follows_its_listings(self):
        self.assertEqual(qa.verified_answers([product("new", "tms:a")], [self.ANSWER]), {"new": {"type": "Mini Tower"}})
        self.assertEqual(qa.verified_answers([product("x", "tms:a"), product("y", "yahav:b")], [self.ANSWER]), {})
        self.assertEqual(qa.verified_answers([product("x", "tms:a", category="psu")], [self.ANSWER]), {})

    def restore(self, *facts, overrides=None):
        by_field = {"type": list(facts)}
        merged = merge_facts("case", by_field)
        changed = build.restore_verified("case", by_field, merged, {"type": "Mini Tower"}, overrides or {})
        return changed, by_field["type"][-1]

    def test_shop_drift_is_put_back_but_a_maker_is_not_overruled(self):
        changed, fact = self.restore(Fact("Mid Tower", TIER_VENDOR, "vendor:detail"))
        self.assertTrue(changed)
        self.assertEqual((fact.value, fact.tier), ("Mini Tower", TIER_OVERRIDE))
        self.assertFalse(self.restore(Fact("Mini Tower", TIER_VENDOR, "vendor:detail"))[0])
        self.assertFalse(self.restore(Fact("Mid Tower", TIER_MANUFACTURER, "manufacturer:antec"))[0])
        self.assertFalse(self.restore(Fact("Mid Tower", TIER_VENDOR, "vendor:detail"),
                                      overrides={"type": [Fact("Mid Tower", TIER_OVERRIDE, "override:file")]})[0])

    def test_a_published_departure_opens_a_case(self):
        for published, status, opened in (("Mini Tower", "confirmed", 0), ("Mid Tower", "departed", 1)):
            cases: list[dict] = []
            result = qa.reconcile(cases, {"conflicts": []}, catalog(product("new", "tms:a", type=published)),
                                  [self.ANSWER])
            self.assertEqual(result["answers"][0]["status"], status)
            self.assertEqual(sum(qa.disposition(c) == "open" for c in cases), opened)


class IdentityProof(unittest.TestCase):
    def test_one_shop_selling_both_part_numbers_proves_a_split(self):
        def offer(vendor, code):
            return {"vendor_id": vendor, "vendor_sku": code, "mpn": code, "title_raw": "Antec F600 ARGB"}
        self.assertTrue(matching._sold_separately([offer("tms", "F600ARGB")], [offer("tms", "F600ARGB-W")]))
        self.assertFalse(matching._sold_separately([offer("tms", "F600ARGB")], [offer("1pc", "F600ARGB-W")]))
        self.assertFalse(matching._sold_separately([offer("1pc", "223282")], [offer("1pc", "223329")]))

    def test_titles_prove_other_colours_only_when_both_state_one(self):
        white, black = ({"title_raw": f"Antec CX200M RGB Elite {word}"} for word in ("White", "Black"))
        self.assertTrue(matching._titles_state_other_colours(white, black))
        self.assertFalse(matching._titles_state_other_colours(white, white))
        self.assertFalse(matching._titles_state_other_colours(white, {"title_raw": "Antec CX200M RGB Elite"}))

    def test_a_memory_kit_is_one_part_only_word_for_word(self):
        def kit(title):
            return {"category_normalized": "memory", "title_raw": title}
        one = kit("Kingston FURY Beast 32GB (2x16GB) DDR5 6000MHz CL30 Black")
        self.assertEqual(matching._proven_same_part("memory", [one, dict(one)]), "same_memory_kit_title")
        self.assertIsNone(matching._proven_same_part(
            "memory", [one, kit("Kingston FURY Beast RGB 32GB (2x16GB) DDR5 6000MHz CL30 Black")]))

    def test_white_suffix_needs_a_white_listing(self):
        def listing(code, colour):
            return {"mpn": code, "category_normalized": "case", "attributes": {"color": colour}}
        self.assertEqual({identity.white_part_number("case", listing(code, "White"))
                          for code in ("CX700ARGB-W", "CX700-ARGB-WHITE")}, {"CX700ARGB"})
        self.assertIsNone(identity.white_part_number("case", listing("CX700ARGB-W", "Black")))
        self.assertIsNone(identity.white_part_number("case", listing("CX700ARGBW", "White")))


class ShopRows(unittest.TestCase):
    def test_a_card_is_as_long_as_its_longest_side(self):
        for cell, length in (("W=132 H=50 D=288mm", 288), ("120x52x297mm", 297), ("112x241mm", 241),
                             ("H=70 mm D=140 W=2-Slot", 140), ("L=170mm W=69mm", 170), ("W=69 L=170 H=40mm", 170),
                             ("302 mm", 302),
                             ("290x124x490mm", 290),  # 49.0 without its point
                             # An axis printed twice: the last may be the box.
                             ("D=292 H=117 D=413mm", 292)):
            self.assertEqual(vendor_struct._gpu_length_mm(cell), length, cell)
        self.assertIsNone(vendor_struct._gpu_length_mm("W=2-Slot"))

    def test_cpu_cables_are_summed_over_the_whole_cell(self):
        for cell, count in (("1 חיבור CPU 8-pin, 1 חיבור CPU 4+4-pin", 2), ("• חיבור CPU 4+4-pin • חיבור CPU 8-pin", 2),
                            ("2 חיבורי CPU 4+4-pin", 2), ("חיבור CPU 4+4-pin", 1), ("ללא", 0),
                            ("• חיבורי CPU 4+4-pin • חיבורי CPU 8-pin", None)):  # plural, no count
            facts: dict = {}
            vendor_struct._emit_connector_count(facts, "psu", "eps8_connectors", cell, "vendor:detail")
            self.assertEqual([fact.value for fact in facts.get("eps8_connectors", [])],
                             [] if count is None else [count], cell)

    def test_the_boot_speed_is_not_the_rated_speed(self):
        self.assertTrue(labels.is_ignored_label("מהירות זיכרון (ברירת מחדל)"))
        self.assertFalse(labels.is_ignored_label("מהירות זיכרון"))

    def refine(self, category, listing, **facts):
        rows = {field: [Fact(value, tier, "fixture") for tier, value in values] for field, values in facts.items()}
        witness.refine_listing_rows(category, listing, rows)
        return {field: [fact.value for fact in values] for field, values in rows.items()}

    def test_a_listing_settles_its_own_coarser_row(self):
        wifi = [(TIER_VENDOR, "Wi-Fi 6"), (TIER_TITLE, "Wi-Fi 6E")]
        self.assertEqual(self.refine("motherboard", {"title_raw": "MSI B850M GAMING PLUS WIFI6E"}, wireless=wifi),
                         {"wireless": ["Wi-Fi 6E", "Wi-Fi 6E"]})
        self.assertEqual(self.refine("motherboard", {"title_raw": "MSI B850M GAMING PLUS WIFI"}, wireless=wifi),
                         {"wireless": ["Wi-Fi 6", "Wi-Fi 6E"]})
        self.assertEqual(self.refine("gpu", {}, chipset=[(TIER_VENDOR, "GeForce RTX 5070"),
                                                        (TIER_TITLE, "GeForce RTX 5070 Ti")],
                                     memory_gb=[(TIER_VENDOR, 12), (TIER_TITLE, 16)]),
                         {"chipset": ["GeForce RTX 5070 Ti"] * 2, "memory_gb": [16]})
        # Another chip, or a chip sold in two sizes, stays a conflict.
        for chip, title, sizes in (("GeForce RTX 5060", "GeForce RTX 5070 Ti", (8, 12)),
                                   ("GeForce RTX 5060 Ti", "GeForce RTX 5060 Ti", (8, 16))):
            rows = {"chipset": [(TIER_VENDOR, chip), (TIER_TITLE, title)],
                    "memory_gb": [(TIER_VENDOR, sizes[0]), (TIER_TITLE, sizes[1])]}
            self.assertEqual(self.refine("gpu", {}, **rows),
                             {field: [value for _, value in values] for field, values in rows.items()})

    def test_the_sku_settles_a_drive_capacity_only_with_the_title(self):
        rows = [(TIER_VENDOR, 256), (TIER_TITLE, 240)]
        self.assertEqual(self.refine("storage", {"vendor_sku": "SA400S37-240G"}, capacity_gb=rows)["capacity_gb"], [240, 240])
        self.assertEqual(self.refine("storage", {"vendor_sku": "SA400S37"}, capacity_gb=rows)["capacity_gb"], [256, 240])

    def test_title_fragments_are_not_a_product_line(self):
        series, size = field_map("storage")["series"], field_map("case")["dimensions_mm"]
        for value in ("III 512MB", "HDD 400GB", "III 5400RPM", "Series 500GB"):
            self.assertIsNotNone(validate.validate_fact("storage", series, value), value)
        for value in ("WD Purple", "870 EVO", "NV3", "SSD 990", "Toshiba X300"):
            self.assertIsNone(validate.validate_fact("storage", series, value), value)
        self.assertIsNotNone(validate.validate_fact("case", size, "W=210 H=480 D=4450mm"))
        self.assertIsNone(validate.validate_fact("case", size, "W=291 H=626 D=666mm"))

    def sibling(self, rpm, own=(1500,), title="Black"):
        known = {"rpm_max": [Fact(value, TIER_VENDOR, "vendor:detail") for value in own],
                 "color": [Fact("Black", TIER_VENDOR, "vendor:detail"), Fact(title, TIER_TITLE, "title")]}
        row = {"name": "ARCTIC P14 PWM", "specs": {"rpm_max": rpm, "airflow_cfm": 72.8, "color": "Brown", "size_mm": 140}}
        return set(reference.reference_facts("case_fan", row, 0.9, "fuzzy+anchor", known))

    def test_a_sibling_fan_row_says_nothing_about_this_fan(self):
        self.assertEqual(self.sibling(1700, own=(2500,)) & {"rpm_max", "airflow_cfm", "color", "size_mm"}, {"size_mm"})
        self.assertEqual(self.sibling(1500) & {"rpm_max", "airflow_cfm"}, {"rpm_max", "airflow_cfm"})
        self.assertIn("color", self.sibling(1500, title="White"))  # the listing contradicts itself


class SameFactTwoWordings(unittest.TestCase):
    def reason(self, category, field, kept, dropped, **specs):
        return report._compatible_description(category, field, kept, dropped) or (
            report._model_description(kept, dropped, specs, category) if field == "model" else None)

    def test_equivalent_and_contradicting_pairs(self):
        for category, field, kept, dropped, same in (
                ("case", "type", "1U", "Mini-ITX", True), ("case", "type", "Mid Tower", "Full Tower", False),
                ("case", "color", "Black", "Wood", True), ("case", "color", "Black", "White", False),
                ("case", "fan_rear", "1 x 120 mm", "120 mm ARGB", True), ("case", "fan_rear", "1 x 120 mm", "2 x 120 mm ARGB", False),
                ("cpu", "integrated_graphics", "Radeon Vega 8", "Radeon RX Vega 8, Cezanne", True),
                ("cpu", "integrated_graphics", "Radeon Vega 8", "Radeon RX Vega 7, Cezanne", False),
                ("memory", "lighting", "ARGB", "RGB", True), ("memory", "lighting", "ARGB", "No", False),
                ("case_fan", "lighting", "ARGB", "RGB", False)):
            self.assertEqual(bool(self.reason(category, field, kept, dropped)), same, (field, kept, dropped))

    def test_an_amd_order_number_names_its_own_cpu_only(self):
        parts = {"part_numbers": ["100-000001404"]}
        self.assertTrue(self.reason("cpu", "model", "Ryzen 7 9700X", "100-100001404WOF", **parts))
        self.assertFalse(self.reason("cpu", "model", "Ryzen 7 9700X", "100-100001405WOF", **parts))

    def test_part_number_spellings(self):
        self.assertTrue(report._pn_abbreviation("gb550mk", "b550mk"))
        self.assertFalse(report._pn_abbreviation("gb550mk", "b550ma"))
        self.assertTrue(report._pn_variant_word("cx700argbw", "cx700argbwhite", {"color": "White"}))
        self.assertFalse(report._pn_variant_word("cx700argb", "cx700argbwhite", {"color": "White"}))
        self.assertFalse(report._pn_variant_word("cx700argbw", "cx700argbwhite", {"color": "Black"}))

    def test_one_core_cluster_is_not_the_whole_chip(self):
        ks = {"model": "Core i9-14900KS"}
        self.assertTrue(report._core_cluster_figure("base_clock_ghz", 3.2, 2.4, ks))
        self.assertTrue(report._core_cluster_figure("core_count", 24, 16, ks))
        self.assertTrue(report._core_cluster_figure("boost_clock_ghz", 5.5, 5.4, {"model": "Core Ultra 7 265K"}))
        self.assertFalse(report._core_cluster_figure("base_clock_ghz", 3.2, 3.6, ks))
        self.assertFalse(report._core_cluster_figure("core_count", 24, 14, ks))
        self.assertFalse(report._core_cluster_figure("boost_clock_ghz", 5.5, 5.0, {"model": "Core Ultra 7 265K"}))
        self.assertFalse(report._core_cluster_figure("core_count", 16, 8, {"model": "Ryzen 9 9950X"}))

    def test_port_and_slot_lists(self):
        self.assertTrue(ports.usb_facets_compatible(["USB 10Gbps", "USB 5Gbps"], ["1x USB-C", "2x USB 3.0"]))
        self.assertFalse(ports.usb_facets_compatible(["USB 10Gbps"], ["2x USB 3.0"]))
        self.assertTrue(ports.same_slot_widths("PCIe 4.0 x16 | PCIe 3.0 x1", "1x PCI Express x16 slot, 2x PCI Express x1 slots"))
        self.assertFalse(ports.same_slot_widths("PCIe 4.0 x16 | PCIe 3.0 x1", "PCIe 5.0 x16 | PCIe 3.0 x1"))
        self.assertFalse(ports.same_slot_widths("PCIe 4.0 x16", "PCIe 4.0 x16 | PCIe 3.0 x1"))


class Receipts(unittest.TestCase):
    def test_what_reopens_a_reviewed_answer(self):
        base = {"values": {"kept": ["3"], "dropped": ["1"]}, "category": "case", "metric": "drive_bays_25",
                "published": {"value": ["3"]}, "listing_keys": ["tms:a", "yahav:b"],
                "reviewed_scope": [{"value": ["1"], "rank": TIER_VENDOR}]}
        self.assertTrue(qa.still_settled({**base, "listing_keys": ["tms:a", "ivory:c"]}, base))
        for change in ({"listing_keys": ["ivory:c"]}, {"published": {"value": ["2"]}},
                       {"values": {"kept": ["3"], "dropped": ["2"]}},
                       {"reviewed_scope": [{"value": ["1"], "rank": TIER_REFERENCE}]}):
            self.assertFalse(qa.still_settled({**base, **change}, base), change)


if __name__ == "__main__":
    unittest.main()
