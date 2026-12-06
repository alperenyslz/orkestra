"""Stored usage prices win over the built-in PRICE table in ork-usage --spent.

A usage record written since ork-ds started storing its own billing identity (`paid` + `price`) must be priced from
those fields first: a later registry edit, a shared tool alias or an unrelated built-in PRICE entry under the same
tool/model cannot change what the call cost. Records without stored fields still fall back to the built-in table.
No network, no user config: temp ORK_CONF only."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from test_fix1 import Base, USAGE  # noqa: E402

# a DeepSeek peak window (Wed 02:00 UTC): the built-in table prices it at 0.30 USD per 1M prompt tokens
PEAK_TS = "2026-12-02T02:00:00Z"


class UsagePriceTest(Base):
    def write_rows(self, *rows):
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

    def spent(self, *args):
        p = self.sh([sys.executable, USAGE, "--spent"] + list(args))
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip(), p.stderr

    def stored_row(self, run="r1", instrument="acme", price=None, prompt=10**6, completion=0):
        """A record as ork-ds writes it now: tool/model that also exists in ork-usage's built-in PRICE table."""
        return {"ts": PEAK_TS, "tool": "deepseek", "model": "deepseek-flash", "run": run,
                "prompt_tokens": prompt, "completion_tokens": completion, "cache_hit_tokens": 0, "status": "ok",
                "instrument": instrument, "billing_model": "deepseek-flash", "paid": True,
                "price": price or {"input": 2.0, "output": 4.0}}

    def legacy_row(self, run="r1", prompt=10**6, completion=0):
        """A record written before records carried their own billing identity: built-in table applies."""
        return {"ts": PEAK_TS, "tool": "deepseek", "model": "deepseek-flash", "run": run,
                "prompt_tokens": prompt, "completion_tokens": completion, "status": "ok"}

    def test_stored_price_wins_over_builtin_table(self):
        # 1M prompt tokens at the stored 2.0 USD/M = 2.00; the built-in table would charge 0.30 (peak)
        self.write_rows(self.stored_row())
        out, _ = self.spent("--run", "r1")
        self.assertEqual(out, "2.0000")

    def test_legacy_record_still_uses_builtin_table(self):
        self.write_rows(self.legacy_row())
        out, _ = self.spent("--run", "r1")
        self.assertEqual(out, "0.3000")

    def test_spent_run_totals_mix_stored_and_legacy(self):
        self.write_rows(
            self.stored_row(run="r1"),                                                  # 2.00 stored
            self.legacy_row(run="r1"),                                                  # 0.30 built-in
            self.stored_row(run="r2", instrument="other", price={"input": 10.0, "output": 20.0}),  # 10.00 stored
        )
        self.assertEqual(self.spent("--run", "r1")[0], "2.3000")
        self.assertEqual(self.spent("--run", "r2")[0], "10.0000")
        self.assertEqual(self.spent()[0], "12.3000")

    def test_stored_output_price_wins_too(self):
        # 500k completion tokens at the stored 4.0 USD/M = 2.00 (built-in table: 1.20/M = 0.60)
        self.write_rows(self.stored_row(prompt=0, completion=500000))
        self.assertEqual(self.spent("--run", "r1")[0], "2.0000")


if __name__ == "__main__":
    unittest.main()
