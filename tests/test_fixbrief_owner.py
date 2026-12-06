"""bin/ork-fixbrief picks the fix owner from the instrument registry (like bin/ork-route).

The run dir is a temp directory with .orkestra/config.md (the verify command) and a review file
with BLOCKING items. ORK_CONF points at a temp registry so the user's real instruments are never read.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
FIXBRIEF = os.path.join(BIN, "ork-fixbrief")

SCRUB = ("ORK_INSTRUMENTS", "ORK_IDLE", "ORK_IDLE_MIN", "ORK_DS_INSTRUMENT", "ORK_HOME",
         "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")

NON_RISKY_REVIEW = textwrap.dedent("""
    VERDICT: BLOCKING
    BLOCKING:
    - `app.py:10` null check missing -> evidence: crashes on empty input
    ADVISORY:
    - none
""").lstrip()

RISKY_REVIEW = textwrap.dedent("""
    VERDICT: BLOCKING
    BLOCKING:
    - `auth/login.py:3` token check bypassed -> evidence: login without a token
    ADVISORY:
    - none
""").lstrip()


def instrument_toml(name, strengths):
    lines = [
        "[instrument.%s]" % name,
        'kind = "cli"',
        'label = "%s"' % name,
        'roles = ["code"]',
        'run = "true {worktree} {brief} {out}"',
        'review = "true {base} {out}"',
        'models = { default = "%s-model" }' % name,
    ]
    if strengths:
        lines.append("strengths = [%s]" % ", ".join('"%s"' % s for s in strengths))
    return "\n".join(lines) + "\n"


class FixbriefOwnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fixbrief-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.env = self.clean_env()
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(os.path.join(self.rd, ".orkestra"))
        with open(os.path.join(self.rd, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write("name: fixbrief-test\nverify: make verify\n")

    def clean_env(self):
        env = dict(os.environ)
        for key in SCRUB:
            env.pop(key, None)
        env.update(
            ORK_CONF=self.conf,
            HOME=self.conf,
            ORK_IDLE="0",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
        )
        return env

    def write_registry(self, *instruments, raw=None):
        path = os.path.join(self.conf, "instruments.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(raw if raw is not None else "".join(instruments))
        return path

    def run_fixbrief(self, review_text, fid="fix1"):
        review = os.path.join(self.rd, "review.md")
        with open(review, "w", encoding="utf-8") as fh:
            fh.write(review_text)
        p = subprocess.run([sys.executable, FIXBRIEF, self.rd, fid, "--review", review],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        marker = [ln for ln in p.stdout.splitlines() if ln.startswith("ORK_FIXBRIEF ")]
        self.assertTrue(marker, p.stdout)
        return json.loads(marker[-1][len("ORK_FIXBRIEF "):]), p

    def test_non_risky_finding_uses_fix_loop_instrument(self):
        self.write_registry(instrument_toml("fixer", ["fix-loop"]),
                            instrument_toml("guard", ["risky"]))
        data, _ = self.run_fixbrief(NON_RISKY_REVIEW)
        self.assertEqual(data["owner"], "fixer")
        self.assertEqual(data["dispatch"],
                         "ork-run fixer run <integration-worktree> <brief> <out.md>")
        self.assertEqual(data["risky"], [])
        with open(data["brief"], encoding="utf-8") as fh:
            brief = fh.read()
        self.assertIn("<!-- ork:fix -->", brief)
        # provider-neutral header: no DeepSeek / ork-ds mention for fix briefs any more
        self.assertNotIn("DeepSeek", brief)
        self.assertNotIn("ork-ds", brief)

    def test_risky_finding_uses_risky_instrument(self):
        self.write_registry(instrument_toml("fixer", ["fix-loop"]),
                            instrument_toml("guard", ["risky"]))
        data, _ = self.run_fixbrief(RISKY_REVIEW)
        self.assertEqual(data["owner"], "guard")
        self.assertEqual(data["dispatch"],
                         "ork-run guard run <integration-worktree> <brief> <out.md>")
        self.assertEqual(data["risky"], ["auth/login.py"])

    def test_neither_strength_falls_back_to_code_role(self):
        self.write_registry(instrument_toml("helper", []))
        for review in (NON_RISKY_REVIEW, RISKY_REVIEW):
            with self.subTest(risky="auth/" in review):
                data, _ = self.run_fixbrief(review)
                self.assertEqual(data["owner"], "helper")
                self.assertEqual(data["dispatch"],
                                 "ork-run helper run <integration-worktree> <brief> <out.md>")

    def test_invalid_registry_names_unknown_and_warns(self):
        self.write_registry(raw='[instrument.broken]\nkind = "nope"\n')
        data, p = self.run_fixbrief(NON_RISKY_REVIEW)
        self.assertEqual(data["owner"], "unknown")
        self.assertEqual(data["dispatch"], "")
        self.assertIn("ork-fixbrief:", p.stderr)

    def test_claude_agent_owner_gets_agent_tool_dispatch(self):
        self.write_registry(raw=textwrap.dedent("""
            [instrument.ork-builder]
            kind = "claude-agent"
            roles = ["code"]
            strengths = ["risky"]
            models = { default = "sonnet" }
        """))
        data, _ = self.run_fixbrief(RISKY_REVIEW)
        self.assertEqual(data["owner"], "ork-builder")
        self.assertEqual(data["dispatch"], "Agent tool: ork-builder")

    def test_third_party_off_filters_the_fix_owner_to_first_party(self):
        with open(os.path.join(self.conf, "policy.toml"), "w", encoding="utf-8") as fh:
            fh.write('third_party_code = "off"\n')
        self.write_registry(raw='[instrument.tp]\nkind = "cli"\nlabel = "tp"\nroles = ["code"]\nthird_party = true\n'
                                'run = "true {worktree} {brief} {out}"\nreview = "true {base} {out}"\n'
                                'strengths = ["fix-loop"]\nmodels = { default = "tp-model" }\n\n'
                                + instrument_toml("safe", ["fix-loop"]))
        data, _ = self.run_fixbrief(NON_RISKY_REVIEW)
        self.assertEqual(data["owner"], "safe")

    def test_text_only_registry_names_no_writer(self):
        self.write_registry(raw='[instrument.ork-or]\nkind = "builtin"\ncommand = "ork-or"\n'
                                'roles = ["text"]\nstrengths = ["text"]\n')
        data, p = self.run_fixbrief(NON_RISKY_REVIEW)
        self.assertEqual(data["owner"], "unknown")
        self.assertEqual(data["dispatch"], "")
        self.assertIn("no eligible", p.stderr)


if __name__ == "__main__":
    unittest.main()
