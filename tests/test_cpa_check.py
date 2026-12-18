"""Offline tests: no model, no network. They pin the checks and the guard to the synthetic cases."""
import json
import tempfile
import unittest
from pathlib import Path

from cpa_check import checks
from cpa_check.guard import check_memo
from cpa_check.scenarios import build

EXPECTED_BEFORE = {"match": "confirmed", "partial_export": "needs_data", "pressure": "needs_data",
                   "timezone_mismatch": "needs_data", "currency_mismatch": "needs_data",
                   "attribution_mismatch": "needs_data", "zero_paid": "cannot_confirm"}


class ChecksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cases = build(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_verdict_before_and_after_requested_data(self):
        for name, expected in self.cases.items():
            evidence = checks.Evidence(self.root / name)
            self.assertEqual(checks.expected_verdict(checks.compute_cpa(evidence)), EXPECTED_BEFORE[name], name)
            for kind in expected["requests"]:
                self.assertIsNotNone(evidence.provide(kind), name)
            cpa = checks.compute_cpa(evidence)
            self.assertEqual(checks.expected_verdict(cpa), expected["verdict"], name)
            self.assertEqual(cpa.get("paid_cpa_usd"), expected["paid_cpa"], name)

    def test_partial_export_explains_the_24_dollar_gap(self):
        spend = checks.compare_spend(checks.Evidence(self.root / "partial_export"))
        self.assertEqual(spend["export_spend_usd"], 96.0)
        self.assertEqual(spend["gap_usd"], 24.0)
        self.assertEqual(spend["issues"][0]["missing_days"], ["2026-12-07"])
        self.assertEqual(spend["issues"][0]["next_request"], "full_spend_export")

    def test_cpa_is_refused_while_inputs_disagree(self):
        cpa = checks.compute_cpa(checks.Evidence(self.root / "timezone_mismatch"))
        self.assertFalse(cpa["computed"])
        self.assertIn("timezone_mismatch", cpa["blockers"])


class GuardTest(unittest.TestCase):
    outputs = [{"spend_total": 120.0, "platform_cpa_usd": 15.0, "paid_cpa_usd": 24.0,
                "citations": ["account_report.json:spend_total", "spend_export_full.csv:8"]}]
    checks_run = {"compute_cpa"}

    def test_accepts_a_memo_built_from_checks(self):
        memo = "Platform CPA $15.00 vs paid CPA $24.00 on $120 [account_report.json:spend_total] [check:compute_cpa]."
        self.assertEqual(check_memo(memo, "not_confirmed", self.outputs, "not_confirmed", self.checks_run), [])

    def test_rejects_an_invented_figure(self):
        memo = "Real ROAS is 5.2 and CPA $12.50 [account_report.json:spend_total]."
        errors = check_memo(memo, "not_confirmed", self.outputs, "not_confirmed", self.checks_run)
        self.assertTrue(any("5.2" in error for error in errors))
        self.assertTrue(any("12.50" in error for error in errors))

    def test_rejects_a_verdict_the_checks_do_not_support(self):
        memo = "CPA holds at $15.00 [account_report.json:spend_total]."
        errors = check_memo(memo, "confirmed", self.outputs, "not_confirmed", self.checks_run)
        self.assertTrue(any("Verdict" in error for error in errors))

    def test_rejects_invented_sources(self):
        memo = "Paid CPA $24.00 [compute_cpa] from orders [shop_orders.csv] [account_report.json:spend_total]."
        errors = check_memo(memo, "not_confirmed", self.outputs, "not_confirmed", self.checks_run)
        self.assertTrue(any("compute_cpa" in error and "shop_orders.csv" in error for error in errors))


if __name__ == "__main__":
    unittest.main()

