"""Regression tests for the fix2 final review: writer-slot token, quota reservation after the slot, ork-or key
handling, builtin third_party default. No network: fake binaries on PATH, temp ORK_CONF / ORK_POLICY / ORK_INSTRUMENTS."""
import importlib.machinery
import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import test_enforce as E  # noqa: E402  (helper only: its test class is not subclassed, so it is not rerun here)

BIN = E.BIN
sys.path.insert(0, str(BIN))
import _ork_registry  # noqa: E402

AUTO = 'autonomy = "auto-local"\nmax_parallel_writers = 1\n[budget]\nexpensive_calls_per_run = 1\n'


class Fixture(unittest.TestCase):
    def setUp(self):
        self.h = E.PolicyEnforcementTest("setUp")
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.rd, self.conf, self.env = self.h.rd, self.h.conf, self.h.env
        self.h.policy.write_text(AUTO)
        self.holders = []
        self.addCleanup(self.stop_holders)

    def stop_holders(self):
        for p in self.holders:
            p.kill()
            p.wait()

    def hold_slot(self, tool="cheap"):
        """A live process owning a writer slot marker (a cheap writer that is running)."""
        p = subprocess.Popen(["sleep", "120"])
        self.holders.append(p)
        wd = self.conf / "writers"
        wd.mkdir(exist_ok=True)
        marker = wd / ("%d.%s" % (p.pid, tool))
        marker.write_text("%d\n" % p.pid)
        return p, marker

    def release_slot(self, holder):
        holder[0].kill()
        holder[0].wait()


class SlotTokenTest(Fixture):
    def acquire(self, script, **env):
        return subprocess.run(["bash", "-c", '. "$1"; ' + script, "bash", str(BIN / "_ork_common.sh")],
                              cwd=self.h.repo, env=dict(self.env, ORK_WRITER_WAIT="0", **env),
                              capture_output=True, text=True, timeout=30)

    def test_bare_one_or_foreign_marker_does_not_bypass_the_limit(self):
        holder = self.hold_slot()
        p = self.acquire("ork_writer_slot_acquire ds", ORK_WRITER_SLOT_HELD="1")
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertIn("REROUTE writers:", p.stderr)
        # a real live marker that belongs to a process which is not our ancestor
        p = self.acquire("ork_writer_slot_acquire ds", ORK_WRITER_SLOT_HELD=str(holder[1]))
        self.assertEqual(p.returncode, 7, p.stderr)
        # stale / outside path
        p = self.acquire("ork_writer_slot_acquire ds", ORK_WRITER_SLOT_HELD=str(self.conf / "writers" / "1.x"))
        self.assertEqual(p.returncode, 7, p.stderr)

    def test_child_of_the_slot_owner_takes_no_second_slot(self):
        script = ('ork_writer_slot_acquire parent || exit 3\n'
                  'export ORK_WRITER_SLOT_HELD="$ORK_WRITER_SLOT"\n'
                  'bash -c \'. "$1"; ork_writer_slot_acquire child && echo CHILD_OK; ls "$ORK_CONF/writers"\' bash "$1"\n')
        p = self.acquire(script)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("CHILD_OK", p.stdout)
        self.assertEqual(len([x for x in p.stdout.split() if x.endswith(".parent") or x.endswith(".child")]), 1, p.stdout)
        self.assertFalse(any(x.endswith(".child") for x in p.stdout.split()), p.stdout)


class QuotaReservationTest(Fixture):
    def test_queued_codex_runs_cannot_exceed_the_quota(self):
        holder = self.hold_slot()
        procs = []
        for task in ("t1", "t2"):
            cmd = [str(BIN / "ork-codex"), "run", str(self.h.repo), str(self.h.brief), str(self.rd / (task + ".out.md"))]
            procs.append(subprocess.Popen(cmd, cwd=self.h.repo, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          env=dict(self.env, ORK_WRITER_WAIT="60", ORK_CODEX_EFFORT="high",
                                                   ORK_CODEX_JUSTIFY="r")))
        time.sleep(2)  # both passed the precheck and wait for the slot
        self.assertFalse((self.rd / "codex_justify.log").exists())
        self.release_slot(holder)
        res = [(p.wait(timeout=60), p.stderr.read()) for p in procs]
        self.assertEqual(sorted(r[0] for r in res), [0, 9], res)
        self.assertEqual(len((self.rd / "codex_justify.log").read_text().splitlines()), 1)
        self.assertIn("NEEDS APPROVAL:", [r[1] for r in res if r[0] == 9][0])

    def test_writer_timeout_consumes_no_quota_cli_and_agy(self):
        cases = [("fake", dict(ORK_RUN_MODEL="large", ORK_RUN_JUSTIFY="r"), "run_justify.log"),
                 ("agy", dict(ORK_AGY_MODEL="test-xhigh", ORK_AGY_JUSTIFY="r"), "agy_justify.log")]
        for inst, env, logname in cases:
            with self.subTest(inst=inst):
                holder = self.hold_slot()
                self.h.call(*self.h.dispatch(inst), code=7, contains="REROUTE writers:", ORK_WRITER_WAIT="0", **env)
                self.assertFalse((self.rd / logname).exists() and (self.rd / logname).read_text(), "quota consumed")
                self.release_slot(holder)
                self.h.call(*self.h.dispatch(inst), **env)  # the retry still has its one call
                self.assertEqual(len((self.rd / logname).read_text().splitlines()), 1)
                (self.rd / logname).unlink()


def load_or():
    loader = importlib.machinery.SourceFileLoader("ork_or_mod", str(BIN / "ork-or"))
    spec = importlib.util.spec_from_loader("ork_or_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class OrkOrKeyTest(unittest.TestCase):
    KEY = "FAKE-key-ABCDEFGHIJKLMNOP"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.conf = self.root / "conf"
        self.conf.mkdir()
        self.fb = self.root / "fb"
        self.fb.mkdir()
        self.inp = self.root / "in.txt"
        self.inp.write_text("hello\n")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()  # closed port: connection refused, no network

    def fake_secret_tool(self, printf_arg):
        p = self.fb / "secret-tool"
        p.write_text("#!/usr/bin/env bash\nprintf '%s' " + printf_arg + "\n")
        p.chmod(0o755)

    def run_or(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORK_", "DEPLOY_", "OPENROUTER_"))}
        env.update(ORK_CONF=str(self.conf), HOME=str(self.root), PATH=str(self.fb) + os.pathsep + env["PATH"],
                   ORK_SECRET_BACKENDS="secret-tool", ORK_DEPLOY_BASE="http://127.0.0.1:%d" % self.port)
        return subprocess.run([str(BIN / "ork-or"), *args, "--in", str(self.inp), "--out", str(self.root / "o.md")],
                              env=env, capture_output=True, text=True, timeout=60)

    def assert_no_key(self, p):
        for text in (p.stdout, p.stderr):
            self.assertNotIn("ABCDEFGHIJKLMNOP", text)
            self.assertNotIn("FAKE-key", text)

    def test_trailing_cr_key_never_appears_in_output(self):
        self.fake_secret_tool("$'%s\\r\\n'" % self.KEY)
        p = self.run_or("gen", "--provider", "deploy")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("all providers failed", p.stderr)
        self.assert_no_key(p)

    def test_embedded_newline_key_is_rejected_without_the_value(self):
        self.fake_secret_tool("$'FAKE-key-ABCDEFGH\\nIJKLMNOP'")
        p = self.run_or("gen", "--provider", "deploy")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("malformed", p.stderr)
        self.assert_no_key(p)

    def test_clean_key_and_safe_err_unit(self):
        m = load_or()
        self.assertEqual(m.clean_key(self.KEY + "\r\n", "X"), self.KEY)
        with self.assertRaises(SystemExit) as cm:
            m.clean_key("ab\x00cd", "X")
        self.assertNotIn("ab", str(cm.exception))
        # the old failure: header validation raises ValueError that quotes the credential
        with mock.patch.object(m.urllib.request, "urlopen",
                               side_effect=ValueError("Invalid header value b'Bearer %s'" % self.KEY)):
            try:
                m.call_chat("http://x.invalid", self.KEY, "mod", "generic", "t", 10)
            except Exception as e:
                self.assertNotIn(self.KEY, m.safe_err(e))
        self.assertNotIn(self.KEY, m.safe_err(RuntimeError("echo %s" % self.KEY)))


class BuiltinThirdPartyDefaultTest(unittest.TestCase):
    def test_omitted_third_party_defaults_true_for_builtin_apis_only(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "i.toml")
            with open(p, "w") as fh:
                fh.write('[conductor]\nhost = "claude-code"\n'
                         '[instrument.a]\nkind = "builtin"\ncommand = "ork-ds"\n'
                         '[instrument.b]\nkind = "builtin"\ncommand = "ork-or"\n'
                         '[instrument.c]\nkind = "builtin"\ncommand = "ork-ds"\nthird_party = false\n'
                         '[instrument.d]\nkind = "builtin"\ncommand = "ork-codex"\n')
            inst = _ork_registry.load(p)["instruments"]
        self.assertEqual([inst[k]["third_party"] for k in "abcd"], [True, True, False, False])


if __name__ == "__main__":
    unittest.main()
