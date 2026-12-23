import copy
import unittest

from scripts.clean_qa_dismissals import preview_summary


class PreviewSummaryTests(unittest.TestCase):
    def test_live_product(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        result = preview_summary(["gpu|p1|old"], catalog)
        self.assertEqual(result, {
            "total": 1, "by_kind": {"gpu": 1}, "live_product": 1,
            "aliased_product": 0, "absent_product": 0, "unclassified": 0,
        })

    def test_chained_alias_to_live(self):
        catalog = {"products": [{"product_id": "new"}],
                   "pid_aliases": {"old": "mid", "mid": "new"}}
        result = preview_summary(["cpu|old|legacy"], catalog)
        self.assertEqual(result["aliased_product"], 1)
        self.assertEqual(result["live_product"], 0)
        self.assertEqual(result["absent_product"], 0)
        self.assertEqual(result["unclassified"], 0)

    def test_absent_product(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        result = preview_summary(["ram|missing|old"], catalog)
        self.assertEqual(result["absent_product"], 1)
        self.assertEqual(result["aliased_product"], 0)
        self.assertEqual(result["live_product"], 0)

    def test_malformed_missing_pipes(self):
        catalog = {"products": [], "pid_aliases": {}}
        result = preview_summary(["broken", "gpu|p1"], catalog)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["unclassified"], 2)
        self.assertEqual(result["live_product"], 0)
        self.assertEqual(result["aliased_product"], 0)
        self.assertEqual(result["absent_product"], 0)

    def test_empty_input(self):
        result = preview_summary([], {"products": [], "pid_aliases": {}})
        self.assertEqual(result, {
            "total": 0, "by_kind": {}, "live_product": 0,
            "aliased_product": 0, "absent_product": 0, "unclassified": 0,
        })

    def test_no_mutation(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {"old": "p1"}}
        stale = ["gpu|p1|a", "cpu|old|b", "bad"]
        before_catalog = copy.deepcopy(catalog)
        before_stale = list(stale)
        preview_summary(stale, catalog)
        self.assertEqual(stale, before_stale)
        self.assertEqual(catalog, before_catalog)

    def test_empty_suffix_accepted_kinds_live_and_absent(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        for kind in ("identity_merge", "variant_conflict", "packaging_conflict"):
            with self.subTest(kind=kind, state="live"):
                result = preview_summary([f"{kind}|p1|"], catalog)
                self.assertEqual(result["live_product"], 1)
                self.assertEqual(result["aliased_product"], 0)
                self.assertEqual(result["absent_product"], 0)
                self.assertEqual(result["unclassified"], 0)
                self.assertEqual(result["by_kind"], {kind: 1})
            with self.subTest(kind=kind, state="absent"):
                result = preview_summary([f"{kind}|old|"], catalog)
                self.assertEqual(result["live_product"], 0)
                self.assertEqual(result["aliased_product"], 0)
                self.assertEqual(result["absent_product"], 1)
                self.assertEqual(result["unclassified"], 0)
                self.assertEqual(result["by_kind"], {kind: 1})

    def test_spec_conflict_empty_suffix_unclassified(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        result = preview_summary(["spec_conflict|p1|"], catalog)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["unclassified"], 1)
        self.assertEqual(result["live_product"], 0)
        self.assertEqual(result["aliased_product"], 0)
        self.assertEqual(result["absent_product"], 0)

    def test_empty_kind_and_empty_pid_unclassified(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        result = preview_summary(["|p1|old", "identity_merge||"], catalog)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["unclassified"], 2)
        self.assertEqual(result["live_product"], 0)
        self.assertEqual(result["aliased_product"], 0)
        self.assertEqual(result["absent_product"], 0)

    def test_self_and_cyclic_aliases_unclassified(self):
        cases = [
            ("self", {"old": "old"}),
            ("cyclic", {"old": "new", "new": "old"}),
        ]
        for name, aliases in cases:
            with self.subTest(case=name):
                catalog = {"products": [{"product_id": "p1"}], "pid_aliases": aliases}
                result = preview_summary(["gpu|old|old"], catalog)
                self.assertEqual(result["total"], 1)
                self.assertEqual(result["unclassified"], 1)
                self.assertEqual(result["live_product"], 0)
                self.assertEqual(result["aliased_product"], 0)
                self.assertEqual(result["absent_product"], 0)

    def test_by_kind_totals_reconcile_with_total(self):
        catalog = {"products": [{"product_id": "p1"}], "pid_aliases": {}}
        stale = [
            "identity_merge|p1|",
            "variant_conflict|old|",
            "packaging_conflict|p1|",
        ]
        result = preview_summary(stale, catalog)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["by_kind"], {
            "identity_merge": 1,
            "variant_conflict": 1,
            "packaging_conflict": 1,
        })
        self.assertEqual(sum(result["by_kind"].values()), result["total"])
        self.assertEqual(result["live_product"], 2)
        self.assertEqual(result["absent_product"], 1)
        self.assertEqual(result["aliased_product"], 0)
        self.assertEqual(result["unclassified"], 0)


if __name__ == "__main__":
    unittest.main()
