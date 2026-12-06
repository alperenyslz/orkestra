"""API tests for bin/_ork_registry.py (owner t1) exactly as run context.md defines it.

Until that module lands every test here fails with ModuleNotFoundError for ``_ork_registry`` and
nothing else: the import is at module top on purpose. The example registry
(examples/instruments.example.toml) must reproduce today's instruments, so its names and the
routing-relevant fields are pinned here.
"""
import os
import shutil
import sys
import tempfile
import textwrap
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
EXAMPLE = os.path.join(KIT, "examples", "instruments.example.toml")
if BIN not in sys.path:
    sys.path.insert(0, BIN)

import _ork_registry  # noqa: E402  (fails with ModuleNotFoundError until t1 lands)

RegistryError = _ork_registry.RegistryError

# Keys every normalized instrument carries (contract schema + name); defaults filled for absent keys.
SCHEMA_KEYS = {
    "name", "kind", "label", "enabled", "roles", "tools", "family", "tier", "third_party",
    "strengths", "priority", "models", "efforts", "strength_models", "command",
    "model_env", "effort_env", "justify_env", "run", "review", "commits", "timeout",
    "base_url", "secret", "accounts", "pool",
}

CONDUCTOR = '[conductor]\nhost = "claude-code"\n\n'


def toml_instrument(name, body):
    return "[instrument.%s]\n%s\n" % (name, textwrap.dedent(body).strip("\n"))


class RegistryTestCase(unittest.TestCase):
    """Isolates ORK_CONF / ORK_INSTRUMENTS so the user's real config is never read or written."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-registry-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self._saved = {k: os.environ.get(k) for k in ("ORK_CONF", "ORK_INSTRUMENTS")}
        os.environ["ORK_CONF"] = self.conf
        os.environ.pop("ORK_INSTRUMENTS", None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write_registry(self, text, name="instruments.toml"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def custom_registry(self):
        """A tiny registry with a `cli` instrument, deterministic priorities and file order."""
        return self.write_registry(
            CONDUCTOR
            + toml_instrument("alpha", """
                kind = "cli"
                roles = ["code", "review"]
                strengths = ["review-small"]
                priority = { review-small = 2 }
                run = "alpha --cwd {worktree} --prompt-file {prompt_file}"
                review = "alpha review --base {base}"
            """)
            + "\n"
            + toml_instrument("beta", """
                kind = "cli"
                roles = ["code", "review"]
                strengths = ["review-small"]
                priority = { review-small = 1 }
                run = "beta --cwd {worktree} --prompt-file {prompt_file}"
            """)
            + "\n"
            + toml_instrument("gamma", """
                kind = "cli"
                roles = ["code"]
                strengths = ["backend-medium"]
                run = "gamma --cwd {worktree} --prompt-file {prompt_file}"
            """)
            + "\n")


class LoadExampleTest(RegistryTestCase):
    def test_example_registry_has_todays_instruments(self):
        self.assertTrue(os.path.isfile(EXAMPLE), "examples/instruments.example.toml must exist")
        reg = _ork_registry.load(EXAMPLE)
        for name in ("codex", "deepseek", "agy", "gemini", "ork-or", "ork-builder", "ork-scout"):
            self.assertIn(name, reg["instruments"], "example registry lost instrument %r" % name)

    def test_example_deepseek_writes_deploy_code_results(self):
        reg = _ork_registry.load(EXAMPLE)
        self.assertIn("deploy-code", reg["instruments"]["deepseek"]["tools"])

    def test_example_is_the_fallback_source(self):
        """No $ORK_INSTRUMENTS and no $ORK_CONF/instruments.toml -> the kit's example file."""
        reg = _ork_registry.load()
        self.assertEqual(os.path.realpath(reg["source"]), os.path.realpath(EXAMPLE))
        self.assertEqual(reg["conductor"]["host"], "claude-code")

    def test_load_shape(self):
        reg = _ork_registry.load(EXAMPLE)
        self.assertLessEqual({"source", "conductor", "instruments"}, set(reg))
        self.assertIsInstance(reg["source"], str)
        self.assertIsInstance(reg["conductor"], dict)
        self.assertIn("host", reg["conductor"])
        for name, inst in reg["instruments"].items():
            self.assertIn("name", inst)
            self.assertEqual(inst["name"], name)
            self.assertLessEqual(SCHEMA_KEYS, set(inst), "normalized %r is missing schema keys" % name)


class FamilyTest(RegistryTestCase):
    def test_family_of_uses_tool_mapping(self):
        reg = _ork_registry.load(EXAMPLE)
        self.assertEqual(_ork_registry.family_of(reg, "deploy-code"), "deepseek")

    def test_family_of_unknown_tool_is_itself(self):
        reg = _ork_registry.load(EXAMPLE)
        self.assertEqual(_ork_registry.family_of(reg, "unknown"), "unknown")

    def test_by_tool_finds_instrument(self):
        reg = _ork_registry.load(EXAMPLE)
        inst = _ork_registry.by_tool(reg, "deploy-code")
        self.assertIsNotNone(inst)
        self.assertEqual(inst["name"], "deepseek")
        self.assertIsNone(_ork_registry.by_tool(reg, "no-such-tool"))


class ExpensiveTest(RegistryTestCase):
    def setUp(self):
        super(ExpensiveTest, self).setUp()
        self.reg = _ork_registry.load(EXAMPLE)

    def assertExpensive(self, name, model, effort, expected):
        inst = _ork_registry.get(self.reg, name)
        self.assertEqual(_ork_registry.is_expensive(inst, model, effort), expected,
                         "%s / %s / %s" % (name, model, effort))

    def test_codex(self):
        self.assertExpensive("codex", "gpt-6.2-astra", "medium", True)
        self.assertExpensive("codex", "gpt-6.2-sol", "high", True)
        self.assertExpensive("codex", "gpt-6.2-sol", "xhigh", True)
        self.assertExpensive("codex", "gpt-6.2-sol", "medium", False)

    def test_deepseek(self):
        self.assertExpensive("deepseek", "deepseek-v4-pro", "", True)
        self.assertExpensive("deepseek", "deepseek-flash", "", False)

    def test_agy_xhigh_models(self):
        self.assertExpensive("agy", "gemini-4-neon-xhigh", "", True)
        self.assertExpensive("agy", "anything-xhigh", "low", True)

    def test_custom_globs_fnmatched(self):
        path = self.write_registry(
            CONDUCTOR
            + toml_instrument("mycli", """
                kind = "cli"
                models = { default = "m1", expensive = ["m1-pro*"] }
                efforts = { default = "low", expensive = ["ultra"] }
                run = "mycli {worktree} {prompt_file}"
            """))
        reg = _ork_registry.load(path)
        inst = _ork_registry.get(reg, "mycli")
        self.assertTrue(_ork_registry.is_expensive(inst, "m1-pro-xl", "low"))
        self.assertTrue(_ork_registry.is_expensive(inst, "m1", "ultra"))
        self.assertFalse(_ork_registry.is_expensive(inst, "m1", "low"))


class OrderingTest(RegistryTestCase):
    def test_file_order_and_priority(self):
        reg = _ork_registry.load(self.custom_registry())
        self.assertEqual(list(reg["instruments"]), ["alpha", "beta", "gamma"])
        ranked = [i["name"] for i in _ork_registry.instruments(reg, strength="review-small")]
        # priority[review-small] wins over file order (gamma lacks the strength entirely)
        self.assertEqual(ranked, ["beta", "alpha"])

    def test_role_filter(self):
        reg = _ork_registry.load(self.custom_registry())
        self.assertEqual([i["name"] for i in _ork_registry.instruments(reg, role="review")],
                         ["alpha", "beta"])
        self.assertEqual([i["name"] for i in _ork_registry.instruments(reg, role="code")],
                         ["alpha", "beta", "gamma"])

    def test_enabled_only(self):
        path = self.write_registry(
            CONDUCTOR
            + toml_instrument("on", 'kind = "cli"\nrun = "on {worktree}"')
            + "\n"
            + toml_instrument("off", 'kind = "cli"\nenabled = false\nrun = "off {worktree}"'))
        reg = _ork_registry.load(path)
        self.assertEqual([i["name"] for i in _ork_registry.instruments(reg)], ["on"])
        self.assertEqual([i["name"] for i in _ork_registry.instruments(reg, enabled_only=False)],
                         ["on", "off"])


class OverrideTest(RegistryTestCase):
    def test_ork_instruments_override(self):
        path = self.custom_registry()
        os.environ["ORK_INSTRUMENTS"] = path
        reg = _ork_registry.load()
        self.assertEqual(os.path.realpath(reg["source"]), os.path.realpath(path))
        self.assertEqual(list(reg["instruments"]), ["alpha", "beta", "gamma"])
        self.assertEqual(reg["instruments"]["alpha"]["kind"], "cli")

    def test_ork_conf_registry_beats_example(self):
        target = os.path.join(self.conf, "instruments.toml")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(CONDUCTOR + toml_instrument("only", 'kind = "cli"\nrun = "only {worktree}"'))
        reg = _ork_registry.load()
        self.assertEqual(os.path.realpath(reg["source"]), os.path.realpath(target))
        self.assertEqual(list(reg["instruments"]), ["only"])

    def test_explicit_path_beats_ork_instruments(self):
        os.environ["ORK_INSTRUMENTS"] = self.custom_registry()
        explicit = self.write_registry(
            CONDUCTOR + toml_instrument("picked", 'kind = "cli"\nrun = "picked {worktree}"'),
            name="explicit.toml")
        reg = _ork_registry.load(explicit)
        self.assertEqual(os.path.realpath(reg["source"]), os.path.realpath(explicit))
        self.assertEqual(list(reg["instruments"]), ["picked"])


class DefaultsTest(RegistryTestCase):
    def test_minimal_cli_instrument_gets_defaults(self):
        path = self.write_registry(
            CONDUCTOR + toml_instrument("mycli", """
                kind = "cli"
                run = "mycli --cwd {worktree} --prompt-file {prompt_file}"
            """))
        reg = _ork_registry.load(path)
        inst = _ork_registry.get(reg, "mycli")
        self.assertLessEqual(SCHEMA_KEYS, set(inst))
        self.assertEqual(inst["label"], "mycli")
        self.assertEqual(inst["roles"], ["code"])
        self.assertEqual(inst["tools"], ["mycli"])
        self.assertEqual(inst["family"], "mycli")
        self.assertEqual(inst["tier"], "subscription-limited")
        self.assertEqual(inst["enabled"], True)
        self.assertEqual(inst["third_party"], False)
        self.assertEqual(inst["pool"], "off")

    def test_explicit_values_survive(self):
        path = self.write_registry(
            CONDUCTOR + toml_instrument("svc", """
                kind = "openai-api"
                label = "My Service"
                enabled = false
                roles = ["code", "text"]
                tools = ["svc-tool"]
                family = "vendor"
                tier = "cheap"
                third_party = true
                strengths = ["backend-simple", "text"]
                models = { default = "svc-1" }
                efforts = { default = "low" }
                base_url = "https://api.example.invalid/v1"
                secret = "SVC_API_KEY"
                accounts = ["a", "work"]
                pool = "auto"
                commits = false
                timeout = 600
            """))
        reg = _ork_registry.load(path)
        inst = _ork_registry.get(reg, "svc")
        self.assertEqual(inst["label"], "My Service")
        self.assertEqual(inst["enabled"], False)
        self.assertEqual(inst["roles"], ["code", "text"])
        self.assertEqual(inst["tools"], ["svc-tool"])
        self.assertEqual(inst["family"], "vendor")
        self.assertEqual(inst["tier"], "cheap")
        self.assertEqual(inst["third_party"], True)
        self.assertEqual(inst["base_url"], "https://api.example.invalid/v1")
        self.assertEqual(inst["secret"], "SVC_API_KEY")
        self.assertEqual(inst["accounts"], ["a", "work"])
        self.assertEqual(inst["pool"], "auto")
        self.assertEqual(inst["commits"], False)
        self.assertEqual(inst["timeout"], 600)


class ValidationTest(RegistryTestCase):
    def test_invalid_kind_raises_registry_error(self):
        path = self.write_registry(
            CONDUCTOR + toml_instrument("bogus", 'kind = "telepathy"\nrun = "x {worktree}"'))
        with self.assertRaises(RegistryError):
            _ork_registry.load(path)

    def test_validate_returns_human_readable_errors(self):
        raw = {
            "conductor": {"host": "claude-code"},
            "instrument": {"bogus": {"kind": "telepathy"}},
        }
        errors = _ork_registry.validate(raw)
        self.assertIsInstance(errors, list)
        self.assertTrue(errors)
        self.assertTrue(all(isinstance(e, str) for e in errors))
        self.assertTrue(any("bogus" in e for e in errors), errors)

    def test_validate_accepts_minimal_valid_raw(self):
        raw = {
            "conductor": {"host": "claude-code"},
            "instrument": {"ok": {"kind": "cli", "run": "ok {worktree}"}},
        }
        self.assertEqual(_ork_registry.validate(raw), [])

    def test_unknown_name_get_raises_keyerror(self):
        reg = _ork_registry.load(self.custom_registry())
        with self.assertRaises(KeyError):
            _ork_registry.get(reg, "no-such-instrument")


class SecretTest(RegistryTestCase):
    def test_secret_names_default_keychain_service(self):
        path = self.write_registry(
            CONDUCTOR + toml_instrument("deepseek", """
                kind = "openai-api"
                base_url = "https://api.deepseek.invalid/v1"
                secret = "DEEPSEEK_API_KEY"
            """))
        reg = _ork_registry.load(path)
        env_var, service = _ork_registry.secret_names(_ork_registry.get(reg, "deepseek"))
        self.assertEqual(env_var, "DEEPSEEK_API_KEY")
        self.assertEqual(service, "orkestra-deepseek")

    def test_secret_service_override(self):
        path = self.write_registry(
            CONDUCTOR + toml_instrument("svc", """
                kind = "anthropic-api"
                base_url = "https://api.example.invalid"
                secret = "SVC_API_KEY"
                secret_service = "custom-service"
            """))
        reg = _ork_registry.load(path)
        self.assertEqual(_ork_registry.secret_names(_ork_registry.get(reg, "svc")),
                         ("SVC_API_KEY", "custom-service"))

    def test_no_secret_still_returns_a_pair(self):
        reg = _ork_registry.load(self.custom_registry())
        env_var, service = _ork_registry.secret_names(_ork_registry.get(reg, "alpha"))
        self.assertIsInstance(env_var, str)
        self.assertIsInstance(service, str)
        self.assertIn("alpha", service)


if __name__ == "__main__":
    unittest.main()
