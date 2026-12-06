"""Regression tests for the phase-2 advisories: quota precheck env cannot hide the override audit line, ork-or never
leaks a key (also in JSON-escaped form) via error text, ork-ds strips the writer-slot marker before its claude child.
No network: fake binaries on PATH, temp ORK_CONF / ORK_POLICY / ORK_INSTRUMENTS."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import test_fix3 as F  # noqa: E402
import test_fix1 as F1  # noqa: E402

BIN = F.BIN


class PrecheckEnvTest(F.Fixture):
    def test_reserve_logs_override_even_with_exported_precheck(self):
        self.h.policy.write_text(F.AUTO.replace("expensive_calls_per_run = 1", "expensive_calls_per_run = 0"))
        script = '. "$1"; ork_expensive_reserve "$2" "$3" "$2/x_justify.log" "pick"'
        p = subprocess.run(["bash", "-c", script, "bash", str(BIN / "_ork_common.sh"), str(self.rd), str(self.h.repo)],
                           cwd=self.h.repo, env=dict(self.env, ORK_QUOTA_PRECHECK="1", ORK_RUN_USER_OK="user said yes"),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        log = self.rd / "run_overrides.log"
        self.assertTrue(log.exists(), p.stderr)
        self.assertEqual(len(log.read_text().splitlines()), 1)


class SafeErrEscapedKeyTest(unittest.TestCase):
    KEY = 'FAKE-te"st\\key-ABCDEFGH0123456789'

    def test_escaped_forms_and_upstream_text_never_leak(self):
        m = F.load_or()
        m.KNOWN_KEYS.append(self.KEY)
        frags = ['te"st', 'te\\"st', "key-ABCDEFGH", "ABCDEFGH" + "0123"]
        esc = json.dumps(self.KEY)[1:-1]
        out = m.safe_err(RuntimeError("bad %s and %s and %r" % (self.KEY, esc, self.KEY)))
        for f in frags:
            self.assertNotIn(f, out)
        resp = {"error": {"message": "echo " + self.KEY, "code": 401}}
        with mock.patch.object(m, "http", return_value=resp):
            with self.assertRaises(RuntimeError) as cm:
                m.call_chat("http://x.invalid", self.KEY, "m", "generic", "t", 10)
        for f in frags + [esc]:
            self.assertNotIn(f, str(cm.exception))


class DsMarkerTest(F1.Base):
    def test_claude_child_never_inherits_writer_slot_marker(self):
        self.fake("claude", '#!/usr/bin/env bash\necho "HELD=[${ORK_WRITER_SLOT_HELD-UNSET}]" >> "$FAKE_LOG"\n'
                            'cat >/dev/null\necho \'{"result":"done","usage":{"input_tokens":1,"output_tokens":1},"is_error":false}\'\n')
        self.fake("litellm", F1.FAKE_LITELLM)
        self.write_reg('[instrument.acme]\nkind = "openai-api"\nroles = ["code"]\nbase_url = "https://x.example/v1"\n'
                       'secret = "ACME_KEY"\nmodels = { default = "m" }\nprice = { input = 1, output = 1 }\n')
        with open(self.policy, "w") as fh:
            fh.write('autonomy = "auto-local"\nthird_party_code = "on"\n')
        root, brief = self.repo()
        out = os.path.join(os.path.dirname(brief), "t.out.md")
        wd = os.path.join(self.conf, "writers")
        os.makedirs(wd, exist_ok=True)
        # the shell owns the marker, so ork-ds (its child) sees it as inherited
        script = ('m="$1/$$.ds"; echo $$ > "$m"; ORK_WRITER_SLOT_HELD="$m" bash "$2" run "$3" "$4" "$5"; rc=$?; '
                  'rm -f "$m"; exit $rc')
        p = self.sh(["bash", "-c", script, "bash", wd, F1.DS, root, brief, out], ORK_DS_INSTRUMENT="acme",
                    ACME_KEY=F1.KEY, ORK_DS_USER_OK="")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        log = self.log_text()
        self.assertIn("HELD=[UNSET]", log)
        self.assertNotIn(wd, log)
        self.assertNotIn(F1.KEY, p.stdout + p.stderr + log)


if __name__ == "__main__":
    unittest.main()
