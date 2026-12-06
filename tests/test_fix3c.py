"""Regression tests for the generic-protocol fix3 review findings: a case-insensitive name can no
longer shadow another instrument's shared label (canonical name first, then the name+label union),
ork-route prints a dispatchable owner, a custom builtin named ork-or is not exempt from the plan
approval gate. No network: temp ORK_CONF / ORK_INSTRUMENTS, fake binaries, temp git repos."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import test_fix2_review as F2  # noqa: E402  (helpers only: its test classes are not rerun here)
import test_route_registry as TR  # noqa: E402

BIN = TR.BIN
sys.path.insert(0, BIN)
import _ork_registry as R  # noqa: E402

ORK_RUN = os.path.join(BIN, "ork-run")

SHARED_LABEL = textwrap.dedent("""
    [conductor]
    host = "claude-code"

    [instrument.deepseek]
    kind = "cli"
    label = "DeepSeek"
    roles = ["code"]
    tools = ["deepseek"]
    family = "deepseek"
    tier = "cheap"
    strengths = ["backend-simple"]
    run = "true {worktree}"
    models = { default = "ds-flash" }

    [instrument.deepseek_alt]
    kind = "cli"
    label = "DeepSeek"
    roles = ["code"]
    tools = ["deepseek-alt"]
    family = "deepseek"
    tier = "cheap"
    strengths = ["backend-hard"]
    run = "true {worktree}"
    models = { default = "ds-pro" }
""").lstrip()

NAME_SHADOWED_BY_LABEL = textwrap.dedent("""
    [conductor]
    host = "claude-code"

    [instrument.alpha]
    kind = "cli"
    label = "Beta"
    roles = ["code"]
    run = "true {worktree}"

    [instrument.beta]
    kind = "cli"
    label = "Other"
    roles = ["code"]
    run = "true {worktree}"
""").lstrip()


class RegistryGetNameLabelUnionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="ork-fix3c-reg-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.tmp = tmp

    def write(self, text):
        path = os.path.join(self.tmp, "instruments.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_case_insensitive_name_cannot_shadow_a_shared_label(self):
        # evidence case: get("DeepSeek") used to return `deepseek` on the CI name match alone,
        # silently ignoring that `deepseek_alt` also carries that label.
        reg = R.load(self.write(SHARED_LABEL))
        with self.assertRaises(R.AmbiguousLookup) as raised:
            R.get(reg, "DeepSeek")
        self.assertIn("deepseek_alt", str(raised.exception))
        self.assertIn("deepseek", str(raised.exception))
        # exact canonical names still resolve, and the CLI still accepts them
        self.assertEqual(R.get(reg, "deepseek")["name"], "deepseek")
        self.assertEqual(R.get(reg, "deepseek_alt")["name"], "deepseek_alt")

    def test_case_insensitive_name_vs_another_instruments_label(self):
        reg = R.load(self.write(NAME_SHADOWED_BY_LABEL))
        with self.assertRaises(R.AmbiguousLookup) as raised:
            R.get(reg, "BETA")  # alpha's label "Beta" and beta's name "beta"
        self.assertIn("alpha", str(raised.exception))
        self.assertIn("beta", str(raised.exception))


class RouteCanonicalOwnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix3c-route-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.regfile = os.path.join(self.tmp, "instruments.toml")
        with open(self.regfile, "w", encoding="utf-8") as fh:
            fh.write(SHARED_LABEL)

    def test_shared_label_owner_is_the_canonical_name(self):
        env = TR.clean_env(self.conf, self.regfile)
        wt = TR.make_repo(self.tmp, env)
        lines, rows = TR.run_route(wt, env, "t1\tfix small typo\n"
                                             "t2\toptimize the parser performance\n")
        self.assertEqual([r["instrument"] for r in rows], ["deepseek", "deepseek_alt"])
        # the shared label "DeepSeek" cannot dispatch, so the owner is the canonical registry name
        self.assertEqual([r["owner"] for r in rows], ["deepseek", "deepseek_alt"])
        table = [ln for ln in lines if ln.startswith("| ")]
        self.assertIn("| deepseek |", table[0])
        self.assertIn("| deepseek_alt |", table[1])
        # what ork-route prints resolves back to the instrument it picked
        reg = R.load(self.regfile)
        for row in rows:
            self.assertEqual(R.get(reg, row["owner"])["name"], row["instrument"])

    def test_without_a_registry_file_the_rows_keep_the_old_shape(self):
        env = TR.clean_env(self.conf)  # no ORK_INSTRUMENTS: the shipped example is the fallback
        wt = TR.make_repo(self.tmp, env)
        _, rows = TR.run_route(wt, env, "t1\tfix small typo\n")
        self.assertEqual(set(rows[0]), {"id", "owner", "model", "effort", "why", "files", "flags"})


class CustomOrkOrGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix3c-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        with open(os.path.join(self.conf, "policy.toml"), "w", encoding="utf-8") as fh:
            fh.write('autonomy = "plan-approve"\nthird_party_code = "on"\n')
        self.env = F2.scrub_env(os.environ)
        self.env.update(ORK_CONF=self.conf, HOME=self.conf, ORK_DIGEST="0", ORK_HOLDOUT="0",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid", TMPDIR=self.tmp)
        self.wt = F2.make_repo(os.path.join(self.tmp, "wt"), self.env)
        self.rd = os.path.join(self.wt, ".orkestra", "runs", "run1")
        os.makedirs(self.rd)
        with open(os.path.join(self.rd, "t1.brief.md"), "w", encoding="utf-8") as fh:
            fh.write(F2.BRIEF)

    def test_builtin_named_ork_or_outside_the_kit_is_not_exempt(self):
        marker = os.path.join(self.tmp, "ran.txt")
        fake = os.path.join(self.tmp, "custom", "ork-or")  # basename matches, path does not
        os.makedirs(os.path.dirname(fake))
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write('#!/usr/bin/env bash\ntouch "%s"\n' % marker)
        os.chmod(fake, 0o755)
        with open(os.path.join(self.conf, "instruments.toml"), "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent("""
                [conductor]
                host = "claude-code"

                [instrument.custom-or]
                kind = "builtin"
                command = "%s"
                roles = ["text"]
            """).lstrip() % fake)
        out = os.path.join(self.rd, "t1.out.md")
        p = subprocess.run(["bash", ORK_RUN, "custom-or", "run", self.wt,
                            os.path.join(self.rd, "t1.brief.md"), out],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("NEEDS APPROVAL", p.stderr)
        self.assertFalse(os.path.exists(marker), "an unapproved custom ork-or must not run")


if __name__ == "__main__":
    unittest.main()
