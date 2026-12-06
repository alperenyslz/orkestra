"""Regression tests for the fix2 review findings (ork-or policy, proxy lifetime, stored usage prices, finite
prices, Deploy proxy fingerprint, Gemini review role). No network: fakes on PATH, temp ORK_CONF / ORK_INSTRUMENTS."""
import json
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from test_fix1 import (Base, BIN, DS, EXAMPLE, FAKE_CLAUDE, FAKE_LITELLM, KEY, RUN, USAGE, free_port,  # noqa: E402
                       private_bin, _ork_registry)

# reports big token counts (4.0 USD at input 2 / output 4 per M) and can be held until HOLD file disappears
FAKE_CLAUDE_BIG = """#!/usr/bin/env bash
echo "MODEL=${ANTHROPIC_MODEL:-} TOKEN=${ANTHROPIC_AUTH_TOKEN:-}" >> "$FAKE_LOG"
cat >/dev/null
while [ -n "${CLAUDE_HOLD:-}" ] && [ -e "$CLAUDE_HOLD" ]; do sleep 0.1; done
echo '{"result":"done","usage":{"input_tokens":1000000,"output_tokens":500000},"is_error":false}'
"""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class OrkOrPolicyTest(Base):
    def setUp(self):
        super().setUp()
        # ork-run identifies ork-or by resolved path ($BIN/ork-or), so the fake replaces a copied bin/ork-or
        self.kbin = private_bin(self.tmp)
        fake = os.path.join(self.kbin, "ork-or")
        os.unlink(fake)
        with open(fake, "w") as fh:
            fh.write("#!/usr/bin/env bash\necho \"args=$*\" > \"$FAKE_LOG\"\n")
        os.chmod(fake, 0o755)
        self.write_reg('[instrument.ork-or]\nkind = "builtin"\ncommand = "%s"\nroles = ["text"]\n' % fake)

    def run_or(self, cfg, **env):
        self.n = getattr(self, "n", 0) + 1
        root, brief = self.repo(name="repo%d" % self.n)
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write(cfg)
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        return self.sh(["bash", os.path.join(self.kbin, "ork-run"), "ork-or", "run", root, brief, out], **env)

    def test_cheap_text_off_refuses_before_dispatch(self):
        p = self.run_or("cheap_text: off\n")
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertIn("REROUTE policy:", p.stderr)
        self.assertEqual(self.log_text(), "")
        p = self.run_or("cheap_text: off\n", ORK_OR_FORCE="1")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_deepseek_off_forces_openrouter_only(self):
        p = self.run_or("deepseek: off\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--provider openrouter", self.log_text())
        p = self.run_or("deepseek: on\n")
        self.assertNotIn("--provider", self.log_text())


class ProxyLifetimeTest(Base):
    def setUp(self):
        super().setUp()
        self.fake("claude", FAKE_CLAUDE_BIG)
        self.fake("litellm", FAKE_LITELLM)
        self.port = free_port()
        self.write_reg("""
            [instrument.oai]
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://hosted.example/v1"
            secret = "ORKTEST_OAI_KEY"
            proxy_port = %d
            models = { default = "small" }
            price = { input = 2.0, output = 4.0 }
        """ % self.port)

    def start(self, root, brief, n, model, **extra):
        env = self.env(ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=KEY, ORK_DS_MODEL=model,
                       ORK_DS_BUDGET_RUN="1000", ORK_DS_BUDGET_DAY="1000", **extra)
        return subprocess.Popen(["bash", DS, "run", root, brief, os.path.join(self.tmp, "o%d.md" % n)], env=env,
                                cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def wait_for(self, text, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if text in self.log_text():
                return
            time.sleep(0.1)
        self.fail("timeout waiting for %r in %r" % (text, self.log_text()))

    def test_running_request_keeps_its_model_and_key(self):
        root, brief = self.repo()
        hold = os.path.join(self.tmp, "hold")
        open(hold, "w").close()
        a = self.start(root, brief, 1, "small", CLAUDE_HOLD=hold)
        self.wait_for("MODEL=ork-oai")  # A's claude is running, holding its proxy
        b = self.start(root, brief, 2, "large", ORK_PROXY_WAIT="120")
        time.sleep(5)  # B must wait: replacing the proxy now would swap A's model and master key
        self.assertIsNone(b.poll(), "B must wait for A to finish")
        cfg = self.find_files("config.yaml")[0]
        self.assertIn("openai/small", open(cfg).read())
        self.assertEqual(self.log_text().count("LITELLM"), 1)
        first_master = [l for l in self.log_text().splitlines() if l.startswith("LITELLM")][0].split("master=")[1].split()[0]
        os.remove(hold)
        out_a, err_a = a.communicate(timeout=120)
        out_b, err_b = b.communicate(timeout=120)
        self.assertEqual(a.returncode, 0, out_a + err_a)
        self.assertEqual(b.returncode, 0, out_b + err_b)
        lines = self.log_text().splitlines()
        starts = [l for l in lines if l.startswith("LITELLM")]
        self.assertEqual(len(starts), 2, starts)
        tokens = [l.split("TOKEN=")[1] for l in lines if "TOKEN=" in l]
        self.assertEqual(tokens[0], first_master, "A used the key of the proxy it started with")
        self.assertNotEqual(tokens[1], first_master)
        self.assertIn("openai/large", open(cfg).read())
        rows = [json.loads(l) for l in open(os.path.join(self.conf, "usage.jsonl"))]
        self.assertEqual(sorted(r["billing_model"] for r in rows), ["large", "small"])

    def test_marker_of_dead_process_does_not_block(self):
        root, brief = self.repo()
        p = self.start(root, brief, 1, "small")
        p.communicate(timeout=120)
        use = os.path.join(os.path.dirname(self.find_files("master.key")[0]), "use")
        self.assertEqual(os.listdir(use), [], "marker released after the request")
        with open(os.path.join(use, "999999"), "w"):
            pass
        p = self.start(root, brief, 2, "large", ORK_PROXY_WAIT="30")
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        self.assertEqual(self.log_text().count("LITELLM"), 2)


class DeployFingerprintTest(Base):
    def test_deploy_proxy_reused_then_restarted_on_change(self):
        self.fake("claude", FAKE_CLAUDE)
        self.fake("litellm", FAKE_LITELLM)
        self.write_reg('[instrument.other]\nkind = "cli"\nrun = "true"\n')
        root, brief = self.repo()
        port = str(free_port())

        def run(n, **e):
            env = dict(ORK_DS_PROVIDER="deploy", DEPLOY_API_KEY=KEY, ORK_DEPLOY_PROXY_PORT=port,
                       ORK_DS_BUDGET_RUN="1000", ORK_DS_BUDGET_DAY="1000")
            env.update(e)
            return self.sh(["bash", DS, "run", root, brief, os.path.join(self.tmp, "d%d.md" % n)], **env)
        for n, kw, want in ((1, {}, 1), (2, {}, 1), (3, {"ORK_DEPLOY_BASE": "http://127.0.0.1:9/v1"}, 2),
                            (4, {"ORK_DEPLOY_BASE": "http://127.0.0.1:9/v1", "DEPLOY_API_KEY": KEY + "-r"}, 3)):
            p = run(n, **kw)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual(self.log_text().count("LITELLM"), want, (n, self.log_text()))
        for f in self.find_files("proxy.fingerprint"):
            self.assertNotIn(KEY, open(f).read())
        self.assertNotIn(KEY, "\n".join(l for l in self.log_text().splitlines() if l.startswith("LITELLM")))


class StoredPriceTest(Base):
    REG = """
        [instrument.%s]
        kind = "openai-api"
        base_url = "https://acme.example/v1"
        secret = "ACME_KEY"
        tools = ["shared"]
        roles = ["code"]
        models = { default = "paid-model" }
        price = { input = 2.0, output = 4.0 }
    """

    def spent(self, **e):
        p = self.sh([sys.executable, USAGE, "--spent", "--days", "1"], **e)
        return p.stdout.strip(), p.stderr

    def test_price_and_identity_stored_and_survive_registry_edits(self):
        self.fake("claude", FAKE_CLAUDE_BIG)
        self.fake("litellm", FAKE_LITELLM)
        self.write_reg(self.REG % "acme" + '\nproxy_port = %d\n' % free_port())
        root, brief = self.repo()
        p = self.sh(["bash", DS, "run", root, brief, os.path.join(self.tmp, "o.md")], ORK_DS_INSTRUMENT="acme",
                    ACME_KEY=KEY, ORK_DS_BUDGET_RUN="1000", ORK_DS_BUDGET_DAY="1000")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        rec = json.loads(open(os.path.join(self.conf, "usage.jsonl")).read().splitlines()[-1])
        self.assertEqual((rec["instrument"], rec["billing_model"], rec["paid"]), ("acme", "paid-model", True))
        self.assertEqual(rec["price"], {"input": 2.0, "output": 4.0})
        self.assertNotIn(KEY, json.dumps(rec))
        self.assertEqual(self.spent()[0], "4.0000")
        # rename the instrument, and let another one claim the same tool alias at a different price
        self.write_reg((self.REG % "renamed").replace("2.0", "0.1").replace("4.0", "0.1") + (self.REG % "acme2").replace("2.0", "0.01"))
        self.assertEqual(self.spent()[0], "4.0000")
        self.write_reg('[instrument.zzz]\nkind = "cli"\nrun = "true"\n')
        self.assertEqual(self.spent()[0], "4.0000")

    def test_legacy_records_are_priced_with_todays_rules_and_flagged(self):
        self.write_reg(self.REG % "acme")
        row = {"ts": now(), "tool": "shared", "model": "acme/paid-model", "run": "r1", "prompt_tokens": 10**6,
               "completion_tokens": 0, "status": "ok"}
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(row) + "\n")
        out, err = self.spent()
        self.assertEqual(out, "2.0000")
        self.assertIn("legacy", err)

    def test_stored_free_record_costs_nothing(self):
        self.write_reg(self.REG % "acme")
        row = {"ts": now(), "tool": "shared", "model": "m", "prompt_tokens": 10**6, "completion_tokens": 0,
               "instrument": "gone", "billing_model": "m", "paid": False}
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(row) + "\n")
        self.assertEqual(self.spent()[0], "0.0000")


class FinitePriceTest(Base):
    def test_registry_rejects_non_finite_and_negative_prices(self):
        for bad in (float("nan"), float("inf"), float("-inf"), -1):
            raw = {"instrument": {"a": {"kind": "builtin", "command": "x", "price": {"input": bad, "output": 75}}}}
            self.assertTrue(_ork_registry.validate(raw), bad)
            raw = {"instrument": {"a": {"kind": "builtin", "command": "x", "price": {"input": 1, "output": 1, "cache_hit": bad}}}}
            self.assertTrue(_ork_registry.validate(raw), bad)

    def test_toml_nan_price_fails_validation_command(self):
        self.write_reg('[instrument.a]\nkind = "openai-api"\nbase_url = "https://x.example"\nsecret = "K"\n'
                       'price = { input = nan, output = 75 }\n')
        p = self.sh([sys.executable, os.path.join(BIN, "ork-registry"), "validate"])
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)

    def test_unknown_price_env_must_be_finite_and_non_negative(self):
        self.write_reg('[instrument.acme]\nkind = "openai-api"\nbase_url = "https://x.example"\nsecret = "K"\n')
        row = {"ts": now(), "tool": "acme", "model": "m", "prompt_tokens": 10**6, "completion_tokens": 0}
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(row) + "\n")
        for bad in ("nan,1", "inf,1", "1,nan", "-1,1"):
            p = self.sh([sys.executable, USAGE, "--spent", "--days", "1"], ORK_UNKNOWN_PRICE=bad)
            self.assertEqual(p.stdout.strip(), "15.0000", bad)
        p = self.sh([sys.executable, USAGE, "--spent", "--days", "1"], ORK_UNKNOWN_PRICE="1,1")
        self.assertEqual(p.stdout.strip(), "1.0000")

    def test_guard_refuses_non_finite_total(self):
        self.fake("claude", FAKE_CLAUDE)
        self.write_reg('[instrument.acme]\nkind = "openai-api"\nbase_url = "https://x.example"\nsecret = "ACME_KEY"\n'
                       'roles = ["code"]\nmodels = { default = "m" }\nprice = { input = 1, output = 1 }\n')
        root, brief = self.repo()
        row = {"ts": now(), "tool": "acme", "model": "m", "run": "r1", "prompt_tokens": float("nan"),
               "completion_tokens": 0}
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(row) + "\n")
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        p = self.sh(["bash", DS, "run", root, brief, out, "--dry-run"], ORK_DS_INSTRUMENT="acme", ACME_KEY=KEY)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("\nREROUTE budget:", "\n" + p.stderr)
        # a non-finite budget is refused too
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write("")
        p = self.sh(["bash", DS, "run", root, brief, out, "--dry-run"], ORK_DS_INSTRUMENT="acme", ACME_KEY=KEY,
                    ORK_DS_BUDGET_DAY="nan")
        # the budget now comes from the policy: a non-finite env value is an invalid policy input (exit 1), never a pass
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)


class GeminiReviewRoleTest(unittest.TestCase):
    def test_gemini_has_no_review_role_or_strengths(self):
        reg = _ork_registry.load(EXAMPLE)
        g = reg["instruments"]["gemini"]
        self.assertNotIn("review", g["roles"])
        self.assertFalse([s for s in g["strengths"] if s.startswith("review")])
        reg["instruments"]["gemini"]["enabled"] = True
        for s in (None, "review-small", "review-large"):
            names = [i["name"] for i in _ork_registry.instruments(reg, role="review", strength=s)]
            self.assertNotIn("gemini", names)


if __name__ == "__main__":
    unittest.main()
