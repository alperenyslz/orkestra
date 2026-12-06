"""Tests for bin/ork-run (owner t3): the generic instrument entrypoint.

A temp git repo plus a temp registry ($ORK_CONF/instruments.toml) with `cli` instruments whose
run templates are tiny shell commands. Nothing reaches the network: the templates only touch the
worktree, and the env sets ORK_CONF / ORK_IDLE=0 / ORK_DIGEST=0 / ORK_HOLDOUT=0 so the user's real
config is never read or written.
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
ORK_RUN = os.path.join(BIN, "ork-run")
ORK_REGISTRY = os.path.join(BIN, "ork-registry")

BRIEF = textwrap.dedent("""
    # Task
    Write the file.

    ## Acceptance check
    ```
    test -f made.txt
    ```
""").lstrip()


def git(repo, env, *args):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, env=env)
    if p.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def toml_instrument(name, body):
    return "[instrument.%s]\n%s\n" % (name, textwrap.dedent(body).strip("\n"))


class OrkRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-run-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.policy = os.path.join(self.conf, "policy.toml")
        with open(self.policy, "w") as fh:
            fh.write('autonomy = "auto-local"\n')
        self.env = self.clean_env()
        self.wt = self.make_repo()

    # -- fixtures -----------------------------------------------------------
    def clean_env(self):
        env = dict(os.environ)
        for key in ("ORK_INSTRUMENTS", "ORK_IDLE", "ORK_RUN_MODEL", "ORK_RUN_EFFORT",
                    "ORK_RUN_JUSTIFY", "ORK_DS_INSTRUMENT"):
            env.pop(key, None)
        env.update(
            ORK_CONF=self.conf,
            ORK_POLICY=self.policy,
            HOME=self.conf,
            ORK_IDLE="0",
            ORK_DIGEST="0",
            ORK_HOLDOUT="0",
            ORK_ACCEPT_TIMEOUT="60",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
            GIT_AUTHOR_NAME="run-test",
            GIT_AUTHOR_EMAIL="run-test@example.invalid",
            GIT_COMMITTER_NAME="run-test",
            GIT_COMMITTER_EMAIL="run-test@example.invalid",
        )
        return env

    def make_repo(self):
        wt = os.path.join(self.tmp, "wt")
        os.makedirs(wt)
        with open(os.path.join(wt, "README.md"), "w", encoding="utf-8") as fh:
            fh.write("base\n")
        git(wt, self.env, "init", "-q", "-b", "main", ".")
        git(wt, self.env, "add", "-A")
        git(wt, self.env, "commit", "-qm", "base")
        return wt

    def write_registry(self, *bodies):
        text = '[conductor]\nhost = "claude-code"\n\n' + "\n".join(bodies)
        with open(os.path.join(self.conf, "instruments.toml"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def run_dir(self, run="run1"):
        rd = os.path.join(self.wt, ".orkestra", "runs", run)
        os.makedirs(rd, exist_ok=True)
        return rd

    def write_brief(self, rd, name="t1"):
        path = os.path.join(rd, name + ".brief.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(BRIEF)
        return path

    def ork_run(self, *args, **env_overrides):
        env = dict(self.env)
        env.update(env_overrides)
        return subprocess.run(["bash", ORK_RUN] + list(args), capture_output=True, text=True, env=env)

    def out_line(self, stdout):
        for line in stdout.splitlines():
            if line.startswith("ORK_RESULT "):
                return json.loads(line[len("ORK_RESULT "):])
        return None

    # -- cli instrument, run mode -------------------------------------------
    def test_cli_run_writes_file_and_reports_result(self):
        self.write_registry(toml_instrument("tiny", """
            kind    = "cli"
            roles   = ["code", "review"]
            run     = "printf 'made' > {worktree}/made.txt; echo model={model} effort={effort}"
            models  = { default = "tiny-1" }
            efforts = { default = "low" }
            timeout = 60
            commits = false
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        out = os.path.join(rd, "t1.out.md")

        p = self.ork_run("tiny", "run", self.wt, brief, out)
        self.assertEqual(p.returncode, 0, p.stderr)
        # the template really ran in the worktree, with the registry's default model/effort
        self.assertTrue(os.path.exists(os.path.join(self.wt, "made.txt")))
        with open(out, encoding="utf-8") as fh:
            report = fh.read()
        self.assertIn("model=tiny-1", report)
        self.assertIn("effort=low", report)
        # one ORK_RESULT line, pass because the brief's acceptance check now passes
        result = self.out_line(p.stdout)
        self.assertIsNotNone(result, p.stdout + p.stderr)
        self.assertEqual(result["result"], "pass")
        self.assertEqual(result["task"], "t1")
        # usage.jsonl written under the temp ORK_CONF, with the instrument's tool id and model
        usage_path = os.path.join(self.conf, "usage.jsonl")
        self.assertTrue(os.path.exists(usage_path), "usage.jsonl must be written under ORK_CONF")
        with open(usage_path, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(rows[-1]["tool"], "tiny")
        self.assertEqual(rows[-1]["model"], "tiny-1/low")
        self.assertEqual(rows[-1]["run"], "run1")
        # the rendered prompt file exists and carries the brief text
        prompt_file = os.path.join(rd, "t1.prompt.md")
        self.assertTrue(os.path.exists(prompt_file))
        with open(prompt_file, encoding="utf-8") as fh:
            self.assertIn("Write the file", fh.read())

    def test_cli_run_env_model_and_effort_override_defaults(self):
        self.write_registry(toml_instrument("tiny", """
            kind  = "cli"
            run   = "echo model={model} effort={effort}"
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("tiny", "run", self.wt, brief, os.path.join(rd, "t1.out.md"),
                         ORK_RUN_MODEL="tiny-7", ORK_RUN_EFFORT="high")
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(rd, "t1.out.md"), encoding="utf-8") as fh:
            self.assertIn("model=tiny-7 effort=high", fh.read())

    def test_expensive_model_without_justify_exits_2(self):
        self.write_registry(toml_instrument("tiny", """
            kind    = "cli"
            run     = "echo model={model}"
            models  = { default = "tiny-1", expensive = ["tiny-pro*"] }
            efforts = { default = "low", expensive = ["max"] }
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        out = os.path.join(rd, "t1.out.md")
        p = self.ork_run("tiny", "run", self.wt, brief, out, ORK_RUN_MODEL="tiny-pro-9")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("REFUSED", p.stderr)
        self.assertIn("ORK_RUN_JUSTIFY", p.stderr)
        self.assertFalse(os.path.exists(out), "nothing may run when the pick is refused")

        p = self.ork_run("tiny", "run", self.wt, brief, out,
                         ORK_RUN_MODEL="tiny-pro-9", ORK_RUN_JUSTIFY="second attempt: tests still red")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.exists(out))
        with open(os.path.join(rd, "run_justify.log"), encoding="utf-8") as fh:
            self.assertIn("second attempt: tests still red", fh.read())

    def test_expensive_effort_is_gated_too(self):
        self.write_registry(toml_instrument("tiny", """
            kind    = "cli"
            run     = "echo ok"
            efforts = { default = "low", expensive = ["max"] }
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("tiny", "run", self.wt, brief, os.path.join(rd, "t1.out.md"),
                         ORK_RUN_EFFORT="max")
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_claude_agent_exits_4_with_dispatch_hint(self):
        self.write_registry(toml_instrument("builder", """
            kind  = "claude-agent"
            roles = ["code", "review"]
            models = { default = "sonnet" }
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("builder", "run", self.wt, brief, os.path.join(rd, "t1.out.md"))
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertIn("Agent tool (Claude Code conductor)", p.stderr)

    def test_missing_binary_exits_4_with_unavailable_line(self):
        self.write_registry(toml_instrument("ghost", """
            kind = "cli"
            run  = "ork-run-no-such-binary-xyz --go {worktree}"
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("ghost", "run", self.wt, brief, os.path.join(rd, "t1.out.md"))
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertIn("UNAVAILABLE:", p.stdout + p.stderr)
        self.assertIn("ork-run-no-such-binary-xyz", p.stdout + p.stderr)
        unavail = os.path.join(self.conf, "unavailable.jsonl")
        self.assertTrue(os.path.exists(unavail), "missing binary should be recorded for ork-route")
        with open(unavail, encoding="utf-8") as fh:
            self.assertIn("ork-run-no-such-binary-xyz", fh.read())

    def test_cli_without_review_template_exits_4(self):
        # the registry (t1) requires `run` on a cli instrument but `review` stays optional
        self.write_registry(toml_instrument("half", """
            kind = "cli"
            run  = "echo ok"
        """))
        rd = self.run_dir()
        with open(os.path.join(self.wt, "new.txt"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        git(self.wt, self.env, "add", "-A")
        git(self.wt, self.env, "commit", "-qm", "change")
        p = self.ork_run("half", "review", self.wt, "main", os.path.join(rd, "r1.md"))
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertIn("UNAVAILABLE:", p.stdout + p.stderr)
        self.assertIn("'review' template", p.stderr)

    def test_worktree_path_with_spaces_stays_one_word(self):
        spaced = os.path.join(self.tmp, "wt with spaces")
        os.makedirs(spaced)
        with open(os.path.join(spaced, "README.md"), "w", encoding="utf-8") as fh:
            fh.write("base\n")
        git(spaced, self.env, "init", "-q", "-b", "main", ".")
        git(spaced, self.env, "add", "-A")
        git(spaced, self.env, "commit", "-qm", "base")
        self.write_registry(toml_instrument("tiny", """
            kind = "cli"
            run  = "printf 'x' > {worktree}/spaced.txt"
        """))
        rd = os.path.join(spaced, ".orkestra", "runs", "spaced"); os.makedirs(rd)
        brief = self.write_brief(rd)
        p = self.ork_run("tiny", "run", spaced, brief, os.path.join(rd, "t1.out.md"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.exists(os.path.join(spaced, "spaced.txt")))

    # -- cli instrument, review mode ----------------------------------------
    def test_cli_review_uses_review_template(self):
        self.write_registry(toml_instrument("tiny", """
            kind   = "cli"
            run    = "echo writing"
            review = "echo reviewing {base}"
        """))
        rd = self.run_dir()
        with open(os.path.join(self.wt, "new.txt"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        git(self.wt, self.env, "add", "-A")
        git(self.wt, self.env, "commit", "-qm", "change")
        out = os.path.join(rd, "r1.md")
        p = self.ork_run("tiny", "review", self.wt, "main", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(out, encoding="utf-8") as fh:
            self.assertIn("reviewing main", fh.read())
        self.assertTrue(os.path.exists(os.path.join(rd, "last_reviewed")))
        # a second review with nothing new makes no call
        p = self.ork_run("tiny", "review", self.wt, "main", os.path.join(rd, "r2.md"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("nothing new", p.stdout)
        self.assertTrue(os.path.exists(os.path.join(rd, "r1.md")),
                        "review cleanup must not delete the run-dir report")

    # -- builtin mapping ----------------------------------------------------
    def test_builtin_execs_command_with_mapped_env(self):
        fake = os.path.join(self.tmp, "fakebin")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\n"
                     "echo \"args=$*\"\n"
                     "echo \"MODEL=$FMY_MODEL EFFORT=$FMY_EFFORT JUSTIFY=$FMY_JUSTIFY UI=$FMY_UI\"\n")
        os.chmod(fake, 0o755)
        self.write_registry(toml_instrument("fake", """
            kind        = "builtin"
            command     = "%s"
            model_env   = "FMY_MODEL"
            effort_env  = "FMY_EFFORT"
            justify_env = "FMY_JUSTIFY"
            env         = { FMY_UI = "gemini" }
        """ % fake))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        out = os.path.join(rd, "t1.out.md")
        p = self.ork_run("fake", "run", self.wt, brief, out,
                         ORK_RUN_MODEL="m9", ORK_RUN_EFFORT="high", ORK_RUN_JUSTIFY="why")
        self.assertEqual(p.returncode, 0, p.stderr)
        # builtin scripts get the same args and the translated env names
        self.assertIn("args=run %s %s %s" % (self.wt, brief, out), p.stdout)
        self.assertIn("MODEL=m9 EFFORT=high JUSTIFY=why UI=gemini", p.stdout)

    # -- listing / usage ----------------------------------------------------
    def test_list_matches_ork_registry_list(self):
        self.write_registry(toml_instrument("tiny", """
            kind = "cli"
            run  = "true"
        """))
        p = self.ork_run("--list")
        self.assertEqual(p.returncode, 0, p.stderr)
        q = subprocess.run([sys.executable, ORK_REGISTRY, "list"], capture_output=True, text=True,
                           env=self.env)
        self.assertEqual(q.returncode, 0, q.stderr)
        self.assertEqual(p.stdout, q.stdout)

    def test_unknown_instrument_fails(self):
        self.write_registry(toml_instrument("tiny", """
            kind = "cli"
            run  = "true"
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("nope", "run", self.wt, brief, os.path.join(rd, "t1.out.md"))
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("nope", p.stderr)

    def test_text_only_ork_or_skips_plan_approval(self):
        # Recon summaries (step 2) run before the plan is approved: a text-only instrument writes only
        # its out.md and never the worktree, so ork-run must not ask for a plan approval.
        with open(self.policy, "w", encoding="utf-8") as fh:
            fh.write('autonomy = "plan-approve"\nthird_party_code = "on"\n')
        # ork-run exempts only the kit's own ork-or ($BIN/ork-or), so fake it inside a copied bin/
        kbin = os.path.join(self.tmp, "kit", "bin")
        shutil.copytree(BIN, kbin)
        fake = os.path.join(kbin, "ork-or")
        os.unlink(fake)
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\nexit 0\n")
        os.chmod(fake, 0o755)
        self.write_registry(toml_instrument("ork-or", """
            kind    = "builtin"
            command = "%s"
            roles   = ["text"]
        """ % fake))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = subprocess.run(["bash", os.path.join(kbin, "ork-run"), "ork-or", "run", self.wt,
                            brief, os.path.join(rd, "t1.out.md")],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_code_role_still_needs_plan_approval(self):
        with open(self.policy, "w", encoding="utf-8") as fh:
            fh.write('autonomy = "plan-approve"\n')
        self.write_registry(toml_instrument("coder", """
            kind  = "cli"
            roles = ["code"]
            run   = "true"
        """))
        rd = self.run_dir()
        brief = self.write_brief(rd)
        p = self.ork_run("coder", "run", self.wt, brief, os.path.join(rd, "t2.out.md"))
        self.assertEqual(p.returncode, 9, p.stderr)
        self.assertIn("NEEDS APPROVAL", p.stderr)


if __name__ == "__main__":
    unittest.main()
