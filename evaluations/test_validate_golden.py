"""Corrupt copies in memory. Never edit the source cases or launch a portal."""

import unittest

from validate_golden import DATASET, RUBRIC, check_rubric, parse, validate


class GoldenFixturesTest(unittest.TestCase):
    def setUp(self):
        self.raw = DATASET.read_bytes()
        self.pack = parse(self.raw)
        self.cases = {case["id"]: case for case in self.pack["cases"]}

    def invalid(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            validate(self.pack)

    def test_pack_and_review_index(self):
        validate(self.pack)
        check_rubric(self.raw, RUBRIC.read_text())

    def test_duplicate_json_key(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            parse('{"limit_cents":100,"limit_cents":200}')

    def test_wrong_count(self):
        self.pack["cases"].pop()
        self.invalid("minItems")

    def test_duplicate_id(self):
        self.cases["G02"]["id"] = "G01"
        self.invalid("duplicate case ID")

    def test_renaming_a_case_does_not_make_a_new_input(self):
        policy = self.cases["G03"]["policy"]
        policy.update(limit_cents=4987500, effective_date="2026-01-01")
        self.invalid("duplicate customer input")

    def test_unsafe_asset_path(self):
        self.pack["assets"]["photos"]["front"]["path"] = "../outside.webp"
        self.invalid("schema violation")

    def test_changed_photo(self):
        self.pack["assets"]["photos"]["side"]["sha256"] = "a" * 64
        self.invalid("checksum mismatch")

    def test_changed_catalog(self):
        self.pack["assets"]["catalog"]["sha256"] = "b" * 64
        self.invalid("checksum mismatch")

    def test_unexpected_field(self):
        self.cases["G14"]["notes"] = "unreviewed"
        self.invalid("additionalProperties")

    def test_bad_policy_date(self):
        self.cases["G07"]["policy"]["expiration_date"] = "2026-02-30"
        self.invalid("G07")

    def test_wrong_vehicle_in_positive_case(self):
        self.cases["G01"]["vehicle"]["vin"] = "DEMO-99"
        self.invalid("VIN reference mismatch")

    def test_early_exit_cannot_require_and_forbid_a_tool(self):
        self.pack["paths"]["one_photo"]["forbidden_tools"].append("check_photos")
        self.invalid("contradictory")

    def test_unknown_path(self):
        self.cases["G01"]["turns"][0]["permitted_paths"] = ["unknown"]
        self.invalid("unknown path")

    def test_order_matters(self):
        self.pack["paths"]["submitted"]["agents"].reverse()
        self.invalid("agent order")

    def test_missing_view(self):
        self.cases["G11"]["turns"][1]["photos"] = []
        self.invalid("insufficient views")

    def test_changed_payload_for_receipt(self):
        self.cases["G19"]["turns"][1]["text"] += " Changed."
        self.invalid("invalid receipt replay")

    def test_nonexistent_profile(self):
        self.cases["G17"]["script"]["vision"] = "unavailable"
        self.invalid("unknown vision fixture")

    def test_inferred_part_charged(self):
        self.cases["G17"]["expected"]["pricing"]["claimed_only"].append("engine")
        self.invalid("provenance mismatch")

    def test_wrong_policy_cap(self):
        self.cases["G16"]["expected"]["pricing"]["insurable_cents"] += 1
        self.invalid("inconsistent cap")

    def test_missing_hard_signal(self):
        self.cases["G18"]["expected"]["hard_signals"] = []
        self.invalid("lacks a hard signal")

    def test_stale_answer_key(self):
        with self.assertRaisesRegex(ValueError, "dataset changed"):
            check_rubric(self.raw + b" ", RUBRIC.read_text())

    def test_incomplete_review_index(self):
        with self.assertRaisesRegex(ValueError, "rubric index"):
            check_rubric(self.raw, RUBRIC.read_text().replace("| G20 |", "| G01 |"))
