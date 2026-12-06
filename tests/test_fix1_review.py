"""Regression tests for the fix1 review findings (deepseek: off automatic text, sandbox claim,
flock writer lock, label resolution). No network."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
sys.path.insert(0, BIN)
import _ork_registry as R  # noqa: E402

ORK_OR = os.path.join(BIN, "ork-or")
ORK_REGISTRY = os.path.join(BIN, "ork-registry")
COMMON = os.path.join(BIN, "_ork_common.sh")
EXAMPLE = os.path.join(KIT, "examples", "instruments.example.toml")


class OrkOrAutomaticTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix1-or-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        repo = os.path.join(self.tmp, "repo")
        runs = os.path.join(repo, ".orkestra", "runs", "r1")
        os.makedirs(runs)
        with open(os.path.join(repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write("deepseek: off\n")
        self.inp = os.path.join(runs, "in.txt")
        with open(self.inp, "w", encoding="utf-8") as fh:
            fh.write("summary input\n")
        self.out = os.path.join(runs, "out.md")
        self.env = dict(os.environ, ORK_CONF=self.conf, HOME=self.tmp)

    def gen(self, task):
        return subprocess.run(
            [sys.executable, ORK_OR, "gen", "--task", task, "--in", self.inp, "--out", self.out],
            capture_output=True, text=True, env=self.env)

    def test_automatic_tasks_refuse_deepseek_off(self):
        for task in ("commit-msg", "digest", "report"):
            with self.subTest(task=task):
                p = self.gen(task)
                self.assertEqual(p.returncode, 1, p.stderr)
                self.assertIn("deepseek: off", p.stderr)

    def test_manual_generic_task_keeps_openrouter_skip(self):
        p = self.gen("generic")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertNotIn("deepseek: off", p.stderr)


class RoutingDocTest(unittest.TestCase):
    def test_sandbox_claim_is_scoped_to_sandboxed_adapters(self):
        with open(os.path.join(KIT, "ROUTING.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("builtin third-party adapters that enforce a sandbox", text)
        self.assertNotIn("Third-party code instruments are sandboxed", text)


class LabelResolutionTest(unittest.TestCase):
    def test_get_resolves_display_labels_case_insensitively(self):
        reg = R.load(EXAMPLE)
        self.assertEqual(R.get(reg, "DeepSeek")["name"], "deepseek")
        self.assertEqual(R.get(reg, "deepseek")["name"], "deepseek")
        self.assertEqual(R.get(reg, "DEEPSEEK")["name"], "deepseek")
        self.assertEqual(R.get(reg, "Codex")["name"], "codex")
        with self.assertRaises(KeyError):
            R.get(reg, "no-such-instrument")

    def test_ork_registry_get_accepts_a_label(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, ORK_CONF=td, HOME=td, ORK_INSTRUMENTS=EXAMPLE)
            p = subprocess.run([sys.executable, ORK_REGISTRY, "get", "DeepSeek"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("name\tdeepseek", p.stdout)


class WriterLockFlockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix1-lock-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        os.makedirs(os.path.join(self.conf, "writers"))
        with open(os.path.join(self.conf, "policy.toml"), "w", encoding="utf-8") as fh:
            fh.write("max_parallel_writers = 1\n")
        self.env = dict(os.environ, ORK_CONF=self.conf, HOME=self.tmp)

    def source(self, script):
        return ["bash", "-c", '. "$1"; shift\n' + script, "bash", COMMON]

    def test_killed_holder_releases_the_lock(self):
        held = os.path.join(self.tmp, "held")
        a = subprocess.Popen(self.source('ork_writer_lock "$ORK_CONF/writers"; : > "$HELD"; sleep 30'),
                             cwd=self.tmp, env=dict(self.env, HELD=held),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not os.path.exists(held):
                time.sleep(0.02)
            self.assertTrue(os.path.exists(held), "holder did not acquire the lock")
            a.kill()
            a.wait()
            b = subprocess.run(self.source('ork_writer_lock "$ORK_CONF/writers"; echo GOT'),
                               cwd=self.tmp, env=self.env, capture_output=True, text=True, timeout=10)
            self.assertEqual(b.returncode, 0, b.stderr)
            self.assertIn("GOT", b.stdout)
        finally:
            if a.poll() is None:
                a.kill()
                a.wait()

    def test_stale_legacy_lock_admits_exactly_one_writer(self):
        lock = os.path.join(self.conf, "writers", ".lock")
        os.mkdir(lock)
        stale = time.time() - 120  # older than the 60 s window: the old mkdir lock is dead
        os.utime(lock, (stale, stale))
        got = os.path.join(self.tmp, "got")
        release = os.path.join(self.tmp, "release")
        script = ('ork_writer_slot_acquire test\n'
                  'echo GOT >> "$GOT_FILE"\n'
                  'for ((i = 0; i < 400; i++)); do [ ! -e "$RELEASE" ] || break; sleep 0.02; done\n')
        env = dict(self.env, ORK_WRITER_WAIT="0", GOT_FILE=got, RELEASE=release)
        procs = [subprocess.Popen(self.source(script), cwd=self.tmp, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(3)]
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if os.path.exists(got):
                    with open(got, encoding="utf-8") as fh:
                        if fh.read().strip():
                            break
                time.sleep(0.02)
            with open(got, encoding="utf-8") as fh:
                self.assertTrue(fh.read().strip(), "no writer won the slot")
            deadline = time.monotonic() + 10
            exited = []
            while time.monotonic() < deadline:
                exited = [p for p in procs if p.poll() is not None]
                if len(exited) >= 2:
                    break
                time.sleep(0.02)
            self.assertEqual(len(exited), 2, "exactly two losers should have exited")
            self.assertEqual(sorted(p.returncode for p in exited), [7, 7],
                             "both losers must exit with the slot-busy code")
            alive = [p for p in procs if p.poll() is None]
            self.assertEqual(len(alive), 1, "only the winner should still run")
        finally:
            open(release, "w").close()
            outs = [p.communicate(timeout=15) for p in procs]
        codes = sorted(p.returncode for p in procs)
        self.assertEqual(codes, [0, 7, 7], outs)
        with open(got, encoding="utf-8") as fh:
            self.assertEqual(fh.read().splitlines(), ["GOT"])
        self.assertEqual(os.listdir(os.path.join(self.conf, "writers")), [],
                         "stale .lock dir and slot markers must be gone")


if __name__ == "__main__":
    unittest.main()
