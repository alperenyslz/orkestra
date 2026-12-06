import os
from pathlib import Path
import pty
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "ork-setup"
SECRET = "FAKE-test-SUPERSECRET-12345"


class SetupCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.home = self.temp / "home"
        self.conf = self.temp / "conf"
        self.kit = self.temp / "kit"
        self.fakebin = self.temp / "fakebin"
        for d in (self.home, self.conf, self.kit, self.fakebin):
            d.mkdir()
        for name in ("claude", "codex"):
            path = self.fakebin / name
            path.write_text("#!/bin/sh\necho '%s 1.2.3'\n" % name)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            ORK_HOME=str(self.kit),
            ORK_CONF=str(self.conf),
            ORK_SECRET_BACKENDS="file",
            ORK_SETUP_NO_DOCTOR="1",
            PATH=os.pathsep.join([str(self.fakebin), os.path.dirname(sys.executable), "/usr/bin", "/bin"]),
        )
        for var in ("ORK_INSTRUMENTS", "ORK_POLICY", "DEEPSEEK_API_KEY"):
            self.env.pop(var, None)

    def run_cli(self, *args, stdin=subprocess.DEVNULL, env=None):
        return subprocess.run([str(CLI), *args], stdin=stdin, capture_output=True, text=True,
                              env=env or self.env, cwd=str(self.temp))

    def answers(self, text):
        path = self.temp / "answers.toml"
        path.write_text(text)
        return str(path)

    def tree(self):
        return sorted(str(p.relative_to(self.temp)) for p in self.temp.rglob("*")
                      if p.relative_to(self.temp).parts[0] in ("home", "conf")
                      and len(p.relative_to(self.temp).parts) > 1)

    BASIC = """
[setup]
conductor = "claude-code"
install_conductor = true
[[instrument]]
name = "codex"
kind = "builtin"
command = "ork-codex"
roles = ["code"]
family = "openai"
tier = "subscription-limited"
[policy]
autonomy = "plan-approve"
push = "never"
"""

    def test_answers_apply_writes_and_installs_conductor(self):
        r = self.run_cli("--answers", self.answers(self.BASIC), "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('[instrument.codex]', (self.conf / "instruments.toml").read_text())
        self.assertIn("plan-approve", (self.conf / "policy.toml").read_text())
        self.assertTrue((self.home / ".claude" / "skills" / "orkestra" / "SKILL.md").is_file())
        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("claude-code", status.stdout)

    def test_dry_run_writes_nothing(self):
        before = self.tree()
        r = self.run_cli("--answers", self.answers(self.BASIC), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Plan:", r.stdout)
        self.assertEqual(self.tree(), before)

    def test_pool_without_consent_fails(self):
        text = self.BASIC + '[[account]]\ninstrument = "codex"\nname = "work"\n[pool]\ncodex = "auto"\n'
        before = self.tree()
        r = self.run_cli("--answers", self.answers(text), "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertIn("pool_tos", r.stderr)
        self.assertEqual(self.tree(), before)

    def test_pool_with_consent_sets_registry_pool(self):
        text = self.BASIC + '[pool]\ncodex = "auto"\n[consent]\npool_tos = true\n'
        r = self.run_cli("--answers", self.answers(text), "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('pool = "auto"', (self.conf / "instruments.toml").read_text())

    def test_secret_from_env_never_printed(self):
        text = self.BASIC + '[[secret]]\nservice = "orkestra-deepseek"\nfrom_env = "DEEPSEEK_API_KEY"\n'
        env = dict(self.env, DEEPSEEK_API_KEY=SECRET)
        r = self.run_cli("--answers", self.answers(text), "--yes", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertNotIn(SECRET, "".join(p.read_text() for p in self.temp.rglob("*.toml")))

    def test_answers_with_secret_value_rejected(self):
        text = self.BASIC + '[[secret]]\nservice = "orkestra-x"\nfrom_env = "X"\nvalue = "%s"\n' % SECRET
        r = self.run_cli("--answers", self.answers(text), "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(SECRET, r.stdout + r.stderr)

    def test_no_tty_without_answers_exits_2(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 2)
        self.assertIn("--answers", r.stderr)
        self.assertEqual(self.tree(), [])

    def test_template_and_conductor_subcommand(self):
        r = self.run_cli("--print-answers-template")
        self.assertEqual(r.returncode, 0)
        self.assertIn("[setup]", r.stdout)
        r = self.run_cli("conductor", "gemini")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / ".gemini" / "GEMINI.md").is_file())
        r = self.run_cli("conductor", "gemini", "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- pty ---------------------------------------------------------------

    def drive(self, script, args=()):
        """Run ork-setup on a pty; script = [(expected prompt text, reply or None to Ctrl-C)]."""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(str(self.temp))
            os.execve(str(CLI), [str(CLI), *args], self.env)
        out = b""

        def read_until(text, timeout=20):
            nonlocal out
            end = time.time() + timeout
            while text.encode() not in out[read_until.mark:]:
                if time.time() > end:
                    self.fail("timeout waiting for %r; got %r" % (text, out.decode("utf-8", "replace")[-400:]))
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        return
                    if not chunk:
                        return
                    out += chunk
            read_until.mark = out.index(text.encode(), read_until.mark) + len(text)

        read_until.mark = 0
        try:
            for expect, reply in script:
                read_until(expect)
                os.write(fd, b"\x03" if reply is None else reply.encode() + b"\r")
            # Keep reading until EOF/EIO (child gone) with a generous timeout, so a
            # loaded machine cannot cut the output short. If a Ctrl-C byte was lost,
            # fall back to SIGINT after a few seconds.
            interrupted = bool(script) and script[-1][1] is None
            start = time.time()
            end = start + 60
            sigint_sent = False
            while time.time() < end:
                if interrupted and not sigint_sent and time.time() > start + 5:
                    try:
                        os.kill(pid, signal.SIGINT)
                    except OSError:
                        pass
                    sigint_sent = True
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk
        finally:
            status = 9
            for _ in range(300):
                done, st = os.waitpid(pid, os.WNOHANG)
                if done:
                    status = st
                    break
                time.sleep(0.1)
            else:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
            os.close(fd)
        return out.decode("utf-8", "replace"), os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status >> 8

    def test_wizard_hidden_key_and_apply(self):
        script = [
            ("Conductor (", "claude-code"),
            ("Enable codex?", ""),
            ("Add an API instrument", "y"),
            ("API kind", "openai-api"),
            ("Instrument name", "deepseek"),
            ("Base URL", "https://api.deepseek.com/v1"),
            ("Default model", "deepseek-chat"),
            ("key (blank", "DEEPSEEK_API_KEY"),
            ("explicitly trust", ""),
            ("(hidden, Enter to skip)", SECRET),
            ("Add an API instrument", "n"),
            ("Add an account", "n"),
            ("autonomy", ""),
            ("push", ""),
            ("merge_main", ""),
            ("paid_usd_per_run", ""),
            ("paid_usd_per_day", ""),
            ("Apply this plan?", "y"),
        ]
        out, code = self.drive(script)
        self.assertEqual(code, 0, out)
        self.assertNotIn(SECRET, out)
        self.assertIn("stored secret orkestra-deepseek", out)
        registry = (self.conf / "instruments.toml").read_text()
        self.assertIn("[instrument.deepseek]", registry)
        self.assertIn("third_party = true", registry)  # fix1: external endpoint, no trust decision
        self.assertNotIn(SECRET, registry)
        self.assertTrue((self.conf / "secrets").is_file())
        self.assertTrue((self.home / ".claude" / "skills" / "orkestra" / "SKILL.md").is_file())

    def test_wizard_ctrl_c_leaves_no_files(self):
        script = [("Conductor (", "claude-code"), ("Enable codex?", "y"), ("Add an API instrument", None)]
        out, code = self.drive(script)
        self.assertEqual(code, 130, out)
        self.assertIn("nothing was written", out)
        self.assertEqual(self.tree(), [])

    def test_wizard_decline_writes_nothing(self):
        script = [
            ("Conductor (", "none"), ("Enable codex?", "y"),
            ("Add an API instrument", "n"), ("Add an account", "n"),
            ("autonomy", ""), ("push", ""), ("merge_main", ""),
            ("paid_usd_per_run", ""), ("paid_usd_per_day", ""), ("Apply this plan?", "n"),
        ]
        out, code = self.drive(script)
        self.assertEqual(code, 0, out)
        self.assertIn("nothing was written", out)
        self.assertEqual(self.tree(), [])


if __name__ == "__main__":
    unittest.main()
