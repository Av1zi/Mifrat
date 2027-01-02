"""Offline QA automation proofs, including real normalization and matching."""
from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.specs.merge import Fact, TIER_MANUFACTURER, TIER_TITLE, TIER_VENDOR, merge_facts, same_value
from scraper.specs.report import CoverageReport, _same_model_without_brand, _wording_only, case_id, qa_cases
from scraper.specs.derive import cpu_generation, infer_specs
from scraper.specs import build, canon, labels, schema
from scraper.specs import resolution
from scraper.specs.resolvers.vendor_struct import parse_detail_specs
from scraper.specs.merge import TIER_OVERRIDE
from scraper.mfr import store
from scraper.site_data import _prefer_independent
from scraper import normalize_and_match as normalize
from scraper import qa_tool


class GpuLengthCandidateTests(unittest.TestCase):
    def setUp(self):
        reader = patch.object(build.vendor_struct, "GPU_DIMENSIONS_MODE", "enabled")
        reader.start()
        self.addCleanup(reader.stop)

    def test_sapphire_width_is_unverified_and_exact_ivory_length_survives(self):
        from scraper.specs.measurements import gpu_dimension_axes

        observations = (
            ("tms:11350-04-20G", "מימדים", "W=111 H=46 D=244mm"),
            ("ivory:133692", "מידות כרטיס מסך כ-", 'אורך: 244 מ"מ רוחב: 124 מ"מ עובי: 46.1 מ"מ'),
        )
        listings = [dict(listing_key=key, vendor_id=key.split(":")[0], product_id="sapphire",
                         mpn="11350-04-20G", title_raw="Sapphire PULSE Radeon RX 9060 XT 8GB",
                         category_normalized="gpu", vendor_meta={"detail_specs": {label: raw}})
                    for key, label, raw in observations]
        product = {"product_id": "sapphire", "category": "gpu", "brand": "Sapphire",
                   "offers": listings, "attributes": {}}
        self.assertNotIn("length_mm", build.build_listing_attributes(listings[0]))
        axes = gpu_dimension_axes(observations[0][2])
        self.assertEqual([(axis["axis"], axis["mm"]) for axis in axes],
                         [("width", 111), ("height", 46), ("depth", 244)])
        report = build.build_product_specs([product], listings, verbose=False)
        self.assertEqual(product["specs"]["length_mm"], 244)
        fact = report["selected_evidence"]["sapphire"]["length_mm"]
        self.assertEqual(fact["listing_key"], "ivory:133692")
        self.assertEqual(fact["evidence"]["raw"], observations[1][2])
        self.assertTrue(any("מימדים" in row["label"] for row in report["label_gaps"]))

        sibling = {"vendor_meta": {"detail_specs": {
            "מידות כרטיס מסך כ-": 'אורך: 240 מ"מ רוחב: 124 מ"מ עובי: 46.1 מ"מ'}},
            "listing_key": "ivory:133689", "category_normalized": "gpu", "mpn": "11350-03-20G"}
        self.assertEqual(build.build_listing_attributes(sibling)["length_mm"], 240)

    def test_only_an_explicit_length_axis_sets_card_length(self):
        samples = (
            ("L=170 W=69 H=40mm", 170),
            ("W=69 H=40 L=170mm", 170),
            ("L=17 cm", 170),
            ('H=4.4” x 9.5”=L', 242),
            ('אורך: 24.4 ס"מ רוחב: 124 מ"מ', 244),
            ("Bracket: L=120mm | Board: L=211mm W=103mm", 211),
            ("Packaging dimensions:\nL=300mm\nBoard dimensions: L=211mm W=103mm", 211),
        )
        for raw, expected in samples:
            with self.subTest(raw=raw):
                facts = parse_detail_specs("gpu", {"מימדים": raw})
                self.assertEqual([claim.value for claim in facts["length_mm"]], [expected])
        for raw in ("W=332 H=127 D=50mm", "W=111 H=46 D=244mm", "W=305 H=137mm",
                    "244 x 124 x 46 mm", "L=170 W=69", "L=24 GB",
                    "Bracket: L=120mm | PCB: L=222mm", "Without bracket: L=230mm"):
            with self.subTest(raw=raw):
                self.assertNotIn("length_mm", parse_detail_specs("gpu", {"מימדים": raw}))

    def test_conflicting_lengths_in_one_listing_keep_both_labels_and_values(self):
        raw = "Length: 250 mm | Length: 244 mm"
        facts = parse_detail_specs("gpu", {"מימדים": raw, "אורך": "240 mm"})
        self.assertEqual([claim.value for claim in facts["length_mm"]], [250, 244, 240])
        self.assertEqual((facts["length_mm"][0].evidence or {}).get("label"), "מימדים")
        self.assertEqual((facts["length_mm"][2].evidence or {}).get("label"), "אורך")
        merged = merge_facts("gpu", facts)
        self.assertEqual(len(merged.conflicts), 2)

    def test_singular_rows_require_a_stated_unit(self):
        facts = parse_detail_specs("gpu", {"length_mm": 244})
        self.assertEqual([claim.value for claim in facts["length_mm"]], [244])
        self.assertNotIn("length_mm", parse_detail_specs("gpu", {"Length": 244}))
        self.assertNotIn("length_mm", parse_detail_specs("gpu", {"length_mm": "24.4 cm"}))


class ProductLineNameTests(unittest.TestCase):
    """Names keep the line that tells two products apart."""

    def test_lines_survive(self):
        from scraper import matching

        for title, expected in (
            ("G.Skill Trident Z5 Royal Neo DDR5 32GB (2x16GB) 6000 CL28", "Trident Z5 Royal Neo"),
            ("Corsair DDR5 32GB (2x16GB) 6000 CL36 Vengeance White", "Vengeance"),
            ("Corsair Vengeance RGB PRO SL DDR4 16GB (8GBx2) 3200", "Vengeance PRO SL"),
            ("Corsair Vengeance DDR5 32GB", "Vengeance"),
        ):
            self.assertEqual(matching._memory_series(title), expected, title)
        for brand, category, title, expected in (
            ("Fractal Design", "case", "Fractal Design Meshify 3 XL Black Solid", "Meshify 3 XL Solid"),
            ("Fractal Design", "case", "Fractal Design North Black TG Light Tint", "North"),
            ("Corsair", "case", "Corsair AIR 5400 RS-R ARGB Triple Chamber", "AIR 5400 RS-R ARGB"),
            ("NZXT", "aio", "NZXT Kraken Elite 360 RGB 360mm", "Kraken Elite"),
            ("Corsair", "case", "Corsair 6500X Dual Chamber", ""),
        ):
            self.assertEqual(" ".join(matching._line_name([{"title_raw": title}], brand, category)),
                             expected, title)

    def test_plain_board_is_not_matched_to_its_wifi_sibling(self):
        from scraper.mfr import asus

        core, _ = asus._signature("tuf-gaming-b850m-plus")
        key = "|".join(core)
        pages = {key: {"slug": "plain", "key": key}, key + "#wifi": {"slug": "wifi", "key": key + "#wifi"}}
        board = {"canonical_name": "ASUS TUF Gaming B850M-Plus WIFI6E"}
        self.assertEqual(asus.match(pages, {**board, "offers": [
            {"title_raw": "Asus TUF GAMING B850M-PLUS"}]})["slug"], "plain")
        self.assertEqual(asus.match(pages, {**board, "offers": [
            {"title_raw": "Asus TUF GAMING B850M-PLUS WIFI"}]})["slug"], "wifi")


class ShopSheetRowTests(unittest.TestCase):
    """Rows on 1PC spec sheets that the site did not read before January 2027."""

    def test_shop_rows_keep_their_facts(self):
        for category, rows, expected in (
            ("motherboard", {"חריצים פנויים": "4 חריצי DDR5 UDIMM"}, {"memory_slots": 4}),
            ("motherboard", {"זיכרון": "2x DDR5 UDIMM, Maximum 128GB"},
             {"memory_slots": 2, "memory_max_gb": 128}),
            ("motherboard", {"SATA III": "4× SATA 6G"}, {"sata_ports": 4}),
            ("psu", {"חיבור לכרטיס מסך": "4X8 PIN", "מידות": "182 x 86 x 150mm"},
             {"pcie8_connectors": 4, "length_mm": 182}),
            ("psu", {"מחברי PCIe": "4x 8-Pin (6+2)"}, {"pcie62_connectors": 4}),
            ("case", {"מגבלות מרחב": "גובה קירור CPU: 165 מ״מ אורך כרטיס גרפי (VGA): 400 מ״מ"},
             {"max_cooler_height_mm": 165, "max_gpu_length_mm": 400}),
            ("case", {"מקום לקירור נוזלי": "אין"}, {"radiator_support": {"None": 1}}),
            ("case", {"מקום לקירור נוזלי": 'עד 360 מ"מ'}, {"radiator_support": {"360 mm": 1}}),
            ("cooler_air", {"תאימות למעבדי INTEL": "1700 ,1851", "תאימות למעבדי AMD": "AM4/AM5"},
             {"sockets": ["LGA1700", "LGA1851", "AM4", "AM5"]}),
        ):
            with self.subTest(rows=rows):
                facts = parse_detail_specs(category, rows)
                self.assertEqual({k: v[0].value for k, v in facts.items()}, expected)

    def test_a_size_that_could_be_two_things_stays_empty(self):
        self.assertNotIn("length_mm", parse_detail_specs("psu", {"מידות": "160x140x86"}))
        self.assertNotIn("length_mm", parse_detail_specs("psu", {"מידות": "125 x 64 x 100mm"}))

    def test_decimal_card_length_is_rounded_up(self):
        facts = parse_detail_specs("gpu", {"מידות הכרטיס": "220.5 × 120.25 × 41.6 mm"})
        self.assertEqual(facts["length_mm"][0].value, 221)

    def test_title_facts(self):
        from scraper.specs.resolvers.title_parse import parse_title
        self.assertEqual(canon.canon_power_plug("8PINx1"), "1x8-pin")
        for category, title, field, value in (
                ("memory", "Lexar 16GB DDR5 5600 SO\u2011DIMM", "form_factor", "SO-DIMM"),
                ("storage", "Lenovo VA 480GB M.2 SATA SSD", "interface", "SATA 6.0 Gb/s"),
                ("case_fan", "Antec Neon ערכת 3 מאווררים 120mm", "quantity", 3)):
            with self.subTest(title=title):
                self.assertEqual(parse_title(category, title)[field][0].value, value)


class ComparisonTests(unittest.TestCase):
    def test_unknown_and_boolean_are_distinct(self):
        for a, b in ((False, None), (False, 0), (True, 1), (True, 'Yes'), (None, 'None')):
            self.assertFalse(same_value(a, b))

    def test_vectors_preserve_order_but_socket_sets_do_not(self):
        self.assertFalse(same_value([120, 160, 70], [160, 120, 70], field='dimensions_mm'))
        self.assertTrue(same_value(['AM5', 'LGA 1700'], ['LGA1700', 'AM5'], field='sockets'))
        self.assertFalse(same_value(['AM5'], ['AM5', 'AM5'], field='dimensions_mm'))

    def test_two_tone_colour_token_order_is_not_a_conflict(self):
        self.assertTrue(same_value('Black / Silver', 'Silver / Black', field='color'))
        self.assertTrue(same_value('Gray / Black', 'Black/Grey', field='color'))
        self.assertFalse(same_value('Black / Silver', 'Black', field='color'))

    def test_supported_feature_sets_keep_legitimate_representation_equivalence(self):
        for field, values in (
                ('memory_speeds', ['DDR5-5600', 'DDR5-6000']),
                ('m2_slots', ['1 x M.2 PCIe 4.0', '1 x M.2 PCIe 5.0']),
                ('mb_form_factors', ['ATX', 'Mini ITX']),
                ('front_usb', ['USB 3.0', 'USB Type-C']),
                ('connectors', ['4-pin PWM', '3-pin ARGB']),
                ('external_power', ['1 x 8-pin', '1 x 6-pin'])):
            self.assertTrue(same_value(values, list(reversed(values)), field=field), field)
        self.assertFalse(same_value(['1 x 8-pin'], ['2 x 8-pin'], field='external_power'))

    def test_meaningful_model_tokens_cannot_be_wording_noise(self):
        for a, b in (('RX 9070', 'RX 9070 XT'), ('NF-P12', 'NF-P12 redux'),
                     ('Core Ultra 5 245K', 'Core Ultra 5 245KF'),
                     ('Threadripper 7980X', 'Threadripper 7960X'),
                     ('P10 FLUX', 'P10 FLUX FT'), ('FT', 'FT ARGB'),
                     ('AP303 Glass', 'AP303 Metal'), ('Box', 'Tray')):
            self.assertFalse(_wording_only('model', a, b), (a, b))
        self.assertTrue(_wording_only('model', 'NH-U12S', 'NH U12S'))

    def test_model_category_labels_preserve_the_actual_edition(self):
        def cases(category, kept, dropped, **options):
            return qa_cases({'conflicts': [dict(product_id='fixture', category=category,
                                                field='model', kept=kept, dropped=dropped)]}, **options)

        self.assertEqual(cases('case', 'NX416L Case', 'NX416L'), [])
        self.assertEqual(cases('aio', 'H100i ELITE', 'H100i ELITE Liquid CPU Cooler'), [])
        self.assertEqual(cases('cooler_air', 'FB12DS-6', 'FB12DS-6 CPU Cooler'), [])
        self.assertTrue(cases('case', 'CX705 Case', 'CX705 Wood'))
        self.assertTrue(cases('cooler_air', 'FB12DS-6', 'FB12DS-6 ARGB CPU Cooler'))
        self.assertTrue(cases('gpu', 'NX416L Case', 'NX416L'))
        self.assertTrue(cases('case', 'NX416L Case', 'NX416L',
                              dismissed={'spec_conflict|fixture|model'})[0]['dismissed'])

    def test_numeric_units_not_rounding_tolerances(self):
        self.assertTrue(same_value('65W', '65 w'))
        self.assertFalse(same_value(158, 160, field='height_mm'))

    def test_front_io_keeps_port_counts_and_full_speed(self):
        captured = ('• חיבור USB 10Gbps (Type-C) • 2 חיבורי USB 5Gbps (Type-A) '
                    '• חיבור מיקרופון/אוזניות מאוחד 3.5 מ"מ')
        variants = (
            (captured, ['USB 10Gbps (Type-C)', '2 x USB 5Gbps (Type-A)', 'Earphone/Mic']),
            ('1x USB 3.2 Gen 2x2 Type-C 4x USB 3.2 Gen 1 Type-A 1x Audio in/out',
             ['1 x USB 3.2 Gen 2x2 (Type-C)', '4 x USB 3.2 Gen 1 (Type-A)', 'Earphone/Mic']),
            ('USB-C | USB 2.0 | Microphone | Headphone',
             ['USB (Type-C)', 'USB 2.0', 'Microphone', 'Headphone']),
        )
        for value, expected in variants:
            facts = parse_detail_specs('case', {'חיבורים בקדמת המארז': value})
            self.assertEqual(facts['front_usb'][0].value, expected)

    def test_video_audio_and_bus_qa_keep_actual_disagreements(self):
        for field, kept, dropped in (
                ('onboard_video', 'HDMI | DisplayPort', 'DisplayPort | HDMI'),
                ('audio', 'Realtek ALC897', '3 port'),
                ('audio', 'Realtek audio CODEC', '2 ports + S/PDIF'),
                ('interface', 'PCIe 5.0 x16', 'PCI Express 5.0'),
                ('interface', 'PCIe 5.0 x16', 'PCIe'),
                ('bluetooth', 'Bluetooth 5.4', 'Yes'),
                ('bluetooth', 'Yes', '5.4'),
                ('audio', '3 port', 'Realtek Audio CODEC High Definition Audio'),
                ('audio', 'SupremeFX S1220A', '5 port')):
            self.assertTrue(_wording_only(field, kept, dropped), (kept, dropped))
        for field, kept, dropped in (
                ('onboard_video', 'HDMI | DisplayPort', 'HDMI'),
                ('onboard_video', 'HDMI | DisplayPort', 'DisplayPort | HDMI | HDMI'),
                ('audio', 'Realtek ALC897', 'Realtek ALC4080'),
                ('audio', 'No audio codec', '3 port'),
                ('interface', 'PCIe 5.0 x16', 'PCIe 4.0'),
                ('interface', 'PCIe 5.0 x16', 'PCIe 5.0 x8'),
                ('interface', 'PCIe 5.0', 'PCIe 5.0 x16'),
                ('bluetooth', 'Bluetooth 5.3', 'Bluetooth 5.2')):
            self.assertFalse(_wording_only(field, kept, dropped), (kept, dropped))

    def test_usb_qa_accepts_only_literal_port_list_reordering(self):
        original = '2 x USB 3.2 Gen 1 Type-A | USB Type-C'
        self.assertTrue(_wording_only('usb_ports', original, 'USB Type-C | 2 x USB 3.2 Gen 1 Type-A'))
        for changed in ('USB Type-C | 3 x USB 3.2 Gen 1 Type-A',
                        'USB Type-C | 2 x USB 3.2 Gen 2 Type-A',
                        'USB Type-A | 2 x USB 3.2 Gen 1 Type-A',
                        'USB Type-C | USB Type-C | 2 x USB 3.2 Gen 1 Type-A'):
            self.assertFalse(_wording_only('usb_ports', original, changed))
        self.assertFalse(_wording_only('usb_ports', 'Rear USB 2.0 | Front USB 3.2',
                                       'Front USB 3.2 | Rear USB 2.0'))
        self.assertFalse(_wording_only('model', original, 'USB Type-C | 2 x USB 3.2 Gen 1 Type-A'))

    def test_workbench_ignores_typed_rows_and_uses_listing_pair_keys(self):
        files = {
            qa_tool.CATALOG: {'products': [], 'listings': []},
            qa_tool.QUEUE: [
                {'kind': 'variant_conflict', 'product_id': 'variant:test'},
                {'listing_a': 'onepc:123', 'listing_b': 'tms:456', 'score': 88},
                {'listing_a': 'onepc:123'},
                {'listing_a': 'onepc:123', 'listing_b': 'onepc:123'},
            ],
            qa_tool.DECISIONS: {
                '0': {'listing_a': 'tms:456', 'listing_b': 'onepc:123', 'decision': 'not_match'},
            },
        }
        with patch.object(qa_tool, '_read', side_effect=lambda path, default: files.get(path, default)):
            cases = qa_tool.build_cases()
        self.assertEqual([(sorted(o['key'] for o in c['offers']), c['state']) for c in cases],
                         [(['onepc:123', 'tms:456'], 'fixed')])
        self.assertTrue(cases[0]['id'].startswith('fuzzy|'))
        self.assertTrue(cases[0]['read_only'])

    def test_generic_network_presence_never_overrules_a_precise_claim(self):
        self.assertTrue(_wording_only('wireless', 'Wi-Fi 6E', 'Yes'))
        self.assertTrue(_wording_only('ethernet', 'LAN 2.5 Gb/s', 'Ethernet'))
        for field, kept, dropped in (
                ('wireless', 'Yes', 'Wi-Fi 6E'), ('wireless', 'Wi-Fi 6', 'Wi-Fi 6E'),
                ('wireless', 'Wi-Fi 6E', 'No'), ('ethernet', 'LAN 2.5 Gb/s', 'LAN 1 Gb/s'),
                ('ethernet', 'Ethernet', 'LAN 2.5 Gb/s')):
            self.assertFalse(_wording_only(field, kept, dropped), (kept, dropped))

    def test_model_brand_repetition_preserves_variant_text(self):
        self.assertTrue(_same_model_without_brand('Corsair', 'Corsair RM850x', 'RM850x'))
        self.assertFalse(_same_model_without_brand('Corsair', 'Corsair RM850x', 'RM850e'))
        self.assertFalse(_same_model_without_brand('Corsair', 'Corsair RM850x Shift', 'RM850x'))
        self.assertFalse(_same_model_without_brand(None, 'Corsair RM850x', 'RM850x'))
        self.assertFalse(_same_model_without_brand('ASUS', 'ASUS Prime', 'Prime'))

    def test_wording_rule_keeps_prior_human_dismissal_visible_as_history(self):
        conflict = dict(kind='spec_conflict', product_id='test:board', category='motherboard',
                        field='wireless', kept='Wi-Fi 7', dropped='Yes')
        report = {'conflicts': [conflict]}
        self.assertEqual(qa_cases(report), [])
        self.assertTrue(qa_cases(report, dismissed={case_id(conflict)})[0]['dismissed'])

    def test_computed_echo_is_marked_and_loses_the_public_sample_slot(self):
        echo = dict(product_id='test:echo', category='motherboard', field='model',
                    kept={'value': 'AORUS 360 GP-ALQCO360', 'tier': 'vendor',
                          'source': 'matching:computed'},
                    dropped={'value': 'AORUS LIQUID COOLER 360 LCD', 'tier': 'vendor',
                             'source': 'matching:computed'})
        real = dict(product_id='test:real', category='motherboard', field='model',
                    kept={'value': 'X870E AORUS MASTER', 'tier': 'vendor',
                          'source': 'vendor:detail'},
                    dropped={'value': 'X870 AORUS MASTER', 'tier': 'vendor',
                             'source': 'vendor:detail'})
        cases = qa_cases({'conflicts': [echo, real]}, limit=None)
        self.assertTrue(next(c for c in cases if c['product_id'] == 'test:echo')['derived'])
        self.assertFalse(next(c for c in cases if c['product_id'] == 'test:real')['derived'])
        ordered = _prefer_independent(cases)
        self.assertEqual([c['product_id'] for c in ordered], ['test:real', 'test:echo'])

    def test_display_connectors_cannot_win_a_bus_field(self):
        facts = {'interface': [Fact('HDMI, DisplayPort', TIER_VENDOR, 'vendor:detail'),
                               Fact('PCI Express 5.0 x16', TIER_TITLE, 'title:listing')]}
        result = merge_facts('gpu', facts)
        self.assertEqual(result.specs['interface'], 'PCI Express 5.0 x16')
        self.assertEqual(len(result.invalid), 1)
        for value in ('PCIe 4.0 x16, HDMI', 'AGP 8x, VGA', 'PCI Express 5.0',
                      'HDMI, DisplayPort, Thunderbolt 4', 'USB4, DisplayPort',
                      'OCuLink, HDMI'):
            result = merge_facts('gpu', {'interface': [Fact(value, TIER_VENDOR, 'vendor:detail')]})
            self.assertEqual(result.specs['interface'], value)
        result = merge_facts('motherboard', {'storage_interface': [
            Fact(['HDMI', 'USB-C'], TIER_VENDOR, 'vendor:detail'),
            Fact(['M.2 PCIe', 'SATA3'], TIER_TITLE, 'title:listing'),
        ]})
        self.assertEqual(result.specs['storage_interface'], ['M.2 PCIe', 'SATA3'])
        self.assertEqual(len(result.invalid), 1)

    def test_gpu_title_cannot_displace_exact_manufacturer_memory(self):
        result = merge_facts('gpu', {'memory_gb': [
            Fact(16, TIER_MANUFACTURER, 'manufacturer:sheet'),
            Fact(12, TIER_TITLE, 'title:listing')]})
        self.assertEqual(result.specs['memory_gb'], 16)

    def test_more_digits_do_not_displace_qualified_model(self):
        result = merge_facts('cooler_air', {'model': [
            Fact('NH-U12S', TIER_MANUFACTURER, 'manufacturer:sheet'),
            Fact('NH-U12S 120 160', TIER_TITLE, 'title:listing')]})
        self.assertEqual(result.specs['model'], 'NH-U12S')

    def test_part_number_from_a_good_source_is_not_a_qualified_model_name(self):
        result = merge_facts('cpu', {'model': [
            Fact('100-1000001084WOF', TIER_MANUFACTURER, 'manufacturer:sheet'),
            Fact('Ryzen 7 9800X3D', TIER_TITLE, 'title:listing')]})
        self.assertEqual(result.specs['model'], 'Ryzen 7 9800X3D')

    def test_platform_memory_is_unknown_without_exact_model_source(self):
        for socket in ('LGA1851', 'LGA1151', 'AM4', 'AM5', 'LGA1700'):
            specs = {'manufacturer': 'Intel', 'model': 'Core Ultra 5 245K', 'socket': socket}
            infer_specs('cpu', specs, {})
            self.assertIsNone(specs.get('max_memory_gb'))
        specs = {'model': 'Core Ultra 5 245K', 'socket': 'LGA1851', 'max_memory_gb': 256}
        sources = {'max_memory_gb': 'manufacturer'}
        infer_specs('cpu', specs, sources)
        self.assertEqual((specs['max_memory_gb'], sources['max_memory_gb']), (256, 'manufacturer'))


class UnknownColourTests(unittest.TestCase):
    def test_unknown_phrase_is_distinct_from_an_explicit_negative(self):
        for raw in ('לא ידוע', '\u200fלא\u00a0ידוע.', 'אין מידע', 'No information'):
            with self.subTest(raw=raw):
                self.assertIsNone(labels.clean_detail_value(raw))
        self.assertEqual(labels.clean_detail_value('ללא מעבד גרפי'), 'no')
        self.assertFalse(parse_detail_specs('psu', {'fanless': 'לא'})['fanless'][0].value)

    def test_colour_rejects_boolean_cells_and_keeps_both_real_tones(self):
        for raw in ('No', 'yes', 'False', '0', '1', 'לא', 'כן', True):
            with self.subTest(raw=raw):
                self.assertNotIn('color', parse_detail_specs('memory', {'צבע': raw}))
        facts = parse_detail_specs('memory', {'צבע': 'שחור / כסוף'})
        self.assertEqual(facts['color'][0].value, 'Black / Silver')

    def test_real_colour_difference_remains_a_conflict(self):
        from scraper.identity import variant_conflict

        black = parse_detail_specs('memory', {'צבע': 'שחור'})['color'][0]
        white = parse_detail_specs('memory', {'צבע': 'לבן'})['color'][0]
        self.assertTrue(variant_conflict('memory', {'attributes': {'color': black.value}},
                                         {'attributes': {'color': white.value}}))
        merged = merge_facts('memory', {'color': [black, white]})
        self.assertEqual([(case.field, case.kept.value, case.dropped.value) for case in merged.conflicts],
                         [('color', 'Black', 'White')])

    def test_samsung_colour_follows_the_1pc_title(self):
        from scraper.grouping import match_listings
        from scraper.matching import enrich_listing

        tms = {
            'vendor_id': 'tms', 'vendor_sku': 'D432G3200SA3RD', 'category_guess': 'ram',
            'url': 'https://tms.co.il/desktop-ram/samsung-ddr4-32gb-3200-3rd-party',
            'title_raw': 'Samsung DDR4 32GB 3200 3rd Party', 'price_ils': 1099,
            'in_stock': True, 'vendor_meta': {'detail_specs': {
                'סוג זכרון': 'DDR4', 'ערכת זיכרון': '1x32GB',
                'מהירות זיכרון (Max)': '3200', 'צבע': 'לא ידוע',
            }},
        }
        onepc = {
            'vendor_id': '1pc', 'vendor_sku': 'D432G3200SA3RD', 'category_guess': 'memory',
            'url': 'https://1pc.co.il/web/product/153135', 'price_ils': 1136,
            'in_stock': True, 'vendor_meta': {'detail_specs': {'נפח זיכרון': '32GB'}},
        }
        for title, expected in (('זיכרון Samsung DDR4 32GB צבע שחור', 'Black'),
                                ('זיכרון Samsung DDR4 32GB', None)):
            with (self.subTest(title=title), tempfile.TemporaryDirectory() as directory,
                  ExitStack() as stack):
                stack.enter_context(patch.object(build.reference, '_load_reference', return_value=(None, None)))
                stack.enter_context(patch.object(build.reference, 'overrides_for', return_value={}))
                for source_store in (build.mfr_store, build.icecat_store, build.extract_store, build.xref_store):
                    stack.enter_context(patch.object(source_store, 'facts_for', return_value={}))
                manual = Path(directory) / 'manual.json'
                manual.write_text('{"products": [], "blocked_pairs": []}', encoding='utf-8')
                listings = [enrich_listing(copy.deepcopy(tms)),
                            enrich_listing({**onepc, 'title_raw': title})]
                self.assertNotIn('color', listings[0]['attributes'])
                self.assertEqual(listings[1]['attributes'].get('color'), expected)
                matched = match_listings(listings, manual_path=manual)
                keys = {'tms:D432G3200SA3RD', '1pc:153135'}
                self.assertEqual(matched['assignments'].keys(), keys)
                self.assertEqual(len(set(matched['assignments'].values())), 1)
                for listing in listings:
                    listing['product_id'] = matched['assignments'][listing['listing_key']]
                report = build.build_product_specs(matched['products'], listings)
                self.assertEqual(matched['products'][0]['specs']['color'], expected)
                self.assertFalse(any(case['field'] == 'color' for case in qa_cases(report, limit=None)))


class ManufacturerTests(unittest.TestCase):
    def test_ambiguous_name_and_same_page_variants_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            entries = {str(i): {'url': 'https://example.invalid/family', 'category': 'case_fan',
                               'keys': ['BL122'], 'names': ['lightwings'], 'specs': {'rpm_max': rpm}}
                       for i, rpm in enumerate((1600, 2100))}
            (path / 'brand.json').write_text(json.dumps({'brand': 'be quiet!',
                'schema_version': schema.SCHEMA_VERSION, 'entries': entries}), encoding='utf-8')
            index = store.load_index(path)
            self.assertNotIn(('be quiet!', 'k:BL122'), index)
            self.assertNotIn(('be quiet!', 'n:lightwings'), index)
            store.load_index.cache_clear()

    def test_multiple_distinct_exact_keys_never_become_last_entry_wins(self):
        index = {('brand', 'k:' + key): {'category': 'case_fan', 'url': url,
                 'keys': [key], 'specs': {'rpm_max': rpm}}
                 for key, url, rpm in [('AAA1', 'https://example.invalid/a', 1600),
                                      ('AAA2', 'https://example.invalid/b', 2100)]}
        for keys in (['AAA1', 'AAA2'], ['AAA2', 'AAA1']):
            self.assertEqual(store.facts_from(index, 'case_fan', 'brand', keys, '',
                tier=TIER_MANUFACTURER, source='manufacturer'), {})

    def test_reordered_duplicate_keys_are_not_ambiguous_variants(self):
        a = {'url': 'https://example.invalid/fan', 'category': 'case_fan',
             'keys': ['BL122', '4260052191606'], 'specs': {'rpm_max': 1600}}
        b = {**a, 'keys': list(reversed(a['keys']))}
        self.assertEqual(store._entry_key(a), store._entry_key(b))

    def test_asus_board_code_order_matters_even_with_only_one_sheet(self):
        sheet = {'url': 'https://example.invalid/b850', 'category': 'motherboard',
                 'keys': ['90MB1J50M0EAY0'], 'specs': {'memory_type': 'DDR5'}}
        index = {('asus', 'a:' + store.alt_key(sheet['keys'][0])): sheet,
                 ('asus', 'k:90MB1J50M0EAY0'): sheet}
        def resolve(code):
            return store.facts_from(index, 'motherboard', 'ASUS', [code], None,
                                    tier=0.75, source='catalog:icecat')
        self.assertEqual(resolve('90MB15J0-M0EAY0'), {})
        self.assertEqual(resolve('90MB1J50-M0EAY0')['memory_type'][0].value, 'DDR5')

    def test_refused_alt_key_cannot_borrow_another_part_sheet(self):
        # 90MB1I40-M0EAY0 (ROG STRIX Z890-F) and 90MB14I0-M0EAY0 (PRIME
        # B550M-A) reduce to the same alt key; the fallback must not hand one
        # board the other's sheet (2026-12-04 QA audit). A shared key is
        # refused, while a legitimate reordered spelling still matches.
        shared = store.alt_key('90MB14I0-M0EAY0')
        self.assertEqual(store.alt_key('90MB1I40-M0EAY0'), shared)
        index = {('asus', 'k:90MB14I0M0EAY0'): {
                     'url': 'https://example.invalid/prime-b550m-a',
                     'category': 'motherboard', 'keys': ['90MB14I0-M0EAY0'],
                     'specs': {'chipset': 'B550'}},
                 ('asus', 'a:' + shared): {
                     'url': 'https://example.invalid/prime-b550m-a',
                     'category': 'motherboard', 'keys': ['90MB14I0-M0EAY0'],
                     'specs': {'chipset': 'B550'}}}
        self.assertEqual(store.facts_from(
            index, 'motherboard', 'asus', ['90MB1I40-M0EAY0'], '',
            tier=TIER_MANUFACTURER, source='manufacturer',
            refuse_alt=frozenset({shared})), {})

        omni = {'url': 'https://example.invalid/omni', 'category': 'aio',
                'keys': ['OMNIMATRIX360ARGB'], 'specs': {'lighting': 'ARGB'}}
        allowed = store.facts_from(
            {('antec', 'a:' + store.alt_key('OMNIMATRIX360ARGB')): omni},
            'aio', 'antec', ['OMNI360MATRIXARGB'], '',
            tier=TIER_MANUFACTURER, source='manufacturer')
        self.assertTrue(allowed)

    def test_nonfan_duplicate_cache_selection_is_unchanged_in_this_rollout(self):
        # Non-fan duplicate-cache rules require their own rollout. Do not
        # change Antec case answers as a side effect of fan QA automation.
        old = {'url': 'https://www.antec.com/product/case/df700-flux', 'fetched': '2026-10-17',
               'category': 'case', 'keys': ['0761345800709', 'df700flux'], 'names': ['df700 flux'],
               'specs': {'max_gpu_length_mm': 405}}
        new = {**old, 'url': old['url'] + '.php', 'fetched': '2026-10-20',
               'keys': old['keys'] + ['DF700FLUX'], 'specs': {'max_gpu_length_mm': 405, 'weight_kg': 7.4}}
        for entries in ((old, new), (new, old)):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory)
                (path / 'antec.json').write_text(json.dumps({'brand': 'Antec', 'schema_version': schema.SCHEMA_VERSION,
                    'entries': dict(enumerate(entries))}), encoding='utf-8')
                index = store.load_index(path)
                self.assertEqual(index[('antec', 'n:df700 flux')], entries[-1])
                self.assertNotIn(('antec', 'k:0761345800709'), index)
                store.load_index.cache_clear()

    def test_nonfan_multi_key_selection_is_annotation_only(self):
        a = {'category': 'case', 'url': 'https://example.invalid/a', 'keys': ['AAA1'],
             'specs': {'max_gpu_length_mm': 330}}
        b = {'category': 'case', 'url': 'https://example.invalid/b', 'keys': ['AAA2'],
             'specs': {'max_gpu_length_mm': 405}}
        facts = store.facts_from({('brand', 'k:AAA1'): a, ('brand', 'k:AAA2'): b},
            'case', 'brand', ['AAA1', 'AAA2', 'AAA1'], '', tier=TIER_MANUFACTURER, source='manufacturer')
        self.assertEqual(facts['max_gpu_length_mm'][0].value, 330)
        self.assertEqual((facts['max_gpu_length_mm'][0].evidence or {})['match_method'], 'ambiguous_legacy')


class PipelineTests(unittest.TestCase):
    def test_yahav_snapshot_expires_at_the_scrape_night_boundary(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(normalize, 'RAW_DIR', Path(tmp)):
            def snapshot(day):
                path = Path(tmp) / day / 'yahav.jsonl'
                path.parent.mkdir()
                path.write_text('{}\n', encoding='utf-8')
                return path, day

            snapshot('2026-12-12')
            last = snapshot('2026-12-13')
            before = datetime(2026, 12, 27, 20, 59, 59, tzinfo=timezone.utc)
            after = datetime(2026, 12, 27, 21, 0, tzinfo=timezone.utc)
            self.assertEqual(normalize.find_latest_snapshot('yahav', before), last)
            self.assertIsNone(normalize.find_latest_snapshot('yahav', after))
            fresh = snapshot('2026-12-28')
            self.assertEqual(normalize.find_latest_snapshot('yahav', before), last)
            self.assertEqual(normalize.find_latest_snapshot('yahav', after), fresh)

    def replay(self, *, rpm=1600, method='exact', override=None, uncertain=False,
               boxed=False, all_metrics=False, suspect_package=False):
        fixture = json.loads((ROOT / 'scripts/fixtures/qa_automation_2026_11_23.json').read_text(encoding='utf-8'))
        entry = fixture['manufacturer']['entry']
        if all_metrics:
            # Synthetic competing vendor cells around the pinned real sheet.
            fixture['listings'][0]['vendor_meta']['detail_specs'].update(
                {'ספיקת אוויר': '48.8 CFM', 'רעש': '28.5 dB', 'לחץ סטטי': '1.2 mmH2O'})
        if boxed:
            box = copy.deepcopy(fixture['listings'][1])
            box['vendor_sku'] = 'fixture-245K-Box'
            box['title_raw'] = 'Intel Core Ultra 5 245K / 1851 Box'
            fixture['listings'][1]['vendor_meta']['tags'] = {'Family': 'Intel Core Ultra 5'}
            box['vendor_meta']['tags'] = {'Family': 'Intel Core Ultra 5'}
            if not suspect_package:
                box['price_ils'] += 100
            fixture['listings'].append(box)
        entry['specs']['rpm_max'] = rpm
        index = {('be quiet!', 'k:BL122'): entry}
        if method == 'name':
            from scraper.mfr.common import strict_name
            index = {('be quiet!', 'n:' + strict_name(fixture['listings'][0]['title_raw'], 'be quiet!')): entry}
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(patch.dict(resolution.RULE_MODES, {'manufacturer_fan_performance': 'enabled'}))
            path = Path(directory)
            manual = path / 'manual.json'
            manual.write_text('{"products": [], "blocked_pairs": []}', encoding='utf-8')
            stack.enter_context(patch.object(normalize, 'MANUAL_PATH', manual))
            stack.enter_context(patch.object(normalize, 'OUTPUT_PATH', path / 'catalog.json'))
            stack.enter_context(patch.object(normalize, 'VENDOR_SPIDER_NAMES', ['tms']))
            stack.enter_context(patch.object(normalize, 'find_latest_snapshot', return_value=(path / 'tms_test.jsonl', '2026-11-23')))
            stack.enter_context(patch.object(normalize, 'load_listings', return_value=copy.deepcopy(fixture['listings'])))
            stack.enter_context(patch.object(normalize, '_attach_eilat', return_value=([], {})))
            stack.enter_context(patch.object(normalize, '_merge_detail_specs', side_effect=lambda rows: rows))
            stack.enter_context(patch.object(build.reference, 'match_reference_row', return_value=None))
            stack.enter_context(patch.object(build.reference, 'overrides_for', return_value=override or {}))
            stack.enter_context(patch.object(store, '_index', return_value=index))
            if method == 'name':
                stack.enter_context(patch.object(store, 'facts_for', side_effect=lambda category, brand, numbers, name:
                    store.facts_from(index, category, brand, numbers, fixture['listings'][0]['title_raw'],
                                     tier=TIER_MANUFACTURER, source='manufacturer')))
            for extra in (build.icecat_store, build.extract_store, build.xref_store):
                stack.enter_context(patch.object(extra, 'facts_for', return_value={}))
            stack.enter_context(patch.object(normalize, 'suggest_fuzzy_matches', return_value=[]))
            if uncertain:
                stack.enter_context(patch.object(build, '_identity_uncertain', return_value=True))
            with redirect_stdout(io.StringIO()):
                catalog, queue, report = normalize.build_catalog(datetime(2026, 11, 23, 12, tzinfo=timezone.utc))
            self.assertEqual(len(catalog['products']), 4 if boxed else 3)
            for product in catalog['products']:
                if product['category'] == 'cpu':
                    self.assertIsNone(product['specs']['max_memory_gb'])
            if boxed:
                packages = {p['specs']['packaging'] for p in catalog['products']
                            if p.get('specs', {}).get('model') == 'Core Ultra 5 245K'}
                self.assertEqual(packages, {'boxed', 'tray'})
                pair_alerts = [row for row in queue if row.get('kind') == 'packaging_conflict'
                               and len(row.get('offers', [])) == 2]
                self.assertEqual(len(pair_alerts), 1)
                self.assertEqual(bool(pair_alerts[0].get('auto_resolved')), not suspect_package)
            for raw, current in zip(sorted(fixture['listings'], key=lambda x: x['vendor_sku']),
                                    sorted(catalog['listings'], key=lambda x: x['vendor_sku'])):
                for field in ('vendor_sku', 'price_ils', 'in_stock', 'url', 'title_raw', 'scraped_at'):
                    self.assertEqual(current[field], raw[field])
            fan = next(p for p in catalog['products'] if p['category'] == 'case_fan')
            case = next(c for c in qa_cases(report, limit=None) if c.get('field') == 'rpm_max')
            return fan, case, report

    def test_native_exact_manufacturer_answer_resolves_without_manual_entries(self):
        fan, case, _ = self.replay()
        self.assertEqual(fan['specs']['rpm_max'], 1600)
        self.assertEqual({key: case['resolution'][key] for key in ('state', 'reason', 'rule')},
                         {'state': 'auto_resolved', 'reason': 'exact_manufacturer_spec',
                          'rule': 'manufacturer_fan_performance'})
        self.assertRegex(case['resolution']['evidence_ref'], r'^[0-9a-f]{64}$')

    def test_name_fallback_cannot_authorize_automatic_resolution(self):
        _, case, _ = self.replay(method='name')
        self.assertFalse(case.get('auto_resolved'))

    def test_identity_uncertainty_prevents_automatic_resolution(self):
        _, case, _ = self.replay(uncertain=True)
        self.assertFalse(case.get('auto_resolved'))

    def test_changed_evidence_reopens_the_case(self):
        _, case, _ = self.replay(rpm=2100)
        # Stronger conflicting source must reopen even an otherwise qualified sheet.
        report = CoverageReport()
        report.add_product(product_id='p', category='case_fan', specs={'rpm_max': 2100},
            sources={'rpm_max': 'manufacturer'}, invalid=[], issues=[], reference={}, conflicts=[
                {'field': 'rpm_max', 'kept': {'value': 2100, 'tier': 'manufacturer'},
                 'dropped': {'value': 1600, 'tier': 'reference'}}])
        self.assertFalse(qa_cases(report.to_dict())[0].get('auto_resolved'))

    def test_human_override_remains_authoritative(self):
        fan, case, _ = self.replay(override={'rpm_max': [Fact(1650, TIER_OVERRIDE, 'override:cited') ]})
        self.assertEqual(fan['specs']['rpm_max'], 1650)
        self.assertTrue(case.get('fixed'))
        self.assertFalse(case.get('auto_resolved'))

    def test_box_tray_and_full_suffix_remain_separate_in_the_real_pipeline(self):
        self.replay(boxed=True)

    def test_same_price_and_tags_keep_opposing_package_labels_in_qa(self):
        self.replay(boxed=True, suspect_package=True)

    def test_every_enabled_fan_metric_has_a_native_pipeline_proof(self):
        fan, _, report = self.replay(all_metrics=True)
        cases = {c['field']: c for c in qa_cases(report, limit=None) if c.get('field') in resolution.FAN_FIELDS}
        self.assertEqual(set(cases), set(resolution.FAN_FIELDS))
        for field, value in {'rpm_max': 1600, 'airflow_cfm': 51.5, 'noise_db': 25.5,
                             'static_pressure_mmh2o': 1.34}.items():
            self.assertEqual(fan['specs'][field], value)
            self.assertTrue(cases[field].get('auto_resolved'), field)


class ResolutionTests(unittest.TestCase):
    def conflict(self):
        fixture = json.loads((ROOT / 'scripts/fixtures/qa_automation_2026_11_23.json').read_text(encoding='utf-8'))
        entry = fixture['manufacturer']['entry']
        facts = store.facts_from({('be quiet!', 'k:BL122'): entry}, 'case_fan', 'be quiet!', ['BL122'], '',
                                 tier=TIER_MANUFACTURER, source='manufacturer')
        facts['rpm_max'].append(Fact(1700, 1, 'vendor:tms'))
        return merge_facts('case_fan', facts).conflicts_as_dicts()[0]

    def cases(self, conflicts=None, *, actual: int | None = 1600, issues=None, invalid=None, mode='enabled'):
        report = CoverageReport()
        with patch.dict(resolution.RULE_MODES, {'manufacturer_fan_performance': mode}):
            report.add_product(product_id='p', category='case_fan', specs={'rpm_max': actual},
                sources={'rpm_max': 'manufacturer'}, conflicts=conflicts or [self.conflict()],
                invalid=invalid or [], issues=issues or [], reference={})
        return qa_cases(report.to_dict(), limit=None)

    def test_off_shadow_enabled_are_distinct(self):
        self.assertNotIn('resolution', self.cases(mode='off')[0])
        self.assertEqual(self.cases(mode='shadow')[0]['resolution']['state'], 'shadow')
        self.assertFalse(self.cases(mode='shadow')[0].get('auto_resolved'))
        self.assertTrue(self.cases()[0]['auto_resolved'])

    def test_any_equally_qualified_contradiction_blocks_every_claim_for_the_field(self):
        for rank in (-1, 0, 0.5, None, float('nan')):
            competing = copy.deepcopy(self.conflict())
            competing['dropped'].update(value=1800, rank=rank)
            cases = self.cases([self.conflict(), competing])
            self.assertTrue(all(not c.get('auto_resolved') for c in cases))

    def test_missing_or_different_proof_does_not_resolve(self):
        for key, value in (('match_method', 'name'), ('complete', None), ('meaning', 'pump_rpm'),
                           ('unit', 'GHz'), ('origin', None), ('source_url', None),
                           ('fingerprint', None), ('matched_key', 'OTHER')):
            conflict = self.conflict()
            conflict['kept']['evidence'][key] = value
            self.assertFalse(self.cases([conflict])[0].get('auto_resolved'), key)

    def test_malformed_legacy_proof_stays_open_instead_of_crashing(self):
        for proof in (None, [], 'proof', 42):
            conflict = self.conflict()
            conflict['kept']['evidence'] = proof
            self.assertFalse(self.cases([conflict])[0].get('auto_resolved'))
        conflict = self.conflict()
        conflict['kept']['evidence']['sku_keys'] = 'BL122'
        self.assertFalse(self.cases([conflict])[0].get('auto_resolved'))
        conflict = self.conflict()
        conflict['kept']['evidence']['fingerprint'] = int('1' * 64)
        self.assertFalse(self.cases([conflict])[0].get('auto_resolved'))

    def test_unknown_changed_and_invalid_final_answers_reopen_even_with_old_flags(self):
        conflict = self.conflict()
        conflict.update(auto_resolved=True, resolution={'state': 'auto_resolved'})
        for actual in (None, 1580, 1700):
            self.assertFalse(self.cases([conflict], actual=actual)[0].get('auto_resolved'))
        self.assertFalse(self.cases(issues=[{'field': 'rpm_max'}])[0].get('auto_resolved'))
        self.assertFalse(self.cases(invalid=[{'field': 'rpm_max'}])[0].get('auto_resolved'))

    def test_resolved_history_does_not_consume_either_cap(self):
        conflict = self.conflict()
        with patch.dict(resolution.RULE_MODES, {'manufacturer_fan_performance': 'enabled'}):
            report = CoverageReport()
            report.add_product(product_id='a', category='case_fan', specs={'rpm_max': 1600},
                sources={'rpm_max': 'manufacturer'}, conflicts=[conflict], invalid=[], issues=[], reference={})
            report.add_product(product_id='z', category='case_fan', specs={'rpm_max': 1700},
                sources={'rpm_max': 'vendor'}, conflicts=[conflict], invalid=[], issues=[], reference={})
        cases = qa_cases(report.to_dict(), limit=1, per_category=1)
        self.assertEqual([c['product_id'] for c in cases], ['a', 'z'])

    def test_final_identity_flags_reopen_resolution(self):
        report = {'conflicts': [{'product_id': 'p', 'auto_resolved': True,
                                'resolution': {'state': 'auto_resolved'}}]}
        resolution.reopen_uncertain(report, [{'product_id': 'p', 'kind': 'variant_conflict'}])
        self.assertNotIn('auto_resolved', report['conflicts'][0])

    def test_dismissed_identity_flag_no_longer_vetoes_resolution(self):
        report = {'conflicts': [{'product_id': 'p', 'auto_resolved': True,
                                 'resolution': {'state': 'auto_resolved'}}]}
        resolution.reopen_uncertain(report, [{'product_id': 'p', 'kind': 'variant_conflict'}],
                                    dismissed={'variant_conflict|p|'})
        self.assertTrue(report['conflicts'][0]['auto_resolved'])

    def test_cross_product_twin_flag_reopens_every_implicated_product(self):
        from scraper.matching import find_cross_product_twin_cases
        products = [
            {'product_id': 'a', 'category': 'case_fan', 'offers': [
                {'vendor_id': 'tms', 'listing_key': 'tms:BL122', 'vendor_sku': 'BL122',
                 'mpn': 'BL122', 'title_raw': 'be quiet! Light Wings LX', 'price_ils': 195}]},
            {'product_id': 'b', 'category': 'case_fan', 'offers': [
                {'vendor_id': 'tms', 'listing_key': 'tms:BL122-PC', 'vendor_sku': 'BL122-PC',
                 'mpn': 'BL122-PC', 'title_raw': 'be quiet! Light Wings LX', 'price_ils': 185}]},
        ]
        identity_cases = find_cross_product_twin_cases(products)
        self.assertEqual(identity_cases[0]['product_ids'], ['a', 'b'])
        report = {'conflicts': [{'product_id': pid, 'auto_resolved': True,
                                 'resolution': {'state': 'auto_resolved'}}
                                for pid in ('a', 'b', 'unrelated')]}
        resolution.reopen_uncertain(report, identity_cases)
        self.assertTrue(all('auto_resolved' not in case and 'resolution' not in case
                            for case in report['conflicts'][:2]))
        self.assertTrue(report['conflicts'][2]['auto_resolved'])

    def test_exact_key_manufacturer_clearance_needs_no_shared_scope_label(self):
        proof = {"match_method": "exact_key", "matched_key": "CASE1", "sku_keys": ["CASE1"],
                 "meaning": "max_cooler_height_mm", "unit": "mm", "complete": True,
                 "source_url": "https://example.com/case-1", "fingerprint": "b" * 64}
        conflict = {"kept": {"value": 167, "tier": "manufacturer", "rank": 0.5,
                             "source": "manufacturer:fixture", "evidence": proof},
                    "dropped": {"value": 165, "tier": "vendor", "rank": 1,
                                "source": "vendor:detail", "listing_key": "tms:case"}}
        result = resolution.case_clearance_resolution(
            "case", "max_cooler_height_mm", 167, "manufacturer", [conflict])
        assert result is not None
        self.assertEqual(result["state"], "auto_resolved")
        self.assertIsNone(resolution.case_clearance_resolution(
            "case", "max_cooler_height_mm", 167, "manufacturer", [conflict], uncertain=True))
        wrong = copy.deepcopy(conflict)
        wrong["kept"]["evidence"]["match_method"] = "name"
        self.assertIsNone(resolution.case_clearance_resolution(
            "case", "max_cooler_height_mm", 167, "manufacturer", [wrong]))

    def memory_conflict(self, *, dropped=1.1):
        proof = {"match_method": "exact_key", "matched_key": "MEM1", "sku_keys": ["MEM1"],
                 "meaning": "voltage_v", "unit": None, "complete": True,
                 "origin": "manufacturer:fixture",
                 "source_url": "https://example.com/mem-1", "fingerprint": "c" * 64}
        return {"field": "voltage_v",
                "kept": {"value": 1.35, "tier": "manufacturer", "rank": 0.5,
                         "source": "manufacturer:fixture", "evidence": proof},
                "dropped": {"value": dropped, "tier": "vendor", "rank": 1,
                            "source": "vendor:detail", "listing_key": "tms:mem"}}

    def test_memory_profile_resolution_accepts_manufacturer_ddr5_voltage_over_jedec(self):
        conflict = self.memory_conflict()
        result = resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer", [conflict], memory_type="DDR5")
        assert result is not None
        self.assertEqual(result["state"], "auto_resolved")
        self.assertEqual(result["rule"], "manufacturer_memory_profile")
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer", [conflict],
            memory_type="DDR5", uncertain=True))

    def test_memory_profile_resolution_rejects_non_jedec_or_wrong_generation_dropped(self):
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer",
            [self.memory_conflict(dropped=1.2)], memory_type="DDR5"))
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer",
            [self.memory_conflict(dropped=1.1)], memory_type="DDR4"))
        good = resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer",
            [self.memory_conflict(dropped=1.2)], memory_type="DDR4")
        self.assertIsNotNone(good)

    def test_memory_profile_resolution_rejects_vendor_tier_and_missing_proof(self):
        wrong = self.memory_conflict()
        wrong["kept"]["tier"] = "vendor"
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer", [wrong], memory_type="DDR5"))
        wrong = self.memory_conflict()
        wrong["kept"]["evidence"].pop("fingerprint")
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "voltage_v", 1.35, "manufacturer", [wrong], memory_type="DDR5"))

    def test_memory_profile_resolution_rejects_when_one_of_several_conflicts_fails_proof(self):
        good = self.memory_conflict()
        for key, value in (("complete", False), ("match_method", "name"),
                           ("matched_key", "OTHER"), ("meaning", "speed_mhz"),
                           ("unit", "mV"), ("source_url", "http://example.com/mem-1"),
                           ("fingerprint", "not-a-fingerprint")):
            bad = self.memory_conflict()
            bad["kept"]["evidence"][key] = value
            self.assertIsNone(resolution.memory_profile_resolution(
                "memory", "voltage_v", 1.35, "manufacturer", [good, bad],
                memory_type="DDR5"), key)

    def test_memory_profile_resolution_fails_closed_without_generation_or_for_speed(self):
        conflict = self.memory_conflict()
        for memory_type in (None, "DDR3", "unknown"):
            self.assertIsNone(resolution.memory_profile_resolution(
                "memory", "voltage_v", 1.35, "manufacturer", [conflict],
                memory_type=memory_type), memory_type)
        speed = self.memory_conflict(dropped=4800)
        speed["kept"]["value"] = 6000
        speed["kept"]["evidence"]["meaning"] = "speed_mhz"
        speed["field"] = "speed_mhz"
        self.assertIsNone(resolution.memory_profile_resolution(
            "memory", "speed_mhz", 6000, "manufacturer", [speed], memory_type="DDR5"))

    def test_memory_profile_dispatch_auto_resolves_and_rejected_stays_open(self):
        def build(conflict):
            report = CoverageReport()
            report.add_product(product_id='p', category='memory',
                specs={'voltage_v': 1.35, 'memory_type': 'DDR5'},
                sources={'voltage_v': 'manufacturer'}, conflicts=[conflict],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict(), limit=None)[0]
        good = build(self.memory_conflict())
        self.assertTrue(good.get('auto_resolved'))
        self.assertEqual(good['resolution']['rule'], 'manufacturer_memory_profile')
        bad = build(self.memory_conflict(dropped=1.2))
        self.assertFalse(bad.get('auto_resolved'))

    def test_contradictory_memory_kit_does_not_turn_into_an_automatic_answer(self):
        from scraper.specs.resolvers.vendor_struct import parse_detail_specs
        facts = parse_detail_specs('memory', {'נפח': '96GB (2×24GB)'})
        for field in ('total_gb', 'module_count', 'module_size_gb'):
            self.assertNotIn(field, facts)

    def test_workbench_does_not_call_an_unapplied_current_pid_override_fixed(self):
        from scraper import qa_tool
        data = {
            qa_tool.CATALOG: {'products': [{'product_id': 'p', 'specs': {'rpm_max': 1700},
                                            'spec_sources': {'rpm_max': 'vendor'}}]},
            qa_tool.QA: {'cases': [{'kind': 'spec_conflict', 'product_id': 'p', 'field': 'rpm_max',
                                    'kept': 1700, 'dropped': 1600}]},
            qa_tool.OVERRIDES: {'products': {'p': {'rpm_max': 1600}}}}
        with patch.object(qa_tool, '_read', side_effect=lambda path, default: data.get(path, default)):
            self.assertEqual(qa_tool.build_cases()[0]['state'], 'open')

    def test_workbench_keeps_auto_and_human_dismissal_distinct(self):
        from scraper import qa_tool
        case = {'kind': 'spec_conflict', 'product_id': 'p', 'field': 'rpm_max',
                'kept': 1600, 'dropped': 1700, 'auto_resolved': True,
                'resolution': {'state': 'auto_resolved', 'reason': 'exact_manufacturer_spec'}}
        data = {qa_tool.CATALOG: {'products': [{'product_id': 'p'}]}, qa_tool.QA: {'cases': [case]}}
        with patch.object(qa_tool, '_read', side_effect=lambda path, default: data.get(path, default)):
            self.assertEqual(qa_tool.build_cases()[0]['state'], 'auto_resolved')
        data[qa_tool.DISMISSED] = {'spec_conflict|p|rpm_max': True}
        with patch.object(qa_tool, '_read', side_effect=lambda path, default: data.get(path, default)):
            self.assertEqual(qa_tool.build_cases()[0]['state'], 'dismissed')



class IdentityReviewTests(unittest.TestCase):
    def test_pinned_candidates_surface_without_regrouping_and_keep_prior_decisions(self):
        from scraper.identity_review import candidates

        path = ROOT / "data/matching/identity_review.json"
        probes = json.loads(path.read_text(encoding="utf-8"))["reviews"]
        rows = []
        for watch in probes:
            for i, evidence in enumerate(watch["listings"]):
                k = evidence["key"]
                pid = watch["id"] if watch["relation"] == "mixed_group" else f"{watch['id']}-{i}"
                rows.append({"listing_key": k, "vendor_id": k.split(":")[0], "mpn": evidence.get("mpn"),
                             "title_raw": evidence["title_has"], "category_normalized": watch["category"],
                             "product_id": pid})
        left, right = [r["listing_key"] for r in rows[:2]]
        with tempfile.TemporaryDirectory() as tmp:
            manual = Path(tmp) / "manual.json"
            manual.write_text(json.dumps({"products": [{"product_id": "curated", "listing_keys": [left]}],
                                          "blocked_pairs": [[left, right]]}), encoding="utf-8")
            original = copy.deepcopy(rows)
            cases = candidates(rows, manual, probes)
        self.assertEqual(rows, original)
        self.assertEqual({c["review_id"] for c in cases}, {w["id"] for w in probes})
        mixed = next(c for c in cases if c["review_id"] == "xf7-x-j20")
        self.assertEqual(mixed["blocked_pairs"], [[left, right]])
        self.assertEqual(mixed["offers"][0]["curated_product"], "curated")
        for case in cases:
            report = {"conflicts": [{"product_id": pid, "auto_resolved": True}
                                    for pid in case["product_ids"]]}
            resolution.reopen_uncertain(report, [case])
            self.assertTrue(all("auto_resolved" not in row for row in report["conflicts"]))

    def test_shared_number_cannot_merge_or_recommend_opposite_physical_axes(self):
        from scraper.identity_review import candidates

        for category, brand, titles in (("gpu", "ASUS", ("ASUS PRIME RX 9070 OC", "ASUS PRIME RX 9070 XT OC")),
                                        ("cpu", "Intel", ("Intel Core Ultra 5 245K Box", "Intel Core Ultra 5 245K Tray")),
                                        ("case", "ASUS", ("ASUS ProArt PA602 Tempered Glass", "ASUS ProArt PA602 Metal Panel"))):
            rows = [{"listing_key": f"{vendor}:a", "vendor_id": vendor, "mpn": "MAKER-123456",
                     "product_id": vendor, "brand": brand, "model_code": "same",
                     "category_normalized": category, "title_raw": title}
                    for vendor, title in zip(("tms", "ivory"), titles)]
            self.assertEqual(candidates(rows, None, []), [], (category, titles))


class QaTrendTests(unittest.TestCase):
    def test_alias_recurrence_expiry_unknown_and_audited_error_rates(self):
        from scraper.qa_metrics import add_metrics

        def product(pid, slots, clearance):
            return {"product_id": pid, "category": "case",
                    "specs": {"expansion_slots": slots, "max_cooler_height_mm": clearance}}
        def disagree(pid, field, **extra):
            return {"kind": "spec_conflict", "product_id": pid, "category": "case",
                    "field": field, **extra}
        previous = {"generated_at": "past", "qa_open_product_fields": [
            ["retired", "expansion_slots"], ["expired", "expansion_slots"]],
            "products": [product("retired", "7", 167), product("new", "7", 167)]}
        catalog = {"pid_aliases": {"retired": "current"}, "listings": [
            {"listing_key": "tms:a", "mpn": "CASE-A", "product_id": "current"}],
            "products": [product("current", "7", 166), product("new", None, 167)]}
        qa = {"cases": [disagree("current", "expansion_slots"), disagree("new", "expansion_slots"),
                        disagree("current", "max_cooler_height_mm", auto_resolved=True)],
              "summary": {}, "reviews": {"scoped": []}}
        spec_report = {"categories": {"case": {"fields": {
            "expansion_slots": {"filled": 1, "null": 1}, "max_cooler_height_mm": {"filled": 2}}}}}
        audits = {"version": 1, "specs": [{"listing_key": "tms:a", "printed_mpn": "CASE-A",
                  "source": "https://manufacturer.example", "expected": {"max_cooler_height_mm": 167}}]}
        add_metrics(qa, catalog, previous, spec_report, audits=audits)
        by_field = {f["field"]: f for f in qa["summary"]["trends"]["families"]}
        self.assertEqual(by_field["expansion_slots"]["counts"],
                         {"open": 2, "new": 1, "recurring": 1, "reopened": 0, "newly_unknown": 1})
        self.assertEqual(by_field["expansion_slots"]["per_1000"]["new"], 500)
        self.assertEqual(by_field["max_cooler_height_mm"]["audited"], 1)
        self.assertEqual(qa["summary"]["audit"]["false_closures"], 1)
        self.assertEqual(catalog["qa_open_product_fields"],
                         [("current", "expansion_slots"), ("new", "expansion_slots")])
        add_metrics(qa, catalog, {}, spec_report, audits={})
        self.assertIsNone(qa["summary"]["trends"]["families"][0]["counts"]["new"])
        self.assertIsNone(qa["summary"]["confirmed_wrong_shipped"])


class PhysicalEvidenceTests(unittest.TestCase):
    def test_cooler_measurement_beats_a_cut_estimate_without_closing_a_real_conflict(self):
        from scraper.specs.resolvers.vendor_struct import parse_detail_specs

        facts = parse_detail_specs("cooler_air", {"גובה": "157 mm"})
        facts["height_mm"] += [
            Fact(160, TIER_VENDOR, "ivory:cut-label"),
            Fact(160, TIER_VENDOR, "matching:computed",
                 evidence={"inputs": [{"source": "ivory:cut-label"}]}),
            Fact(159, TIER_VENDOR, "vendor:detail", confidence=0.7),
        ]
        result = merge_facts("cooler_air", facts)
        self.assertEqual(result.specs["height_mm"], 157)
        self.assertIn(159, [c.dropped.value for c in result.conflicts])
        case = parse_detail_specs("case", {"גובה קירור מקסימלי": "167 mm"})
        self.assertEqual(case["max_cooler_height_mm"][0].value, 167)
        self.assertNotIn("height_mm", case)

    def test_connector_shape_and_included_fans_do_not_invent_counts(self):
        from scraper.specs.resolvers.vendor_struct import _emit_connector_count, _emit_fan_mount_cell

        for text in ("4+4-pin", "24-pin", "12VHPWR", "12 VHPWR", "6+2-pin"):
            facts = {}
            _emit_connector_count(facts, "psu", "eps8_connectors", text, "vendor:detail")
            self.assertFalse(facts, text)
        _emit_connector_count(facts, "psu", "eps8_connectors", "2 × 4+4-pin", "vendor:detail")
        self.assertEqual(facts["eps8_connectors"][0].value, 2)
        self.assertEqual(facts["eps8_connectors"][0].evidence["raw"], "2 × 4+4-pin")
        _emit_fan_mount_cell(facts, "case", "fan_front", "1 x 120 mm pre-installed", "vendor:detail")
        self.assertNotIn("fan_front", facts)
        _emit_fan_mount_cell(facts, "case", "fan_front", "Support 3 x 120 mm", "vendor:detail")
        self.assertEqual(facts["fan_front"][0].value, "3 x 120 mm")

    def test_lighting_presence_and_efficiency_keep_their_actual_metrics(self):
        facts = parse_detail_specs("case_fan", {"led": "Yes"})
        self.assertEqual(merge_facts("case_fan", facts).specs["led"], "Yes")
        self.assertFalse(_wording_only("efficiency", "80+ Gold", "80+ Platinum"))
        self.assertFalse(_wording_only("led", "RGB", "ARGB"))

    def test_external_drive_and_heatsink_do_not_infer_an_internal_form_factor(self):
        from scraper.specs.derive import _infer_storage

        for specs, title in (({"interface": "M.2 PCIe | USB 3.2"}, "External portable SSD"),
                             ({"interface": "M.2 PCIe"}, "M.2 NVMe heatsink")):
            _infer_storage(specs, {}, {"title": title})
            self.assertNotEqual(specs.get("form_factor"), "M.2")
        external = {"interface": "M.2 PCIe | USB 3.2", "form_factor": "External"}
        self.assertFalse(schema.applies("storage", "pcie_gen", external))
        self.assertTrue(schema.applies("storage", "pcie_gen", {}))
        report = CoverageReport()
        report.add_product(product_id="external", category="storage", specs=external, sources={},
                           conflicts=[], invalid=[], reference={}, issues=[])
        self.assertEqual(report.to_dict()["categories"]["storage"]["fields"]["pcie_gen"]["inapplicable"], 1)


class MetricEvidenceTests(unittest.TestCase):
    def test_225_and_245_split_threads_replace_the_bad_vendor_candidate(self):
        from scraper.specs.validate import cross_check

        for efficient in (4, 8):
            total = 6 + efficient
            raw = f"Performance 6 | Efficient {efficient}"
            facts = parse_detail_specs("cpu", {"Threads #": raw})
            fact = facts["thread_count"][0]
            self.assertEqual(fact.value, total)
            assert fact.evidence is not None
            self.assertEqual(fact.evidence["raw"], raw)
            self.assertEqual(fact.evidence["components"], {"performance_core": 6, "efficient_core": efficient})
            bad = {"thread_count": 6, "core_count": total}
            issues = cross_check("cpu", bad, {"thread_count": "vendor", "core_count": "vendor"})
            self.assertEqual(next(i for i in issues if i["field"] == "thread_count")["dropped"], 6)
            fixed = {"thread_count": total, "core_count": total}
            self.assertFalse(cross_check("cpu", fixed, {"thread_count": "vendor", "core_count": "vendor"}))
        self.assertNotIn("thread_count", parse_detail_specs("cpu", {"Threads #": "Performance 6"}))

    def test_cpu_clock_limits_keep_core_labels_and_override_precedence(self):
        from scraper.specs.measurements import hybrid_clocks
        from scraper.site_data import _trim_product

        hybrid = hybrid_clocks("Performance: 2.1GHz - 4.9GHz Efficient: 1.6GHz - 3.6GHz")
        self.assertEqual(hybrid, {"performance_core_base": 2.1, "performance_core_turbo": 4.9,
                                  "efficient_core_base": 1.6, "efficient_core_turbo": 3.6})
        raw = ("Max Turbo Frequency 5.20 GHz Performance-core Base 3.2 GHz "
               "Performance-core Max Turbo Frequency 5.10 GHz Efficient-core Max Turbo Frequency 4.30 GHz")
        facts = parse_detail_specs("cpu", {"מהירות מעבד": raw})
        base = facts["base_clock_ghz"][0].evidence
        boost = facts["boost_clock_ghz"][0].evidence
        assert base is not None and boost is not None
        self.assertEqual(base["metric"], "performance_core_base")
        self.assertEqual(boost["metric"], "overall_turbo")
        self.assertEqual(facts["boost_clock_ghz"][0].value, 5.2)
        self.assertNotIn("base_clock_ghz", parse_detail_specs(
            "cpu", {"מהירות מעבד": "Efficient-core Base Frequency 2.4 GHz"}))
        listing = {"listing_key": "cpu:fixture", "product_id": "fixture", "vendor_id": "fixture",
                   "category_normalized": "cpu", "vendor_meta": {"detail_specs": {"מהירות מעבד": raw}}}
        product = {"category": "cpu", "product_id": "fixture", "offers": [listing]}
        override = {"boost_clock_ghz": [Fact(5.3, TIER_OVERRIDE, "override:cited")]}
        with patch.object(build.reference, "match_reference_row", return_value=None), \
                patch.object(build.reference, "overrides_for", return_value=override):
            build.build_product_specs([product], [listing], verbose=False)
        self.assertEqual(product["specs"]["boost_clock_ghz"], 5.3)
        self.assertEqual(product["spec_sources"]["boost_clock_ghz"], "override")
        self.assertEqual(_trim_product(product)["specs"]["boost_clock_ghz"], 5.3)

    def test_memory_profiles_preserve_tested_values_without_using_spd_as_rating(self):
        facts = parse_detail_specs("memory", {
            "Capacity": "2×24 GB", "Speed": "SPD 4800 MT/s | Tested XMP 6000 MT/s",
            "Voltage": "JEDEC 1.1V | XMP 1.35V", "ECC": "unknown"})
        product = merge_facts("memory", facts).specs
        self.assertEqual((product["module_count"], product["module_size_gb"], product["total_gb"]),
                         (2, 24, 48))
        self.assertEqual((product["speed_mhz"], product["voltage_v"]), (6000, 1.35))
        self.assertIsNone(product["ecc"])
        evidence = facts["voltage_v"][0].evidence
        assert evidence is not None
        self.assertEqual(evidence["components"],
                         {"jedec": ["1.1"], "xmp": ["1.35"]})
        for row, rated in (("1.4V (DDR5-6400 CL32 XMP/EXPO); 1.1V JEDEC DDR5-4800 CL40", 1.4),
                           ("1.35 XMP", 1.35)):
            facts = parse_detail_specs("memory", {"מתח זיכרון": row})
            self.assertEqual(facts["voltage_v"][0].value, rated)
        self.assertNotIn("speed_mhz", parse_detail_specs("memory", {"SPD Speed": "4800 MT/s"}))
        self.assertNotIn("speed_mhz", parse_detail_specs("memory", {"Speed": "XMP 6000 MHz | EXPO 5600 MHz"}))

    def test_default_memory_speed_is_not_a_claim_about_max_speed(self):
        defaults = {"מהירות זיכרון (Default)": "4800"}
        self.assertNotIn("speed_mhz", parse_detail_specs("memory", defaults))
        facts = parse_detail_specs("memory", defaults | {"מהירות זיכרון (Max)": "6000"})
        self.assertEqual([fact.value for fact in facts["speed_mhz"]], [6000])
        self.assertFalse(merge_facts("memory", facts).conflicts)


class PortEvidenceTests(unittest.TestCase):
    def test_board_storage_refuses_unrelated_rear_network_and_display_claims(self):
        storage = Fact(["M.2 PCIe", "SATA3"], TIER_TITLE, "title:listing")
        for value in (["HDMI"], ["USB 3.2"], ["Wi-Fi 7", "Bluetooth 5.4"],
                      ["HDMI", "PCIe 5.0 x16"]):
            with self.subTest(value=value):
                result = merge_facts("motherboard", {"storage_interface": [
                    Fact(value, TIER_VENDOR, "vendor:detail"), storage]})
                self.assertEqual(result.specs["storage_interface"], storage.value)
                self.assertEqual(result.invalid[0].value, value)
        detail = ["M.2 PCIe 4.0 x4", "SATA3", "USB-C"]
        result = merge_facts("motherboard", {"storage_interface": [
            Fact(detail, TIER_VENDOR, "vendor:detail"), storage]})
        self.assertEqual(result.specs["storage_interface"], detail)

    def test_video_outputs_keep_explicit_counts_and_roles(self):
        raw = "2x Display Port, HDMI 2.1, 2x USB Type-C, 1x USB Type-C (DP Alt Mode)"
        facts = parse_detail_specs("motherboard", {"חיבורי תצוגה": raw})
        video = facts["onboard_video"][0]
        self.assertEqual(video.value, "2 x DisplayPort | HDMI 2.1 | 1 x USB Type-C (DisplayPort Alt Mode)")
        assert video.evidence is not None
        self.assertEqual(video.evidence["raw"], raw)
        for a, b in (("2 x HDMI | DisplayPort", "DisplayPort | HDMI"),
                     ("2 x HDMI | DisplayPort", "HDMI | HDMI | DisplayPort"),
                     ("USB Type-C | HDMI", "USB Type-C (DisplayPort Alt Mode) | HDMI"),
                     ("Front HDMI | Rear HDMI", "HDMI | HDMI"),
                     ("HDMI 2.1 | DisplayPort", "HDMI 2.0 | DisplayPort")):
            self.assertFalse(_wording_only("onboard_video", a, b))
        self.assertTrue(_wording_only("expansion_slots",
                                     "PCIe 4.0 x16, mode x4 | PCIe 5.0 x16 slot",
                                     "PCIe 5.0 x16 slot | PCIe 4.0 x16, mode x4"))
        self.assertFalse(_wording_only("expansion_slots", "PCIe 4.0 x16, mode x4",
                                      "PCIe 4.0 x16"))

    def test_egpu_keeps_host_and_internal_roles(self):
        from scraper.specs.ports import gpu_bus

        self.assertEqual(gpu_bus("Thunderbolt 4, PCIe 4.0 x16, HDMI 2.1"),
                         "Host Thunderbolt 4 | Internal PCIe 4.0 x16")
        self.assertEqual(gpu_bus("Internal PCI Express 4.0 x16, DisplayPort"),
                         "PCI Express 4.0 x16")
        self.assertIsNone(gpu_bus("HDMI 2.1 and DisplayPort 1.4"))


class SourceScopeTests(unittest.TestCase):
    def test_haf_shared_scope_ships_clearance_with_exact_proof_and_keeps_colour_own(self):
        from scraper.site_data import _trim_product

        for pn, color in (("H500-KGNN-S00", "Black"), ("H500-WGNN-S00", "White")):
            with self.subTest(pn=pn):
                resolved = store.facts_for("case", "Cooler Master", [pn], "HAF 500")
                self.assertNotIn("color", resolved)
                claim = resolved["max_gpu_length_mm"][0]
                self.assertEqual(claim.value, 410)
                assert claim.evidence is not None
                self.assertEqual(claim.evidence["match_method"], "exact_key")
                self.assertEqual(claim.evidence["scope"], "shared_variants")
                self.assertEqual(claim.evidence["unit"], "mm")
                self.assertFalse(store.facts_for("case", "Cooler Master", [], "HAF 500"))
                listing = {"listing_key": "test:" + pn, "product_id": pn, "vendor_id": "test",
                           "url": "https://example.com/case", "category_normalized": "case",
                           "title_raw": f"Cooler Master HAF 500 {color} {pn}", "brand": "Cooler Master",
                           "mpn": pn, "vendor_meta": {"detail_specs": {"color": color,
                                                                     "max gpu length mm": 400}}}
                product = {"category": "case", "brand": "Cooler Master", "product_id": pn,
                           "offers": [listing], "attributes": {"brand": "Cooler Master",
                                                              "max_gpu_length_mm": 400}}
                with patch.object(build.reference, "match_reference_row", return_value=None), \
                        patch.object(build.reference, "overrides_for", return_value={}):
                    report = build.build_product_specs([product], [listing], verbose=False)
                self.assertEqual(product["specs"]["max_gpu_length_mm"], 410)
                self.assertEqual(product["specs"]["color"], color)
                self.assertEqual(_trim_product(product)["specs"]["max_gpu_length_mm"], 410)
                self.assertEqual(report["selected_evidence"][pn]["max_gpu_length_mm"]["evidence"],
                                 claim.evidence)
                odds = [c for c in report["conflicts"] if c["field"] == "max_gpu_length_mm"]
                projection = next(c["dropped"] for c in odds if c["dropped"]["source"] == "matching:computed")
                self.assertEqual(projection["evidence"]["inputs"][0]["listing_key"], listing["listing_key"])
                with patch.dict(resolution.RULE_MODES, {"manufacturer_case_clearance": "enabled"}):
                    result = resolution.case_clearance_resolution("case", "max_gpu_length_mm",
                                                                  410, "manufacturer", odds)
                    assert result is not None
                    self.assertEqual(result["state"], "auto_resolved")
                    wrong = copy.deepcopy(odds)
                    wrong[0]["kept"]["evidence"].pop("label")
                    self.assertIsNone(resolution.case_clearance_resolution("case", "max_gpu_length_mm",
                                                                         410, "manufacturer", wrong))
                    self.assertIsNone(resolution.case_clearance_resolution("case", "max_gpu_length_mm",
                                                                         410, "manufacturer", odds,
                                                                         uncertain=True))

    def test_shared_supplier_only_counts_once_for_title_witnesses(self):
        from scraper.specs.witness import apply_title_witness

        title = "Vendor catalog example motherboard series model DDR5"
        listings = [({"vendor_id": vendor, "title_raw": title,
                      "vendor_meta": {"supplier_statement_id": "supplier-a-row"}}, {})
                    for vendor in ("a", "b")]
        for metadata in (True, False):
            if not metadata:
                for listing, _ in listings:
                    listing.pop("vendor_meta", None)
            specs, sources = {"memory_type": "DDR4"}, {"memory_type": "vendor"}
            cases, _ = apply_title_witness("motherboard", specs, sources, listings, {})
            self.assertEqual(specs["memory_type"], "DDR4")
            self.assertIn("vendor:a/vendor:b", cases[0]["detail"])
        listings[1][0]["title_raw"] = "A different independently described board with DDR5"
        specs, sources = {"memory_type": "DDR4"}, {"memory_type": "vendor"}
        apply_title_witness("motherboard", specs, sources, listings, {})
        self.assertEqual(specs["memory_type"], "DDR5")


class QaPreventionTests(unittest.TestCase):
    def test_catalog_compares_storage_bios_and_gpu_metrics_in_their_own_roles(self):
        comparisons = (
            ("storage", "interface", "M.2 PCIe 4.0 x4", "NVMe", "compatible_storage"),
            ("storage", "interface", "PCI Express Gen3: Single port x4 lanes", "PCIe 3.0 x4", "compatible_storage"),
            ("storage", "interface", "M.2 PCIe 5.0 x2", "PCIe 4.0", None),
            ("storage", "interface", "M.2 PCIe 5.0 x2", "PCIe 4.0 x4 / PCIe 5.0 x2 NVMe 2.0",
             "compatible_storage"),
            ("storage", "interface", "M.2 PCIe 5.0 x2", "PCIe 4.0 x4 / PCIe 3.0 x4", None),
            ("storage", "interface", "M.2 PCIe 3.0 x4", "PCIe 4.0 x4 / PCIe 5.0 x2", None),
            ("storage", "interface", "M.2 NVMe", "M.2 SATA", None),
            ("storage", "interface", "PCIe 4.0 x4", "PCIe 4.0 x2", None),
            ("storage", "interface", "NVMe 1.4", "NVMe 2.0", None),
            ("storage", "form_factor", "M.2-2280", "M.2", "compatible_storage"),
            ("storage", "form_factor", '"3.5', '3.5"', "compatible_storage"),
            ("storage", "form_factor", "M.2-2280", "M.2 22110", None),
            ("storage", "nand", "V-NAND TLC", "3D NAND", "compatible_nand"),
            ("storage", "nand", "MLC", "3D NAND", "compatible_nand"),
            ("storage", "nand", "V-NAND TLC", "V-NAND MLC", None),
            ("storage", "capacity_gb", 1000, 1024, "compatible_capacity"),
            ("storage", "capacity_gb", 480, 512, "compatible_capacity"),
            ("storage", "capacity_gb", 400, 512, None),
            ("motherboard", "bios", "256 Mb Flash ROM, UEFI AMI BIOS", "UEFI AMI", "compatible_bios"),
            ("motherboard", "bios", "256 Mb Flash ROM, UEFI AMI BIOS", "128 Mb Flash ROM, UEFI AMI BIOS", None),
            ("cpu", "integrated_graphics", "Radeon 740M", "AMD Radeon Graphics", "compatible_graphics"),
            ("cpu", "integrated_graphics", "Radeon 740M", "Radeon 760M", None),
            ("cpu", "integrated_graphics", "Radeon", "Ryzen 7000 Graphics", "compatible_graphics"),
            ("cpu", "integrated_graphics", "Radeon Vega 8", "Radeon RX Vega 8", "compatible_graphics"),
            ("cpu", "integrated_graphics", "Radeon Vega 8", "Radeon™ Vega 8 Graphics", "compatible_graphics"),
            ("cpu", "integrated_graphics", "No", "Intel Graphics", None),
            ("case", "manufacturer", "Lancool", "Lian Li", "compatible_manufacturer"),
            ("storage", "manufacturer", "Western Digital WD", "Western Digital", "compatible_manufacturer"),
            ("accessories", "manufacturer", "Ivory Gaming", "Ivory", "compatible_manufacturer"),
            ("motherboard", "cpu_support", "AMD Ryzen™ 9", "AMD Ryzen 3 / Ryzen 5 / Ryzen 7 / Ryzen 9", "compatible_cpu_support"),
            ("motherboard", "cpu_support", "Socket AM5", "AMD Ryzen 3 / Ryzen 5", None),
            ("case", "type", "Mini Tower", "ATX", "compatible_case_roles"),
            ("case", "type", "Mini Tower", "Full Tower", None),
            ("motherboard", "ethernet", "LAN 2.5 Gb/s", "Realtek 2.5Gb Ethernet", "compatible_ethernet"),
            ("motherboard", "ethernet", "Gigabit Ethernet", "Yes", "compatible_ethernet"),
            ("motherboard", "ethernet", "LAN 1 Gb/s", "REALTEK 8111M LAN (10/100/1000Mbit)", "compatible_ethernet"),
            ("motherboard", "ethernet", "LAN 2.5 Gb/s", "Realtek 1Gb Ethernet", None),
            ("motherboard", "ethernet", "1x Realtek 2.5GbE LAN (2.5 Gbps/1 Gbps/100 Mbps)", "LAN 2.5 Gb/s",
             "compatible_ethernet"),
            ("motherboard", "ethernet", "Realtek RTL8125D 2.5G Ethernet", "LAN 2.5 Gb/s",
             "compatible_ethernet"),
            ("motherboard", "ethernet", "Realtek 8111HN", "Realtek RTL8111H Gigabit LAN",
             "compatible_ethernet"),
            ("motherboard", "audio", "2 / 4 / 5.1 / 7.1", "3 port", "compatible_audio_scope"),
            ("motherboard", "audio", "3 port", "2 / 4 / 5.1 / 7.1", "compatible_audio_scope"),
            ("motherboard", "audio", "2 / 4 / 5.1 / 7.1", "Realtek HD Audio, 3 × 3.5 mm",
             "compatible_audio_scope"),
            ("motherboard", "audio", "Realtek HD Audio, 3 × 3.5 mm", "2 / 4 / 5.1 / 7.1",
             "compatible_audio_scope"),
            ("motherboard", "audio", "3 port", "6 port", None),
            ("motherboard", "audio", "5.1", "7.1", None),
            ("motherboard", "audio", "2 / 4 / 5.1 / 7.1 channels", "3 port", None),
            ("motherboard", "audio", "Realtek HD Audio, 3 × 3.5 mm", "3 port", None),
            ("motherboard", "audio", "2", "3 port", None),
            ("motherboard", "audio", "7.1", "3 port", None),
            ("motherboard", "audio", "4 / 2 / 5.1 / 7.1", "3 port", None),
            ("motherboard", "audio", "2 / 4 / 5.1 / 7.1", "0 port", None),
            ("motherboard", "audio", "2 / 4 / 5.1 / 7.1", "0 × 3.5 mm", None),
            ("case", "lighting", "ARGB | LCD", "ARGB", "compatible_lighting"),
            ("case", "type", "Mid-tower", "Mid Tower", "compatible_case_roles"),
            ("motherboard", "storage_interface", ["M.2 PCIe", "SATA3"], ["SATA3 and M.2 PCIe."],
             "compatible_storage"),
            ("motherboard", "storage_interface", ["4x SATA3", "2x M.2 PCIe 4.0/3.0"],
             ["SATA3", "M.2 PCIe"], "compatible_storage"),
            ("case", "fan_top", "3 x 120 mm", "3 x 120 mm, 2 x 140 mm", "compatible_filter"),
            ("case", "fan_front", "2 x 120 mm RGB", "2 x 120 mm", "compatible_filter"),
            ("case", "fan_side", "3 x 120 mm", "3 x 120 mm RGB", "compatible_fan_detail"),
            ("case", "fan_side", "3 x 120 mm RGB", "3 x 120 mm", "compatible_fan_detail"),
            ("case", "fan_bottom", "2 x 120 mm", "2 x 120 mm RGB", "compatible_fan_detail"),
            ("case", "fan_bottom", "2 x 120 mm RGB", "2 x 120 mm", "compatible_fan_detail"),
            ("case", "fan_rear", "120 mm", "120 mm RGB", "compatible_fan_detail"),
            ("case", "fan_rear", "120 mm RGB", "120 mm", "compatible_fan_detail"),
            ("case", "fan_rear", "1 x 120 mm", "120 mm", "compatible_fan_detail"),
            ("case", "fan_side", "120 mm", "1 x 120 mm", "compatible_fan_detail"),
            ("case", "fan_side", "120 mm", "2 x 120 mm", None),
            ("case", "fan_bottom", "1 x 120 mm", "2 x 120 mm", None),
            ("case", "fan_rear", "2 x 120 mm", "3 x 120 mm", None),
            ("case", "fan_rear", "120 mm", "140 mm", None),
            ("case", "fan_rear", "120 mm RGB", "120 mm ARGB", None),
            ("case", "fan_rear", "3 x 120 mm RGB", "3 x 120 mm ARGB", None),
            ("case", "fan_rear", "120 mm RGB", "120 mm PWM", None),
            ("case", "fan_rear", "120 mm RGB", "120 mm RGB fans", None),
            ("motherboard", "fan_rear", "120 mm", "120 mm RGB", None),
            ("case", "fan_side", "0 x 120 mm RGB", "0 x 120 mm", None),
            ("case", "fan_rear", "0 mm", "0 mm RGB", None),
            ("case", "fan_rear", "120 mm", "120 mm TBD", None),
            ("storage", "interface", "Serial ATA III", "SATA 6.0 Gb/s", "compatible_storage"),
            ("storage", "interface", "U.2", "NVMe", "compatible_storage"),
            ("storage", "interface", "SATA 6.0 Gb/s", "2.5in SATA III (6Gb/s)", "compatible_storage"),
            ("motherboard", "storage_interface", ["M.2 PCIe", "SATA3"], ["SATA III", "M.2"], "compatible_storage"),
            ("motherboard", "storage_interface", ["SATA 6Gb/s"], ["M.2 PCIe", "SATA3"], "compatible_storage"),
            ("motherboard", "storage_interface", ["SATA 6 Gbps"], ["SATA3", "M.2 PCIe", "M.2 SATA"],
             "compatible_storage"),
            ("motherboard", "storage_interface", ["4x SATA 6Gb/s"], ["M.2 PCIe", "SATA3"],
             "compatible_storage"),
            ("cooler_air", "sockets", ["LGA115X", "LGA1200", "LGA1700", "LGA1851", "AM5", "AM4"],
             ["AM4", "AM5", "LGA1700", "LGA1851"], "compatible_sockets"),
            ("cooler_air", "sockets", ["AM4"], ["LGA1700"], None),
            ("motherboard", "storage_interface", ["M.2 PCIe", "SATA3"], ["M.2 SATA", "SATA3"], None),
            ("cpu", "chipset_support", ["AMD X570"], ["AMD B550", "AMD B450", "AMD X570"],
             "compatible_chipset_support"),
            ("cpu", "chipset_support", ["Intel Z690", "Intel H610"],
             ["Intel Z690", "Intel H610", "Intel Z790"], "compatible_chipset_support"),
            ("cpu", "chipset_support", ["AMD X570"], ["AMD B650"], None),
            ("motherboard", "cpu_support", "Socket AM5",
             "AMD Ryzen 5 / Ryzen 7 / Ryzen 9000", "compatible_cpu_support"),
            ("gpu", "directx", "DirectX 12 API", "12 Ultimate", "compatible_directx"),
            ("gpu", "directx", "DirectX 11 API", "12 Ultimate", None),
            ("case_fan", "airflow_cfm", 49.9, 84.8, "compatible_airflow_units"),
            ("case_fan", "airflow_cfm", 41.5, 52.3, None),
            ("motherboard", "color", "Silver / Black", "Black", "compatible_color"),
            ("motherboard", "color", "Black / White", "Black / Silver", "compatible_color"),
            ("motherboard", "color", "Silver", "White", "compatible_color"),
            ("motherboard", "color", "Brown / Silver", "Black", None),
            ("motherboard", "color", "Black", "Gray", None),
            ("case", "color", "Black / White", "Black / Silver", None),
        )
        for category, field, kept, dropped, reason in comparisons:
            with self.subTest(field=field, kept=kept, dropped=dropped):
                merged = merge_facts(category, {field: [Fact(kept, TIER_VENDOR, "vendor:detail"),
                                                       Fact(dropped, TIER_VENDOR, "vendor:meta")]})
                report = CoverageReport()
                report.add_product(product_id="p", category=category, specs=merged.specs,
                                   sources=merged.sources, conflicts=merged.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={})
                self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), reason)

    def test_identifier_panels_and_estimated_height_filters_have_clear_scopes(self):
        comparisons = (
            ("gpu", "part_numbers", ["N507TEAGLEOC"], ["GV-N507TEAGLEOC"], {},
             "part_number_spelling"),
            ("gpu", "part_numbers", ["N507TEAGLEOC", "0-761345-12345-6"], ["N507TEAGLEOC"], {},
             "part_number_spelling"),
            ("gpu", "part_numbers", ["N507TEAGLEOC"], ["GV-N507TEAGLEOC"],
             {"part_numbers": ["N507TEAGLEOC", "GV-N507TEAGLEOC"]}, "part_number_spelling"),
            ("memory", "model", "Vengeance 2x24G 6000 CL30", "Vengeance",
             {"module_count": 2, "module_size_gb": 24, "total_gb": 48, "speed_mhz": 6000,
              "cas_latency": 30}, "model_repeats_kit_specs"),
            ("memory", "model", "Trident Z5 2x16GB 5600 CL40 XMP 3.0", "Trident Z5 RGB",
             {"module_count": 2, "module_size_gb": 16, "total_gb": 32, "speed_mhz": 5600,
              "cas_latency": 40, "lighting": "ARGB"}, "model_repeats_kit_specs"),
            ("memory", "model", "Trident Z5 2x16GB 5600 CL40 XMP 3.0", "Trident Z5 RGB",
             {"module_count": 2, "module_size_gb": 16, "total_gb": 32, "speed_mhz": 5600,
              "cas_latency": 40, "lighting": "No"}, None),
            ("case", "side_panel", "Windowed", "Tempered Glass", {}, "compatible_side_panel"),
            ("case", "side_panel", "Includes Screen", "Windowed", {}, "compatible_side_panel"),
            ("gpu", "interface", "PCI Express 5.0", "PCIe 5.0 x16",
             {"chipset": "GeForce RTX 5060", "memory_type": "GDDR7"}, "compatible_filter"),
            ("gpu", "model", "AMD Radeon RX 9060 XT", "PULSE AMD Radeon RX 9060 XT OC", {},
             "compatible_model"),
            ("gpu", "model", "DUAL-RTX5060-O8G-A",
             "Dual GeForce RTX 5060 8GB GDDR7 OC Edition Advanced (DUAL-RTX5060-O8G-A)",
             {"part_numbers": ["DUAL-RTX5060-O8G-A"]}, "compatible_model"),
            ("cpu", "model", "Ryzen 9 9900X", "AMD Ryzen™ 9 Processor", {}, "compatible_model"),
            ("cpu", "model", "Ryzen 7 9800X3D", "100-1000001084WOF",
             {"part_numbers": ["100-1000001084"]}, "part_number_label"),
            ("cpu", "generation", "14th Generation", "Gen 14", {}, "compatible_generation"),
            ("cpu", "generation", "Ultra Series 2", "Series 2", {}, "compatible_generation"),
            ("cpu", "generation", "Ultra Series 2", "Series 1", {}, None),
            ("case", "dimensions_mm", "242.1 × 520.9 × 490.9 mm", "W=242 H=521 D=491mm", {},
             "compatible_dimensions"),
            ("case", "dimensions_mm", "W=232 H=463 D=450mm", "W=232 H=443 D=450mm", {}, None),
            ("memory", "model", "3200 CL16 Vengence LPX", "Vengeance LPX",
             {"speed_mhz": 3200, "cas_latency": 16}, "model_repeats_kit_specs"),
            ("memory", "model", "2x32GB 6000 CL30 Dominator Titanium", "Dominat Titan RGB",
             {"module_count": 2, "module_size_gb": 32, "total_gb": 64,
              "speed_mhz": 6000, "cas_latency": 30, "lighting": "RGB"}, "model_repeats_kit_specs"),
            ("case", "type", "SFF", "Mini ITX Tower", {}, "compatible_case_roles"),
            ("case", "type", "SFF | HTPC", "Mini ITX Tower", {}, "compatible_case_roles"),
            ("case", "mb_form_factors", ["ATX", "Micro ATX", "Mini ITX"], ["Micro ATX", "ATX"], {},
             "compatible_case_roles"),
            ("case", "mb_form_factors", ["ATX"], ["Micro ATX", "Mini ITX"], {}, None),
            ("case_fan", "led", "ARGB", "RGB", {"manufacturer": "Corsair"}, "compatible_lighting"),
            ("case_fan", "led", "ARGB", "RGB", {"manufacturer": "Lian Li"}, "compatible_lighting"),
            ("case", "lighting", "RGB", "ARGB", {"manufacturer": "Gigabyte"}, "compatible_lighting"),
            ("case_fan", "led", "ARGB", "RGB", {"manufacturer": "Thermalright"}, None),
            ("motherboard", "expansion_slots", "PCIe 5.0 x16 slot | PCIe 4.0 x16, mode x4",
             "PCIe 5.0 x16 slot", {}, "compatible_expansion"),
            ("case", "front_usb", ["USB 3.0", "Earphone/Mic", "USB Type-C"],
             ["USB 3.1 (Type-C)", "USB 3.0"], {}, "compatible_usb"),
            ("storage", "interface", "NVMe (PCIe Gen 3 x4)", "M.2 PCIe 3.0 x4", {},
             "compatible_storage"),
            ("storage", "interface", "NVMe (PCIe Gen 3 x4)", "PCIe NVMe", {},
             "compatible_storage"),
            ("case", "side_panel", "Windowed", "Mesh", {}, None),
            ("psu", "model", "VITA GM 1000W White", "VITA GM",
             {"wattage_w": 1000, "color": "White"}, "model_repeats_specs"),
            ("psu", "model", "H3-450", "Hyper 80+ Pro", {"wattage_w": 450}, None),
            ("psu", "model", "HX1500i SHIFT", "HXi SHIFT", {"wattage_w": 1500},
             "model_repeats_specs"),
            ("psu", "model", "RM1000e", "RMe Series", {"wattage_w": 1000},
             "model_repeats_specs"),
            ("storage", "series", "E100", "Crucial E100", {"manufacturer": "Crucial"},
             "compatible_series"),
            ("cpu", "series", "Core Ultra 7", "Ultra 7", {"manufacturer": "Intel"},
             "compatible_series"),
            ("storage", "series", "9100 PRO", "Samsung 9100", {"manufacturer": "Samsung"},
             "compatible_series"),
            ("storage", "series", "Skyhawk 20TB", "Seagate 20TB", {"manufacturer": "Seagate"},
             "compatible_series"),
            ("storage", "series", "WD Purple Pro", "Pro 12TB", {"manufacturer": "Western Digital"},
             "compatible_series"),
            ("storage", "series", "NM610 PRO", "Lexar NM610PRO", {"manufacturer": "Lexar"},
             "compatible_series"),
            ("storage", "series", "Toshiba 18TB", "Toshiba X300", {"manufacturer": "Toshiba"}, None),
            ("storage", "series", "BarraCuda", "IronWolf", {"manufacturer": "Seagate"}, None),
            ("storage", "model", "ST6000VX009 Skyhawk CACHE 6.0GBPS", "SkyHawk",
             {"manufacturer": "Seagate"}, "compatible_model"),
            ("storage", "model", "WD122PURP", "NAS 24/7 | WD Purple",
             {"manufacturer": "Western Digital", "part_numbers": ["WD122PURP"]},
             "compatible_model"),
            ("storage", "model", "Toshiba N300 Cache", "NAS 24/7",
             {"manufacturer": "Toshiba"}, "compatible_model"),
            ("storage", "model", "WD 5640", "WD Blue", {"manufacturer": "Western Digital"}, None),
            ("memory", "model", "FURY Beast 5600 CL36 EXPO XMP 3.0", "FURY",
             {"speed_mhz": 5600, "cas_latency": 36}, "model_repeats_kit_specs"),
            ("memory", "model", "3200 CL22 Pristine Edition", "Pristine",
             {"speed_mhz": 3200, "cas_latency": 22}, "model_repeats_kit_specs"),
            ("memory", "model", "SO-DIMM AD4S320032G22-SGN", "SO-DIMM",
             {"form_factor": "SO-DIMM", "part_numbers": ["AD4S320032G22-SGN"],
              "module_count": 1, "module_size_gb": 32, "total_gb": 32,
              "speed_mhz": 3200, "cas_latency": 22}, "model_repeats_kit_specs"),
            ("memory", "model", "Dominator 2x32GB 6000 CL30 EXPO XMP 3.0", "Dominator Platinum RGB",
             {"module_count": 2, "module_size_gb": 32, "total_gb": 64,
              "speed_mhz": 6000, "cas_latency": 30, "lighting": "RGB"}, None),
            ("memory", "model", "KLEVV URBANE V 6000MT s 2x16GB CL28", "URBAN V RGB",
             {"manufacturer": "Klevv", "color": "Black", "total_gb": 32,
              "module_count": 2, "module_size_gb": 16, "speed_mhz": 6000,
              "cas_latency": 28, "lighting": "ARGB"}, "model_repeats_kit_specs"),
            ("aio", "lighting", "ARGB | LCD", "RGB", {"manufacturer": "Corsair"},
             "compatible_lighting"),
        )
        for category, field, kept, dropped, extra_specs, reason in comparisons:
            with self.subTest(field=field, kept=kept, dropped=dropped):
                merged = merge_facts(category, {field: [Fact(kept, TIER_VENDOR, "vendor:detail"),
                                                        Fact(dropped, TIER_VENDOR, "vendor:meta")]})
                specs = {**merged.specs, **extra_specs}
                report = CoverageReport()
                report.add_product(product_id="p", category=category, specs=specs,
                                   sources=merged.sources, conflicts=merged.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={})
                self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), reason)

        direct = {"value": 155, "tier": "vendor", "rank": 1, "source": "vendor:detail",
                  "listing_key": "ivory:134946",
                  "evidence": {"origin": "ivory:134946:vendor:detail",
                               "label": "dimensions (height)", "raw": "155 mm"}}
        projected = {"value": 155, "tier": "vendor", "rank": 1, "source": "matching:computed",
                     "evidence": {"match_method": "projection", "inputs": [direct]}}
        estimated = {"value": 160, "tier": "vendor", "rank": 1, "source": "ivory:cut-label",
                     "evidence": {"origin": "ivory:134946:ivory:cut-label",
                                  "label": "cooler_height_mm", "raw": 160}}
        report = CoverageReport()
        report.add_product(product_id="p", category="cooler_air", specs={"height_mm": 155},
                           sources={"height_mm": "vendor"},
                           conflicts=[{"field": "height_mm", "kind": "same_tier",
                                       "kept": projected, "dropped": estimated}],
                           invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), "estimated_filter")

        wrong_brand = CoverageReport()
        wrong_brand.add_product(
            product_id="p", category="cpu",
            specs={"manufacturer": "AMD", "integrated_graphics": "Radeon"},
            sources={"integrated_graphics": "reference"},
            conflicts=[{"field": "integrated_graphics", "kind": "cross_tier",
                        "kept": {"value": "Radeon", "tier": "reference", "rank": 0,
                                 "source": "reference:pcpartdb"},
                        "dropped": {"value": "Intel Graphics", "tier": "vendor", "rank": 1,
                                    "source": "ivory:cut-label", "listing_key": "ivory:57251"}}],
            invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(wrong_brand.to_dict())[0].get("audit_only"), "wrong_brand_filter")

        same_listing_lan = CoverageReport()
        same_listing_lan.add_product(
            product_id="p", category="motherboard",
            specs={"ethernet": "Realtek RTL8111H"}, sources={"ethernet": "vendor"},
            conflicts=[{"field": "ethernet", "kind": "same_tier",
                        "kept": {"value": "Realtek RTL8111H", "tier": "vendor", "rank": 1,
                                 "source": "vendor:detail", "listing_key": "1pc:222509"},
                        "dropped": {"value": "Gigabit Ethernet", "tier": "vendor", "rank": 1,
                                    "source": "vendor:detail", "listing_key": "1pc:222509"}}],
            invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(same_listing_lan.to_dict())[0].get("audit_only"), "compatible_ethernet")

    def test_partial_port_lists_and_reference_precedence_have_clear_scopes(self):
        def board_report(kept, dropped, field="onboard_video"):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard", specs={field: kept["value"]},
                sources={field: "vendor"},
                conflicts=[{"field": field, "kind": "same_tier", "kept": kept, "dropped": dropped}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        detail = {"value": "HDMI", "tier": "vendor", "rank": 1, "source": "vendor:detail",
                  "listing_key": "yahav:1", "evidence": {"metric": "video_ports"}}
        presence = {"value": "HDMI | USB Type-C", "tier": "vendor", "rank": 1,
                    "source": "vendor:detail", "listing_key": "tms:1",
                    "evidence": {"metric": "video_port_presence"}}
        self.assertEqual(board_report(detail, presence), "compatible_video_scope")
        crossing = {**presence, "value": "DisplayPort | USB Type-C"}
        self.assertIsNone(board_report(detail, crossing))

        # A rear USB Type-C port in DisplayPort Alt Mode is the same output
        # one side names by its signal kind; a lone alt-mode claim against
        # a lone HDMI claim still crosses kinds and stays open.
        alt_detail = {"value": "1 x HDMI | 2 x USB Type-C (DisplayPort Alt Mode)",
                      "tier": "vendor", "rank": 1, "source": "vendor:detail",
                      "listing_key": "asus:1", "evidence": {"metric": "video_ports"}}
        alt_presence = {"value": "DisplayPort | HDMI", "tier": "vendor", "rank": 1,
                        "source": "vendor:detail", "listing_key": "yahav:2",
                        "evidence": {"metric": "video_port_presence"}}
        self.assertEqual(board_report(alt_detail, alt_presence), "compatible_video_scope")
        alt_only = {**alt_presence, "value": "USB Type-C (DisplayPort Alt Mode)"}
        hdmi_only = {**detail, "value": "1 x HDMI"}
        self.assertIsNone(board_report(hdmi_only, alt_only))

        counted = {"value": "1 x DisplayPort | 1 x HDMI", "tier": "vendor", "rank": 1,
                   "source": "vendor:detail", "listing_key": "1pc:1",
                   "evidence": {"metric": "video_ports"}}
        cut = {"value": "HDMI | DisplayPort", "tier": "vendor", "rank": 1,
               "source": "ivory:cut-label", "listing_key": "ivory:1"}
        self.assertEqual(board_report(counted, cut), "compatible_filter")
        extra_cut = {**cut, "value": "HDMI | DisplayPort | USB Type-C"}
        self.assertIsNone(board_report(counted, extra_cut))

        usb_kept = {"value": "USB 2.0 | USB 3.2 | USB Type-C", "tier": "vendor", "rank": 1,
                    "source": "vendor:detail", "listing_key": "1pc:2"}
        usb_dropped = {"value": "USB 4, USB, USB 3.2 Gen2, USB 3.2 Gen1, USB 2.0",
                       "tier": "vendor", "rank": 1, "source": "vendor:detail",
                       "listing_key": "tms:2"}
        self.assertEqual(board_report(usb_kept, usb_dropped, "usb_ports"), "compatible_usb")
        gen2 = {"value": "USB 3.2 Gen2 Type-A", "tier": "vendor", "rank": 1,
                "source": "vendor:detail", "listing_key": "tms:3"}
        gen1 = {"value": "USB 3.2 Gen1 Type-A", "tier": "vendor", "rank": 1,
                "source": "vendor:detail", "listing_key": "1pc:3"}
        self.assertIsNone(board_report(gen1, gen2, "usb_ports"))

        # Resolution annotations ride along with an onboard-video connector;
        # stripping them leaves the same counted kinds as the plain list.
        annotated = {"value": "1× HDMI 2.1 (4K 60Hz), 1× VGA (up to 2048x1536/50Hz)",
                     "tier": "vendor", "rank": 1, "source": "vendor:detail",
                     "listing_key": "msi:1", "evidence": {"metric": "video_ports"}}
        plain = {"value": "HDMI | VGA", "tier": "vendor", "rank": 1,
                 "source": "vendor:detail", "listing_key": "tms:4",
                 "evidence": {"metric": "video_ports"}}
        self.assertEqual(board_report(annotated, plain), "compatible_video_scope")
        doubled = {**plain, "value": "2 x HDMI"}
        hdmi_one = {**detail, "value": "1 x HDMI"}
        self.assertIsNone(board_report(hdmi_one, doubled))
        # The same annotated list also scopes an Ivory cut-label facet pair.
        ivory_plain = {"value": "HDMI | VGA", "tier": "vendor", "rank": 1,
                       "source": "ivory:cut-label", "listing_key": "ivory:9"}
        maker_annotated = {**annotated, "source": "manufacturer:msi"}
        self.assertEqual(board_report(maker_annotated, ivory_plain), "compatible_filter")

        # Registered marks, bare "USB x1" counts and video neighbours in
        # rear-panel prose carry no crossing USB claim.
        registered = {"value": "USB Type-C®, USB 3.2 Gen 1, USB 3.2 Gen 2, USB 2.0",
                      "tier": "vendor", "rank": 1, "source": "vendor:detail",
                      "listing_key": "tms:5"}
        self.assertEqual(board_report(usb_kept, registered, "usb_ports"), "compatible_usb")
        bare_usb = {"value": "USB x1", "tier": "vendor", "rank": 1,
                    "source": "vendor:detail", "listing_key": "tms:6"}
        self.assertEqual(board_report(usb_kept, bare_usb, "usb_ports"), "compatible_usb")
        prose = {"value": "HDMI / USB Type-C", "tier": "vendor", "rank": 1,
                 "source": "vendor:detail", "listing_key": "tms:7"}
        self.assertEqual(board_report(usb_kept, prose, "usb_ports"), "compatible_usb")
        prose_crossing = {"value": "HDMI / USB 3.2 Gen 2 Type-A", "tier": "vendor",
                          "rank": 1, "source": "vendor:detail", "listing_key": "tms:8"}
        usb_slow = {"value": "USB 2.0 | USB Type-C", "tier": "vendor", "rank": 1,
                    "source": "vendor:detail", "listing_key": "1pc:4"}
        self.assertIsNone(board_report(usb_slow, prose_crossing, "usb_ports"))

        # Decomposed storage vocabularies ("M.2", "NVMe", "PCI Express 4.0")
        # and generation-split M.2 rows still cover the generic pair.
        decomposed = {"value": ["M.2", "NVMe", "PCI Express 3.0", "PCI Express 4.0", "SATA"],
                      "tier": "vendor", "rank": 1, "source": "vendor:detail",
                      "listing_key": "gigabyte:1"}
        generic = {"value": ["M.2 PCIe", "SATA3"], "tier": "vendor", "rank": 1,
                   "source": "vendor:detail", "listing_key": "tms:9"}
        self.assertEqual(board_report(decomposed, generic, "storage_interface"),
                         "compatible_storage")
        split_rows = {"value": ["PCIe 5.0 x16 (1)", "M.2 PCIe 5.0 (3)",
                                 "M.2 PCIe 4.0 (3)", "SATA 6Gb/s (4)"],
                      "tier": "vendor", "rank": 1, "source": "vendor:detail",
                      "listing_key": "asus:2"}
        self.assertEqual(board_report(split_rows, generic, "storage_interface"),
                         "compatible_storage")
        sata_mode = {"value": ["M.2 SATA", "SATA3"], "tier": "vendor", "rank": 1,
                     "source": "vendor:detail", "listing_key": "tms:10"}
        self.assertIsNone(board_report(generic, sata_mode, "storage_interface"))

        # Filter-sampled speed ladders share a rung; a disjoint ladder is a
        # genuine fight, and a generation-only entry names no speed.
        ladder = {"value": ["9000", "8000", "7000"], "tier": "vendor", "rank": 1,
                  "source": "vendor:detail", "listing_key": "asus:3"}
        rung = {"value": ["8000"], "tier": "vendor", "rank": 1,
                "source": "vendor:detail", "listing_key": "tms:11"}
        self.assertEqual(board_report(ladder, rung, "memory_speeds"), "compatible_speeds")
        generation_only = {"value": ["DDR5"], "tier": "vendor", "rank": 1,
                           "source": "vendor:detail", "listing_key": "tms:12"}
        self.assertEqual(board_report(ladder, generation_only, "memory_speeds"),
                         "compatible_speeds")
        low_ladder = {"value": ["4800", "5600"], "tier": "vendor", "rank": 1,
                      "source": "vendor:detail", "listing_key": "1pc:5"}
        self.assertIsNone(board_report(low_ladder, rung, "memory_speeds"))

        # A chip-platform manufacturer facet beside the board maker names
        # the same board's two roles; a third maker still fights.
        def manufacturer_report(final, kept_value, dropped_value):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard",
                specs={"manufacturer": final}, sources={"manufacturer": "manufacturer"},
                conflicts=[{"field": "manufacturer", "kind": "same_tier",
                            "kept": {"value": kept_value, "tier": "vendor", "rank": 1,
                                     "source": "vendor:detail", "listing_key": "1pc:60"},
                            "dropped": {"value": dropped_value, "tier": "vendor", "rank": 1,
                                        "source": "vendor:meta", "listing_key": "tms:60"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(manufacturer_report("ASUS", "AMD", "ASUS"), "compatible_manufacturer")
        self.assertIsNone(manufacturer_report("Gigabyte", "AMD", "ASUS"))

        reference = {"value": "Micro-ATX", "tier": "reference", "rank": 0,
                     "source": "reference:pcpartdb"}
        title = {"value": "ATX", "tier": "title", "rank": 2, "source": "title"}
        report = CoverageReport()
        report.add_product(
            product_id="p", category="motherboard", specs={"form_factor": "Micro-ATX"},
            sources={"form_factor": "reference"},
            conflicts=[{"field": "form_factor", "kind": "cross_tier",
                        "kept": reference, "dropped": title}],
            invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), "ranked_source")
        maker = {"value": "ATX", "tier": "manufacturer", "rank": 0.5,
                 "source": "manufacturer:asus"}
        report = CoverageReport()
        report.add_product(
            product_id="p", category="motherboard", specs={"form_factor": "Micro-ATX"},
            sources={"form_factor": "reference"},
            conflicts=[{"field": "form_factor", "kind": "cross_tier",
                        "kept": reference, "dropped": maker}],
            invalid=[], issues=[], reference={})
        self.assertIsNone(qa_cases(report.to_dict())[0].get("audit_only"))

        def pn_report(kept_source, dropped_source):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="cpu", specs={"part_numbers": ["C14600KT"]},
                sources={"part_numbers": "vendor"},
                conflicts=[{"field": "part_numbers", "kind": "same_tier",
                            "kept": {"value": ["C14600KT"], "tier": "vendor", "rank": 1,
                                     "source": kept_source, "listing_key": "1pc:1"},
                            "dropped": {"value": ["CM8071504821015"], "tier": "vendor", "rank": 1,
                                        "source": dropped_source, "listing_key": "tms:1"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(pn_report("matching:computed", "matching:computed"),
                         "listing_identifiers")
        self.assertIsNone(pn_report("matching:computed", "vendor:detail"))

        uncounted = {"value": "DisplayPort | HDMI", "tier": "vendor", "rank": 1,
                     "source": "vendor:detail", "listing_key": "tms:9",
                     "evidence": {"metric": "video_ports"}}
        self.assertEqual(board_report(counted, uncounted), "compatible_video_scope")
        miscounted = {"value": "3 x DisplayPort | HDMI", "tier": "vendor", "rank": 1,
                      "source": "vendor:detail", "listing_key": "tms:10",
                      "evidence": {"metric": "video_ports"}}
        two_dp = {"value": "2 x DisplayPort | HDMI", "tier": "vendor", "rank": 1,
                  "source": "vendor:detail", "listing_key": "tms:11",
                  "evidence": {"metric": "video_ports"}}
        self.assertIsNone(board_report(miscounted, two_dp))

        gpu = CoverageReport()
        gpu.add_product(
            product_id="p", category="gpu",
            specs={"manufacturer": "PNY", "chip_manufacturer": "NVIDIA"},
            sources={"manufacturer": "vendor"},
            conflicts=[{"field": "manufacturer", "kind": "same_tier",
                        "kept": {"value": "PNY", "tier": "vendor", "rank": 1,
                                 "source": "vendor:detail", "listing_key": "tms:11"},
                        "dropped": {"value": "NVIDIA", "tier": "vendor", "rank": 1,
                                    "source": "vendor:detail", "listing_key": "1pc:11"}}],
            invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(gpu.to_dict())[0].get("audit_only"), "compatible_manufacturer")

        support = CoverageReport()
        support.add_product(
            product_id="p", category="motherboard",
            specs={"cpu_support": "AMD Ryzen 9000 / 8000 / 7000"},
            sources={"cpu_support": "derived"},
            conflicts=[{"field": "cpu_support", "kind": "same_tier",
                        "kept": {"value": "AMD Ryzen™ 9", "tier": "vendor", "rank": 1,
                                 "source": "matching:computed", "listing_key": "1pc:12"},
                        "dropped": {"value": "AMD Ryzen 3 / Ryzen 5 / Ryzen 7 / Ryzen 9 / Ryzen 9000 / 8000 / 7000",
                                    "tier": "vendor", "rank": 1, "source": "vendor:detail",
                                    "listing_key": "tms:12"}}],
            invalid=[], issues=[], reference={})
        self.assertEqual(qa_cases(support.to_dict())[0].get("audit_only"),
                         "compatible_cpu_support")

        def board_pn_report(kept_code, dropped_code):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard", specs={"part_numbers": [kept_code]},
                sources={"part_numbers": "vendor"},
                conflicts=[{"field": "part_numbers", "kind": "same_tier",
                            "kept": {"value": [kept_code], "tier": "vendor", "rank": 1,
                                     "source": "vendor:detail", "listing_key": "tms:21"},
                            "dropped": {"value": [dropped_code], "tier": "vendor", "rank": 1,
                                        "source": "vendor:detail", "listing_key": "1pc:21"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(board_pn_report("GB650GAMINGXAXV2", "B650GAMXAX"),
                         "part_number_spelling")
        self.assertIsNone(board_pn_report("GB650GAMINGXAXV2", "B650MDS3H"))

        def simple_report(category, field, specs, sources, kept_fact, dropped_fact):
            report = CoverageReport()
            report.add_product(
                product_id="p", category=category, specs=specs, sources=sources,
                conflicts=[{"field": field, "kind": "cross_tier",
                            "kept": kept_fact, "dropped": dropped_fact}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(simple_report(
            "gpu", "interface", {"interface": "PCIe 5.0 x16"}, {"interface": "catalog"},
            {"value": "PCIe 5.0 x16", "tier": "catalog", "rank": 0.75, "source": "catalog:icecat:asus"},
            {"value": "192-bit", "tier": "vendor", "rank": 1, "source": "vendor:detail"}),
            "compatible_filter")
        self.assertEqual(simple_report(
            "motherboard", "form_factor", {"form_factor": "Micro-ATX"}, {"form_factor": "reference"},
            {"value": "Micro-ATX", "tier": "reference", "rank": 0, "source": "reference:pcpartdb"},
            {"value": "ATX", "tier": "vendor", "rank": 1, "source": "vendor:detail"}),
            "ranked_source")
        self.assertIsNone(simple_report(
            "motherboard", "form_factor", {"form_factor": "Micro-ATX"}, {"form_factor": "reference"},
            {"value": "Micro-ATX", "tier": "reference", "rank": 0, "source": "reference:pcpartdb"},
            {"value": "ATX", "tier": "manufacturer", "rank": 0.5, "source": "manufacturer:asus"}))
        self.assertEqual(simple_report(
            "motherboard", "color", {"color": "Black / Silver"}, {"color": "reference"},
            {"value": "Black / Silver", "tier": "reference", "rank": 0, "source": "reference:pcpartdb"},
            {"value": "Black", "tier": "vendor", "rank": 1, "source": "matching:computed",
             "listing_key": "1pc:31"}),
            "compatible_color")
        # Motherboard cosmetic colour namings are compatible at any depth:
        # a retailer's dominant-PCB colour beside the maker's PCB+accent
        # list (or silver sold as white) is one board, not two colourways.
        self.assertEqual(simple_report(
            "motherboard", "color", {"color": "Black / Silver"}, {"color": "reference"},
            {"value": "Black / Silver", "tier": "reference", "rank": 0, "source": "reference:pcpartdb"},
            {"value": "Black", "tier": "vendor", "rank": 1, "source": "vendor:detail"}),
            "compatible_color")
        self.assertEqual(simple_report(
            "case", "lighting", {"lighting": "RGB", "manufacturer": "be quiet!"},
            {"lighting": "catalog"},
            {"value": "RGB", "tier": "catalog", "rank": 0.75, "source": "catalog:icecat:be quiet!"},
            {"value": "ARGB", "tier": "vendor", "rank": 1, "source": "vendor:detail"}),
            "compatible_lighting")

        def storage_report(final, kept_value, dropped_value):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard",
                specs={"storage_interface": final}, sources={"storage_interface": "vendor"},
                conflicts=[{"field": "storage_interface", "kind": "same_tier",
                            "kept": {"value": kept_value, "tier": "vendor", "rank": 1,
                                     "source": "vendor:detail", "listing_key": "1pc:41"},
                            "dropped": {"value": dropped_value, "tier": "vendor", "rank": 1,
                                        "source": "vendor:detail", "listing_key": "tms:41"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(storage_report(["M.2 PCIe", "SATA3"], ["M.2 PCIe"],
                                        ["M.2 PCIe", "SATA3"]), "compatible_storage")
        self.assertEqual(storage_report(["SATA 6Gb/s"], ["SATA 6Gb/s"],
                                        ["M.2 PCIe", "SATA3"]), "compatible_storage")

        def storage_invalid_report():
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard",
                specs={"storage_interface": ["SATA III", "M.2"]},
                sources={"storage_interface": "vendor"},
                conflicts=[{"field": "storage_interface", "kind": "same_tier",
                            "kept": {"value": ["SATA III", "M.2"], "tier": "vendor", "rank": 1,
                                     "source": "vendor:detail", "listing_key": "1pc:51"},
                            "dropped": {"value": ["M.2 PCIe", "SATA3"], "tier": "vendor", "rank": 1,
                                        "source": "vendor:detail", "listing_key": "tms:51"}}],
                invalid=[{"field": "storage_interface", "value": ["USB 3.2", "HDMI"]}],
                issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(storage_invalid_report(), "compatible_storage")

        def onboard_report(kept_value, dropped_value, usb_ports, kept_source="vendor:detail",
                           dropped_source="ivory:cut-label"):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="motherboard",
                specs={"onboard_video": kept_value, "usb_ports": usb_ports},
                sources={"onboard_video": "vendor"},
                conflicts=[{"field": "onboard_video", "kind": "same_tier",
                            "kept": {"value": kept_value, "tier": "vendor", "rank": 1,
                                     "source": kept_source, "listing_key": "1pc:42"},
                            "dropped": {"value": dropped_value, "tier": "vendor", "rank": 1,
                                        "source": dropped_source, "listing_key": "ivory:42"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(onboard_report("HDMI", "HDMI | USB Type-C",
                                        "2 x USB4 (Type-C) | 4 x USB 2.0"),
                         "compatible_filter")
        self.assertIsNone(onboard_report("HDMI", "HDMI | USB Type-C",
                                         "4 x USB 2.0 | 2 x USB 3.2"))
        # A manufacturer-selected list scopes Ivory filter facets the same
        # way a structured listing does, and a USB-C facet is the board's
        # DisplayPort output when USB4 evidence names it.
        self.assertEqual(onboard_report("1 x DisplayPort | 1 x HDMI",
                                        "HDMI | DisplayPort | Thunderbolt (Type-C)",
                                        "2 x Thunderbolt 5 (Type-C)",
                                        kept_source="manufacturer:asus"),
                         "compatible_filter")
        self.assertEqual(onboard_report("DisplayPort | HDMI", "HDMI | USB Type-C",
                                        "2 x USB4 (Type-C) | 4 x USB 2.0"),
                         "compatible_filter")
        self.assertIsNone(onboard_report("1 x HDMI", "HDMI | USB Type-C",
                                         "4 x USB 2.0 | 2 x USB 3.2",
                                         kept_source="manufacturer:asus"))

        def clock_report(kept_value, dropped_value, kept_source="reference:pcpartdb",
                         dropped_source="matching:computed"):
            report = CoverageReport()
            report.add_product(
                product_id="p", category="cpu",
                specs={"base_clock_ghz": kept_value}, sources={"base_clock_ghz": "reference"},
                conflicts=[{"field": "base_clock_ghz", "kind": "cross_tier",
                            "kept": {"value": kept_value, "tier": "reference", "rank": 0,
                                     "source": kept_source},
                            "dropped": {"value": dropped_value, "tier": "vendor", "rank": 1,
                                        "source": dropped_source, "listing_key": "1pc:43"}}],
                invalid=[], issues=[], reference={})
            return qa_cases(report.to_dict())[0].get("audit_only")

        self.assertEqual(simple_report(
            "motherboard", "onboard_video",
            {"onboard_video": "HDMI", "usb_ports": "USB 10Gbps (Type-A) | USB 2.0 (Type-A)",
             "chipset": "X870E"}, {"onboard_video": "vendor"},
            {"value": "HDMI", "tier": "vendor", "rank": 1, "source": "vendor:detail",
             "listing_key": "1pc:52", "evidence": {"metric": "video_ports"}},
            {"value": "HDMI | USB Type-C", "tier": "vendor", "rank": 1,
             "source": "ivory:cut-label", "listing_key": "ivory:52"}),
            "compatible_filter")
        self.assertIsNone(simple_report(
            "motherboard", "onboard_video",
            {"onboard_video": "HDMI", "usb_ports": "USB 10Gbps (Type-A) | USB 2.0 (Type-A)",
             "chipset": "B550"}, {"onboard_video": "vendor"},
            {"value": "HDMI", "tier": "vendor", "rank": 1, "source": "vendor:detail",
             "listing_key": "1pc:53", "evidence": {"metric": "video_ports"}},
            {"value": "HDMI | USB Type-C", "tier": "vendor", "rank": 1,
             "source": "ivory:cut-label", "listing_key": "ivory:53"}))
        self.assertEqual(simple_report(
            "case", "volume_l", {"volume_l": 23.1}, {"volume_l": "vendor"},
            {"value": 23.1, "tier": "vendor", "rank": 1, "source": "matching:computed",
             "evidence": {"match_method": "projection",
                          "inputs": [{"evidence": {"metric": "bounding_box_volume"}}]}},
            {"value": 21.3, "tier": "title", "rank": 2, "source": "title",
             "listing_key": "yahav:54"}),
            "calculated_volume")
        self.assertEqual(simple_report(
            "gpu", "length_mm", {"length_mm": 342, "chipset": "GeForce RTX 5080",
                                 "memory_type": "GDDR7"}, {"length_mm": "reference"},
            {"value": 342, "tier": "reference", "rank": 0, "source": "reference:pckombo"},
            {"value": 340, "tier": "vendor", "rank": 1, "source": "matching:computed",
             "listing_key": "1pc:55"}),
            "ranked_source")
        self.assertEqual(clock_report(3.5, 2.6), "ranked_source")
        self.assertIsNone(clock_report(3.5, 2.6, dropped_source="manufacturer:amd"))

        self.assertEqual(simple_report(
            "gpu", "interface", {"interface": "PCIe 5.0 x16"}, {"interface": "manufacturer"},
            {"value": "PCIe 5.0 x16", "tier": "manufacturer", "rank": 0.5,
             "source": "manufacturer:asus"},
            {"value": "192-bit", "tier": "vendor", "rank": 1, "source": "vendor:detail"}),
            "compatible_filter")
        self.assertEqual(simple_report(
            "motherboard", "color", {"color": "Black / Silver"}, {"color": "reference"},
            {"value": "Black / Silver", "tier": "reference", "rank": 0, "source": "reference:pcpartdb"},
            {"value": "Black", "tier": "vendor", "rank": 1, "source": "ivory:cut-label",
             "listing_key": "ivory:44"}),
            "compatible_color")

    def test_ultra_200_series_generation_is_series_2(self):
        self.assertEqual(cpu_generation("Intel Core Ultra 9 285K"), "Ultra Series 2")
        self.assertEqual(cpu_generation("Intel Core Ultra 5 245KF"), "Ultra Series 2")
        self.assertEqual(cpu_generation("Intel Core Ultra 5 125H"), "Ultra Series")

    def test_manufacturer_join_uses_product_brand_over_chip_maker_row(self):
        listing = {"listing_key": "tms:90MB1P30-M0EAY0", "product_id": "fixture-board",
                   "vendor_id": "tms", "category_normalized": "motherboard",
                   "mpn": "90MB1P30-M0EAY0", "title_raw": "ASUS ROG Strix X870E-A Gaming WIFI7",
                   "vendor_meta": {"detail_specs": {"Manufacturer": "AMD",
                                                    "חיבורי תצוגה": "HDMI"}}}
        product = {"category": "motherboard", "product_id": "fixture-board", "brand": "ASUS",
                   "canonical_name": "ASUS ROG Strix X870E-A Gaming WIFI7",
                   "offers": [listing], "attributes": {}}
        with patch.object(build.reference, "match_reference_row", return_value=None):
            build.build_product_specs([product], [listing], verbose=False)
        self.assertEqual(product["specs"]["onboard_video"],
                         "1 x HDMI | 2 x USB Type-C (DisplayPort Alt Mode)")
        self.assertEqual(product["spec_sources"]["onboard_video"], "manufacturer")

    def test_asus_techspec_graphics_section_supplies_onboard_video(self):
        from scraper.mfr import asus as asus_mfr

        def page(graphics_lines, rear_lines):
            sections = [("CPU", ["Socket AM5"]), ("Chipset", ["AMD B850"]),
                        ("Memory", ["4 x DIMM slots, max. 256GB, DDR5"]),
                        ("Storage", ["1 x M.2 slot"]), ("Expansion Slots", ["1 x PCIe 5.0 x16 slot"]),
                        ("Audio", ["Realtek 7.1 Surround Sound High Definition Audio CODEC"]),
                        ("Graphics", graphics_lines), ("Back Panel I/O Ports", rear_lines),
                        ("BIOS", ["32MB (256Mb) Flash ROM, UEFI AMI BIOS"]),
                        ("Form Factor", ["ATX Form Factor"])]
            body = "".join(
                f'<div class="rowTableTitle">{title}</div>' +
                "".join(f"<p>{line}</p>" for line in lines)
                for title, lines in sections)
            return f"<html>{body}</html>"

        parsed = asus_mfr.parse(page(
            ["1 x DisplayPort**", "2 x HDMI™ port****", "*Graphics specifications may vary"],
            ["2 x USB 10Gbps ports (2 x Type-A )"]), "motherboard")
        self.assertEqual(parsed["onboard_video"], "1 x DisplayPort | 2 x HDMI")
        parsed = asus_mfr.parse(page(
            ["1 x HDMI™ port", "1 x USB Type-C (DisplayPort Alt Mode)"],
            ["2 x USB 10Gbps ports (2 x Type-A )"]), "motherboard")
        self.assertEqual(parsed["onboard_video"],
                         "1 x HDMI | USB Type-C (DisplayPort Alt Mode)")
        parsed = asus_mfr.parse(page(
            ["1 x DisplayPort*", "1 x HDMI™ port**",
             "2 x Intel® Thunderbolt™ 4 support DisplayPort and Thunderbolt communications"],
            ["2 x USB 10Gbps ports (2 x Type-A )"]), "motherboard")
        self.assertEqual(parsed["onboard_video"],
                         "1 x DisplayPort | 1 x HDMI | 2 x USB Type-C (DisplayPort Alt Mode)")
        parsed = asus_mfr.parse(page(
            ["*Graphics specifications may vary between CPU types"],
            ["1 x DisplayPort", "2 x HDMI™ port"]), "motherboard")
        self.assertEqual(parsed["onboard_video"], "1 x DisplayPort | 2 x HDMI")

    def test_exact_key_clearance_accepts_the_schema_unit(self):
        evidence = {"match_method": "exact_key", "matched_key": "B4X", "sku_keys": ["B4X"],
                    "meaning": "max_cooler_height_mm", "unit": None, "complete": True,
                    "source_url": "https://example.com/b4", "fingerprint": "a" * 64}
        conflicts = [{"kept": {"value": 159, "tier": "manufacturer", "rank": 0.5,
                               "source": "manufacturer:lian li", "evidence": evidence},
                      "dropped": {"value": 155, "tier": "vendor", "rank": 1,
                                  "source": "vendor:detail"}}]
        result = resolution.case_clearance_resolution(
            "case", "max_cooler_height_mm", 159, "manufacturer", conflicts)
        assert result is not None
        self.assertEqual(result["reason"], "exact_manufacturer_clearance")
        for unit, expected in (("mm", True), ("cm", False)):
            conflicts[0]["kept"] = {**conflicts[0]["kept"], "evidence": {**evidence, "unit": unit}}
            resolved = resolution.case_clearance_resolution(
                "case", "max_cooler_height_mm", 159, "manufacturer", conflicts)
            self.assertEqual(resolved is not None, expected, unit)

    def test_gpu_exact_hdmi_output_label_counts_plain_digits(self):
        for raw, count in (("1", 1), ("2", 2), (" 2 ", 2)):
            facts = parse_detail_specs("gpu", {"יציאות HDMI": raw})
            value = facts["hdmi_outputs"][0].value
            self.assertEqual(value, {"HDMI": count})
            self.assertFalse(any(key.isdigit() for key in value))
        facts = parse_detail_specs("gpu", {
            "יציאות HDMI": " 2 ",
            "יציאות תצוגה בכרטיס המסך": "2x HDMI 2.1b 3x DisplayPort 2.1b",
        })
        merged = merge_facts("gpu", facts)
        self.assertEqual(merged.specs["hdmi_outputs"], {"HDMI": 2})
        self.assertEqual(merged.specs["dp_outputs"], {"DisplayPort": 3})
        self.assertFalse(any(key.isdigit() for key in merged.specs["hdmi_outputs"]))

    def test_ivory_gpu_filter_options_cannot_outvote_its_exact_port_count(self):
        listing = {"vendor_id": "ivory", "listing_key": "ivory:140366",
                   "vendor_meta": {"cuts": [8747, 8755, 8754, 8753]}}
        facts = build.listing_facts("gpu", listing)
        self.assertNotIn("dp_outputs", facts)
        self.assertEqual(facts["hdmi_outputs"][0].value, {"HDMI": 1})
        listing["vendor_meta"]["detail_specs"] = {
            "יציאות תצוגה בכרטיס המסך": "1x HDMI 2.1b 3x DisplayPort 2.1b",
        }
        merged = merge_facts("gpu", build.listing_facts("gpu", listing))
        self.assertEqual(merged.specs["dp_outputs"], {"DisplayPort": 3})
        self.assertFalse(any(c.field == "dp_outputs" for c in merged.conflicts))
        mini = parse_detail_specs("gpu", {"יציאות תצוגה בכרטיס המסך": "4x Mini DisplayPort 1.4"})
        self.assertEqual(mini["dp_outputs"][0].value, {"Mini DisplayPort": 4})

    def test_gpu_dedicated_hdmi_output_count_requires_an_explicit_count(self):
        label = "יציאות HDMI"
        general = "יציאות תצוגה בכרטיס המסך"

        def hdmi_values(category, value, raw_label=label):
            facts = parse_detail_specs(category, {raw_label: value})
            return [claim.value for claim in facts.get("hdmi_outputs", [])]

        cases = [(str(count), [{"HDMI": count}]) for count in range(1, 10)]
        cases += [
            (" 7 ", [{"HDMI": 7}]),
            ("1x HDMI", [{"HDMI": 1}]),
            ("2 × HDMI 2.1b", [{"HDMI": 2}]),
            (1, []),
            (None, []),
            (["HDMI"], []),
            (["HDMI", "DisplayPort"], []),
            ("0", []),
            ("10", []),
            ("01", []),
            ("1.4", []),
            ("2.1", []),
            ("HDMI 2.1", []),
            ("one HDMI output", []),
            ("1 HDMI output", []),
            ("1-2", []),
            ("1–2", []),
            ("HDMI | DisplayPort", []),
            ("١", []),
        ]
        for value, expected in cases:
            self.assertEqual(hdmi_values("gpu", value), expected, value)

        for category in ("motherboard", "case"):
            self.assertEqual(hdmi_values(category, "1"), [], category)

        self.assertEqual(
            hdmi_values("gpu", "HDMI | DisplayPort", general), []
        )
        self.assertEqual(
            hdmi_values("gpu", "1x HDMI 2.1", general), [{"HDMI": 1}]
        )

    def test_rgb_controller_is_not_a_case_front_panel_port(self):
        facts = parse_detail_specs("case", {"יציאות קדמיות": "Earphone/Mic | USB Type-C | RGB Controller | USB 3.2"})
        self.assertEqual(facts["front_usb"][0].value, ["Earphone/Mic", "USB Type-C", "USB 3.2"])

    def test_memory_generation_in_capacity_cell_is_not_a_capacity(self):
        facts = parse_detail_specs("memory", {"נפח זיכרון": "16GB", "גודל זיכרון (RAM)": "DDR5"})
        self.assertEqual([claim.value for claim in facts["total_gb"]], [16])
        self.assertEqual(facts["memory_type"][0].value, "DDR5")
        rated = parse_detail_specs("memory", {"גודל זיכרון (RAM)": "DDR5 32GB"})
        self.assertEqual(rated["total_gb"][0].value, 32)

    def test_network_summary_does_not_select_between_wifi6_and_6e(self):
        facts = parse_detail_specs("motherboard", {
            "חיבורי תקשורת": "Wi-Fi 6/6E (802.11ax) | LAN 2.5 Gb/s | Bluetooth 5.3",
            "קישוריות Wi-Fi": "Wi-Fi 6E",
        })
        result = merge_facts("motherboard", facts)
        self.assertEqual(result.specs["wireless"], "Wi-Fi 6E")
        self.assertEqual(result.specs["ethernet"], "LAN 2.5 Gb/s")
        self.assertEqual({fact.value for fact in facts["wireless"]}, {"Wi-Fi 6E", "Yes"})

    def test_board_graphics_summary_is_not_a_different_quantity(self):
        scopes = (("חיבור גרפי", "DisplayPort | HDMI", "compatible_video_scope"),
                  ("חיבור גרפי", "3 x DisplayPort | HDMI", None),
                  ("חיבור גרפי", "VGA", None),
                  ("כרטיס מסך", "AMD APU", "compatible_video_scope"))
        for label, summary, reason in scopes:
            with self.subTest(summary=summary):
                facts = parse_detail_specs("motherboard", {label: summary, "חיבורי תצוגה": "2X Display Port, HDMI"})
                result = merge_facts("motherboard", facts)
                report = CoverageReport()
                report.add_product(product_id="p", category="motherboard", specs=result.specs,
                                   sources=result.sources, conflicts=result.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={})
                self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), reason)

    def test_sync_board_is_an_accessory_without_recategorizing_compatible_gpus(self):
        from scraper.matching import canonical_category

        self.assertEqual(canonical_category("gpu", "PNY NVIDIA Quadro Sync II"), "accessories")
        self.assertEqual(canonical_category("gpu", "NVIDIA Quadro Sync"), "accessories")
        self.assertEqual(canonical_category("gpu", "PNY NVIDIA RTX A6000 GPU compatible with Quadro Sync II"), "gpu")

    def test_closed_cpu_split_needs_own_title_and_maker_number_on_both_sides(self):
        from scraper.matching import _confirmed_cpu_packaging

        boxed = {"title_raw": "AMD Ryzen 9 9950X3D Box", "mpn": "100-100000719WOF"}
        tray = {"title_raw": "AMD Ryzen 9 9950X3D AM5 Tray", "mpn": "100-000000719"}
        self.assertEqual(_confirmed_cpu_packaging([boxed]), "boxed")
        self.assertEqual(_confirmed_cpu_packaging([tray]), "tray")
        self.assertIsNone(_confirmed_cpu_packaging([tray | {"mpn": "C9950X3DT"}]))
        self.assertEqual(_confirmed_cpu_packaging([tray | {"mpn": None, "vendor_sku": "100-000000719"}]), "tray")
        self.assertIsNone(_confirmed_cpu_packaging([tray | {"vendor_sku": "100-100000719WOF"}]))
        self.assertIsNone(_confirmed_cpu_packaging([boxed, tray]))

    def test_mixed_board_storage_row_keeps_only_internal_interfaces(self):
        facts = parse_detail_specs("motherboard", {"ממשק אחסון": "USB4 | HDMI | SATA 6Gb/s | M.2 PCIe"})
        self.assertEqual(facts["storage_interface"][0].value, ["SATA 6Gb/s", "M.2 PCIe"])

    def test_exclusive_maker_spec_can_settle_identical_retail_sku_claims(self):
        category, field = "case", "color"
        proof = {"match_method": "exact_key", "matched_key": "CASE1", "sku_keys": ["CASE1"],
                 "meaning": field, "unit": schema.field_map(category)[field].unit, "complete": True,
                 "source_url": "https://example.com/case-1", "fingerprint": "a" * 64}
        maker = Fact("Black", TIER_MANUFACTURER, "manufacturer:fixture", evidence=proof)
        vendors = [Fact("White", TIER_VENDOR, "vendor:detail", listing_key=f"{vendor}:part")
                   for vendor in ("onepc", "tms")]
        for identities, extra, reason in (
            ({"onepc:part": {"case1"}, "tms:part": {"case1"}}, [], "exact_primary_source"),
            ({"onepc:part": {"case1"}, "tms:part": {"case2"}}, [], None),
            ({"onepc:part": {"case1"}, "tms:part": {"case1"}},
             [Fact("Red", TIER_MANUFACTURER, "manufacturer:alternate")], None),
        ):
            with self.subTest(identities=identities, extra=extra):
                merged = merge_facts(category, {field: [maker, *vendors, *extra]})
                report = CoverageReport()
                report.add_product(product_id="p", category=category, specs=merged.specs,
                                   sources=merged.sources, conflicts=merged.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={}, listing_identifiers=identities)
                result = next(case for case in qa_cases(report.to_dict()) if case["dropped"] == "White")
                self.assertEqual(result.get("audit_only"), reason)

    def test_retail_filter_scope_does_not_override_or_invent_ports(self):
        from scraper.specs.ports import includes_usb_facets

        detail = ["1x USB-C", "2 x USB 3.0 (Type-A)", "Earphone/Mic"]
        cuts = ["1x USB-C", "2x USB 3.0"]
        self.assertTrue(includes_usb_facets(detail, cuts))
        self.assertFalse(includes_usb_facets(detail, ["1x USB 3.0 (Type-A)"]))
        self.assertFalse(includes_usb_facets(detail, ["USB 10Gbps (Type-A)"]))
        self.assertFalse(includes_usb_facets(detail, ["rear USB 3.0"]))
        result = merge_facts("case", {"front_usb": [Fact(cuts, TIER_VENDOR, "ivory:cut-label", 0.8),
                                                   Fact(detail, TIER_VENDOR, "vendor:detail", 0.75)]})
        self.assertEqual(result.specs["front_usb"], detail)

    def test_unqualified_title_rgb_is_presence_but_analog_and_absence_stay_open(self):
        from scraper.specs.resolvers.title_parse import parse_title

        for title, reported, reason in (("120mm RGB fan", "ARGB", "compatible_lighting"),
                                        ("120mm RGB 12V fan", "ARGB", None),
                                        ("120mm RGB fan", "No", None)):
            with self.subTest(title=title, reported=reported):
                conflict = merge_facts("case_fan", {"led": [Fact(reported, TIER_VENDOR, "vendor:detail"),
                                                             *parse_title("case_fan", title)["led"]]})
                report = CoverageReport()
                report.add_product(product_id="p", category="case_fan", specs=conflict.specs,
                                   sources=conflict.sources, conflicts=conflict.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={})
                self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), reason)

    def test_listing_successor_overrides_a_crossed_run_alias(self):
        catalog = {
            "listings": [{"listing_key": "a:1", "product_id": "manual:black"},
                         {"listing_key": "a:2", "product_id": "manual:white"}],
            "products": [{"product_id": "manual:black"}, {"product_id": "manual:white"}],
            "pid_aliases": {"old:black": "manual:white", "old:white": "manual:black"},
        }
        previous = {
            "listings": [{"listing_key": "a:1", "product_id": "old:black"},
                         {"listing_key": "a:2", "product_id": "old:white"}],
            "pid_aliases": {},
        }
        normalize._carry_pid_aliases(catalog, previous)
        self.assertEqual(catalog["pid_aliases"],
                         {"old:black": "manual:black", "old:white": "manual:white"})

    def test_audit_comparisons_do_not_fill_the_review_queue(self):
        from scraper.ops.report import catalog_facts
        from scraper.site_data import collect_qa

        report = CoverageReport()
        category, field = "case", "color"
        proof = {"match_method": "exact_key", "matched_key": "CASE-1", "sku_keys": ["CASE-1"],
                 "meaning": field, "unit": schema.field_map(category)[field].unit, "complete": True,
                 "source_url": "https://example.com/case-1", "fingerprint": "a" * 64}
        maker = Fact("Black", TIER_MANUFACTURER, "manufacturer:fixture", evidence=proof)
        vendor = Fact("Black", TIER_VENDOR, "vendor:detail", listing_key="onepc:case")
        other = Fact("White", TIER_VENDOR, "vendor:detail", listing_key="tms:case")
        projection = Fact("White", TIER_VENDOR, "matching:computed",
                          evidence={"match_method": "projection", "inputs": []})

        def add(pid, winning, *competing):
            merged = merge_facts(category, {field: [winning, *competing]})
            report.add_product(product_id=pid, category=category, specs=merged.specs,
                               sources=merged.sources, conflicts=merged.conflicts_as_dicts(),
                               invalid=[], issues=[], reference={})
            return {"product_id": pid, "category": category, "specs": merged.specs,
                    "spec_sources": merged.sources}

        products = [add("exact", maker, other), add("projection", vendor, projection),
                    add("real", vendor, projection, other), add("uncertain", maker, other),
                    add("fallback", Fact("Black", TIER_MANUFACTURER, "manufacturer:fixture",
                                         evidence=proof | {"match_method": "name"}), other),
                    add("corroborated", maker, other,
                        Fact("White", TIER_VENDOR, "vendor:detail", listing_key="ivory:case"))]
        summary_input = report.to_dict()
        identity = [{"kind": "variant_conflict", "product_id": "uncertain", "category": category}]
        resolution.reopen_uncertain(summary_input, identity)
        catalog = {"generated_at": "2026-12-06T07:30:00+00:00",
                   "products": products, "identity_cases": identity}
        result = collect_qa(catalog, summary_input, frozenset())
        self.assertEqual(result["summary"]["raw_spec_observations"]["conflicts"], 8)
        self.assertEqual(result["summary"]["open_product_fields"], 4)
        self.assertEqual(result["summary"]["open_total"], 5)
        self.assertEqual(result["summary"]["audit_only_spec_comparisons"], 2)
        self.assertEqual(result["summary"]["audit_only_by_reason"],
                         {"matching_projection": 1, "ranked_source": 1})
        self.assertEqual(catalog_facts(catalog | {"qa_summary": result["summary"]})["qa"]["spec_conflict"], 4)
        self.assertEqual({c["product_id"] for c in result["sample"]["cases"]
                          if c["kind"] == "spec_conflict"}, {"corroborated", "fallback"})
        self.assertFalse(next(c for c in result["cases"] if c["product_id"] == "real").get("audit_only"))
        ledger = frozenset({"spec_conflict|projection|color"})
        with_dismissal = collect_qa(catalog, summary_input, ledger)
        self.assertTrue(any(c.get("dismissed") for c in with_dismissal["sample"]["cases"]))

    def test_video_filter_is_only_a_presence_claim_when_the_port_is_listed(self):
        category, field = "motherboard", "onboard_video"
        detailed = Fact("HDMI | DisplayPort", TIER_VENDOR, "vendor:detail", listing_key="tms:board")
        for value, reason in (("HDMI", "compatible_filter"), ("2 x HDMI", None), ("USB Type-C", None)):
            with self.subTest(value=value):
                filtered = Fact(value, TIER_VENDOR, "ivory:cut-label", listing_key="ivory:board")
                merged = merge_facts(category, {field: [detailed, filtered]})
                report = CoverageReport()
                report.add_product(product_id="board", category=category, specs=merged.specs,
                                   sources=merged.sources, conflicts=merged.conflicts_as_dicts(),
                                   invalid=[], issues=[], reference={})
                self.assertEqual(qa_cases(report.to_dict())[0].get("audit_only"), reason)

    def board(self, pid="board", slots=None):
        return {"product_id": pid, "category": "motherboard",
                "specs": {"m2_slots": slots or ["3"]},
                "spec_sources": {"m2_slots": "vendor"},
                "offers": [{"listing_key": "onepc:board"}]}

    def conflict(self, pid, dropped, key="ivory:board"):
        return {"product_id": pid, "category": "motherboard", "field": "m2_slots",
                "kept": {"value": ["3"], "source": "vendor:detail", "rank": 1,
                         "listing_key": "onepc:board"},
                "dropped": {"value": [str(dropped)], "source": "vendor:detail", "rank": 1,
                            "listing_key": key}}

    def inputs(self, pid="board"):
        products = [self.board(p) for p in (pid, "second", "third", "good")]
        catalog = {"products": products, "listings": [{"listing_key": "onepc:board"}],
                   "generated_at": "2026-12-06T07:30:00+00:00", "source_revision": "fixture",
                   "identity_cases": [{"kind": "variant_conflict", "product_id": pid,
                                       "category": "motherboard"}]}
        conflicts = [self.conflict(pid, value) for value in (1, 2, 4)]
        conflicts += [self.conflict("second", 5), self.conflict("third", 2)]
        # A second source supplies the same disagreement but no second case.
        conflicts += [self.conflict("third", 2, "tms:third")]
        return catalog, {"conflicts": conflicts}

    def test_uncapped_reconciliation_and_through_workbench(self):
        from scraper import qa_reporting as qa
        from scraper.ops.report import catalog_facts
        from scraper.site_data import collect_qa, write_site_data

        catalog, report = self.inputs()
        legacy = frozenset({"spec_conflict|second|m2_slots"})
        seed = collect_qa(catalog, report, legacy)
        case = next(c for c in seed["cases"] if c.get("dropped") == ["1"])
        record = qa.review_record(case, catalog, qa.evidence_by_field(report),
                                  catalog["products"][0])
        full = collect_qa(catalog, report, legacy, decisions=[record])
        summary = full["summary"]
        self.assertEqual(summary["raw_spec_observations"]["conflicts"], 6)
        self.assertEqual(summary["distinct_disagreements"], 5)
        self.assertEqual(summary["distinct_product_fields"], 3)
        self.assertEqual(summary["open_product_fields"], 2)
        self.assertEqual(summary["open_by_kind"], {"spec_conflict": 3, "variant_conflict": 1})
        self.assertEqual(summary["sampled_open_by_kind"],
                         {"spec_conflict": 2, "variant_conflict": 1})
        self.assertEqual(summary["legacy_unverified"], 1)
        self.assertIsNone(summary["confirmed_wrong_shipped"])
        self.assertEqual(sum(c.get("dismissed", False) for c in full["sample"]["cases"]), 2)
        shuffled = {"conflicts": list(reversed(report["conflicts"]))}
        self.assertEqual(full, collect_qa(catalog, shuffled, legacy, decisions=[record]))
        self.assertEqual(catalog_facts(catalog | {"qa_summary": summary})["qa"],
                         summary["open_by_kind"])

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            site = root / "site"
            artifact = root / "qa-replay.json"
            matching = root / "matching"
            decisions = matching / "qa_dismissal_evidence.json"
            catalog_path = root / "catalog.json"
            dismissed = matching / "qa_dismissed.json"
            write_site_data(catalog, site, report, qa_result=full)
            self.assertEqual(qa.read_json(site / "qa.json", {}), full["sample"])
            qa_tool._write(catalog_path, catalog)
            qa_tool._write(dismissed, {key: True for key in legacy})
            qa_tool._write(artifact, {"schema": qa.VERSION, "generated_at": catalog["generated_at"],
                                      "source_revision": "fixture", "qa": full, "spec_report": report})
            with (patch.object(qa, "ARTIFACT", artifact), patch.object(qa, "DECISIONS", decisions),
                  patch.object(qa_tool, "CATALOG", catalog_path), patch.object(qa_tool, "DISMISSED", dismissed)):
                spec_cases = [c for c in qa_tool.build_cases() if c["kind"] == "spec_conflict"]
                self.assertEqual(len(spec_cases), 5)
                self.assertEqual(len({c["id"] for c in spec_cases}), 5)
                target = next(c for c in spec_cases if c["dropped"] == ["1"])
                qa_tool.act({"action": "dismiss", "id": target["id"], "edit_token": target["edit_token"],
                             "citation": {"source": "https://maker.example/spec", "reason": "Exact board layout"}})
                states = {c["id"]: c["state"] for c in qa_tool.build_cases()}
                self.assertEqual(states[target["id"]], "dismissed")
                self.assertEqual(sum(state == "dismissed" for state in states.values()), 2)
                reviewed = next(c for c in qa_tool.build_cases() if c["id"] == target["id"])
                qa_tool.act({"action": "undismiss", "id": reviewed["id"], "edit_token": reviewed["edit_token"]})
                self.assertEqual(qa.read_decisions(), [])
                self.assertEqual(qa.read_json(dismissed, {}), {key: True for key in legacy})

    def test_identity_receipt_distinguishes_member_sets_and_changed_evidence(self):
        from scraper import qa_reporting as qa

        catalog = {"generated_at": "old", "listings": [
            {"listing_key": "a:1", "mpn": "MP-100", "attributes": {"packaging": "Box"},
             "packaging_basis": "title"},
            {"listing_key": "b:1", "mpn": "MP-100", "attributes": {"packaging": "Box"}},
            {"listing_key": "b:2", "mpn": "MP-100", "attributes": {"packaging": "Tray"}},
        ]}
        case = {"kind": "identity_merge", "category": "cpu", "product_id": "same",
                "offers": [{"listing_key": "a:1"}, {"listing_key": "b:1"}]}
        sibling = {**case, "offers": [{"listing_key": "a:1"}, {"listing_key": "b:2"}]}
        record = qa.identity_review_record(case, catalog)
        assert record is not None
        self.assertEqual(qa.settled_identity([case, sibling], catalog, [record]), {id(case)})
        rekeyed = {**case, "product_id": "renamed", "offers": [
            {"listing_key": "b:1", "price": 200}, {"listing_key": "a:1", "price": 300}]}
        self.assertEqual(qa.settled_identity([rekeyed], {**catalog, "generated_at": "later"}, [record]),
                         {id(rekeyed)})
        catalog["listings"][1]["attributes"]["packaging"] = "Tray"
        self.assertEqual(qa.settled_identity([case], catalog, [record]), set())
        catalog["listings"][1]["attributes"]["packaging"] = "Box"
        catalog["listings"][1]["mpn"] = "MP-102"
        self.assertEqual(qa.settled_identity([case], catalog, [record]), set())

    def test_review_receipt_rekeys_and_reopens_on_new_evidence(self):
        from scraper import qa_reporting as qa
        from scraper.site_data import collect_qa

        old, report = self.inputs("old")
        target = next(c for c in collect_qa(old, report, frozenset())["cases"]
                      if c.get("dropped") == ["1"])
        record = qa.review_record(target, old, qa.evidence_by_field(report), old["products"][0])
        unchanged = collect_qa(old, report, frozenset(), decisions=[record])
        self.assertEqual(unchanged["reviews"]["scoped"][0]["reason"], "unchanged")
        current, report = self.inputs("new")
        current["pid_aliases"] = {"old": "new"}
        rekey = collect_qa(current, report, frozenset(), decisions=[record])
        self.assertEqual(rekey["reviews"]["scoped"][0]["reason"], "rekeyed")
        # Another shop repeating the rejected value, or a new rival value, is
        # not new evidence for this pair; the new rival opens its own case.
        for claim, opened in ((self.conflict("new", 1, "tms:new-witness"), []), (self.conflict("new", 6), [["6"]])):
            joined = {"conflicts": report["conflicts"] + [claim]}
            kept_closed = collect_qa(current, joined, frozenset(), decisions=[record])
            self.assertEqual(kept_closed["reviews"]["scoped"][0]["status"], "dismissed")
            self.assertEqual([c["dropped"] for c in kept_closed["cases"]
                              if c["product_id"] == "new" and c["kind"] == "spec_conflict"
                              and not c.get("dismissed") and c["dropped"] not in (["2"], ["4"])], opened)
        # A stronger source behind the rejected value is.
        for rank, source in ((0.5, "manufacturer:asus"), (0, "reference:pcpartdb")):
            claim = self.conflict("new", 1)
            claim["dropped"].update(rank=rank, source=source, listing_key=None)
            changed = {"conflicts": report["conflicts"] + [claim]}
            result = collect_qa(current, changed, frozenset(), decisions=[record])
            self.assertEqual(result["reviews"]["scoped"][0]["status"], "reopened")
            self.assertEqual(result["summary"]["reopened_reviews"], 1)
            self.assertTrue(all(not c.get("dismissed") for c in result["cases"]))
            reopened = next(c for c in result["cases"] if c.get("dropped") == ["1"])
            renewed = qa.review_record(reopened, current, qa.evidence_by_field(changed),
                                       current["products"][0])
            reviewed_again = collect_qa(current, changed, frozenset(), decisions=[record, renewed])
            self.assertEqual(reviewed_again["reviews"]["scoped"][0]["status"], "superseded")
            self.assertEqual(reviewed_again["summary"]["reopened_reviews"], 0)
        different = {"conflicts": [r for r in report["conflicts"] if r["dropped"]["value"] != ["1"]]}
        self.assertEqual(collect_qa(current, different, frozenset(), decisions=[record])
                         ["reviews"]["scoped"][0]["reason"], "different_values")
        current["listings"] = []
        self.assertEqual(collect_qa(current, different, frozenset(), decisions=[record])
                         ["reviews"]["scoped"][0]["status"], "inactive")

    def test_canonical_disagreement_has_one_action_and_keeps_every_raw_claim(self):
        from scraper import qa_reporting as qa
        from scraper.site_data import collect_qa

        catalog, report = self.inputs()
        different_format = self.conflict("board", " 1 ", "tms:board")
        report["conflicts"].append(different_format)
        result = collect_qa(catalog, report, frozenset())
        self.assertEqual(result["summary"]["raw_spec_observations"]["conflicts"], 7)
        self.assertEqual(result["summary"]["distinct_disagreements"], 5)
        board_cases = [case for case in result["cases"]
                       if case["kind"] == "spec_conflict" and case["product_id"] == "board"]
        self.assertEqual(len({qa.disagreement_id(case) for case in board_cases}), 3)
        self.assertEqual(len(board_cases), 3)
        self.assertEqual(collect_qa(catalog, {"conflicts": list(reversed(report["conflicts"]))},
                                    frozenset()), result)
        first = next(case for case in board_cases if case["dropped"][0].strip() == "1")
        evidence = qa.evidence_by_field(report)
        receipt = qa.review_record(first, catalog, evidence, catalog["products"][0])
        self.assertIn("tms:board", [claim.get("listing_key") for claim in receipt["reviewed_scope"]])
        result = collect_qa(catalog, report, frozenset(), decisions=[receipt])
        dismissed = [case for case in result["cases"] if case.get("dismissed")]
        self.assertEqual([qa.disagreement_id(case) for case in dismissed], [qa.disagreement_id(first)])

    def test_expired_listing_does_not_reopen_a_review_on_the_remaining_disagreement(self):
        from scraper import qa_reporting as qa
        from scraper.site_data import collect_qa

        catalog, report = self.inputs()
        first = next(c for c in collect_qa(catalog, report, frozenset())["cases"]
                     if c.get("dropped") == ["1"])
        receipt = qa.review_record(first, catalog, qa.evidence_by_field(report), catalog["products"][0])
        catalog["listings"] = []
        result = collect_qa(catalog, report, frozenset(), decisions=[receipt])
        self.assertEqual(result["reviews"]["scoped"][0]["reason"], "listing_absent")
        self.assertEqual(result["summary"]["reopened_reviews"], 0)
        self.assertTrue(all(not case.get("dismissed") for case in result["cases"]))

    def test_older_public_sample_cannot_reopen_scoped_review_without_evidence(self):
        from scraper import qa_reporting as qa

        timestamp = "2026-12-06T07:30:00+00:00"
        catalog = {"generated_at": timestamp, "products": [self.board("p")]}
        sample = {"generated_at": timestamp, "cases": [{"kind": "spec_conflict",
                  "product_id": "p", "field": "m2_slots", "dismissed": True}]}
        data = {qa_tool.CATALOG: catalog, qa_tool.QA: sample}
        with patch.object(qa_tool, "_read", side_effect=lambda path, default: data.get(path, default)), \
                patch.object(qa, "read_json", return_value={}), patch.object(qa_tool, "_write") as write:
            with self.assertRaisesRegex(ValueError, "Public sample is read-only"):
                qa_tool.act({"action": "undismiss", "id": "spec_conflict|p|m2_slots"})
            write.assert_not_called()


    def test_m2_count_rejects_dimensions_generation_and_lane_width(self):
        from scraper.site_data import _trim_product
        from scraper.specs.legacy import to_attributes
        from scraper.specs.values import m2_slot_count

        for raw, expected in ((None, None), ("0", 0), ("0 slots", 0),
                              ("22110", None), ("4.0", None), ("PCIe 4.0 x4", None),
                              ("1 (PCIe 4.0 x4 and SATA modes)", 1),
                              ("2 + 1 (supports 22110)", 3),
                              ("3 חריצים: M.2_1 PCIe 5.0 x4", 3),
                              ("חריץ אחד PCIe 4.0 x4, תמיכה בכוננים בגודל 2280", 1),
                              (["1 x M.2 PCIe 5.0", "2 x M.2 PCIe 4.0"], 3),
                              (["1 x M.2 slot", "2 x M.2 slot (from chipset)"], None),
                              (["3", "4"], None)):
            with self.subTest(raw=raw):
                self.assertEqual(m2_slot_count(raw), expected)
        bad = parse_detail_specs("motherboard", {"מפרט": "M.2 PCIe: 4.0 x4", "M.2": "22110"})
        good = parse_detail_specs("motherboard", {
            "מפרט": "HDMI: 1; m.2: 3 חריצים: אחד PCIe 5.0 x4 ושניים PCIe 4.0 x4",
            "m.2": "3 חריצים: אחד PCIe 5.0 x4 ושניים PCIe 4.0 x4",
        })
        result = merge_facts("motherboard", {"m2_slots": bad["m2_slots"] + good["m2_slots"]})
        self.assertEqual(result.specs["m2_slots"], ["3"])
        self.assertEqual(result.sources["m2_slots"], "vendor")
        self.assertEqual(len(result.invalid), 2)
        evidence = good["m2_slots"][0].evidence
        assert evidence is not None
        self.assertIn("m.2: 3 חריצים", evidence["raw"])
        self.assertEqual(to_attributes("motherboard", result.specs)["m2_slots"], 3)
        self.assertNotIn("m2_slots", to_attributes("motherboard", {"m2_slots": ["PCIe 4.0 x4"]}))
        product = self.board(slots=result.specs["m2_slots"])
        product["attributes"] = to_attributes("motherboard", result.specs)
        self.assertEqual(_trim_product(product)["specs"]["m2_slots"], ["3"])


if __name__ == '__main__':
    unittest.main()
