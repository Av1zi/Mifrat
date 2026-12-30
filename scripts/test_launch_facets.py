import unittest

from scraper.specs.report import _audit_reason


class LaunchFacetAuditReasonTests(unittest.TestCase):
    def _reason(
        self,
        *,
        final_value="PCIe Gen 4.0 x4",
        kept_value="PCIe Gen 4.0 x4",
        dropped_value="M.2 2280 (S3-M)",
        form_factor="M.2-2280",
        kept_key="vendor:1",
        dropped_key="vendor:1",
        source="vendor:detail",
        review_required=False,
        identity_uncertain=False,
    ):
        conflict = {
            "kept": {
                "value": kept_value,
                "source": source,
                "tier": "vendor",
                "listing_key": kept_key,
            },
            "dropped": {
                "value": dropped_value,
                "source": source,
                "tier": "vendor",
                "listing_key": dropped_key,
            },
        }
        specs = {"form_factor": form_factor} if form_factor is not None else {}
        return _audit_reason(
            "storage",
            "interface",
            conflict,
            [],
            final_value,
            "vendor",
            review_required=review_required,
            specs=specs,
            identity_uncertain=identity_uncertain,
        )

    def test_storage_interface_with_matching_m2_form_factor_is_compatible(self):
        self.assertEqual(self._reason(), "compatible_storage")

    def test_module_designation_names_no_pcie_generation(self):
        self.assertEqual(
            self._reason(final_value="PCIe Gen 5.0 x4", kept_value="PCIe Gen 5.0 x4"),
            "compatible_storage",
        )

    def test_other_module_sizes_follow_the_same_rule(self):
        self.assertEqual(
            self._reason(dropped_value="M.2 2230 (S3-M)", form_factor="M.2-2230"),
            "compatible_storage",
        )

    def test_kept_value_that_is_not_the_final_one_keeps_conflict_open(self):
        self.assertIsNone(self._reason(final_value="PCIe Gen 5.0 x4"))

    def test_unobserved_extra_suffix_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(dropped_value="M.2 2280 (S3-M) PCIe Gen 4.0 x4")
        )

    def test_missing_kept_listing_key_keeps_conflict_open(self):
        self.assertIsNone(self._reason(kept_key=None))

    def test_missing_dropped_listing_key_keeps_conflict_open(self):
        self.assertIsNone(self._reason(dropped_key=None))

    def test_empty_kept_listing_key_keeps_conflict_open(self):
        self.assertIsNone(self._reason(kept_key=""))

    def test_empty_dropped_listing_key_keeps_conflict_open(self):
        self.assertIsNone(self._reason(dropped_key=""))

    def test_differing_listing_keys_keep_conflict_open(self):
        self.assertIsNone(self._reason(dropped_key="vendor:2"))

    def test_different_source_keeps_conflict_open(self):
        self.assertIsNone(self._reason(source="vendor:structured"))

    def test_review_required_keeps_conflict_open(self):
        self.assertIsNone(self._reason(review_required=True))

    def test_identity_uncertain_keeps_conflict_open(self):
        self.assertIsNone(self._reason(identity_uncertain=True))

    def test_different_m2_size_keeps_conflict_open(self):
        self.assertIsNone(self._reason(dropped_value="M.2 2230 (S3-M)"))

    def test_mismatched_independent_m2_size_keeps_conflict_open(self):
        self.assertIsNone(self._reason(form_factor="M.2-2230"))

    def test_non_m2_independent_form_factor_keeps_conflict_open(self):
        self.assertIsNone(self._reason(form_factor="2.5-inch"))

    def test_missing_independent_form_factor_keeps_conflict_open(self):
        self.assertIsNone(self._reason(form_factor=None))

    def test_explicit_other_bus_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(
                final_value="SATA 6Gb/s",
                kept_value="SATA 6Gb/s",
            )
        )

    def test_dropped_explicit_other_generation_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(dropped_value="M.2 2280 (S3-M) PCIe Gen 3.0 x4")
        )

    def test_dropped_explicit_other_bus_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(dropped_value="M.2 2280 (S3-M) SATA 6Gb/s")
        )

    def test_dropped_explicit_different_lane_count_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(dropped_value="M.2 2280 (S3-M) PCIe Gen 4.0 x2")
        )

    def test_unrelated_suffix_keeps_conflict_open(self):
        self.assertIsNone(self._reason(dropped_value="M.2 2280 (unrelated)"))

    def test_contradicted_kept_keeps_conflict_open(self):
        self.assertIsNone(
            self._reason(
                final_value="PCIe Gen 4.0 x4",
                kept_value="PCIe Gen 3.0 x4",
            )
        )


if __name__ == "__main__":
    unittest.main()
