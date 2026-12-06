"""Regression tests for the phase 3 final review findings (fix2). One test per finding.

Temp HOME / ORK_HOME / ORK_CONF, ORK_SECRET_BACKENDS=file, no network, synthetic passwords only.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_setup_fix1 import BIN, KIT, Base, InstallScriptBase, S, C, git, load_ork_setup_module  # noqa: E402

# synthetic; every fragment below must never reach any output
PASSWORDS = ["pa@ss", "p:w@rd", "x%40y@z", "ab/cd@ef", "sec@ret@tail"]


def leaks(text):
    return [f for f in ("pa@ss", "w@rd", "x%40y", "ab/cd", "sec@ret", "ret@tail", "z@") if f in text]


class Item1InstallerRedactionTest(InstallScriptBase):
    def test_rejected_and_stored_urls_leak_no_password_fragment(self):
        for pw in PASSWORDS:
            kit = self.tmp / ("kit-" + str(abs(hash(pw))))
            url = "https://user:%s@git.example.invalid/org/repo.git" % pw
            result = self.install("--home", str(kit), "--repo", url)
            self.assertEqual(result.returncode, 2, result.stderr)
            out = result.stdout + result.stderr
            self.assertEqual(leaks(out), [], out)
            self.assertNotIn("git.example.invalid", out)
            self.assertFalse(kit.exists())
        # stored remote: displayed with userinfo stripped
        kit = self.tmp / "stored"
        kit.mkdir()
        git("init", "-q", cwd=str(kit))
        git("remote", "add", "origin", "https://user:p@ss:w@rd@git.example.invalid/other.git", cwd=str(kit))
        result = self.install("--home", str(kit), "--repo", "https://git.example.invalid/org/repo.git")
        self.assertEqual(result.returncode, 10, result.stderr)
        out = result.stdout + result.stderr
        self.assertEqual(leaks(out), [], out)
        self.assertNotIn("p@ss", out)
        self.assertIn("git.example.invalid/other.git", out)


class Item2WizardCredentialUrlTest(Base):
    def test_wizard_rejects_credential_url_without_echo(self):
        mod = load_ork_setup_module()
        for pw in PASSWORDS:
            url = "https://user:%s@api.example.invalid/v1" % pw
            said = []
            replies = iter(["name1", url, "model", ""])
            with mock.patch.object(mod, "choose", lambda p, o, d: d), \
                    mock.patch.object(mod, "ask", lambda p, d="": next(replies)), \
                    mock.patch.object(mod, "yesno", lambda p, d=False: False), \
                    mock.patch.object(mod, "say", lambda *a: said.append(" ".join(str(x) for x in a))):
                self.assertIsNone(mod.ask_api_instrument(set()))
            self.assertEqual(leaks("\n".join(said)), [], said)
            self.assertTrue(any("credentials" in s for s in said))

    def test_answers_file_rejects_credential_url_without_echo(self):
        for pw in PASSWORDS:
            path = self.answers_file("""
                [[instrument]]
                name = "x"
                kind = "openai-api"
                roles = ["code"]
                secret = "X_KEY"
                base_url = "https://user:%s@api.example.invalid/v1"
                models = { default = "m" }
            """ % pw)
            with self.assertRaises(S.SetupError) as ctx:
                S.load_answers(path)
            self.assertIn("credentials", str(ctx.exception))
            self.assertEqual(leaks(str(ctx.exception)), [])
            self.assertFalse(self.conf.exists() and any(self.conf.iterdir()))


class Item3AdoptLegacyTest(Base):
    def test_identical_legacy_file_kept_by_default_adopted_with_flag(self):
        for host in ("gemini",):
            C.install(host)
            manifest = C._manifest_path(self.home)
            manifest.unlink()  # simulate a legacy install: files exist, no ownership record
            cmd = self.home / ".gemini" / "commands" / "orkestra.toml"
            self.assertTrue(cmd.is_file())
            lines = C.install(host)
            self.assertTrue(any("--adopt" in l for l in lines), lines)
            C.uninstall(host)
            self.assertTrue(cmd.exists(), "unowned file must be preserved by default")
            C.install(host, adopt=True)
            C.uninstall(host)
            self.assertFalse(cmd.exists(), "adopted file must be removed on uninstall")

    def test_cli_adopt_flag(self):
        env = dict(os.environ)
        C.install("claude-code")
        C._manifest_path(self.home).unlink()
        skill = self.home / ".claude" / "skills" / "orkestra" / "SKILL.md"
        result = subprocess.run([sys.executable, str(BIN / "ork-setup"), "conductor", "claude-code", "--adopt"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("adopt", result.stdout)
        subprocess.run([sys.executable, str(BIN / "ork-setup"), "conductor", "claude-code", "--uninstall"],
                       env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertFalse(skill.exists())


class Item4EffectivePoolTest(Base):
    def test_pool_override_off_needs_no_consent(self):
        path = self.answers_file("""
            [[instrument]]
            name = "codex"
            kind = "openai-api"
            roles = ["code"]
            base_url = "http://127.0.0.1:11434/v1"
            models = { default = "m" }
            pool = "auto"
            [pool]
            codex = "off"
        """)
        answers = S.load_answers(path)
        self.assertEqual(S.effective_pool(answers["instrument"], answers["pool"]), {"codex": "off"})
        S.plan(answers, str(self.conf))
        text = S._merged_instruments(answers, str(self.conf))[1]
        self.assertIn('pool = "off"', text)

    def test_effective_auto_still_requires_consent(self):
        path = self.answers_file("""
            [[instrument]]
            name = "codex"
            kind = "openai-api"
            roles = ["code"]
            base_url = "http://127.0.0.1:11434/v1"
            models = { default = "m" }
            pool = "off"
            [pool]
            codex = "auto"
        """)
        with self.assertRaises(S.SetupError):
            S.load_answers(path)


class Item5LoopbackTest(Base):
    def test_one_loopback_rule_in_setup_doctor_and_ds(self):
        self.assertTrue(S.is_loopback_url("http://127.0.0.2:11434/v1"))
        self.assertTrue(S.is_loopback_url("https://localhost:11434/v1"))
        self.assertTrue(S.is_loopback_url("http://[::1]:4000/v1"))
        self.assertFalse(S.is_loopback_url("ftp://localhost/v1"))
        self.assertFalse(S.is_loopback_url("https://api.far.example/v1"))
        self.assertFalse(S.is_loopback_url("http://u:p@localhost/v1"))
        registry = self.tmp / "inst.toml"
        registry.write_text(textwrap.dedent("""
            [instrument.loc]
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://localhost:11434/v1"
            models = { default = "m" }
        """), encoding="utf-8")
        ds = self.run_cmd([str(BIN / "ork-ds"), "providers", "--instrument", "loc"], ORK_INSTRUMENTS=str(registry))
        self.assertEqual(ds.returncode, 0, ds.stderr)
        self.assertIn("key:present", ds.stdout)
        doc = self.run_cmd(["bash", str(BIN / "ork-doctor")], ORK_INSTRUMENTS=str(registry))
        self.assertIn("keyless", doc.stdout)
        # a non-loopback host is refused by both
        registry.write_text(registry.read_text().replace("https://localhost", "https://localhost.evil.example"))
        ds = self.run_cmd([str(BIN / "ork-ds"), "providers", "--instrument", "loc"], ORK_INSTRUMENTS=str(registry))
        self.assertNotEqual(ds.returncode, 0)
        doc = self.run_cmd(["bash", str(BIN / "ork-doctor")], ORK_INSTRUMENTS=str(registry))
        self.assertNotIn("keyless", doc.stdout)


if __name__ == "__main__":
    unittest.main()
