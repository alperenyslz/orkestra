"""Regression tests for the phase 2 review findings (one writer slot per dispatch, repo-tightened gates for ork-ds,
third_party_code everywhere, task id from the output name, approval target injection, secrets file safety, ork-or keys,
writer slot after the quota gate). No network: fake binaries on PATH, temp ORK_CONF / ORK_POLICY / ORK_INSTRUMENTS."""
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from test_fix1 import BIN, Base, DS, EXAMPLE, FAKE_CLAUDE, KEY, RUN  # noqa: E402

sys.path.insert(0, BIN)
import _ork_secrets  # noqa: E402

APPROVE = os.path.join(BIN, "ork-approve")
ZED = """
    [instrument.zed]
    kind = "anthropic-api"
    roles = ["code", "review"]
    base_url = "https://api.zed.example/anthropic"
    secret = "ORKTEST_ZED_KEY"
    third_party = false
    models = { default = "zed-1", expensive = ["zed-big"] }
"""


class Fix1bBase(Base):
    def policy_text(self, text):
        with open(self.policy, "w") as fh:
            fh.write(text)

    def use_example(self):
        with open(EXAMPLE) as src, open(self.reg, "w") as fh:
            fh.write(src.read())

    def out_for(self, brief, name="t.out.md"):
        return os.path.join(os.path.dirname(brief), name)


class WriterSlotTest(Fix1bBase):
    def setUp(self):
        super().setUp()
        self.fake("claude", FAKE_CLAUDE)
        self.write_reg(ZED)
        self.root, self.brief = self.repo()
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "on"\nmax_parallel_writers = 1\n'
                         '[budget]\nexpensive_calls_per_run = 5\n')

    def test_ork_run_to_ork_ds_takes_one_slot(self):
        p = self.sh(["bash", RUN, "zed", "run", self.root, self.brief, self.out_for(self.brief)],
                    ORKTEST_ZED_KEY=KEY, ORK_WRITER_WAIT="2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("REROUTE writers", p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)

    def test_builtin_deepseek_through_ork_run_takes_one_slot(self):
        self.use_example()
        self.fake("env", "#!/usr/bin/env bash\nexec /usr/bin/env \"$@\"\n")
        p = self.sh(["bash", RUN, "deepseek", "run", self.root, self.brief, self.out_for(self.brief)],
                    DEEPSEEK_API_KEY=KEY, ORK_DS_PROVIDER="deepseek", ORK_DS_BUDGET_RUN="100",
                    ORK_DS_BUDGET_DAY="100", ORK_WRITER_WAIT="2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("REROUTE writers", p.stderr)

    def test_slot_not_taken_before_quota_refusal(self):
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "on"\nmax_parallel_writers = 1\n'
                         '[budget]\nexpensive_calls_per_run = 0\n')
        sleeper = subprocess.Popen(["sleep", "30"])
        self.addCleanup(sleeper.kill)
        wdir = os.path.join(self.conf, "writers")
        os.makedirs(wdir)
        with open(os.path.join(wdir, "%d.other" % sleeper.pid), "w") as fh:
            fh.write("%d\n" % sleeper.pid)
        t0 = time.time()
        p = self.sh(["bash", RUN, "zed", "run", self.root, self.brief, self.out_for(self.brief)],
                    ORKTEST_ZED_KEY=KEY, ORK_WRITER_WAIT="20", ORK_RUN_MODEL="zed-big")
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertLess(time.time() - t0, 15)
        self.assertNotIn("REROUTE writers", p.stderr)


class RepoTighteningTest(Fix1bBase):
    def test_ork_ds_honours_repo_autonomy(self):
        self.write_reg(ZED)
        root, brief = self.repo()
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write("deepseek: on\nautonomy: ask-every-step\n")
        p = self.sh(["bash", DS, "run", root, brief, self.out_for(brief), "--dry-run"],
                    ORK_DS_INSTRUMENT="zed", ORKTEST_ZED_KEY=KEY)
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("NEEDS APPROVAL:", p.stderr)


class ThirdPartyEverywhereTest(Fix1bBase):
    def test_builtin_deepseek_missing_from_custom_registry_is_third_party(self):
        self.write_reg('[instrument.other]\nkind = "cli"\nrun = "true"\n')
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "off"\n')
        root, brief = self.repo()
        p = self.sh(["bash", DS, "run", root, brief, self.out_for(brief), "--dry-run"], DEEPSEEK_API_KEY=KEY)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("REROUTE policy:", p.stderr)

    def test_ork_run_cli_third_party_off_and_ask(self):
        self.write_reg("""
            [instrument.tpcli]
            kind = "cli"
            roles = ["code"]
            third_party = true
            run = "touch made-by-tpcli.txt"
        """)
        root, brief = self.repo()
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "off"\n')
        p = self.sh(["bash", RUN, "tpcli", "run", root, brief, self.out_for(brief)])
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("REROUTE policy:", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(root, "made-by-tpcli.txt")))
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write("# nothing\n")
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "ask"\n')
        p = self.sh(["bash", RUN, "tpcli", "run", root, brief, self.out_for(brief)])
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("override third_party", p.stderr)

    def test_ork_run_ork_or_third_party_off(self):
        self.use_example()
        self.policy_text('autonomy = "auto-local"\nthird_party_code = "off"\n')
        root, brief = self.repo()
        p = self.sh(["bash", RUN, "ork-or", "run", root, brief, self.out_for(brief)])
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("REROUTE policy:", p.stderr)


class TaskIdTest(Fix1bBase):
    def test_task_id_from_out_name(self):
        self.fake("claude", FAKE_CLAUDE)
        self.write_reg(ZED)
        self.policy_text('autonomy = "ask-every-step"\nthird_party_code = "on"\n')
        root, _brief = self.repo()
        rd = os.path.join(root, ".orkestra", "runs", "r1")
        brief = os.path.join(rd, "fix-t1.md")
        with open(brief, "w") as fh:
            fh.write("# t\n\n## Acceptance check\n```\ntrue\n```\n")
        for kind, target in (("plan", "-"), ("task", "t1")):
            p = self.sh([sys.executable, APPROVE, rd, kind, target, "ok go"])
            self.assertEqual(p.returncode, 0, p.stderr)
        p = self.sh(["bash", RUN, "zed", "run", root, brief, os.path.join(rd, "t1.out.md")], ORKTEST_ZED_KEY=KEY)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class ApproveTargetTest(Fix1bBase):
    def test_target_injection_rejected(self):
        rd = os.path.join(self.tmp, "rd")
        os.makedirs(rd)
        for bad in ("t1\tlegit\n2026-01-01T00:00:00Z\tmerge\tr1", "t1\n", "a\rb", "", "x\x01y"):
            p = self.sh([sys.executable, APPROVE, rd, "task", bad, "ok"])
            self.assertEqual(p.returncode, 2, (bad, p.stdout, p.stderr))
        self.assertFalse(os.path.exists(os.path.join(rd, "approvals.log")))
        p = self.sh([sys.executable, APPROVE, "--check", rd, "merge", "r1"])
        self.assertEqual(p.returncode, 9)
        p = self.sh([sys.executable, APPROVE, rd, "task", "t1", "ok"])
        self.assertEqual(p.returncode, 0, p.stderr)


class SecretsFileTest(Fix1bBase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.conf, "secrets")
        self.senv = {"ORK_CONF": self.conf, "HOME": self.tmp, "PATH": self.fakebin, "ORK_SECRET_BACKENDS": "file"}

    def write(self, mode):
        if os.path.exists(self.path):
            os.chmod(self.path, 0o600)
        with open(self.path, "w") as fh:
            fh.write("svc=%s\n" % KEY)
        os.chmod(self.path, mode)

    def test_only_exact_0600_is_read(self):
        for mode in (0o400, 0o200, 0o4600, 0o640, 0o700):
            self.write(mode)
            with mock.patch.object(_ork_secrets, "warn"):
                self.assertIsNone(_ork_secrets.get("svc", self.senv)[0], oct(mode))
        self.write(0o600)
        self.assertEqual(_ork_secrets.get("svc", self.senv)[0], KEY)

    def test_fstat_recheck_after_open(self):
        self.write(0o600)
        real_open = os.open

        def swap(path, flags, *a, **k):
            os.chmod(path, 0o644)   # the file changes between lstat and open
            return real_open(path, flags, *a, **k)
        with mock.patch.object(_ork_secrets.os, "open", swap), mock.patch.object(_ork_secrets, "warn") as w:
            self.assertIsNone(_ork_secrets.get("svc", self.senv)[0])
        self.assertTrue(w.called)

    def test_delete_unsafe_warns(self):
        self.write(0o644)
        with mock.patch.object(_ork_secrets, "warn") as w:
            self.assertEqual(_ork_secrets.delete("svc", self.senv), [])
        self.assertTrue(w.called)
        self.assertEqual(oct(os.stat(self.path).st_mode & 0o7777), oct(0o644))

    def test_run_uses_given_env_path(self):
        self.fake("security", "#!/bin/sh\necho %s\n" % KEY)
        env = dict(self.senv, ORK_SECRET_BACKENDS="keychain", PATH=self.fakebin)
        self.assertEqual(_ork_secrets.get("svc", env), (KEY, "keychain"))


class OrkOrKeyTest(Fix1bBase):
    def load(self):
        loader = importlib.machinery.SourceFileLoader("ork_or_under_test", os.path.join(BIN, "ork-or"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_keys_come_from_secrets_file(self):
        path = os.path.join(self.conf, "secrets")
        with open(path, "w") as fh:
            fh.write("orkestra-openrouter=%s\norkestra-deploy=%s-d\n" % (KEY, KEY))
        os.chmod(path, 0o600)
        env = {"ORK_CONF": self.conf, "HOME": self.tmp, "PATH": self.fakebin, "ORK_SECRET_BACKENDS": "file"}
        with mock.patch.dict(os.environ, env, clear=True):
            mod = self.load()
            self.assertEqual(mod.load_key(), KEY)
            self.assertEqual(mod.load_deploy_key(), KEY + "-d")


if __name__ == "__main__":
    unittest.main()
