import unittest

from scraper.specs.resolvers.vendor_struct import parse_detail_specs


class PsuWattLabelTests(unittest.TestCase):
    def test_structured_watt_values_are_typed(self):
        for raw, expected in (
            ("1000W", 1000),
            ("750W", 750),
            ("850 w", 850),
            ("1200w ", 1200),
        ):
            with self.subTest(raw=raw):
                facts = parse_detail_specs("psu", {"WATT": raw})
                self.assertEqual(facts["wattage_w"][0].value, expected)

    def test_watt_mapping_is_psu_only(self):
        for category in ("case", "cpu"):
            with self.subTest(category=category):
                facts = parse_detail_specs(category, {"WATT": "750W"})
                self.assertNotIn("wattage_w", facts)

    def test_unrelated_watt_labels_do_not_set_wattage(self):
        for label in ("Cooling (WATT)", "WATT (peak)"):
            with self.subTest(label=label):
                facts = parse_detail_specs("psu", {label: "750W"})
                self.assertNotIn("wattage_w", facts)

    def test_invalid_watt_cells_are_rejected(self):
        for raw in ("unknown", "650W - 1100W", "750", "750W 850W"):
            with self.subTest(raw=raw):
                facts = parse_detail_specs("psu", {"WATT": raw})
                self.assertNotIn("wattage_w", facts)

    def test_series_label_does_not_set_wattage(self):
        facts = parse_detail_specs("psu", {"קבוצת הספק": "650W - 1100W"})
        self.assertNotIn("wattage_w", facts)


if __name__ == "__main__":
    unittest.main()
