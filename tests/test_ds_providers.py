"""Tests for ork-ds registry providers (owner t5). No network, no real claude/litellm calls."""
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
DS = os.path.join(KIT, "bin", "ork-ds")

REGISTRY = textwrap.dedent("""
    [conductor]
    host = "claude-code"

    [instrument.deepseek]
    kind        = "builtin"
    command     = "ork-ds"
    roles       = ["code", "review"]
    tools       = ["deepseek", "deploy-code"]
    third_party = true
    models      = { default = "deepseek-flash", expensive = ["deepseek-v4-pro"] }

    [instrument.zed]
    kind        = "anthropic-api"
    roles       = ["code"]
    base_url    = "https://api.zed.example/anthropic"
    secret      = "ORKTEST_ZED_KEY"
    secret_service = "orkestra-test-nonexistent-zed"
    third_party = true
    models      = { default = "zed-1", expensive = ["zed-big*"] }

    [instrument.oai]
    kind        = "openai-api"
    roles       = ["code"]
    base_url    = "https://api.oai.example/v1"
    secret      = "ORKTEST_OAI_KEY"
    secret_service = "orkestra-test-nonexistent-oai"
    models      = { default = "oai-model" }

    [instrument.revonly]
    kind        = "anthropic-api"
    roles       = ["review"]
    base_url    = "https://api.rev.example/anthropic"
    secret      = "ORKTEST_REV_KEY"
    secret_service = "orkestra-test-nonexistent-rev"
    models      = { default = "rev-1" }
""")

FAKE_KEY = "FAKE-secret-value-123"


class DsProvidersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-ds-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.policy = os.path.join(self.tmp, "policy.toml")
        with open(self.policy, "w") as fh:
            fh.write('autonomy = "auto-local"\nthird_party_code = "on"\n')
        self.reg = os.path.join(self.tmp, "instruments.toml")
        with open(self.reg, "w") as fh:
            fh.write(REGISTRY)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ORK_", "ORKTEST_")) and k not in ("DEEPSEEK_API_KEY", "DEPLOY_API_KEY")}
        env.update(ORK_CONF=self.conf, ORK_INSTRUMENTS=self.reg, ORK_IDLE="0", HOME=self.tmp, ORK_POLICY=self.policy)
        env.update(extra)
        return env

    def ds(self, *args, **extra):
        return subprocess.run(["bash", DS] + list(args), env=self.env(**extra), cwd=self.tmp,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def repo(self, deepseek_off=False):
        root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(root, ".orkestra"))
        g = ["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.check_call(["git", "init", "-q", root])
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write("deepseek: off\n" if deepseek_off else "deepseek: on\n")
        brief = os.path.join(self.tmp, "brief.md")
        with open(brief, "w") as fh:
            fh.write("# t\n\n## Acceptance check\n```\ntrue\n```\n")
        subprocess.check_call(g + ["add", "-A"])
        subprocess.check_call(g + ["commit", "-q", "-m", "init"])
        return root, brief

    def test_default_lists_deploy_then_deepseek(self):
        r = self.ds("providers")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [l.split("\t") for l in r.stdout.splitlines()]
        self.assertEqual([x[0] for x in rows], ["deploy", "deepseek"])
        for row in rows:
            self.assertEqual(len(row), 5)
            self.assertIn(row[4], ("key:present", "key:missing"))
        self.assertEqual(rows[1][2], "https://api.deepseek.com/anthropic")

    def test_default_deepseek_first_and_pro(self):
        r = self.ds("providers", ORK_DS_PROVIDER="deepseek-first", ORK_DS_MODEL="deepseek-v4-pro")
        self.assertEqual([l.split("\t")[0] for l in r.stdout.splitlines()], ["deepseek", "deploy"])
        self.assertIn("deepseek-v4-pro", r.stdout)

    def test_default_works_without_registry_entry(self):
        r = self.ds("providers", ORK_INSTRUMENTS=os.path.join(self.tmp, "nope.toml"))
        self.assertEqual([l.split("\t")[0] for l in r.stdout.splitlines()], ["deploy", "deepseek"])

    def test_anthropic_api_line_missing_and_present(self):
        r = self.ds("providers", "--instrument", "zed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "zed\tanthropic-api\thttps://api.zed.example/anthropic\tzed-1\tkey:missing\n")
        r = self.ds("providers", "--instrument", "zed", ORKTEST_ZED_KEY=FAKE_KEY)
        self.assertEqual(r.stdout, "zed\tanthropic-api\thttps://api.zed.example/anthropic\tzed-1\tkey:present\n")
        self.assertNotIn(FAKE_KEY, r.stdout + r.stderr)

    def test_openai_api_line(self):
        r = self.ds("providers", "--instrument", "oai", ORKTEST_OAI_KEY=FAKE_KEY)
        self.assertEqual(r.stdout, "oai\topenai-api\thttps://api.oai.example/v1\toai-model\tkey:present\n")
        self.assertNotIn(FAKE_KEY, r.stdout + r.stderr)

    def test_instrument_via_env(self):
        r = self.ds("providers", ORK_DS_INSTRUMENT="oai")
        self.assertTrue(r.stdout.startswith("oai\topenai-api\t"), r.stdout)

    def test_unknown_instrument_fails(self):
        r = self.ds("providers", "--instrument", "ghost")
        self.assertNotEqual(r.returncode, 0)

    def test_missing_key_exit_4_names_var_not_value(self):
        root, brief = self.repo()
        out = os.path.join(self.tmp, "out", "o.md")
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="zed")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("ORKTEST_ZED_KEY", r.stderr)
        self.assertIn("orkestra-test-nonexistent-zed", r.stderr)

    def test_third_party_refuses_when_deepseek_off(self):
        root, brief = self.repo(deepseek_off=True)
        out = os.path.join(self.tmp, "out", "o.md")
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="zed", ORKTEST_ZED_KEY=FAKE_KEY)
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertIn("deepseek: off", r.stderr)
        self.assertNotIn(FAKE_KEY, r.stdout + r.stderr)

    def test_non_third_party_ignores_deepseek_off(self):
        root, brief = self.repo(deepseek_off=True)
        out = os.path.join(self.tmp, "out", "o.md")
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=FAKE_KEY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(FAKE_KEY, r.stdout + r.stderr)

    def test_expensive_model_needs_justify(self):
        root, brief = self.repo()
        out = os.path.join(self.tmp, "out", "o.md")
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="zed",
                    ORKTEST_ZED_KEY=FAKE_KEY, ORK_DS_MODEL="zed-big-2")
        self.assertEqual(r.returncode, 2, r.stderr)
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="zed",
                    ORKTEST_ZED_KEY=FAKE_KEY, ORK_DS_MODEL="zed-big-2", ORK_DS_JUSTIFY="needed")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_role_enforced(self):
        root, brief = self.repo()
        out = os.path.join(self.tmp, "out", "o.md")
        r = self.ds("run", "--dry-run", root, brief, out, ORK_DS_INSTRUMENT="revonly", ORKTEST_REV_KEY=FAKE_KEY)
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_no_key_in_proxy_config_code(self):
        with open(DS) as fh:
            src = fh.read()
        self.assertIn("api_key: os.environ/$PX_VAR", src)
        self.assertNotIn("api_key: $", src)
        self.assertIn("~/.config/orkestra", src)  # deny list kept


if __name__ == "__main__":
    unittest.main()
