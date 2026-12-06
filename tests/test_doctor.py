"""Tests for bin/ork-doctor: the instrument loop, --json and --report.

Temp HOME / ORK_HOME / ORK_CONF and a temp registry (no network, no real config). The registry
has one `cli` instrument whose binary does not exist and one `openai-api` instrument whose key lives
in the file backend.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
DOCTOR = os.path.join(BIN, "ork-doctor")
SECRET_VALUE = "FAKE-doctor-test-SECRET-0123456789"
ACCOUNT = "work-agent"
MISSING_BINARY = "ork-doctor-missing-binary-xyz"

REGISTRY = """
[conductor]
host = "claude-code"

[instrument.missingcli]
kind    = "cli"
label   = "Missing CLI"
run     = "%s --prompt-file {prompt_file}"
roles   = ["code"]
tools   = ["missingcli"]
family  = "test"
tier    = "cheap"

[instrument.apikey]
kind           = "openai-api"
label          = "API key"
base_url       = "http://127.0.0.1:9/v1"
secret         = "DOCTOR_TEST_KEY"
secret_service = "orkestra-doctor-test"
roles          = ["text"]
tools          = ["apikey"]
family         = "test"
tier           = "free"
""" % MISSING_BINARY


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-doctor-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.orkhome = os.path.join(self.tmp, "orkhome")
        self.conf = os.path.join(self.tmp, "conf")
        for path in (self.home, self.orkhome, self.conf):
            os.makedirs(path)
        self.registry = os.path.join(self.conf, "instruments.toml")
        with open(self.registry, "w") as fh:
            fh.write(REGISTRY)
        secrets = os.path.join(self.conf, "secrets")
        with open(secrets, "w") as fh:
            fh.write("orkestra-doctor-test=%s\n" % SECRET_VALUE)
        os.chmod(secrets, 0o600)
        # one extra account: the count must be the default "a" plus this one
        os.makedirs(os.path.join(self.conf, "accounts", "apikey", ACCOUNT))

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORK_", "ORKTEST_"))}
        env.update(HOME=self.home, ORK_HOME=self.orkhome, ORK_CONF=self.conf,
                   ORK_SECRET_BACKENDS="file")
        env.pop("ORK_INSTRUMENTS", None)
        env.update(extra)
        return env

    def doctor(self, *args, **extra):
        return subprocess.run(["bash", DOCTOR] + list(args), env=self.env(**extra), cwd=self.tmp,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120)

    def line_for(self, text, name):
        for line in text.splitlines():
            if name in line and "kind" in line:
                return line
        self.fail("no instrument line for %r in:\n%s" % (name, text))

    def test_text_lists_every_instrument(self):
        r = self.doctor()
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("core:", out)
        self.assertIn("policy:", out)
        self.assertIn("instruments (registry: %s):" % os.path.realpath(self.registry), out)

        cli = self.line_for(out, "missingcli")
        self.assertIn("kind cli", cli)
        self.assertIn("bin %s: missing" % MISSING_BINARY, cli)
        self.assertIn("accounts 1", cli)
        self.assertIn("pool off", cli)

        api = self.line_for(out, "apikey")
        self.assertIn("kind openai-api", api)
        self.assertIn("key present (file)", api)
        self.assertIn("accounts 2", api)   # "a" (default home) + work-agent
        self.assertIn("pool off", api)

        # counts, not names; values never printed
        self.assertNotIn(ACCOUNT, out)
        self.assertNotIn(SECRET_VALUE, out + r.stderr)

        cache = os.path.join(self.conf, "doctor.txt")
        self.assertTrue(os.path.isfile(cache))
        with open(cache) as fh:
            self.assertEqual(fh.read(), out)
        again = self.doctor("--cached")
        self.assertEqual((again.returncode, again.stdout), (0, out))

    def test_json_shape(self):
        r = self.doctor("--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        for key in ("generated", "registry", "registry_error", "core", "policy", "instruments"):
            self.assertIn(key, data)
        self.assertEqual(data["registry"], os.path.realpath(self.registry))
        self.assertEqual(data["registry_error"], "")
        self.assertEqual(set(data["core"]), {"git", "python3", "ps", "timeout"})
        self.assertTrue(data["policy"]["valid"])

        instruments = dict((i["name"], i) for i in data["instruments"])
        self.assertEqual(set(instruments), {"missingcli", "apikey"})

        cli = instruments["missingcli"]
        self.assertEqual(cli["kind"], "cli")
        self.assertTrue(cli["enabled"])
        self.assertEqual(cli["binary"], MISSING_BINARY)
        self.assertFalse(cli["binary_present"])
        self.assertIsNone(cli["binary_path"])
        self.assertIsNone(cli["key"])
        self.assertEqual(cli["accounts"], 1)
        self.assertEqual(cli["pool"], "off")

        api = instruments["apikey"]
        self.assertEqual(api["kind"], "openai-api")
        self.assertIsNone(api["binary"])
        self.assertEqual(api["key"], {"service": "orkestra-doctor-test",
                                      "state": "present", "backend": "file"})
        self.assertEqual(api["accounts"], 2)
        self.assertEqual(api["pool"], "off")
        self.assertNotIn(SECRET_VALUE, r.stdout + r.stderr)

    def test_report_masks_home_paths_and_account_names(self):
        r = self.doctor("--report")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("missingcli", out)
        self.assertIn("key present (file)", out)
        self.assertIn("~", out)
        paths = [self.tmp, self.home, self.conf, self.orkhome, os.path.dirname(self.tmp)]
        paths += [os.path.realpath(p) for p in paths]
        try:  # PATH can still point into the real home while HOME is a temp dir
            import pwd
            paths.append(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError, OSError):
            pass
        for path in paths:
            self.assertNotIn(path, out)
        self.assertNotIn(ACCOUNT, out)
        self.assertNotIn(SECRET_VALUE, out + r.stderr)

    def test_missing_ps_is_reported(self):
        """A minimal image without procps: PATH holds only what the doctor needs, no `ps`."""
        pathbin = os.path.join(self.tmp, "pathbin")
        os.makedirs(pathbin)
        for tool in ("bash", "sh", "python3", "git", "mkdir", "dirname", "readlink",
                     "uname", "cat", "sed", "awk", "tr", "find"):
            found = shutil.which(tool)
            if found:
                os.symlink(found, os.path.join(pathbin, tool))

        r = self.doctor(PATH=pathbin)
        self.assertEqual(r.returncode, 0, r.stderr)
        ps_lines = [line for line in r.stdout.splitlines()
                    if "ps" in line and "procps" in line]
        self.assertTrue(ps_lines, r.stdout)
        self.assertIn("[--]", ps_lines[0])
        self.assertIn("install procps (Debian/Ubuntu: sudo apt-get install -y procps)", ps_lines[0])

        report = self.doctor("--report", PATH=pathbin)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("install procps", report.stdout)

        j = self.doctor("--json", PATH=pathbin)
        self.assertEqual(j.returncode, 0, j.stderr)
        self.assertIn("ps", json.loads(j.stdout)["core"])
        self.assertFalse(json.loads(j.stdout)["core"]["ps"])

    def test_unknown_argument_is_usage_error(self):
        r = self.doctor("--nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage:", r.stderr)


if __name__ == "__main__":
    unittest.main()
