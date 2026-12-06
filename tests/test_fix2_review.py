"""Regression tests for the fix2 review findings (explicit repo policy for automatic text, writer-lock
release under a failed marker write, fixbrief third-party filter, ambiguous label rejection, text-only
CLI approval gate, and the provider-neutral third_party config key). No network: temp ORK_CONF /
ORK_INSTRUMENTS, no credential lookups reach a provider."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
sys.path.insert(0, BIN)
import _ork_policy as P  # noqa: E402
import _ork_registry as R  # noqa: E402

ORK_OR = os.path.join(BIN, "ork-or")
ORK_RUN = os.path.join(BIN, "ork-run")
ORK_REGISTRY = os.path.join(BIN, "ork-registry")
ORK_WT = os.path.join(BIN, "ork-wt")
FIXBRIEF = os.path.join(BIN, "ork-fixbrief")
COMMON = os.path.join(BIN, "_ork_common.sh")

BRIEF = textwrap.dedent("""
    # Task
    Write the file.

    ## Acceptance check
    ```
    true
    ```
""").lstrip()

NON_RISKY_REVIEW = textwrap.dedent("""
    VERDICT: BLOCKING
    BLOCKING:
    - `app.py:10` null check missing -> evidence: crashes on empty input
    ADVISORY:
    - none
""").lstrip()


def scrub_env(env):
    out = {k: v for k, v in env.items()
           if not k.startswith(("ORK_", "ORKTEST_")) and k not in (
               "DEEPSEEK_API_KEY", "DEPLOY_API_KEY", "OPENROUTER_API_KEY")}
    out["HOME"] = out.get("HOME", env.get("HOME", "/tmp"))
    return out


def git(repo, env, *args):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, env=env)
    if p.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def make_repo(root, env):
    os.makedirs(os.path.join(root, ".orkestra"), exist_ok=True)
    with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("base\n")
    subprocess.check_call(["git", "init", "-q", "-b", "main", root], env=env)
    git(root, env, "add", "-A")
    git(root, env, "commit", "-qm", "base")
    return root


class OrkOrExplicitRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-or-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, ".orkestra"))
        # input OUTSIDE .orkestra/runs/ (the ork-wt commit mktemp fallback shape)
        self.inp = os.path.join(self.tmp, "diff.in")
        self.out = os.path.join(self.tmp, "msg.md")
        self.env = dict(os.environ, ORK_CONF=self.conf, HOME=self.tmp)

    def write_conf(self, text):
        with open(os.path.join(self.repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def gen(self, task="commit-msg"):
        with open(self.inp, "w", encoding="utf-8") as fh:
            fh.write("diff --git a/x b/x\n+one\n")
        return subprocess.run(
            [sys.executable, ORK_OR, "gen", "--task", task, "--repo", self.repo,
             "--in", self.inp, "--out", self.out],
            capture_output=True, text=True, env=scrub_env(self.env))

    def test_automatic_text_refuses_when_repo_explicit_and_third_party_off(self):
        self.write_conf("third_party: off\n")
        p = self.gen()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("third_party: off", p.stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_legacy_deepseek_off_still_refuses_automatic_text(self):
        self.write_conf("deepseek: off\n")
        p = self.gen()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("deepseek: off", p.stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_third_party_on_wins_over_legacy_deepseek_off(self):
        self.write_conf("third_party: on\ndeepseek: off\n")
        p = self.gen()
        self.assertNotIn("third_party: off", p.stderr)
        self.assertNotIn("automatic text calls stay first-party", p.stderr)


class OrkWtCommitFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-wt-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.gitenv = dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                           GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
                           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid",
                           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid")
        self.repo = make_repo(os.path.join(self.tmp, "repo"), self.gitenv)
        with open(os.path.join(self.repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write("third_party: off\n")
        self.wt = os.path.join(self.repo, ".orkestra", "wt", "run1", "t1")
        git(self.repo, self.gitenv, "worktree", "add", "-q", "-b", "ork/run1/t1", self.wt)
        # a present run dir keeps the sandboxed test off `mktemp -d`; the missing-run-dir shape is
        # covered directly by OrkOrExplicitRepoTest (input outside .orkestra/runs/ + --repo).
        os.makedirs(os.path.join(self.repo, ".orkestra", "runs", "run1"), exist_ok=True)

    def test_commit_without_message_uses_plain_fallback(self):
        with open(os.path.join(self.wt, "added.txt"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        git(self.wt, self.gitenv, "add", "-A")
        env = scrub_env(self.gitenv)
        env.update(ORK_CONF=self.conf, HOME=self.conf, TMPDIR=self.tmp)
        p = subprocess.run(["bash", ORK_WT, "commit", self.wt], capture_output=True, text=True,
                           env=env, cwd=self.wt)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        subject = git(self.wt, self.gitenv, "log", "-1", "--format=%s")
        self.assertTrue(subject.startswith("orkestra: t1"), subject)


class WriterUnlockHangTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-lock-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(os.path.join(self.conf, "writers"))
        self.env = dict(os.environ, ORK_CONF=self.conf, HOME=self.tmp, TMPDIR=self.tmp)

    def source(self, script):
        return ["bash", "-c", '. "$1"; shift\n' + script, "bash", COMMON]

    def test_failed_release_marker_write_terminates_and_reaps_the_helper(self):
        held = os.path.join(self.tmp, "held")
        go = os.path.join(self.tmp, "go")
        script = ('ork_writer_lock "$ORK_CONF/writers"\n'
                  ': > "$HELD"\n'
                  'while [ ! -e "$GO" ]; do sleep 0.02; done\n'
                  'ork_writer_unlock "$ORK_CONF/writers"\n'
                  'echo RELEASED')
        p = subprocess.Popen(self.source(script), cwd=self.tmp, env=dict(self.env, HELD=held, GO=go),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not os.path.exists(held):
                time.sleep(0.02)
            self.assertTrue(os.path.exists(held), "holder did not acquire the lock")
            os.chmod(self.conf, 0o555)  # the release-marker write now fails (read-only config fs)
            open(go, "w").close()
            out, err = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0, err)
            self.assertIn("RELEASED", out)
            self.assertNotIn("Permission denied", err)  # the failed marker write is silenced on purpose
        finally:
            os.chmod(self.conf, 0o755)
            if p.poll() is None:
                p.kill()
                p.communicate()


class FixbriefRepoThirdPartyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-fixbrief-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        with open(os.path.join(self.conf, "policy.toml"), "w", encoding="utf-8") as fh:
            fh.write('third_party_code = "on"\n')
        self.rd = os.path.join(self.tmp, "run")
        os.makedirs(os.path.join(self.rd, ".orkestra"))
        with open(os.path.join(self.rd, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write("name: fixbrief-test\nverify: make verify\nthird_party: off\n")
        self.env = scrub_env(os.environ)
        self.env.update(ORK_CONF=self.conf, HOME=self.conf,
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"))

    def run_fixbrief(self):
        review = os.path.join(self.rd, "review.md")
        with open(review, "w", encoding="utf-8") as fh:
            fh.write(NON_RISKY_REVIEW)
        p = subprocess.run([sys.executable, FIXBRIEF, self.rd, "fix1", "--review", review],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        marker = [ln for ln in p.stdout.splitlines() if ln.startswith("ORK_FIXBRIEF ")]
        self.assertTrue(marker, p.stdout)
        return json.loads(marker[-1][len("ORK_FIXBRIEF "):])

    def test_third_party_off_repo_config_filters_fix_owner_even_when_policy_on(self):
        reg = os.path.join(self.conf, "instruments.toml")
        with open(reg, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent("""
                [conductor]
                host = "claude-code"

                [instrument.tp]
                kind = "cli"
                label = "tp"
                roles = ["code"]
                third_party = true
                run = "true {worktree} {brief} {out}"
                review = "true {base} {out}"
                strengths = ["fix-loop"]
                models = { default = "tp-model" }

                [instrument.safe]
                kind = "cli"
                label = "safe"
                roles = ["code"]
                run = "true {worktree} {brief} {out}"
                review = "true {base} {out}"
                strengths = ["fix-loop"]
                models = { default = "safe-model" }
            """).lstrip())
        data = self.run_fixbrief()
        self.assertEqual(data["owner"], "safe")
        self.assertEqual(data["dispatch"], "ork-run safe run <integration-worktree> <brief> <out.md>")


class RegistryAmbiguousLabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-reg-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.regfile = os.path.join(self.tmp, "instruments.toml")
        with open(self.regfile, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent("""
                [conductor]
                host = "claude-code"

                [instrument.primary]
                kind = "cli"
                label = "Builder"
                run = "true"

                [instrument.secondary]
                kind = "cli"
                label = "Builder"
                run = "true"
            """).lstrip())

    def test_get_rejects_a_shared_label(self):
        reg = R.load(self.regfile)
        with self.assertRaises(R.AmbiguousLookup):
            R.get(reg, "Builder")
        self.assertEqual(R.get(reg, "primary")["name"], "primary")
        self.assertEqual(R.get(reg, "secondary")["name"], "secondary")

    def test_cli_reports_the_ambiguity_clearly(self):
        env = scrub_env(os.environ)
        env.update(ORK_CONF=self.tmp, HOME=self.tmp, ORK_INSTRUMENTS=self.regfile)
        p = subprocess.run([sys.executable, ORK_REGISTRY, "get", "Builder"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("matches 2 instruments", p.stderr)
        self.assertIn("primary", p.stderr)
        self.assertIn("secondary", p.stderr)


class OrkRunTextCliGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-run-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        with open(os.path.join(self.conf, "policy.toml"), "w", encoding="utf-8") as fh:
            fh.write('autonomy = "plan-approve"\nthird_party_code = "on"\n')
        self.env = scrub_env(os.environ)
        self.env.update(ORK_CONF=self.conf, HOME=self.conf, ORK_DIGEST="0", ORK_HOLDOUT="0",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid",
                        TMPDIR=self.tmp)
        self.wt = make_repo(os.path.join(self.tmp, "wt"), self.env)
        self.rd = os.path.join(self.wt, ".orkestra", "runs", "run1")
        os.makedirs(self.rd)
        with open(os.path.join(self.rd, "t1.brief.md"), "w", encoding="utf-8") as fh:
            fh.write(BRIEF)

    def write_registry(self, text):
        with open(os.path.join(self.conf, "instruments.toml"), "w", encoding="utf-8") as fh:
            fh.write('[conductor]\nhost = "claude-code"\n\n' + textwrap.dedent(text))

    def test_text_role_cli_needs_plan_approval_before_writing(self):
        self.write_registry("""
            [instrument.txt]
            kind = "cli"
            roles = ["text"]
            run = "touch {worktree}/generated.txt"
        """)
        out = os.path.join(self.rd, "t1.out.md")
        p = subprocess.run(["bash", ORK_RUN, "txt", "run", self.wt,
                            os.path.join(self.rd, "t1.brief.md"), out],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 9, p.stdout + p.stderr)
        self.assertIn("NEEDS APPROVAL", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.wt, "generated.txt")))


class ThirdPartyConfigKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix2-key-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, ".orkestra"))
        subprocess.check_call(["git", "init", "-q", "-b", "main", self.repo],
                              env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                                       GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig")))

    def write_conf(self, text):
        with open(os.path.join(self.repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_python_helper_precedence(self):
        self.write_conf("third_party: on\ndeepseek: off\n")
        self.assertEqual(P.third_party(self.repo), "on")
        self.write_conf("third_party: off\ndeepseek: on\n")
        self.assertEqual(P.third_party(self.repo), "off")
        self.write_conf("deepseek: off\n")
        self.assertEqual(P.third_party(self.repo), "off")
        self.write_conf("")
        self.assertEqual(P.third_party(self.repo), "")

    def test_shell_helper_precedence(self):
        self.write_conf("third_party: on\ndeepseek: off\n")
        script = '. "$1"; shift\nork_cfg_third_party "$REPO"\n'
        env = scrub_env(os.environ)
        env.update(ORK_CONF=self.tmp, HOME=self.tmp, REPO=self.repo,
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"))
        p = subprocess.run(["bash", "-c", script, "bash", COMMON], capture_output=True,
                           text=True, env=env)
        self.assertEqual(p.stdout.strip(), "on")
        self.write_conf("deepseek: off\n")
        p = subprocess.run(["bash", "-c", script, "bash", COMMON], capture_output=True,
                           text=True, env=env)
        self.assertEqual(p.stdout.strip(), "off")


if __name__ == "__main__":
    unittest.main()
