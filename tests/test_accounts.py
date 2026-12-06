import os, stat, subprocess, sys, tempfile, time, unittest

BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
ACC = os.path.join(BIN, "_ork_accounts.py")

REG = """
[conductor]
host = "claude-code"
[instrument.agy]
kind = "builtin"
command = "ork-ui"
tools = ["agy", "agy-review"]
pool = "%s"
[instrument.foo]
kind = "cli"
run = "foo {prompt_file}"
pool = "auto"
"""


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.conf = os.path.join(self.d.name, "conf"); os.makedirs(self.conf)
        self.home = os.path.join(self.d.name, "home"); os.makedirs(self.home)
        self.reg = os.path.join(self.d.name, "inst.toml")
        self.pool("off")

    def tearDown(self):
        self.d.cleanup()

    def pool(self, mode):
        with open(self.reg, "w") as f: f.write(REG % mode)

    def run_acc(self, *args, **env):
        e = dict(os.environ, ORK_CONF=self.conf, ORK_INSTRUMENTS=self.reg, ORK_IDLE="0", HOME=self.home)
        e.pop("ORK_AGY_POOL", None); e.pop("ORK_FOO_POOL", None)
        e.update(env)
        return subprocess.run([sys.executable, ACC] + list(args), capture_output=True, text=True, env=e)

    def mk(self, inst, name):
        p = os.path.join(self.conf, "accounts", inst, name); os.makedirs(p); return p

    def pick(self, inst, *a, **env):
        r = self.run_acc(inst, "pick", *a, **env)
        return r.stdout.split("\t")[0] if r.returncode == 0 else None

    def test_pool_off(self):
        self.mk("agy", "work")
        self.assertEqual(self.pick("agy", "auto"), "a")
        self.assertEqual(self.pick("agy", "work"), "work")
        self.assertEqual(self.pick("agy", "auto", "a"), "a")
        r = self.run_acc("agy", "pick", "nope"); self.assertNotEqual(r.returncode, 0)

    def test_pool_auto_rotation_and_cool(self):
        self.pool("auto")
        self.mk("agy", "b"); self.mk("agy", "c")
        # fewest calls wins among idle accounts
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as f:
            for acc in ("a", "a", "b"):
                f.write('{"ts":"%s","tool":"agy","account":"%s"}\n' % (ts, acc))
        self.assertEqual(self.pick("agy", "auto"), "c")
        # busy account loses to idle one
        bd = os.path.join(self.conf, "accounts", "agy", ".state", "busy"); os.makedirs(bd)
        open(os.path.join(bd, "c.%d" % os.getpid()), "w").close()
        self.assertEqual(self.pick("agy", "auto"), "b")
        # cooled account is skipped
        self.assertEqual(self.run_acc("agy", "cool", "b", "30").returncode, 0)
        self.assertEqual(self.pick("agy", "auto"), "a")
        self.assertEqual(self.pick("agy", "auto", "a"), "c")
        lst = [l.split("\t") for l in self.run_acc("agy", "list").stdout.splitlines()]
        self.assertEqual({l[0]: l[4] for l in lst}["b"] != "0", True)

    def test_env_override(self):
        self.mk("agy", "b")
        self.assertEqual(self.pick("agy", "auto"), "a")
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as f:
            f.write('{"ts":"%s","tool":"agy","account":"a"}\n' % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        self.assertEqual(self.pick("agy", "auto", "", ORK_AGY_POOL="auto"), "b")
        self.pool("auto")
        self.assertEqual(self.pick("agy", "auto", "", ORK_AGY_POOL="off"), "a")

    def test_other_instrument(self):
        self.mk("foo", "x")
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as f:
            f.write('{"ts":"%s","tool":"foo","account":"a"}\n' % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        self.assertEqual(self.pick("foo", "auto"), "x")  # registry pool = auto

    def test_legacy_agy_home(self):
        p = os.path.join(self.conf, "agy-old", ".gemini", "antigravity-cli"); os.makedirs(p)
        open(os.path.join(p, "antigravity-oauth-token"), "w").close()
        os.makedirs(os.path.join(self.conf, "agy-notoken"))
        self.assertEqual(self.pick("agy", "old"), "old")
        self.assertIsNone(self.pick("agy", "notoken"))
        self.assertEqual(self.run_acc("agy", "home", "old").stdout.strip(), os.path.join(self.conf, "agy-old"))
        # legacy cool file honored
        os.makedirs(os.path.join(self.conf, "agy_cool"))
        with open(os.path.join(self.conf, "agy_cool", "old"), "w") as f: f.write(str(time.time() + 600))
        self.pool("auto")
        self.assertEqual(self.pick("agy", "auto"), "a")
        self.assertEqual(self.pick("agy", "auto", "a"), "old")  # only candidate, even if cooled

    def test_add(self):
        open(os.path.join(self.home, ".gitconfig"), "w").close()
        r = self.run_acc("foo", "add", "work")
        self.assertEqual(r.returncode, 0, r.stderr)
        h = os.path.join(self.conf, "accounts", "foo", "work")
        self.assertEqual(stat.S_IMODE(os.stat(h).st_mode), 0o700)
        self.assertTrue(os.path.islink(os.path.join(h, ".gitconfig")))
        self.assertIn("HOME=" + h, r.stdout)
        self.assertEqual(self.pick("foo", "work"), "work")
        self.assertNotEqual(self.run_acc("foo", "add", "../evil").returncode, 0)
        self.assertNotEqual(self.run_acc("foo", "add", "a").returncode, 0)

    def test_shim(self):
        self.mk("agy", "b")
        r = subprocess.run([sys.executable, os.path.join(BIN, "_ork_agy_acct.py"), "pick", "b"], capture_output=True, text=True,
                           env=dict(os.environ, ORK_CONF=self.conf, ORK_INSTRUMENTS=self.reg, HOME=self.home))
        self.assertEqual(r.stdout.split("\t")[0], "b")


if __name__ == "__main__":
    unittest.main()
