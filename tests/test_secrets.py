"""Tests for the portable secret store (bin/_ork_secrets.py, bin/ork-secret, ork_secret in _ork_common.sh).
File backend plus fake `security` / `secret-tool` on PATH. Never the real Keychain, secret-tool or ~/.config."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
CLI = os.path.join(BIN, "ork-secret")
MOD = os.path.join(BIN, "_ork_secrets.py")
COMMON = os.path.join(BIN, "_ork_common.sh")
VALUE = "FAKE-test-secret-VALUE-0123456789"
SVC = "orkestra-test-svc"

FAKE_SECURITY = """#!/usr/bin/env python3
import binascii, os, sys
store = os.environ["FAKE_STORE"]
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write("security " + " ".join(sys.argv[1:]) + "\\n")
a = sys.argv[1:]
def path(svc): return os.path.join(store, "kc." + svc)
if a[:1] == ["-i"]:
    toks = sys.stdin.read().split()
    assert toks[0] == "add-generic-password"
    svc = toks[toks.index("-s") + 1]
    with open(path(svc), "wb") as fh:
        fh.write(binascii.unhexlify(toks[toks.index("-X") + 1]))
elif a[0] == "find-generic-password":
    p = path(a[a.index("-s") + 1])
    if not os.path.exists(p): sys.exit(44)
    sys.stdout.write(open(p).read() + "\\n")
elif a[0] == "delete-generic-password":
    p = path(a[a.index("-s") + 1])
    if not os.path.exists(p): sys.exit(44)
    os.unlink(p)
else:
    sys.exit(2)
"""

FAKE_SECRET_TOOL = """#!/usr/bin/env python3
import os, sys
store = os.environ["FAKE_STORE"]
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write("secret-tool " + " ".join(sys.argv[1:]) + "\\n")
a = sys.argv[1:]
svc = a[a.index("service") + 1]
p = os.path.join(store, "st." + svc)
if a[0] == "store":
    open(p, "w").write(sys.stdin.read())
elif a[0] == "lookup":
    if not os.path.exists(p): sys.exit(1)
    sys.stdout.write(open(p).read())
elif a[0] == "clear":
    if os.path.exists(p): os.unlink(p)
"""


class SecretsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-secrets-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        self.fakebin = os.path.join(self.tmp, "fakebin")
        self.store = os.path.join(self.tmp, "store")
        os.makedirs(self.fakebin)
        os.makedirs(self.store)
        self.log = os.path.join(self.tmp, "fake.log")
        open(self.log, "w").close()

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORK_", "ORKTEST_"))}
        env.update(ORK_CONF=self.conf, HOME=self.tmp, ORK_SECRET_BACKENDS="file", FAKE_STORE=self.store,
                   FAKE_LOG=self.log, PATH=self.fakebin + os.pathsep + env.get("PATH", ""))
        env.update(extra)
        return env

    def run_cli(self, args, stdin="", **extra):
        return subprocess.run([sys.executable, CLI] + args, input=stdin, env=self.env(**extra), cwd=self.tmp,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def fake(self, name, body):
        p = os.path.join(self.fakebin, name)
        with open(p, "w") as fh:
            fh.write(body)
        os.chmod(p, 0o755)

    def log_text(self):
        with open(self.log) as fh:
            return fh.read()

    def bash_secret(self, var, svc, **extra):
        return subprocess.run(["bash", "-c", '. "$1"; ork_secret "$2" "$3"', "x", COMMON, var, svc],
                              env=self.env(**extra), cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)

    def secrets_file(self):
        return os.path.join(self.conf, "secrets")


class FileBackendTest(SecretsBase):
    def test_set_state_get_delete(self):
        r = self.run_cli(["set", SVC], stdin=VALUE + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(VALUE, r.stdout + r.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(self.secrets_file()).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.conf).st_mode), 0o700)
        r = self.run_cli(["state", SVC])
        self.assertEqual((r.returncode, r.stdout), (0, "present\tfile\n"))
        self.assertNotIn(VALUE, r.stdout + r.stderr)
        r = self.run_cli(["state", "orkestra-other"])
        self.assertEqual((r.returncode, r.stdout), (1, "missing\n"))
        g = subprocess.run([sys.executable, MOD, "get", SVC], env=self.env(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual((g.returncode, g.stdout, g.stderr), (0, VALUE, ""))
        r = self.run_cli(["delete", SVC])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_cli(["state", SVC]).stdout, "missing\n")

    def test_second_service_kept_and_value_with_equals(self):
        self.run_cli(["set", "svc-a"], stdin="a=b=c\n")
        self.run_cli(["set", "svc-b"], stdin="other\n")
        g = subprocess.run([sys.executable, MOD, "get", "svc-a"], env=self.env(), stdout=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(g.stdout, "a=b=c")
        self.assertEqual(self.run_cli(["state", "svc-b"]).stdout, "present\tfile\n")

    def test_value_never_in_argv_and_empty_refused(self):
        r = self.run_cli(["set", SVC, VALUE])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse(os.path.exists(self.secrets_file()))
        for empty in ("", "\n"):
            r = self.run_cli(["set", SVC], stdin=empty)
            self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(os.path.exists(self.secrets_file()))

    def test_bad_service_name_refused(self):
        for bad in ("a b", "a=b", "../x", ""):
            r = self.run_cli(["set", bad], stdin=VALUE)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertNotIn(VALUE, r.stdout + r.stderr)

    def test_wide_mode_refused_for_read_and_write(self):
        self.run_cli(["set", SVC], stdin=VALUE)
        for mode in (0o644, 0o640, 0o666, 0o604):
            os.chmod(self.secrets_file(), mode)
            r = self.bash_secret("ORKTEST_NOPE", SVC)
            self.assertEqual(r.stdout, "", mode)
            self.assertIn("refusing", r.stderr)
            self.assertIn("0600", r.stderr)
            self.assertNotIn(VALUE, r.stdout + r.stderr)
            self.assertEqual(self.run_cli(["state", SVC]).stdout, "missing\n")
            w = self.run_cli(["set", "svc-new"], stdin="x1\n")
            self.assertEqual(w.returncode, 1)
            self.assertNotIn(VALUE, w.stdout + w.stderr)
        os.chmod(self.secrets_file(), 0o600)
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC).stdout, VALUE)

    def test_symlinked_secrets_file_refused(self):
        os.makedirs(self.conf)
        real = os.path.join(self.tmp, "real")
        with open(real, "w") as fh:
            fh.write("%s=%s\n" % (SVC, VALUE))
        os.chmod(real, 0o600)
        os.symlink(real, self.secrets_file())
        r = self.bash_secret("ORKTEST_NOPE", SVC)
        self.assertEqual(r.stdout, "")
        self.assertIn("refusing", r.stderr)

    def test_env_var_wins_and_nothing_logged(self):
        self.run_cli(["set", SVC], stdin="from-file\n")
        r = self.bash_secret("ORKTEST_VAR", SVC, ORKTEST_VAR="from-env")
        self.assertEqual((r.stdout, r.stderr), ("from-env", ""))
        r = self.bash_secret("ORKTEST_VAR", SVC)
        self.assertEqual((r.stdout, r.stderr), ("from-file", ""))

    def test_missing_prints_nothing(self):
        r = self.bash_secret("ORKTEST_VAR", "orkestra-none")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_backends_lists_file(self):
        r = self.run_cli(["backends"])
        self.assertEqual(r.stdout, "file\n")


class FakeToolsTest(SecretsBase):
    def test_keychain_value_not_in_argv(self):
        self.fake("security", FAKE_SECURITY)
        r = self.run_cli(["set", SVC], stdin=VALUE + "\n", ORK_SECRET_BACKENDS="keychain")
        self.assertEqual((r.returncode, r.stdout), (0, "stored\tkeychain\n"), r.stderr)
        self.assertNotIn(VALUE, r.stdout + r.stderr)
        r = self.run_cli(["state", SVC], ORK_SECRET_BACKENDS="keychain")
        self.assertEqual(r.stdout, "present\tkeychain\n")
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC, ORK_SECRET_BACKENDS="keychain").stdout, VALUE)
        log = self.log_text()
        self.assertIn("security -i", log)
        self.assertIn("-a orkestra", log)
        self.assertNotIn(VALUE, log)
        self.assertNotIn(VALUE.encode().hex(), log)
        self.assertFalse(os.path.exists(self.secrets_file()))
        self.assertEqual(self.run_cli(["delete", SVC], ORK_SECRET_BACKENDS="keychain").returncode, 0)
        self.assertEqual(self.run_cli(["state", SVC], ORK_SECRET_BACKENDS="keychain").stdout, "missing\n")

    def test_secret_tool_value_on_stdin_only(self):
        self.fake("secret-tool", FAKE_SECRET_TOOL)
        r = self.run_cli(["set", SVC], stdin=VALUE + "\n", ORK_SECRET_BACKENDS="secret-tool")
        self.assertEqual((r.returncode, r.stdout), (0, "stored\tsecret-tool\n"), r.stderr)
        self.assertEqual(self.run_cli(["state", SVC], ORK_SECRET_BACKENDS="secret-tool").stdout,
                         "present\tsecret-tool\n")
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC, ORK_SECRET_BACKENDS="secret-tool").stdout, VALUE)
        log = self.log_text()
        self.assertIn("service " + SVC, log)
        self.assertIn("account orkestra", log)
        self.assertNotIn(VALUE, log)
        self.assertNotIn(VALUE, r.stdout + r.stderr)
        self.assertEqual(self.run_cli(["delete", SVC], ORK_SECRET_BACKENDS="secret-tool").returncode, 0)

    def test_chain_order_keychain_then_secret_tool_then_file(self):
        self.fake("security", FAKE_SECURITY)
        self.fake("secret-tool", FAKE_SECRET_TOOL)
        chain = "keychain,secret-tool,file"
        self.run_cli(["set", SVC, "--backend", "file"], stdin="in-file\n", ORK_SECRET_BACKENDS=chain)
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC, ORK_SECRET_BACKENDS=chain).stdout, "in-file")
        self.run_cli(["set", SVC, "--backend", "secret-tool"], stdin="in-st\n", ORK_SECRET_BACKENDS=chain)
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC, ORK_SECRET_BACKENDS=chain).stdout, "in-st")
        self.run_cli(["set", SVC, "--backend", "keychain"], stdin="in-kc\n", ORK_SECRET_BACKENDS=chain)
        self.assertEqual(self.bash_secret("ORKTEST_NOPE", SVC, ORK_SECRET_BACKENDS=chain).stdout, "in-kc")
        self.assertEqual(self.run_cli(["backends"], ORK_SECRET_BACKENDS=chain).stdout,
                         "keychain\nsecret-tool\nfile\n")


if __name__ == "__main__":
    unittest.main()
