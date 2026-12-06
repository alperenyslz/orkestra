"""Tests for ork-ds under the conductor policy: budgets from the policy, third_party_code, stderr warning from
ork-usage, SIGKILL of a stubborn old proxy. No network; fakes on PATH, temp ORK_CONF / ORK_POLICY / ORK_INSTRUMENTS."""
import json
import os
import signal
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from test_fix1 import Base, DS, FAKE_CLAUDE, FAKE_LITELLM, KEY, free_port  # noqa: E402

REG = """
    [instrument.acme]
    kind = "openai-api"
    roles = ["code", "review"]
    base_url = "https://x.example/v1"
    secret = "ACME_KEY"
    third_party = true
    models = { default = "m", expensive = ["m-big"] }
    price = { input = 1, output = 1 }
"""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class PolicyBase(Base):
    def set_policy(self, text):
        with open(self.policy, "w") as fh:
            fh.write(text)

    def dry(self, root, brief, **extra):
        out = os.path.join(os.path.dirname(brief), "t.out.md")
        env = dict(ORK_DS_INSTRUMENT="acme", ACME_KEY=KEY)
        env.update(extra)
        return self.sh(["bash", DS, "run", root, brief, out, "--dry-run"], **env)

    def spend(self, usd, run="r1"):
        row = {"ts": now(), "tool": "acme", "model": "m", "run": run, "prompt_tokens": int(usd * 10**6),
               "completion_tokens": 0}
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(row) + "\n")


class BudgetPolicyTest(PolicyBase):
    def setUp(self):
        super().setUp()
        self.write_reg(REG)
        self.root, self.brief = self.repo()

    def test_budget_comes_from_policy(self):
        self.spend(1.0)
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "on"\n[budget]\npaid_usd_per_run = 0.5\n')
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("REROUTE budget", p.stderr)
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "on"\n[budget]\npaid_usd_per_run = 5\n')
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("run 1.0000 of 5,", p.stdout)

    def test_day_budget_from_policy(self):
        self.spend(1.0, run="other")
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "on"\n[budget]\npaid_usd_per_day = 0.5\n')
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("last 24h", p.stderr)

    def test_env_cannot_raise_budget_but_can_lower(self):
        self.spend(1.0)
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "on"\n[budget]\npaid_usd_per_run = 0.5\n')
        p = self.dry(self.root, self.brief, ORK_DS_BUDGET_RUN="1000")
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("ignoring looser", p.stderr)
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "on"\n[budget]\npaid_usd_per_run = 5\n')
        p = self.dry(self.root, self.brief, ORK_DS_BUDGET_RUN="0.5")
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)

    def test_invalid_policy_stops(self):
        self.set_policy('autonomy = "nonsense"\n')
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)


class ThirdPartyTest(PolicyBase):
    def setUp(self):
        super().setUp()
        self.write_reg(REG)
        self.root, self.brief = self.repo()
        self.cfg = os.path.join(self.root, ".orkestra", "config.md")

    def policy_tp(self, value):
        self.set_policy('autonomy = "auto-local"\nthird_party_code = "%s"\n' % value)

    def config(self, text):
        with open(self.cfg, "w") as fh:
            fh.write(text)

    def test_off_refuses_even_when_repo_says_on(self):
        self.policy_tp("off")
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("REROUTE policy:", p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)

    def test_ask_needs_approval_unless_repo_on(self):
        self.policy_tp("ask")
        self.config("# nothing\n")
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("NEEDS APPROVAL:", p.stderr)
        self.assertIn("override third_party", p.stderr)
        self.config("deepseek: on\n")
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_ask_passes_with_recorded_approval(self):
        self.policy_tp("ask")
        self.config("# nothing\n")
        rd = os.path.dirname(self.brief)
        a = subprocess.run([sys.executable, os.path.join(os.path.dirname(DS), "ork-approve"), rd, "override",
                            "third_party", "yes send it to acme"], capture_output=True, text=True)
        self.assertEqual(a.returncode, 0, a.stderr)
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_on_allows(self):
        self.policy_tp("on")
        self.config("# nothing\n")
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_repo_cannot_loosen_policy_off(self):
        self.policy_tp("off")
        self.config("deepseek: on\nthird_party_code: on\n")
        p = self.dry(self.root, self.brief)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)


class AutonomyGateTest(PolicyBase):
    def test_run_needs_plan_approval_under_plan_approve(self):
        self.write_reg(REG)
        root, brief = self.repo()
        self.set_policy('autonomy = "plan-approve"\nthird_party_code = "on"\n')
        p = self.dry(root, brief)
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("ork-approve", p.stderr)


class WarningVisibleTest(PolicyBase):
    def test_unpriced_model_warning_reaches_stderr(self):
        self.write_reg("""
            [instrument.acme]
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://x.example/v1"
            secret = "ACME_KEY"
            models = { default = "m" }
        """)
        root, brief = self.repo()
        p = self.dry(root, brief)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("ork-usage: no price for paid instrument 'acme'", p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)


class StubbornProxyTest(PolicyBase):
    def test_sigterm_ignoring_proxy_is_sigkilled_then_replaced(self):
        self.fake("claude", FAKE_CLAUDE)
        self.fake("litellm", FAKE_LITELLM)
        port = free_port()
        self.write_reg(REG.replace('base_url = "https://x.example/v1"',
                                   'base_url = "https://x.example/v1"\n    proxy_port = %d' % port))
        root, brief = self.repo()
        # a stubborn old proxy, detached so it is not our zombie once killed
        code = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)"
        pid = int(subprocess.check_output(["sh", "-c", "%s -c '%s' >/dev/null 2>&1 & echo $!" % (sys.executable, code)],
                                          universal_newlines=True).strip())
        self.addCleanup(lambda: os.kill(pid, signal.SIGKILL) if self.alive(pid) else None)
        pxdir = os.path.join(self.conf, "proxy", "acme")
        os.makedirs(pxdir)
        with open(os.path.join(pxdir, "proxy.pid"), "w") as fh:
            fh.write(str(pid))
        time.sleep(0.3)
        self.assertTrue(self.alive(pid))
        out = os.path.join(os.path.dirname(brief), "t.out.md")
        p = self.sh(["bash", DS, "run", root, brief, out], ORK_DS_INSTRUMENT="acme", ACME_KEY=KEY,
                    ORK_PROXY_TERM_WAIT="1", ORK_DS_USER_OK="")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        deadline = time.time() + 5
        while self.alive(pid) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(self.alive(pid), "stubborn proxy still alive")
        self.assertEqual(self.log_text().count("LITELLM"), 1)

    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


if __name__ == "__main__":
    unittest.main()
