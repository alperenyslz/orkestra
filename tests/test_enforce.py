"""Integration tests for conductor policy at worktree and dispatch entry points."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
REGISTRY = """
[instrument.fake]
kind = "cli"
run = "fake-agent {prompt_file}"
review = "fake-agent {prompt_file}"
models = {default = "cheap", expensive = ["large"]}

[instrument.codex]
kind = "builtin"
command = "ork-codex"

[instrument.agy]
kind = "builtin"
command = "ork-ui"

[instrument.text]
kind = "builtin"
command = "ork-or"

[instrument.paid]
kind = "anthropic-api"
roles = ["code", "review"]
base_url = "https://provider.invalid"
secret = "FAKE_API_KEY"
models = {default = "large", expensive = ["large"]}
"""


class PolicyEnforcementTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.repo = root / "repo"
        self.repo.mkdir()
        self.remote = root / "remote.git"
        self.conf = root / "conf"
        self.conf.mkdir()
        self.policy = self.conf / "policy.toml"
        self.policy.write_text("")
        registry = self.conf / "instruments.toml"
        registry.write_text(REGISTRY)
        self.fakes = root / "bin"
        self.fakes.mkdir()
        self.started = root / "agent-started"
        self.release = root / "agent-release"
        self.env = dict(
            PATH=f"{self.fakes}{os.pathsep}{os.environ['PATH']}",
            HOME=str(root),
            CODEX_HOME=str(root / ".codex"),
            ORK_CONF=str(self.conf),
            ORK_POLICY=str(self.policy),
            ORK_INSTRUMENTS=str(registry),
            ORK_HOLDOUT="0",
            ORK_DIGEST="0",
            ORK_SMALL_DIFF="0",
            ORK_UI="agy",
            ORK_AGY_ACCOUNT="a",
            ORK_CODEX_MODEL="gpt-6.2-sol",
            ORK_CODEX_EFFORT="medium",
            FAKE_API_KEY="fake-key",
            FAKE_STARTED=str(self.started),
            FAKE_RELEASE=str(self.release),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_AUTHOR_NAME="test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.git("init", "-qb", "main")
        self.git("init", "-q", "--bare", "-b", "main", self.remote)
        self.git("remote", "add", "origin", self.remote)
        self.git("commit", "-qm", "base", "--allow-empty")
        self.git("branch", "feature/test")
        self.git("branch", "other")
        (self.repo / ".git/info/exclude").write_text(".orkestra/\n")
        self.rd = self.repo / ".orkestra/runs/test"
        self.rd.mkdir(parents=True)
        self.brief = self.rd / "t1.md"
        self.brief.write_text("# Task\n\n## Acceptance check\n```\ntrue\n```\n")
        for name, script in {
            "codex": 'case "$*" in *--help) exit 0;; esac\ncat >/dev/null\necho codex',
            "agy": '[ "$1" != models ] || exit 1\necho agy',
            "claude": 'cat >/dev/null\necho \'{"result":"done","usage":{},"is_error":false}\'',
            "fake-agent": """
if [ "${FAKE_BLOCK:-0}" = 1 ]; then
  touch "$FAKE_STARTED"
  for ((attempt=0; attempt<120; attempt++)); do
    [ ! -e "$FAKE_RELEASE" ] || break
    sleep 0.1
  done
fi
echo fake-agent
""",
        }.items():
            path = self.fakes / name
            path.write_text("#!/usr/bin/env bash\n" + script + "\n")
            path.chmod(0o755)

    def git(self, *args, cwd=None):
        return subprocess.check_output(
            ["git", *map(str, args)], cwd=cwd or self.repo, env=self.env, text=True
        ).strip()

    def call(self, *args, code=0, contains=None, cwd=None, **env):
        proc = subprocess.run(
            [str(BIN / args[0]), *map(str, args[1:])],
            cwd=cwd or self.repo, env=dict(self.env, **env), capture_output=True, text=True, timeout=20
        )
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        if contains:
            self.assertIn(contains, proc.stderr)
        return proc

    def approve(self, kind, target):
        self.call("ork-approve", self.rd, kind, target, "I approve this operation")

    def dispatch(self, instrument, mode="run", task="t1"):
        command = {"codex": ("ork-codex",), "agy": ("ork-ui",)}.get(
            instrument, ("ork-run", instrument)
        )
        return (*command, mode, self.repo, self.brief if mode == "run" else "main",
                self.rd / (task + ".out.md"))

    def test_worktree_new_checks_only_plan_for_each_autonomy(self):
        for autonomy in ("auto-local", "plan-approve", "ask-every-step"):
            with self.subTest(autonomy=autonomy):
                self.policy.write_text(f'autonomy = "{autonomy}"\n')
                if autonomy != "auto-local":
                    proc = self.call("ork-wt", "new", "test", "t1", code=9, contains="NEEDS APPROVAL:")
                    self.assertIn(f"ork-approve {self.rd} plan -", proc.stderr)
                    self.assertFalse((self.repo / ".orkestra/wt/test/t1").exists())
                    self.approve("plan", "-")
                self.call("ork-wt", "new", "test", "t1")
                self.call("ork-wt", "abort", "test")
                (self.rd / "approvals.log").unlink(missing_ok=True)

    def test_finish_requires_merge_approval_and_never_overrules_it(self):
        self.git("checkout", "-qb", "orkestra/test")
        self.git("commit", "--allow-empty", "-qm", "integration")
        integration = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        base = self.git("rev-parse", "HEAD")
        self.call("ork-wt", "finish", "test", code=9, contains=f"ork-approve {self.rd} merge test")
        self.approve("merge", "test")
        self.policy.write_text('merge_main = "never"\n')
        self.call("ork-wt", "finish", "test", code=9, contains="policy forbids merging")
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.policy.write_text('merge_main = "ask"\n')
        self.call("ork-wt", "finish", "test")
        self.assertEqual(self.git("rev-parse", "HEAD^2"), integration)

    def test_ship_push_policy(self):
        ship = ("ork-ship", self.rd)
        self.call(*ship, "feature/test", code=9, contains="policy forbids push")
        self.policy.write_text('push = "ask"\n')
        self.call(*ship, "feature/test", code=9, contains=f"ork-approve {self.rd} push feature/test")
        self.approve("push", "feature/test")
        self.call(*ship, "feature/test", "--remote", "origin")
        self.assertEqual(self.git("rev-parse", "feature/test"), self.git("rev-parse", "feature/test", cwd=self.remote))
        self.assertIn("feature/test", (self.rd / "ship.log").read_text())
        self.policy.write_text('push = "never"\n')
        self.call(*ship, "feature/test", code=9, contains="policy forbids push")

    def test_ship_branch_validation_and_allowlist(self):
        self.policy.write_text('push = "allowed-branches"\npush_branches = ["feature/*"]\n')
        self.git("tag", "-a", "tag", "-m", "tag")
        self.git("config", "push.followTags", "true")
        self.git("config", "remote.origin.mirror", "true")
        ship = ("ork-ship", self.rd)
        self.call(*ship, "feature/test", "--force", code=1)
        self.call(*ship, "+feature/test", code=1, contains="expected a local branch name")
        self.call(*ship, "missing", code=1, contains="local branch does not exist")
        dirty = self.repo / "dirty"
        dirty.touch()
        self.call(*ship, "feature/test", code=1, contains="dirty worktree")
        dirty.unlink()
        self.git("checkout", "--detach", "-q")
        self.call(*ship, "feature/test", code=1, contains="detached HEAD")
        self.git("checkout", "-q", "main")
        self.call(*ship, "other", code=9, contains="outside push_branches")
        self.call(*ship, "main", code=9, contains=f"ork-approve {self.rd} push main")
        self.call(*ship, "feature/test")
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)", cwd=self.remote), "refs/heads/feature/test")
        self.approve("push", "main")
        self.call(*ship, "main")

    def test_ship_single_glob_with_a_literal_comma(self):
        # one glob per line: the comma inside a glob is part of the glob, never a separator
        self.policy.write_text('push = "allowed-branches"\npush_branches = ["feature/*,release-*"]\n')
        self.call("ork-ship", self.rd, "feature/test", code=9, contains="outside push_branches")
        self.assertEqual(self.git("for-each-ref", cwd=self.remote), "")
        self.git("branch", "feature/x,release-y")
        self.call("ork-ship", self.rd, "feature/x,release-y")

    def test_push_branches_is_one_glob_per_line_and_keeps_commas(self):
        globs = ["release/*", "feat/a,b"]
        self.policy.write_text(
            'push = "allowed-branches"\npush_branches = ["release/*", "feat/a,b"]\n')
        got = self.call("ork-policy", "get", "push_branches")
        self.assertEqual(got.stdout.splitlines(), globs)
        self.git("branch", "feat/a,b")
        self.git("branch", "release/1.0")
        ship = ("ork-ship", self.rd)
        self.call(*ship, "other", code=9, contains="outside push_branches")
        self.call(*ship, "feature/test", code=9, contains="outside push_branches")
        self.call(*ship, "feat/a,b")
        self.call(*ship, "release/1.0")
        self.assertEqual(set(self.git("for-each-ref", "--format=%(refname)", cwd=self.remote).splitlines()),
                         {"refs/heads/feat/a,b", "refs/heads/release/1.0"})

    def test_concurrent_writer_acquires_take_the_last_slot_once(self):
        self.policy.write_text('autonomy = "auto-local"\nmax_parallel_writers = 1\n')
        common = BIN / "_ork_common.sh"
        got = self.repo / "writer-got"
        release = self.repo / "writer-release"
        script = (
            '. "$1"; shift\n'
            'ork_writer_slot_acquire test\n'
            'echo GOT >> "$GOT_FILE"\n'
            'for ((i = 0; i < 400; i++)); do [ ! -e "$RELEASE" ] || break; sleep 0.05; done\n'
        )
        env = dict(self.env, ORK_WRITER_WAIT="0", GOT_FILE=str(got), RELEASE=str(release))
        procs = [subprocess.Popen(["bash", "-c", script, "bash", str(common)], cwd=self.repo,
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if got.exists() and got.read_text().strip():
                    break
                time.sleep(0.02)
            self.assertTrue(got.exists() and got.read_text().strip(), "no writer got the slot")
            time.sleep(0.5)  # the loser reroutes immediately (ORK_WRITER_WAIT=0)
            markers = [p for p in (self.conf / "writers").iterdir() if p.is_file()]
            self.assertEqual(len(markers), 1, markers)
        finally:
            release.touch()
            outs = [p.communicate(timeout=15) for p in procs]
        self.assertEqual(got.read_text().splitlines(), ["GOT"], "both writers took the last slot")
        codes = sorted(p.returncode for p in procs)
        self.assertEqual(codes, [0, 7], outs)
        loser = [out for p, out in zip(procs, outs) if p.returncode == 7][0]
        self.assertIn("REROUTE writers:", loser[1])
        self.assertEqual(list((self.conf / "writers").iterdir()), [])  # slots released, no lock left

    def test_stale_writer_lock_is_broken_and_released(self):
        self.policy.write_text('autonomy = "auto-local"\nmax_parallel_writers = 1\n')
        writers = self.conf / "writers"
        (writers / ".lock").mkdir(parents=True)
        stale = time.time() - 120  # older than the 60 s stale window: its holder died
        os.utime(writers / ".lock", (stale, stale))
        common = BIN / "_ork_common.sh"
        proc = subprocess.run(
            ["bash", "-c", '. "$1"; shift; ork_writer_slot_acquire test; echo GOT; ork_writer_slot_release',
             "bash", str(common)],
            cwd=self.repo, env=dict(self.env, ORK_WRITER_WAIT="0"), capture_output=True, text=True,
            timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("GOT", proc.stdout)
        self.assertEqual(list(writers.iterdir()), [])  # stale lock broken, slot released, nothing left

    def test_fresh_writer_lock_is_not_broken(self):
        self.policy.write_text('autonomy = "auto-local"\nmax_parallel_writers = 1\n')
        writers = self.conf / "writers"
        (writers / ".lock").mkdir(parents=True)  # fresh: a live acquire holds it
        common = BIN / "_ork_common.sh"
        proc = subprocess.Popen(
            ["bash", "-c", '. "$1"; shift; ork_writer_lock "$ORK_CONF/writers"', "bash", str(common)],
            cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(1.5)
            self.assertIsNone(proc.poll(), "a fresh lock must be waited on, not broken")
            self.assertTrue((writers / ".lock").is_dir())
            self.assertEqual([p for p in writers.iterdir() if p.is_file()], [])  # no slot was claimed
        finally:
            proc.kill()
            proc.communicate(timeout=10)
            (writers / ".lock").rmdir()

    def test_dispatch_autonomy_and_review_exemption(self):
        for autonomy in ("auto-local", "plan-approve", "ask-every-step"):
            self.policy.write_text(f'autonomy = "{autonomy}"\n')
            for instrument in ("codex", "agy", "fake", "paid"):
                with self.subTest(autonomy=autonomy, instrument=instrument):
                    cmd = self.dispatch(instrument)
                    (self.rd / "last_reviewed").unlink(missing_ok=True)
                    self.call(*self.dispatch(instrument, "review"), ORK_RUN_JUSTIFY="Review provider")
                    if autonomy != "auto-local":
                        self.call(*cmd, code=9, contains=f"ork-approve {self.rd} plan -")
                        self.approve("plan", "-")
                    if autonomy == "ask-every-step":
                        self.call(*cmd, code=9, contains=f"ork-approve {self.rd} task t1")
                        self.approve("task", "t1")
                    self.call(*cmd, ORK_RUN_JUSTIFY="Provider test")
                    (self.rd / "approvals.log").unlink(missing_ok=True)
                    (self.rd / "codex_reviews.log").unlink(missing_ok=True)
                    (self.rd / "ds_justify.log").unlink(missing_ok=True)

    def test_project_policy_can_tighten_dispatch_from_outside_repo(self):
        self.policy.write_text('autonomy = "auto-local"\n')
        (self.repo / ".orkestra/config.md").write_text("autonomy: ask-every-step\n")
        cmd = self.dispatch("fake")
        self.call(*cmd, code=9, contains=" plan -", cwd=self.conf, ORK_AUTONOMY="auto-local")
        self.approve("plan", "-")
        self.call(*cmd, code=9, contains=" task t1", cwd=self.conf)
        self.approve("task", "t1")
        self.call(*cmd, cwd=self.conf)

    def test_expensive_quota_for_runs_and_reviews(self):
        self.policy.write_text('autonomy = "auto-local"\n[budget]\nexpensive_calls_per_run = 0\n')
        picks = {
            "codex": dict(ORK_CODEX_EFFORT="high", ORK_CODEX_JUSTIFY="Reason"),
            "agy": dict(ORK_AGY_MODEL="test-xhigh", ORK_AGY_JUSTIFY="Reason"),
            "fake": dict(ORK_RUN_MODEL="large", ORK_RUN_JUSTIFY="Reason"),
            "paid": dict(ORK_RUN_JUSTIFY="Reason"),
        }
        for mode in ("run", "review"):
            for instrument, env in picks.items():
                with self.subTest(mode=mode, instrument=instrument):
                    self.call(*self.dispatch(instrument, mode), code=9, contains="override expensive", **env)
        self.assertFalse(list(self.rd.glob("*_justify.log")))
        # a refused call never took a writer slot (the dir may not even exist: the slot comes after the gates)
        self.assertFalse(list((self.conf / "writers").iterdir()) if (self.conf / "writers").is_dir() else [])
        self.approve("override", "expensive")
        for mode in ("run", "review"):
            for instrument, env in picks.items():
                with self.subTest(mode=mode, instrument=instrument):
                    (self.rd / "last_reviewed").unlink(missing_ok=True)
                    self.call(*self.dispatch(instrument, mode), **env)
        for instrument in ("codex", "agy", "run", "ds"):
            self.assertEqual(len((self.rd / f"{instrument}_justify.log").read_text().splitlines()), 2)

    def test_codex_limit_only_tightens(self):
        self.policy.write_text('autonomy = "auto-local"\ncodex_limit_pct = 50\n')
        snapshot = self.conf / "codex_limits.json"
        cmd = self.dispatch("codex") + ("--dry-run",)
        snapshot.write_text(json.dumps({"rate_limits": {"primary": {"used_percent": 60}}}))
        self.call(*cmd, code=7, contains="60% > 50%", ORK_CODEX_LIMIT_PCT="90")
        snapshot.write_text(json.dumps({"rate_limits": {"primary": {"used_percent": 45}}}))
        self.call(*cmd)
        self.call(*cmd, code=7, contains="45% > 40%", ORK_CODEX_LIMIT_PCT="40")

    def test_writer_slot_blocks_second_dispatch_but_allows_review(self):
        self.policy.write_text('autonomy = "auto-local"\nmax_parallel_writers = 1\n')
        first = self.dispatch("fake")
        proc = subprocess.Popen([str(BIN / first[0]), *map(str, first[1:])],
                                cwd=self.repo, env=dict(self.env, FAKE_BLOCK="1"),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 8
            while not self.started.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(self.started.exists(), "first writer never started")
            slots = self.conf / "writers"
            self.assertEqual(len(list(slots.iterdir())), 1)
            self.call(*self.dispatch("agy", task="t2"), code=7, contains="REROUTE writers:",
                      ORK_WRITER_WAIT="1")
            self.call(*self.dispatch("fake", "review", task="review"), ORK_WRITER_WAIT="0")
            self.assertEqual(len(list(slots.iterdir())), 1)
        finally:
            self.release.touch()
            stdout, stderr = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, stdout + stderr)
        self.assertFalse(list(slots.iterdir()))
        self.call("ork-run", "codex", *self.dispatch("codex", task="t2")[1:], ORK_WRITER_WAIT="0")

    def test_cheap_text_policy_reroutes(self):
        self.policy.write_text('third_party_code = "on"\n')  # ork-or is third party: only the cheap_text gate may refuse
        (self.repo / ".orkestra/config.md").write_text("cheap_text: off\ndeepseek: off\n")
        self.call(*self.dispatch("text"), code=7, contains="REROUTE policy:")
