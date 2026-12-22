import unittest

from scripts.launch_review import inventory


def _summary(open_by_kind, open_total=None):
    return {
        "open_by_kind": open_by_kind,
        "open_total": sum(open_by_kind.values()) if open_total is None else open_total,
        "open_product_fields": 0,
        "legacy_unverified": 0,
        "audit_only_spec_comparisons": 0,
        "reopened_reviews": 0,
    }


class InventoryTests(unittest.TestCase):
    def test_fuzzy_totals_are_distinct_current_ordered_pairs(self):
        queue = [
            {"listing_a": "a", "listing_b": "b", "category": "model"},
            {"listing_a": "b", "listing_b": "a", "category": "model"},
            {"listing_a": "a", "listing_b": "b", "category": "model"},
            {"listing_a": "c", "listing_b": "d", "category": "human"},
            {"listing_a": "e", "listing_b": "f", "category": "automated"},
            {"listing_a": "e", "listing_b": "f", "category": "automated"},
        ]
        decisions = {
            "0": {"listing_a": "x", "listing_b": "y", "decision": "not_match"},
            "5": {"listing_a": "a", "listing_b": "b", "decision": "match"},
            "6": {"listing_a": "b", "listing_b": "a", "decision": "not_match"},
            "7": {"listing_a": "a", "listing_b": "b", "decision": "match"},
        }
        result = inventory([], _summary({}), queue, decisions)
        self.assertEqual(result["fuzzy_queue"], {
            "total": 4,
            "match": 1,
            "not_match": 1,
            "unmatched": 2,
            "unmatched_by_category": {"automated": 1, "human": 1},
        })

    def test_conflicting_duplicate_decisions_raise(self):
        queue = [{"listing_a": "a", "listing_b": "b", "category": "model"}]
        decisions = {
            "1": {"listing_a": "a", "listing_b": "b", "decision": "match"},
            "2": {"listing_a": "a", "listing_b": "b", "decision": "not_match"},
        }
        with self.assertRaises(ValueError):
            inventory([], _summary({}), queue, decisions)

    def test_case_queue_human_automated_open_missing_and_ambiguous_totals(self):
        cases = [
            {"kind": "spec_conflict", "product_id": "p1", "vendor": "Acme"},
            {"kind": "spec_conflict", "product_id": "p2", "vendor": "Acme", "auto_resolved": True},
            {"kind": "price", "product_id": "p3", "fixed": True},
            {"kind": "price", "product_id": "p4", "vendor": "Acme", "fixed": True},
            {"kind": "price", "product_id": "p4", "vendor": "Acme", "fixed": True},
            {"kind": "price", "product_id": "p6", "vendor": ""},
        ]
        queue = [
            {"kind": "spec_conflict", "product_id": "p1", "vendor": "Acme"},
            {"kind": "spec_conflict", "product_id": "p2", "vendor": "Acme"},
            {"kind": "price", "product_id": "p3", "vendor": ""},
            {"kind": "price", "product_id": "p6"},
            {"kind": "price", "product_id": "p4", "vendor": "Acme"},
            {"kind": "price", "product_id": "p9", "vendor": "Acme"},
        ]
        result = inventory(cases, _summary({"price": 1, "spec_conflict": 1}), queue, {})
        self.assertEqual(result["qa"]["open_by_kind"], {"price": 1, "spec_conflict": 1})
        self.assertEqual(result["qa"]["open_total"], 2)
        self.assertEqual(result["case_queue"], {
            "by_disposition": {"auto_resolved": 1, "fixed": 1, "open": 2},
            "ambiguous": 1,
            "missing": 1,
        })

    def test_ambiguous_cases_match_by_sorted_offer_listing_keys(self):
        cases = [
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "fixed": True, "offers": [{"listing_key": "c"}]},
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "auto_resolved": True,
             "offers": [{"listing_key": "a"}, {"listing_key": "b"}]},
        ]
        queue = [
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "offers": [{"listing_key": "b"}, {"listing_key": "a"}]},
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "offers": [{"listing_key": "c"}]},
        ]
        result = inventory(cases, _summary({}), queue, {})
        self.assertEqual(result["case_queue"], {
            "by_disposition": {"auto_resolved": 1, "fixed": 1},
            "ambiguous": 0,
            "missing": 0,
        })

    def test_incomplete_offer_keys_keep_ambiguous_cases_ambiguous(self):
        cases = [
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "fixed": True,
             "offers": [{"listing_key": "a"}, {}]},
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "fixed": True,
             "offers": [{"listing_key": "b"}]},
        ]
        queue = [
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "offers": [{"listing_key": "a"}]},
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "offers": [{"listing_key": "b"}, {}]},
            {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme",
             "offers": [{"listing_key": "c"}]},
        ]
        result = inventory(cases, _summary({}), queue, {})
        self.assertEqual(result["case_queue"], {
            "by_disposition": {},
            "ambiguous": 3,
            "missing": 0,
        })

    def test_single_match_offer_mismatch_or_one_sided_evidence_is_ambiguous(self):
        base = {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme"}
        offers = [{"listing_key": "a"}]
        scenarios = [
            ("changed", {**base, "auto_resolved": True, "offers": offers},
             {**base, "offers": [{"listing_key": "b"}]}),
            ("case only", {**base, "fixed": True, "offers": offers}, base),
            ("queue only", {**base, "fixed": True}, {**base, "offers": offers}),
        ]
        for label, case, row in scenarios:
            with self.subTest(label):
                result = inventory([case], _summary({}), [row], {})
                self.assertEqual(result["case_queue"], {
                    "by_disposition": {},
                    "ambiguous": 1,
                    "missing": 0,
                })

    def test_single_match_complete_or_no_offer_evidence_is_counted(self):
        base = {"kind": "identity_merge", "product_id": "p1", "vendor": "Acme"}
        offers = [{"listing_key": "a"}, {"listing_key": "b"}]
        case = {**base, "fixed": True, "offers": offers}
        row = {**base, "offers": [{"listing_key": "b"}, {"listing_key": "a"}]}
        result = inventory([case], _summary({}), [row], {})
        self.assertEqual(result["case_queue"], {
            "by_disposition": {"fixed": 1},
            "ambiguous": 0,
            "missing": 0,
        })
        result = inventory([{**base, "fixed": True}], _summary({}), [base], {})
        self.assertEqual(result["case_queue"], {
            "by_disposition": {"fixed": 1},
            "ambiguous": 0,
            "missing": 0,
        })

    def test_unsupported_decisions_raise(self):
        queue = [{"listing_a": "a", "listing_b": "b", "category": "model"}]
        for value in ("maybe", "", None):
            with self.subTest(decision=value):
                decisions = {
                    "1": {"listing_a": "a", "listing_b": "b", "decision": value},
                }
                with self.assertRaises(ValueError):
                    inventory([], _summary({}), queue, decisions)

    def test_invalid_pair_identifiers_raise(self):
        queue = [{"listing_a": "a", "listing_b": "b", "category": "model"}]
        invalid_decisions = [
            {"listing_a": "", "listing_b": "b", "decision": "match"},
            {"listing_a": "a", "decision": "match"},
            {"listing_a": 1, "listing_b": "b", "decision": "match"},
        ]
        for decision in invalid_decisions:
            with self.subTest(decision=decision):
                with self.assertRaises(ValueError):
                    inventory([], _summary({}), queue, {"1": decision})
        invalid_queues = [
            [{"listing_a": "a", "listing_b": "", "category": "model"}],
            [{"listing_a": "a", "category": "model"}],
            [{"listing_a": "a", "listing_b": None, "category": "model"}],
        ]
        for rows in invalid_queues:
            with self.subTest(queue=rows):
                with self.assertRaises(ValueError):
                    inventory([], _summary({}), rows, {})

    def test_invalid_open_totals_raise(self):
        case = {"kind": "price", "product_id": "p1", "vendor": "Acme"}
        with self.assertRaises(ValueError):
            inventory([case], _summary({"price": 1}, open_total=2), [], {})
        with self.assertRaises(ValueError):
            inventory([], _summary({"price": 1}), [], {})


if __name__ == "__main__":
    unittest.main()
