"""Regression tests for the phase 3 review findings (fix1). One test per finding.

Every test isolates HOME / ORK_HOME / ORK_CONF in a temp dir, uses ORK_SECRET_BACKENDS=file and never
touches the network or the real user's files.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parents[1]
BIN = KIT / "bin"
sys.path.insert(0, str(BIN))

import _ork_setup as S  # noqa: E402
import _ork_setup_conductor as C  # noqa: E402

SENSITIVE = "example-sensitive-value"


def load_toml(text):
    try:
        import tomllib as toml
    except ImportError:
        sys.path.insert(0, str(BIN / "_vendor"))
        import tomli as toml
    return toml.loads(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ork-fix1-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.conf = self.tmp / "conf"
        self.home.mkdir()
        self.env = {
            "HOME": str(self.home),
            "ORK_HOME": str(self.tmp / "kit-home"),
            "ORK_CONF": str(self.conf),
            "ORK_SECRET_BACKENDS": "file",
        }
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CODEX_HOME", None)
        os.environ.pop("ORK_INSTRUMENTS", None)

    def answers_file(self, text):
        path = self.tmp / "answers.toml"
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        return path

    def run_cmd(self, argv, **extra):
        env = dict(os.environ)
        env.update(extra)
        return subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120)


class Item01SymlinkTest(Base):
    def test_symlinked_command_finds_private_helpers(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for name in ("ork-run", "ork-doctor", "ork-ds", "ork-wt"):
            (bindir / name).symlink_to(BIN / name)
        result = self.run_cmd([str(bindir / "ork-run"), "--list"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("_ork_common.sh", result.stderr)
        self.assertTrue(result.stdout.strip())
        result = self.run_cmd([str(bindir / "ork-doctor"), "--help"])
        self.assertNotIn("No such file", result.stderr)


class Item02ThirdPartyDefaultTest(Base):
    def test_remote_api_entry_defaults_to_third_party(self):
        path = self.answers_file("""
            [setup]
            conductor = "none"
            [[instrument]]
            name = "remote"
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://api.deepseek.com/v1"
            secret = "DEEPSEEK_API_KEY"
            models = { default = "m" }
            [[instrument]]
            name = "trusted"
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://api.mine.example/v1"
            secret = "MINE_KEY"
            third_party = false
            models = { default = "m" }
            [[instrument]]
            name = "localone"
            kind = "openai-api"
            roles = ["code"]
            base_url = "http://localhost:11434/v1"
            models = { default = "m" }
        """)
        S.apply(S.plan(S.load_answers(path), str(self.conf)))
        raw = load_toml((self.conf / "instruments.toml").read_text(encoding="utf-8"))["instrument"]
        self.assertIs(raw["remote"].get("third_party"), True)
        self.assertIs(raw["trusted"].get("third_party"), False)  # explicit trust decision kept
        self.assertNotIn("third_party", raw["localone"])


def load_ork_setup_module():
    loader = importlib.machinery.SourceFileLoader("ork_setup_cli_fix1", str(BIN / "ork-setup"))
    spec = importlib.util.spec_from_loader("ork_setup_cli_fix1", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Item02bWizardTrustTest(Base):
    def test_wizard_asks_trust_for_external_endpoint(self):
        mod = load_ork_setup_module()
        said = []
        replies = {"API kind": "openai-api", "Instrument name": "deepseek",
                   "Base URL": "https://api.deepseek.com/v1", "Default model": "m",
                   "Environment variable name": ""}

        def fake_ask(prompt, default=""):
            for key, value in replies.items():
                if prompt.startswith(key):
                    return value
            return default

        with mock.patch.object(mod, "ask", fake_ask), \
                mock.patch.object(mod, "choose", lambda p, o, d: "openai-api"), \
                mock.patch.object(mod, "say", said.append), \
                mock.patch.object(mod, "yesno", lambda p, d=False: d):
            entry, _, _ = mod.ask_api_instrument(set())
        self.assertIs(entry["third_party"], True)
        with mock.patch.object(mod, "ask", fake_ask), \
                mock.patch.object(mod, "choose", lambda p, o, d: "openai-api"), \
                mock.patch.object(mod, "say", said.append), \
                mock.patch.object(mod, "yesno", lambda p, d=False: "trust" in p):
            entry, _, _ = mod.ask_api_instrument(set())
        self.assertIs(entry["third_party"], False)


class Item03PolicyMergeTest(Base):
    def test_partial_policy_keeps_existing_restrictions(self):
        self.conf.mkdir()
        (self.conf / "policy.toml").write_text(
            'third_party_code = "off"\n[budget]\npaid_usd_per_run = 0.5\npaid_usd_per_day = 2.0\n',
            encoding="utf-8")
        path = self.answers_file("""
            [setup]
            conductor = "none"
            [policy]
            push = "never"
            [policy.budget]
            paid_usd_per_day = 3.0
        """)
        S.apply(S.plan(S.load_answers(path), str(self.conf)))
        got = load_toml((self.conf / "policy.toml").read_text(encoding="utf-8"))
        self.assertEqual(got["third_party_code"], "off")
        self.assertEqual(got["push"], "never")
        self.assertEqual(got["budget"], {"paid_usd_per_run": 0.5, "paid_usd_per_day": 3.0})


class Item04InlinePoolConsentTest(Base):
    def test_inline_pool_auto_needs_consent(self):
        path = self.answers_file("""
            [setup]
            conductor = "none"
            [[instrument]]
            name = "agy"
            kind = "builtin"
            command = "ork-ui"
            roles = ["code"]
            pool = "auto"
        """)
        with self.assertRaises(S.SetupError) as ctx:
            S.load_answers(path)
        self.assertIn("pool_tos", str(ctx.exception))
        with self.assertRaises(S.SetupError):  # the planner refuses too when handed unchecked answers
            S.plan({"setup": {"conductor": "none"}, "consent": {"pool_tos": False},
                    "instrument": [{"name": "agy", "kind": "builtin", "command": "ork-ui",
                                    "roles": ["code"], "pool": "auto"}]}, str(self.conf))
        consented = self.answers_file("""
            [setup]
            conductor = "none"
            [consent]
            pool_tos = true
            [[instrument]]
            name = "agy"
            kind = "builtin"
            command = "ork-ui"
            roles = ["code"]
            pool = "auto"
        """)
        self.assertEqual(S.load_answers(consented)["instrument"][0]["pool"], "auto")


class Item05SecretValueNotPrintedTest(Base):
    def test_rejected_secret_field_value_never_in_error(self):
        for body in ('[pool]\ntoken = "%s"\n' % SENSITIVE,
                     '[setup]\nconductor = "none"\n[policy]\npassword = "%s"\n' % SENSITIVE,
                     '[[instrument]]\nname = "x"\nkind = "openai-api"\nkey = "%s"\n' % SENSITIVE):
            path = self.answers_file(body)
            with self.assertRaises(S.SetupError) as ctx:
                S.load_answers(path)
            self.assertNotIn(SENSITIVE, str(ctx.exception))
            self.assertIn("may not hold a secret value", str(ctx.exception))


class Item06CodexPreviewTest(Base):
    def test_plan_path_matches_installer_dry_run(self):
        path = self.answers_file('[setup]\nconductor = "codex"\ninstall_conductor = true\n')
        action = [a for a in S.plan(S.load_answers(path), str(self.conf)) if a["op"] == "conductor"][0]
        dry = C.install("codex", dry_run=True)
        written = [line.split(" ", 1)[1] for line in dry if line.startswith("write ")]
        self.assertEqual(action["path"], written[0])
        self.assertIn(written[0], action["detail"])
        self.assertFalse((self.home / ".agents").exists())  # preview wrote nothing


class Item07UninstallOwnershipTest(Base):
    def test_uninstall_keeps_user_owned_and_modified_agents(self):
        agents = self.home / ".claude" / "agents"
        agents.mkdir(parents=True)
        mine = agents / "ork-builder.md"
        mine.write_text("my own agent\n", encoding="utf-8")
        C.uninstall("claude-code")  # never installed
        self.assertEqual(mine.read_text(encoding="utf-8"), "my own agent\n")

        shutil.rmtree(str(agents))
        C.install("claude-code")
        manifest = json.loads((self.conf / "installed.json").read_text(encoding="utf-8"))
        skill = self.home / ".claude" / "skills" / "orkestra" / "SKILL.md"
        self.assertEqual(manifest["files"][str(skill)]["sha256"],
                         hashlib.sha256(skill.read_bytes()).hexdigest())
        sources = sorted((KIT / "agents").glob("*.md"))
        self.assertTrue(sources)
        edited = agents / sources[0].name
        edited.write_text("locally edited\n", encoding="utf-8")
        lines = C.uninstall("claude-code")
        self.assertTrue(edited.is_file(), lines)
        self.assertEqual(edited.read_text(encoding="utf-8"), "locally edited\n")
        self.assertFalse(skill.exists())
        for source in sources[1:]:
            self.assertFalse((agents / source.name).exists())


class Item08BackupModeTest(Base):
    def test_backup_is_not_broader_than_original(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        gemini = self.home / ".gemini"
        gemini.mkdir()
        target = gemini / "GEMINI.md"
        target.write_text("private instructions\n", encoding="utf-8")
        target.chmod(0o600)
        C.install("gemini")
        backups = list(gemini.glob("GEMINI.md.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "private instructions\n")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_registry_backup_is_private_too(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        self.conf.mkdir()
        path = self.conf / "instruments.toml"
        path.write_text("# mine\n", encoding="utf-8")
        path.chmod(0o600)
        S.write_toml_safely(str(path), "# new\n")
        backup = list(self.conf.glob("instruments.toml.bak-*"))[0]
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)


class Item09ConductorOnlyKeepsBundleTest(Base):
    def test_conductor_only_setup_keeps_effective_instruments(self):
        path = self.answers_file('[setup]\nconductor = "gemini"\ninstall_conductor = false\n')
        S.apply(S.plan(S.load_answers(path), str(self.conf)))
        listed = self.run_cmd([sys.executable, str(BIN / "ork-registry"), "list"])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        bundled = subprocess.run([sys.executable, str(BIN / "ork-registry"), "list"],
                                 env=dict(os.environ, ORK_CONF=str(self.tmp / "empty")),
                                 stdout=subprocess.PIPE, universal_newlines=True)
        self.assertTrue(bundled.stdout.strip())
        self.assertEqual(listed.stdout, bundled.stdout)
        raw = load_toml((self.conf / "instruments.toml").read_text(encoding="utf-8"))
        self.assertEqual(raw["conductor"]["host"], "gemini")


class Item10KeylessLocalTest(Base):
    def test_suggested_local_entries_run_through_ork_ds(self):
        detected = [{"name": n, "binary": n, "path": "/x/" + n, "version": "", "kind_hint": "openai-api",
                     "family_hint": n} for n in ("ollama", "litellm")]
        suggestions = S.suggest_instruments(detected)
        self.assertEqual(sorted(e["name"] for e in suggestions), ["litellm", "ollama"])
        registry = self.tmp / "inst.toml"
        body = {}
        for entry in suggestions:
            body[entry["name"]] = dict((k, v) for k, v in entry.items() if k != "name")
        registry.write_text(S.toml_dump({"instrument": body}), encoding="utf-8")
        for name in ("ollama", "litellm"):
            result = self.run_cmd([str(BIN / "ork-ds"), "providers", "--instrument", name],
                                  ORK_INSTRUMENTS=str(registry))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("key:present", result.stdout)

    def test_remote_endpoint_without_secret_is_still_refused(self):
        registry = self.tmp / "inst.toml"
        registry.write_text(textwrap.dedent("""
            [instrument.far]
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://api.far.example/v1"
            models = { default = "m" }
        """), encoding="utf-8")
        result = self.run_cmd([str(BIN / "ork-ds"), "providers", "--instrument", "far"],
                              ORK_INSTRUMENTS=str(registry))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("needs secret", result.stderr)


class Item11AndAdvisoryWizardTest(Base):
    def test_accepted_suggestion_is_enabled_and_doctor_runs(self):
        mod = load_ork_setup_module()
        gemini = {"name": "gemini", "binary": "gemini", "path": "/x/gemini", "version": "1",
                  "kind_hint": "builtin", "family_hint": "google"}
        captured = {}
        calls = []

        def fake_commit(answers, pending, confirm):
            captured.update(answers)
            return 0

        def fake_yesno(prompt, default=False):
            return "Enable" in prompt

        with mock.patch.object(mod.S, "detect", lambda env=None: [gemini]), \
                mock.patch.object(mod, "commit", fake_commit), \
                mock.patch.object(mod, "yesno", fake_yesno), \
                mock.patch.object(mod, "choose", lambda p, o, d: d), \
                mock.patch.object(mod, "ask", lambda p, d="": d), \
                mock.patch.object(mod, "say", lambda *a: None), \
                mock.patch.object(mod, "run_doctor", lambda: calls.append(1)):
            self.assertEqual(mod.wizard(), 0)
        entries = [e for e in captured["instrument"] if e["name"] == "gemini"]
        self.assertEqual(len(entries), 1)
        self.assertIs(entries[0]["enabled"], True)
        self.assertEqual(calls, [1])

    def test_template_codex_example_has_command(self):
        mod = load_ork_setup_module()
        self.assertIn('# command = "ork-codex"', mod.TEMPLATE)


def git(*args, cwd=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    return subprocess.run(["git"] + list(args), cwd=cwd, env=env, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True).stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git is required")
class InstallScriptBase(Base):
    def make_source(self):
        src = self.tmp / "src"
        src.mkdir()
        git("init", "-q", "-b", "main", cwd=str(src))
        (src / "bin").mkdir()
        (src / "bin" / "ork-x").write_text("#!/bin/sh\n", encoding="utf-8")
        git("add", "-A", cwd=str(src))
        git("commit", "-q", "-m", "one", cwd=str(src))
        return src

    def install(self, *extra):
        env = dict(os.environ)
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            env.pop(key, None)
        return subprocess.run(["bash", str(KIT / "install.sh"), "--no-ripwire", "--no-setup",
                               "--bin-dir", str(self.tmp / "ubin")] + list(extra),
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120)


class Item14CredentialUrlTest(InstallScriptBase):
    def test_credential_url_is_rejected_before_git_and_never_printed(self):
        token = "FAKE-exampletoken123"
        url = "https://user:%s@git.example.invalid/org/repo.git" % token
        result = self.install("--home", str(self.tmp / "kit"), "--repo", url)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn(token, result.stdout + result.stderr)
        self.assertFalse((self.tmp / "kit").exists())

    def test_origin_mismatch_message_redacts_stored_url(self):
        token = "FAKE-storedtoken456"
        kit = self.tmp / "kit"
        kit.mkdir()
        git("init", "-q", cwd=str(kit))
        git("remote", "add", "origin", "https://user:%s@git.example.invalid/other.git" % token, cwd=str(kit))
        result = self.install("--home", str(kit), "--repo", "https://git.example.invalid/org/repo.git")
        self.assertEqual(result.returncode, 10, result.stderr)
        self.assertNotIn(token, result.stdout + result.stderr)
        self.assertIn("git.example.invalid/other.git", result.stderr)


class Item15BranchFastForwardTest(InstallScriptBase):
    def test_reinstall_named_branch_gets_new_commits(self):
        src = self.make_source()
        kit = self.tmp / "kit"
        first = self.install("--home", str(kit), "--local", str(src), "--ref", "main")
        self.assertEqual(first.returncode, 0, first.stderr)
        (src / "bin" / "ork-y").write_text("#!/bin/sh\n", encoding="utf-8")
        git("add", "-A", cwd=str(src))
        git("commit", "-q", "-m", "two", cwd=str(src))
        second = self.install("--home", str(kit), "--local", str(src), "--ref", "main")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(git("rev-parse", "HEAD", cwd=str(kit)), git("rev-parse", "main", cwd=str(src)))
        self.assertTrue((kit / "bin" / "ork-y").is_file())


class Item12DoctorEnvKeyTest(Base):
    def test_doctor_sees_exported_secret(self):
        registry = self.tmp / "inst.toml"
        registry.write_text(textwrap.dedent("""
            [instrument.acme]
            kind = "openai-api"
            roles = ["code"]
            base_url = "https://api.acme.example/v1"
            secret = "ACME_KEY"
            models = { default = "m" }
        """), encoding="utf-8")
        for exported, expect in ((True, "present"), (False, "missing")):
            extra = {"ORK_INSTRUMENTS": str(registry), "ORK_SETUP_NO_DOCTOR": "1"}
            env = dict(os.environ)
            env.update(extra)
            env.pop("ACME_KEY", None)
            if exported:
                env["ACME_KEY"] = "zzz-not-printed"
            result = subprocess.run([str(BIN / "ork-doctor"), "--json"], env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("zzz-not-printed", result.stdout + result.stderr)
            data = json.loads(result.stdout)
            acme = [i for i in data["instruments"] if i["name"] == "acme"][0]
            self.assertEqual(acme["key"]["state"], expect)


class Item13UnicodeTest(Base):
    def test_unicode_round_trips_through_the_bundled_parser(self):
        data = {"instrument": {"w": {"kind": "cli", "run": "x", "label": "Worker \U0001F9F0 é 中",
                                     "note": 'quote " back\\ tab\t nl\n ctl\x01 del\x7f'},
                               "\U0001F9F0 key": {"kind": "cli", "run": "y"}}}
        text = S.toml_dump(data)
        self.assertEqual(load_toml(text), data)


class ProtocolDoctorJsonTest(Base):
    def test_setup_step_uses_doctor_json_in_both_files(self):
        for path in (KIT / "protocol" / "CONDUCTOR.md", KIT / "skill" / "SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertIn("`ork-setup status` and `ork-doctor --json`", text)
        rendered = subprocess.run([sys.executable, str(BIN / "ork-protocol"), "render", "--host", "claude-code"],
                                  stdout=subprocess.PIPE, check=True).stdout
        self.assertEqual(rendered, (KIT / "skill" / "SKILL.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
