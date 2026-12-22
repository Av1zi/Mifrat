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


if __name__ == "__main__":
    unittest.main()
