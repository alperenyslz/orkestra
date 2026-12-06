"""Tests for `ork-wt integrate` handling of missing task branches."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"


class WtIntegrateMissingBranchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.repo = root / "repo"
        self.repo.mkdir()
        self.home = root / "home"
        self.home.mkdir()
        self.conf = root / "conf"
        self.conf.mkdir()
        self.policy = self.conf / "policy.toml"
        self.policy.write_text('autonomy = "auto-local"\n')
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "ORK_CONF": str(self.conf),
            "ORK_POLICY": str(self.policy),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        self.git("init", "-qb", "main")
        (self.repo / "shared.txt").write_text("base\n")
        self.git("add", "shared.txt")
        self.git("commit", "-qm", "base")
        (self.repo / ".orkestra").mkdir()
        (self.repo / ".orkestra" / "config.md").write_text("merge_driver: git\n")
        (self.repo / ".git" / "info" / "exclude").write_text(".orkestra/\n")

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(
            ["git", *map(str, args)],
            cwd=cwd or self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            check=check,
            timeout=20,
        )

    def run_wt(self, *args):
        return subprocess.run(
            ["bash", str(BIN / "ork-wt"), *map(str, args)],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def create_task_commit(self, run_id, task_id, filename, content):
        proc = self.run_wt("new", run_id, task_id)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        wt = Path(proc.stdout.strip().splitlines()[-1])
        (wt / filename).write_text(content)
        self.git("add", filename, cwd=wt)
        self.git("commit", "-qm", f"{run_id}/{task_id}", cwd=wt)
        return wt

    def test_missing_branch_exits_1_with_message_and_no_side_effects(self):
        proc = self.run_wt("integrate", "run1", "ghost")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(
            "ork-wt: task branch ork/run1/ghost not found; run ork-wt new run1 ghost first",
            proc.stderr,
        )
        self.assertNotIn("CONFLICT", proc.stderr)
        self.assertNotIn("predicted:", proc.stderr)
        self.assertFalse((self.repo / ".orkestra" / "wt" / "run1" / "_integration").exists())
        ref_check = self.git("rev-parse", "--verify", "--quiet", "refs/heads/orkestra/run1", check=False)
        self.assertNotEqual(ref_check.returncode, 0)

    def test_existing_plus_missing_branch_creates_no_integration(self):
        self.create_task_commit("run2", "t1", "a.txt", "alpha\n")
        proc = self.run_wt("integrate", "run2", "t1", "missing")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(
            "ork-wt: task branch ork/run2/missing not found; run ork-wt new run2 missing first",
            proc.stderr,
        )
        self.assertFalse((self.repo / ".orkestra" / "wt" / "run2" / "_integration").exists())
        ref_check = self.git("rev-parse", "--verify", "--quiet", "refs/heads/orkestra/run2", check=False)
        self.assertNotEqual(ref_check.returncode, 0)

    def test_existing_branch_integrates_as_before(self):
        self.create_task_commit("run3", "t1", "feature.txt", "hello\n")
        proc = self.run_wt("integrate", "run3", "t1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        expected_iwt = self.repo / ".orkestra" / "wt" / "run3" / "_integration"
        self.assertEqual(proc.stdout.strip().splitlines()[-1], str(expected_iwt))
        self.assertTrue(expected_iwt.is_dir())
        ref_check = self.git("rev-parse", "--verify", "--quiet", "refs/heads/orkestra/run3", check=False)
        self.assertEqual(ref_check.returncode, 0)
        self.assertEqual((expected_iwt / "feature.txt").read_text(), "hello\n")

    def test_real_conflict_still_exits_2_and_prints_integration_path(self):
        self.create_task_commit("run4", "t1", "shared.txt", "from t1\n")
        self.create_task_commit("run4", "t2", "shared.txt", "from t2\n")
        proc = self.run_wt("integrate", "run4", "t1", "t2")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        expected_iwt = self.repo / ".orkestra" / "wt" / "run4" / "_integration"
        self.assertIn("CONFLICT merging ork/run4/t2", proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], str(expected_iwt))


if __name__ == "__main__":
    unittest.main()
