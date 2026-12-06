"""Tests for the setup core (bin/_ork_setup.py): detection, answers validation, plan/apply, TOML I/O.
Every test runs with HOME, ORK_HOME and ORK_CONF pointing at a temp dir; fake CLIs live on PATH and the
secret store is the file backend. Nothing real (Keychain, ~/.config) is touched."""
import os
import stat
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
if BIN not in sys.path:
    sys.path.insert(0, BIN)

import _ork_policy_file  # noqa: E402
import _ork_registry  # noqa: E402
import _ork_secrets  # noqa: E402
import _ork_setup  # noqa: E402

CLEARED = ("ORK_INSTRUMENTS", "ORK_POLICY", "ORK_AUTONOMY", "ORK_PUSH", "ORK_MERGE_MAIN",
           "ORK_MAX_WRITERS", "ORK_CODEX_LIMIT_PCT", "ORK_DS_BUDGET_RUN", "ORK_DS_BUDGET_DAY",
           "ORK_EXPENSIVE_PER_RUN", "ORK_TEST_KEY", "ORK_SETUP_MISSING")


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.home = os.path.join(root, "home")
        self.ork_home = os.path.join(root, "ork-home")
        self.conf = os.path.join(root, "conf")
        self.fakebin = os.path.join(root, "fakebin")
        for d in (self.home, self.ork_home, self.conf, self.fakebin):
            os.makedirs(d, exist_ok=True)
        self._saved = dict(os.environ)
        for key in CLEARED:
            os.environ.pop(key, None)
        os.environ.update({
            "HOME": self.home,
            "ORK_HOME": self.ork_home,
            "ORK_CONF": self.conf,
            "ORK_SECRET_BACKENDS": "file",
            "PATH": self.fakebin + os.pathsep + os.defpath,
        })

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)
        self.tmp.cleanup()

    # --- helpers -----------------------------------------------------------
    def answers(self, text, name="answers.toml"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def fake(self, name, output="1.2.3", code=0):
        path = os.path.join(self.fakebin, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
            if output:
                fh.write('echo "%s"\n' % output)
            fh.write("exit %d\n" % code)
        os.chmod(path, 0o755)
        return path

    def read(self, path):
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def conf_files(self):
        return [n for n in os.listdir(self.conf) if ".bak-" in n or n.endswith(".bak")]

    def load_plan_apply(self, text, env=None):
        answers = _ork_setup.load_answers(self.answers(text))
        actions = _ork_setup.plan(answers, self.conf)
        lines = _ork_setup.apply(actions, env=dict(os.environ if env is None else env))
        return answers, actions, lines

    # --- detect ------------------------------------------------------------
    def test_detect_reports_fake_binaries(self):
        self.fake("codex", "codex 1.2.3")
        self.fake("ollama", "ollama version 0.9.1")
        self.fake("agy", output="", code=3)  # running binary whose --version fails
        found = _ork_setup.detect(env={"PATH": os.environ["PATH"]})
        by_name = dict((item["name"], item) for item in found)
        self.assertEqual(sorted(by_name), ["agy", "codex", "ollama"])
        self.assertIn("1.2.3", by_name["codex"]["version"])
        self.assertEqual(by_name["codex"]["binary"], "codex")
        self.assertEqual(by_name["codex"]["kind_hint"], "builtin")
        self.assertEqual(by_name["codex"]["family_hint"], "openai")
        self.assertTrue(os.path.isabs(by_name["codex"]["path"]))
        self.assertEqual(by_name["agy"]["version"], "")
        self.assertEqual(by_name["ollama"]["kind_hint"], "openai-api")

    def test_detect_ignores_missing_binaries(self):
        self.assertEqual(_ork_setup.detect(env={"PATH": self.fakebin}), [])

    def test_suggest_instruments_from_example(self):
        detected = [
            {"name": "codex", "kind_hint": "builtin", "family_hint": "openai"},
            {"name": "agy", "kind_hint": "builtin", "family_hint": "google"},
            {"name": "gemini", "kind_hint": "builtin", "family_hint": "google"},
            {"name": "ollama", "kind_hint": "openai-api", "family_hint": "local"},
            {"name": "claude", "kind_hint": "claude-agent", "family_hint": "anthropic"},
        ]
        entries = _ork_setup.suggest_instruments(detected)
        names = [entry["name"] for entry in entries]
        self.assertIn("codex", names)
        self.assertIn("agy", names)
        self.assertIn("gemini", names)
        self.assertIn("ollama", names)
        for entry in entries:
            body = dict((k, v) for k, v in entry.items() if k != "name")
            self.assertEqual(_ork_registry.validate({"instrument": {entry["name"]: body}}), [])
        ollama = [e for e in entries if e["name"] == "ollama"][0]
        self.assertEqual(ollama["kind"], "openai-api")
        codex = [e for e in entries if e["name"] == "codex"][0]
        self.assertEqual(codex["command"], "ork-codex")

    # --- toml_dump ---------------------------------------------------------
    def test_toml_dump_roundtrips(self):
        data = {
            "conductor": {"host": "codex"},
            "instrument": {
                "codex": {
                    "kind": "builtin",
                    "command": "ork-codex",
                    "enabled": True,
                    "timeout": 1800,
                    "roles": ["code", "review"],
                    "models": {"default": "m", "expensive": ["x*"]},
                    "priority": {"review-large": 1},
                    "price": {"input": 0.5, "output": 2},
                    "label": "weird key ç \"quoted\"",
                },
            },
            "account": [{"instrument": "agy", "name": "work"},
                        {"instrument": "agy", "name": "home"}],
            "flag": False,
            "rate": 1.5,
            "empty": [],
        }
        text = _ork_setup.toml_dump(data)
        back = _ork_setup._toml().loads(text)
        self.assertEqual(back, data)

    def test_toml_dump_empty_and_bad_values(self):
        self.assertEqual(_ork_setup.toml_dump({}), "")
        with self.assertRaises(_ork_setup.SetupError):
            _ork_setup.toml_dump({"x": None})

    # --- answers validation ------------------------------------------------
    def test_answers_reject_secret_looking_keys(self):
        path = self.answers("""
[setup]
conductor = "codex"

[policy]
autonomy = "plan-approve"
token = "FAKE-should-never-be-here"
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        message = str(ctx.exception)
        self.assertIn("token", message)
        self.assertIn("may not hold a secret value", message)

    def test_answers_reject_nested_secret_key(self):
        path = self.answers("""
[consent]
password = "hunter2"
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        self.assertIn("password", str(ctx.exception))

    def test_answers_reject_pool_without_consent(self):
        path = self.answers("""
[[instrument]]
name = "agy"
kind = "builtin"
command = "ork-ui"

[pool]
agy = "auto"
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        self.assertIn("pool_tos", str(ctx.exception))

    def test_answers_accept_pool_with_consent(self):
        path = self.answers("""
[[instrument]]
name = "agy"
kind = "builtin"
command = "ork-ui"

[pool]
agy = "auto"

[consent]
pool_tos = true
""")
        answers = _ork_setup.load_answers(path)
        self.assertEqual(answers["pool"], {"agy": "auto"})
        self.assertTrue(answers["consent"]["pool_tos"])

    def test_answers_reject_bad_instrument(self):
        path = self.answers("""
[[instrument]]
name = "mycli"
kind = "cli"
roles = ["code"]
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        self.assertIn("run template", str(ctx.exception))

    def test_answers_reject_bad_conductor_and_duplicate_names(self):
        path = self.answers("""
[setup]
conductor = "vim"

[[instrument]]
name = "a"
kind = "builtin"
command = "ork-ui"

[[instrument]]
name = "a"
kind = "builtin"
command = "ork-ui"
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        message = str(ctx.exception)
        self.assertIn("conductor", message)
        self.assertIn("duplicate", message)

    def test_answers_reject_secret_with_value_field(self):
        path = self.answers("""
[[secret]]
service = "orkestra-x"
from_env = "X_KEY"
value = "plaintext"
""")
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.load_answers(path)
        self.assertIn("value", str(ctx.exception))

    # --- merge / apply -----------------------------------------------------
    def test_merge_replaces_named_instrument_and_keeps_others(self):
        target = os.path.join(self.conf, "instruments.toml")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("""
[conductor]
host = "codex"

[instrument.keep]
kind = "cli"
run = "keep {prompt_file}"

[instrument.codex]
kind = "builtin"
command = "ork-codex"
roles = ["code"]
""")
        answers, actions, lines = self.load_plan_apply("""
[setup]
conductor = "claude-code"
install_conductor = false

[[instrument]]
name = "codex"
kind = "builtin"
command = "ork-codex"
roles = ["code", "review"]
family = "openai"
""")
        self.assertTrue(any(a["op"] == "write" for a in actions))
        self.assertTrue(any(a["op"] == "backup" for a in actions))
        self.assertTrue(lines)
        merged = _ork_registry.load(target)
        self.assertEqual(merged["conductor"]["host"], "claude-code")
        self.assertEqual(merged["instruments"]["keep"]["run"], "keep {prompt_file}")
        self.assertEqual(merged["instruments"]["codex"]["roles"], ["code", "review"])
        self.assertEqual(merged["instruments"]["codex"]["family"], "openai")
        backups = self.conf_files()
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].startswith("instruments.toml.bak-"))

    def test_apply_writes_policy_and_0600(self):
        self.load_plan_apply("""
[setup]
conductor = "none"
install_conductor = false

[policy]
autonomy = "ask-every-step"
[policy.budget]
paid_usd_per_run = 0.5
paid_usd_per_day = 1.0
""")
        path = os.path.join(self.conf, "policy.toml")
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(self.mode(path), 0o600)
        values = _ork_policy_file.load(path)
        self.assertEqual(values["autonomy"], "ask-every-step")
        self.assertEqual(values["paid_usd_per_run"], 0.5)
        self.assertEqual(values["paid_usd_per_day"], 1.0)

    def test_instruments_file_is_0600(self):
        self.load_plan_apply("""
[setup]
conductor = "codex"
install_conductor = false

[[instrument]]
name = "solo"
kind = "builtin"
command = "ork-ui"
""")
        path = os.path.join(self.conf, "instruments.toml")
        self.assertEqual(self.mode(path), 0o600)

    def test_pool_auto_is_applied_with_consent(self):
        self.load_plan_apply("""
[setup]
conductor = "none"
install_conductor = false

[[instrument]]
name = "agy"
kind = "builtin"
command = "ork-ui"

[pool]
agy = "auto"

[consent]
pool_tos = true
""")
        merged = _ork_registry.load(os.path.join(self.conf, "instruments.toml"))
        self.assertEqual(merged["instruments"]["agy"]["pool"], "auto")

    def test_unchanged_file_is_not_rewritten_or_backed_up(self):
        answers_text = """
[setup]
conductor = "codex"
install_conductor = false
"""
        answers = _ork_setup.load_answers(self.answers(answers_text))
        first = _ork_setup.plan(answers, self.conf)
        _ork_setup.apply(first, env=dict(os.environ))
        target = os.path.join(self.conf, "instruments.toml")
        before = self.read(target)
        second = _ork_setup.plan(answers, self.conf)
        self.assertEqual([a for a in second if a["op"] == "write"], [])
        _ork_setup.apply(second, env=dict(os.environ))
        self.assertEqual(self.read(target), before)
        self.assertEqual(self.conf_files(), [])

    def test_write_toml_safely_backs_up_only_when_content_differs(self):
        path = os.path.join(self.conf, "notes.toml")
        self.assertIsNone(_ork_setup.write_toml_safely(path, "a = 1\n"))
        self.assertEqual(self.read(path), "a = 1\n")
        self.assertEqual(self.mode(path), 0o600)
        self.assertIsNone(_ork_setup.write_toml_safely(path, "a = 1\n"))
        self.assertEqual(self.conf_files(), [])
        backup = _ork_setup.write_toml_safely(path, "a = 2\n")
        self.assertIsNotNone(backup)
        self.assertTrue(backup.startswith(path + ".bak-"))
        self.assertEqual(self.read(backup), "a = 1\n")
        self.assertEqual(self.read(path), "a = 2\n")

    def test_invalid_registry_result_leaves_old_file(self):
        target = os.path.join(self.conf, "instruments.toml")
        old = '[instrument.ok]\nkind = "builtin"\ncommand = "ork-ui"\n'
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(old)
        bad_plan = [{
            "op": "write",
            "path": target,
            "detail": "write instruments.toml",
            "text": '[instrument.bad]\nkind = "cli"\n',
            "check": "instruments",
        }]
        with self.assertRaises(_ork_setup.SetupError):
            _ork_setup.apply(bad_plan, env=dict(os.environ))
        self.assertEqual(self.read(target), old)
        self.assertEqual(self.conf_files(), [])

    def test_plan_rejects_invalid_registry_before_apply(self):
        target = os.path.join(self.conf, "instruments.toml")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write('[instrument.ok]\nkind = "builtin"\ncommand = "ork-ui"\n')
        with self.assertRaises(_ork_setup.SetupError):
            _ork_setup.plan({
                "setup": {"conductor": "none", "install_conductor": False},
                "instrument": [{"name": "bad", "kind": "cli"}],
            }, self.conf)
        self.assertEqual(self.read(target),
                         '[instrument.ok]\nkind = "builtin"\ncommand = "ork-ui"\n')

    # --- secrets / accounts / conductor ------------------------------------
    def test_secret_read_from_env_and_never_echoed(self):
        value = "FAKE-live-SETUP-VALUE-0123456789"
        os.environ["ORK_TEST_KEY"] = value
        env = dict(os.environ)
        answers, actions, lines = self.load_plan_apply("""
[setup]
conductor = "none"
install_conductor = false

[[secret]]
service = "orkestra-test-setup"
from_env = "ORK_TEST_KEY"
""", env=env)
        self.assertTrue(any(a["op"] == "secret" for a in actions))
        stored, backend = _ork_secrets.get("orkestra-test-setup", env=env)
        self.assertEqual(stored, value)
        self.assertEqual(backend, "file")
        output = "\n".join(lines)
        self.assertNotIn(value, output)
        self.assertIn("orkestra-test-setup", output)
        secrets_file = os.path.join(self.conf, "secrets")
        self.assertEqual(self.mode(secrets_file), 0o600)
        self.assertIn(value, self.read(secrets_file))  # only the store holds it

    def test_secret_missing_env_names_the_variable_only(self):
        env = dict(os.environ)
        answers = _ork_setup.load_answers(self.answers("""
[[secret]]
service = "orkestra-missing"
from_env = "ORK_SETUP_MISSING"
"""))
        actions = _ork_setup.plan(answers, self.conf)
        with self.assertRaises(_ork_setup.SetupError) as ctx:
            _ork_setup.apply(actions, env=env)
        message = str(ctx.exception)
        self.assertIn("ORK_SETUP_MISSING", message)
        self.assertIn("not set", message)
        self.assertFalse(os.path.exists(os.path.join(self.conf, "secrets")))

    def test_account_action_creates_home(self):
        _, actions, lines = self.load_plan_apply("""
[[instrument]]
name = "agy"
kind = "builtin"
command = "ork-ui"

[[account]]
instrument = "agy"
name = "work"
""")
        self.assertTrue(any(a["op"] == "account" for a in actions))
        home = os.path.join(self.conf, "accounts", "agy", "work")
        self.assertTrue(os.path.isdir(home))
        self.assertEqual(self.mode(home), 0o700)
        self.assertTrue(any("work" in line for line in lines))

    def test_conductor_action_present_only_when_requested(self):
        answers = _ork_setup.load_answers(self.answers("""
[setup]
conductor = "codex"
install_conductor = true
"""))
        actions = _ork_setup.plan(answers, self.conf)
        conductor = [a for a in actions if a["op"] == "conductor"]
        self.assertEqual(len(conductor), 1)
        self.assertEqual(conductor[0]["host"], "codex")
        self.assertTrue(conductor[0]["path"].endswith(os.path.join(".agents", "skills", "orkestra", "SKILL.md")))

        answers = _ork_setup.load_answers(self.answers("""
[setup]
conductor = "none"
install_conductor = true
""", name="none.toml"))
        self.assertEqual([a for a in _ork_setup.plan(answers, self.conf)
                          if a["op"] == "conductor"], [])


if __name__ == "__main__":
    unittest.main()
