"""Regression tests for the fix3 review findings: writer-slot marker never reaches cli templates, a malformed Deploy
credential is a provider failure in auto mode, HTTP error bodies are never printed. No network."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import test_fix3 as F  # noqa: E402

BIN = F.BIN


class CliTemplateSlotTest(F.Fixture):
    def test_cli_template_never_sees_the_slot_marker(self):
        probe = self.conf / "probe.txt"
        fake = self.h.fakes / "fake-agent"
        fake.write_text('#!/usr/bin/env bash\necho "held=[${ORK_WRITER_SLOT_HELD-UNSET}]" > "$PROBE"\n')
        fake.chmod(0o755)
        # even an inherited marker must not pass through a cli template
        self.h.call(*self.h.dispatch("fake"), PROBE=str(probe), ORK_WRITER_SLOT_HELD="/inherited/1.x")
        self.assertEqual(probe.read_text().strip(), "held=[UNSET]")


    def test_user_ok_override_is_recorded_once(self):
        self.h.policy.write_text(F.AUTO.replace("expensive_calls_per_run = 1", "expensive_calls_per_run = 0"))
        self.h.call(*self.h.dispatch("fake"), ORK_RUN_MODEL="large", ORK_RUN_JUSTIFY="r", ORK_RUN_USER_OK="user said yes")
        log = self.rd / "run_overrides.log"
        self.assertEqual(len(log.read_text().splitlines()), 1, log.read_text())


class OrkOrProviderTest(unittest.TestCase):
    DUMMY = "FAKE-dummy-0123456789ABCDEFGHIJ"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        (self.root / "conf").mkdir()
        self.inp = self.root / "in.txt"
        self.inp.write_text("hello\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORK_", "DEPLOY_", "OPENROUTER_"))}
        env.update(ORK_CONF=str(self.root / "conf"), HOME=str(self.root), ORK_SECRET_BACKENDS="env")
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.m = F.load_or()

    def gen(self, provider="auto"):
        a = mock.Mock(inp=str(self.inp), out=str(self.root / "o.md"), task="generic", provider=provider, model=None,
                      run="r", max_tokens=100)
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                self.m.cmd_gen(a)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (print(e.code, file=sys.stderr) or 1)
        return code, out.getvalue(), err.getvalue()

    def test_malformed_deploy_key_continues_to_openrouter_in_auto(self):
        os.environ["DEPLOY_API_KEY"] = "FAKE-bad-key\nINJECTED"
        os.environ["OPENROUTER_API_KEY"] = "FAKE-or-good-key-0123456789"
        calls = []

        def chat(base, key, model, task, text, mt):
            calls.append(base)
            return "done", {}
        with mock.patch.object(self.m, "call_chat", chat), \
                mock.patch.object(self.m, "free_models", return_value=["a/b:free"]):
            code, out, err = self.gen("auto")
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [self.m.API])
        self.assertIn("deploy", err)
        self.assertNotIn("INJECTED", out + err)
        self.assertNotIn("FAKE-bad-key", out + err)
        # an explicit deploy request still fails hard
        code, out, err = self.gen("deploy")
        self.assertEqual(code, 1)
        self.assertIn("malformed", err)

    def test_http_error_body_is_never_printed(self):
        os.environ["OPENROUTER_API_KEY"] = self.DUMMY
        body = ""
        for off in (0, 190, 500):
            body = body.ljust(off, "x") + self.DUMMY
        body = body.ljust(800, "y")

        def boom(*a, **k):
            raise urllib.error.HTTPError("http://x.invalid", 400, "Bad", {}, io.BytesIO(body.encode()))
        with mock.patch.object(self.m, "http", boom), mock.patch.object(self.m, "free_models", return_value=["a/b:free"]):
            code, out, err = self.gen("openrouter")
        self.assertEqual(code, 1)
        self.assertIn("HTTP 400", err)
        usage = (self.root / "conf" / "usage.jsonl").read_text()
        for text in (out, err, usage):
            for frag in (self.DUMMY[:10], "xxxx", "yyyy"):
                self.assertNotIn(frag, text)

    def test_error_field_is_redacted_before_truncation(self):
        os.environ["OPENROUTER_API_KEY"] = self.DUMMY
        resp = {"error": {"message": "x" * 270 + self.DUMMY}}
        self.m.clean_key(self.DUMMY, "t")
        with mock.patch.object(self.m, "http", return_value=resp):
            with self.assertRaises(RuntimeError) as cm:
                self.m.call_chat("http://x.invalid", self.DUMMY, "m", "generic", "t", 10)
        self.assertNotIn(self.DUMMY[:5], str(cm.exception))


if __name__ == "__main__":
    unittest.main()
