"""Tests for the conductor authority policy (owner t1): bin/_ork_policy_file.py, bin/ork-policy,
bin/ork-approve, examples/policy.example.toml and the shared bash helpers in bin/_ork_common.sh.

Every test pins ORK_CONF / ORK_POLICY / HOME into a temp dir and drops the ORK_* policy overrides, so
the user's real ~/.config/orkestra is never read or written and the defaults under test are the
documented ones. No network.
"""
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
EXAMPLE = os.path.join(KIT, "examples", "policy.example.toml")
POLICY = os.path.join(BIN, "ork-policy")
APPROVE = os.path.join(BIN, "ork-approve")
COMMON = os.path.join(BIN, "_ork_common.sh")
if BIN not in sys.path:
    sys.path.insert(0, BIN)

import _ork_policy_file as P  # noqa: E402

PolicyError = P.PolicyError

# Every policy knob that can leak in from the runner's shell and change the effective values.
POLICY_ENV = ("ORK_AUTONOMY", "ORK_PUSH", "ORK_MERGE_MAIN", "ORK_MAX_WRITERS", "ORK_CODEX_LIMIT_PCT",
              "ORK_DS_BUDGET_RUN", "ORK_DS_BUDGET_DAY", "ORK_EXPENSIVE_PER_RUN", "ORK_PUSH_BRANCHES",
              "ORK_WRITER_WAIT", "ORK_CODEX_USER_OK", "ORK_AGY_USER_OK", "ORK_DS_USER_OK")

DEFAULT_POLICY = {
    "autonomy": "plan-approve",
    "push": "never",
    "push_branches": [],
    "merge_main": "ask",
    "max_parallel_writers": 4,
    "third_party_code": "ask",
    "codex_limit_pct": 80,
    "paid_usd_per_run": 1.50,
    "paid_usd_per_day": 5.00,
    "expensive_calls_per_run": 3,
}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-policy-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.policy = os.path.join(self.tmp, "policy.toml")

    # -- fixtures -----------------------------------------------------------
    def clean_env(self, **extra):
        env = dict(os.environ)
        for key in tuple(POLICY_ENV) + ("ORK_POLICY", "ORK_CONF"):
            env.pop(key, None)
        env.update(HOME=self.tmp, ORK_CONF=self.conf,
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
                   GIT_AUTHOR_NAME="policy", GIT_AUTHOR_EMAIL="policy@example.invalid",
                   GIT_COMMITTER_NAME="policy", GIT_COMMITTER_EMAIL="policy@example.invalid")
        env.update(extra)
        return env

    def write_policy(self, text, path=None):
        path = path or self.policy
        with open(path, "w") as fh:
            fh.write(textwrap.dedent(text).lstrip("\n"))
        return path

    def env(self, **extra):
        """A clean env for the temp dir; ORK_POLICY points at the temp policy file once it exists."""
        base = self.clean_env(**extra)
        if "ORK_POLICY" not in extra and os.path.isfile(self.policy):
            base["ORK_POLICY"] = self.policy
        return base

    def sh(self, args, **extra):
        return subprocess.run(args, env=self.env(**extra), cwd=self.tmp,
                              capture_output=True, text=True)

    def eff(self, **extra):
        """effective() against the temp policy file and a clean env (no project repo)."""
        return P.effective(None, env=self.env(**extra))

    def repo(self, config, name="repo"):
        """A throwaway git repo with .orkestra/config.md = `config`."""
        root = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(root, ".orkestra"))
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write(textwrap.dedent(config).lstrip("\n"))
        run = ["git", "-C", root, "init", "-q", "-b", "main", "."]
        subprocess.run(run, env=self.clean_env(), check=True, capture_output=True)
        return root

    def run_dir(self, name="run"):
        rd = os.path.join(self.tmp, name)
        os.makedirs(rd, exist_ok=True)
        return rd


class DefaultsTest(Base):
    def test_defaults_with_no_file(self):
        p = self.sh([sys.executable, POLICY, "show"])
        self.assertEqual(p.returncode, 0, p.stderr)
        rows = [line.split("\t") for line in p.stdout.splitlines()]
        self.assertEqual([r[0] for r in rows], list(P.KEYS))
        self.assertEqual(dict((r[0], r[1]) for r in rows), dict(
            (k, P.fmt(v)) for k, v in DEFAULT_POLICY.items()))
        self.assertTrue(all(r[2] == "defaults" for r in rows), rows)

    def test_load_defaults_match_the_example_file(self):
        # with no file the built-in defaults ARE the example's values
        got = P.load(EXAMPLE)
        self.assertEqual(dict((k, got[k]) for k in P.KEYS), DEFAULT_POLICY)
        self.assertEqual(P.DEFAULTS, DEFAULT_POLICY)

    def test_path_when_there_is_no_file(self):
        p = self.sh([sys.executable, POLICY, "path"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "defaults")

    def test_ork_conf_policy_is_used(self):
        self.write_policy('autonomy = "auto-local"\n', os.path.join(self.conf, "policy.toml"))
        p = self.sh([sys.executable, POLICY, "get", "autonomy"], ORK_POLICY="")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "auto-local")
        p = self.sh([sys.executable, POLICY, "path"], ORK_POLICY="")
        self.assertEqual(p.stdout.strip(), os.path.realpath(os.path.join(self.conf, "policy.toml")))


class FileValuesTest(Base):
    def test_file_values_and_source(self):
        self.write_policy("""
            autonomy = "ask-every-step"
            push = "ask"
            push_branches = ["feature/*"]
            merge_main = "never"
            max_parallel_writers = 2
            third_party_code = "off"
            codex_limit_pct = 65
            [budget]
            paid_usd_per_run = 2.25
            paid_usd_per_day = 7
            expensive_calls_per_run = 1
        """)
        got = self.eff()
        self.assertEqual(got["autonomy"], "ask-every-step")
        self.assertEqual(got["push"], "ask")
        self.assertEqual(got["push_branches"], ["feature/*"])
        self.assertEqual(got["merge_main"], "never")
        self.assertEqual(got["max_parallel_writers"], 2)
        self.assertEqual(got["third_party_code"], "off")
        self.assertEqual(got["codex_limit_pct"], 65)
        self.assertEqual(got["paid_usd_per_run"], 2.25)
        self.assertEqual(got["paid_usd_per_day"], 7)
        self.assertEqual(got["expensive_calls_per_run"], 1)
        self.assertEqual(set(got["why"][k] for k in P.KEYS), {"policy"})
        self.assertEqual(got["source"], os.path.realpath(self.policy))

    def test_partial_file_fills_defaults(self):
        self.write_policy('max_parallel_writers = 2\n')
        got = self.eff()
        self.assertEqual(got["max_parallel_writers"], 2)
        self.assertEqual(got["autonomy"], "plan-approve")
        self.assertEqual(got["paid_usd_per_day"], 5.0)
        self.assertEqual(got["why"]["max_parallel_writers"], "policy")
        self.assertEqual(got["why"]["autonomy"], "defaults")
        self.assertEqual(got["source"], os.path.realpath(self.policy))

    def test_get_prints_one_bare_value(self):
        self.write_policy("[budget]\npaid_usd_per_run = 0.75\n")
        p = self.sh([sys.executable, POLICY, "get", "paid_usd_per_run"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "0.75")

    def test_validate_example_and_invalid_file(self):
        p = self.sh([sys.executable, POLICY, "validate", EXAMPLE])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("valid:", p.stdout)
        bad = self.write_policy('autonomy = "whenever"\n', os.path.join(self.tmp, "bad.toml"))
        p = self.sh([sys.executable, POLICY, "validate", bad])
        self.assertEqual(p.returncode, 1)
        self.assertIn("whenever", p.stderr)
        # no FILE -> the resolved policy file
        p = self.sh([sys.executable, POLICY, "validate"], ORK_POLICY=bad)
        self.assertEqual(p.returncode, 1)


class StrictestTest(Base):
    """Strictest-wins for every key type: enum order, numbers, push_branches never matching main."""

    def test_enum_order_each_key(self):
        cases = {
            # key: [(policy, other, expected)]
            "autonomy": [("auto-local", "ask-every-step", "ask-every-step"),
                         ("ask-every-step", "auto-local", "ask-every-step"),
                         ("auto-local", "plan-approve", "plan-approve")],
            "push": [("allowed-branches", "never", "never"),
                     ("never", "allowed-branches", "never"),
                     ("allowed-branches", "ask", "ask")],
            "merge_main": [("ask", "never", "never"), ("never", "ask", "never")],
            "third_party_code": [("on", "off", "off"), ("ask", "on", "ask"), ("off", "on", "off")],
        }
        for key, rows in cases.items():
            for a, b, expected in rows:
                self.assertEqual(P.stricter(key, a, b), expected, (key, a, b))
                self.assertEqual(P.stricter(key, b, a), expected, (key, b, a))

    def test_numbers_smaller_is_stricter(self):
        cases = {"max_parallel_writers": (4, 2, 2), "codex_limit_pct": (80, 65, 65),
                 "paid_usd_per_run": (1.5, 0.5, 0.5), "paid_usd_per_day": (5.0, 5.0, 5.0),
                 "expensive_calls_per_run": (3, 0, 0)}
        for key, (a, b, expected) in cases.items():
            self.assertEqual(P.stricter(key, a, b), expected, key)
            self.assertEqual(P.stricter(key, b, a), expected, key)

    def test_push_branches_is_an_exact_glob_intersection(self):
        self.assertEqual(P.stricter("push_branches", ["a*", "b*"], ["b*", "c*"]), ["b*"])
        self.assertEqual(P.stricter("push_branches", [], ["b*"]), [])

    def test_project_can_tighten(self):
        self.write_policy('autonomy = "auto-local"\n[budget]\npaid_usd_per_run = 2.00\n')
        root = self.repo("autonomy: ask-every-step\nbudget_run: 1.00\n")
        got = P.effective(root, env=self.env())
        self.assertEqual(got["autonomy"], "ask-every-step")
        self.assertEqual(got["paid_usd_per_run"], 1.00)
        self.assertEqual(got["why"]["autonomy"], "project")
        self.assertEqual(got["why"]["paid_usd_per_run"], "project")

    def test_looser_project_is_ignored_with_a_note(self):
        self.write_policy('autonomy = "ask-every-step"\npush = "never"\n')
        root = self.repo("autonomy: auto-local\npush: allowed-branches\nbudget_run: 9.00\n")
        p = self.sh([sys.executable, POLICY, "show", "--repo", root])
        self.assertEqual(p.returncode, 0, p.stderr)
        got = dict((r.split("\t")[0], r.split("\t")[1]) for r in p.stdout.splitlines())
        self.assertEqual(got["autonomy"], "ask-every-step")
        self.assertEqual(got["push"], "never")
        self.assertEqual(got["paid_usd_per_run"], "1.5")
        self.assertIn("ignoring looser project value autonomy=auto-local", p.stderr)
        self.assertIn("ignoring looser project value push=allowed-branches", p.stderr)
        # budget_run=9.00 is looser than the default 5.00 too: one note per ignored key
        self.assertEqual(p.stderr.count("ignoring looser"), 3, p.stderr)

    def test_looser_env_is_ignored_with_a_note(self):
        self.write_policy('autonomy = "ask-every-step"\n')
        p = self.sh([sys.executable, POLICY, "get", "autonomy"], ORK_AUTONOMY="auto-local")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "ask-every-step")
        self.assertIn("ignoring looser env value ORK_AUTONOMY=auto-local", p.stderr)

    def test_env_can_tighten(self):
        p = self.sh([sys.executable, POLICY, "get", "max_parallel_writers"], ORK_MAX_WRITERS="2")
        self.assertEqual(p.stdout.strip(), "2")
        p = self.sh([sys.executable, POLICY, "get", "expensive_calls_per_run"], ORK_EXPENSIVE_PER_RUN="0")
        self.assertEqual(p.stdout.strip(), "0")

    def test_push_branches_only_ever_shrinks(self):
        # project and env may drop globs, never add them
        self.write_policy('push = "allowed-branches"\npush_branches = ["feature/*", "release-*"]\n')
        root = self.repo("push_branches: release-*\n")
        got = P.effective(root, env=self.env())
        self.assertEqual(got["push_branches"], ["release-*"])
        self.assertEqual(got["why"]["push_branches"], "project")
        root2 = self.repo("push_branches: hotfix-*\n", name="repo2")  # disjoint: nothing may be added
        got = P.effective(root2, env=self.env())
        self.assertEqual(got["push_branches"], [])
        self.assertEqual(got["why"]["push_branches"], "project")  # the project tightened it to nothing

    def test_project_budget_keys_map_to_the_budget_table(self):
        root = self.repo("budget_run: 0.75\nbudget_day: 2\nexpensive_calls_per_run: 0\n")
        got = P.effective(root, env=self.env())
        self.assertEqual(got["paid_usd_per_run"], 0.75)
        self.assertEqual(got["paid_usd_per_day"], 2)
        self.assertEqual(got["expensive_calls_per_run"], 0)
        self.assertEqual(set(got["why"][k] for k in P.BUDGET_KEYS), {"project"})

    def test_env_wins_over_an_equal_or_looser_project_value(self):
        self.write_policy('autonomy = "plan-approve"\n')
        root = self.repo("autonomy: plan-approve\n")
        got = P.effective(root, env=self.env(ORK_AUTONOMY="ask-every-step"))
        self.assertEqual(got["autonomy"], "ask-every-step")
        self.assertEqual(got["why"]["autonomy"], "env")

    def test_push_branches_never_match_the_main_branch(self):
        for branch in ("main", "master", "HEAD", "refs/heads/main", ""):
            self.assertFalse(P.branch_allowed(["*"], branch), branch)
        self.assertTrue(P.branch_allowed(["feature/*", "release-*"], "feature/x"))
        self.assertTrue(P.branch_allowed(["*"], "topic/x"))
        self.assertFalse(P.branch_allowed(["feature/*"], "hotfix/x"))
        self.assertFalse(P.branch_allowed([], "feature/x"))


class InvalidTest(Base):
    def assert_policy_error(self, text):
        bad = os.path.join(self.tmp, "bad.toml")
        with open(bad, "w") as fh:
            fh.write(text)
        with self.assertRaises(PolicyError):
            P.load(bad)
        if os.path.exists(self.policy):
            os.remove(self.policy)  # a stale good policy would shadow the bad one
        p = self.sh([sys.executable, POLICY, "validate", bad])
        self.assertEqual(p.returncode, 1, p.stdout)
        p = self.sh([sys.executable, POLICY, "show"], ORK_POLICY=bad)
        self.assertEqual(p.returncode, 1, p.stdout)

    def test_nan_budget(self):
        self.assert_policy_error("[budget]\npaid_usd_per_run = nan\n")

    def test_negative_budget_and_count(self):
        self.assert_policy_error("[budget]\npaid_usd_per_day = -1.0\n")
        self.assert_policy_error("[budget]\nexpensive_calls_per_run = -1\n")

    def test_negative_and_bad_numbers(self):
        self.assert_policy_error("max_parallel_writers = 0\n")
        self.assert_policy_error("codex_limit_pct = 140\n")
        self.assert_policy_error("codex_limit_pct = nan\n")
        self.assert_policy_error('max_parallel_writers = "four"\n')

    def test_unknown_enum_and_key(self):
        self.assert_policy_error('autonomy = "sometimes"\n')
        self.assert_policy_error('push = "always"\n')
        self.assert_policy_error('nonsense = 1\n')
        self.assert_policy_error('[budget]\nnonsense = 1\n')

    def test_required_policy_file_must_exist(self):
        p = self.sh([sys.executable, POLICY, "show"], ORK_POLICY=os.path.join(self.tmp, "nope.toml"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("not found", p.stderr)

    def test_invalid_project_or_env_value_is_an_error(self):
        root = self.repo("autonomy: whenever\n")
        with self.assertRaises(PolicyError):
            P.effective(root, env=self.env())
        with self.assertRaises(PolicyError):
            P.effective(None, env=self.env(ORK_CODEX_LIMIT_PCT="lots"))


class ApproveTest(Base):
    def test_writes_the_tsv_line(self):
        rd = self.run_dir()
        p = self.sh([sys.executable, APPROVE, rd, "plan", "-", "I approve the plan"])
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(rd, "approvals.log")) as fh:
            line = fh.read()
        self.assertTrue(line.endswith("\n"))
        ts, kind, target, words = line.rstrip("\n").split("\t")
        self.assertRegex(ts, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual((kind, target, words), ("plan", "-", "I approve the plan"))
        self.assertIn("\tplan\t-\tI approve the plan", p.stdout)

    def test_refuses_empty_words(self):
        rd = self.run_dir()
        for words in ("", "   "):
            p = self.sh([sys.executable, APPROVE, rd, "task", "t1", words])
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertIn("words", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(rd, "approvals.log")))

    def test_refuses_unknown_kind(self):
        p = self.sh([sys.executable, APPROVE, self.run_dir(), "blessing", "x", "yes"])
        self.assertEqual(p.returncode, 2)

    def test_check_exit_codes(self):
        rd = self.run_dir()
        p = self.sh([sys.executable, APPROVE, "--check", rd, "merge", "r1"])
        self.assertEqual(p.returncode, 9)
        self.assertTrue(p.stderr.startswith("NEEDS APPROVAL:"), p.stderr)
        self.assertIn("ork-approve", p.stderr)
        self.assertIn("merge r1", p.stderr)
        self.sh([sys.executable, APPROVE, rd, "merge", "r1", "merge it"])
        p = self.sh([sys.executable, APPROVE, "--check", rd, "merge", "r1"])
        self.assertEqual(p.returncode, 0, p.stderr)
        # a different target is still missing
        p = self.sh([sys.executable, APPROVE, "--check", rd, "merge", "r2"])
        self.assertEqual(p.returncode, 9)


class ShellHelpersTest(Base):
    """Each shared helper, sourced exactly like the kit's scripts do."""

    def bash(self, script, *args, **extra):
        """Run `script` in bash with bin/_ork_common.sh sourced; args land in $1, $2, ..."""
        return self.sh(["bash", "-c", '. "$1"; shift; %s' % script, "bash", COMMON] + list(args), **extra)

    def test_ork_policy_prints_the_effective_value(self):
        self.write_policy('autonomy = "auto-local"\n[budget]\npaid_usd_per_run = 0.5\n')
        p = self.bash("ork_policy autonomy")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "auto-local")
        p = self.bash("ork_policy paid_usd_per_run")
        self.assertEqual(p.stdout.strip(), "0.5")
        p = self.bash("ork_policy not_a_key")
        self.assertEqual(p.returncode, 1)
        p = self.bash("ORK_AUTONOMY=auto-local; ork_policy autonomy")  # looser, ignored
        self.assertEqual(p.stdout.strip(), "auto-local")

    def test_ork_policy_with_a_repo_tightens(self):
        self.write_policy('autonomy = "auto-local"\n')
        root = self.repo("autonomy: plan-approve\n")
        p = self.bash('ork_policy autonomy "$1"', root)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "plan-approve")

    def test_dispatch_gate_per_autonomy(self):
        rd = self.run_dir()
        # auto-local: nothing needed
        self.write_policy('autonomy = "auto-local"\n')
        p = self.bash('ork_dispatch_gate "$1" t1 && echo GATE-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("GATE-OK", p.stdout)
        # plan-approve: needs a plan approval
        self.write_policy('autonomy = "plan-approve"\n')
        p = self.bash('ork_dispatch_gate "$1" t1', rd)
        self.assertEqual(p.returncode, 9, p.stderr)
        self.assertIn("NEEDS APPROVAL", p.stderr)
        self.assertIn("plan -", p.stderr)
        self.sh([sys.executable, APPROVE, rd, "plan", "-", "plan ok"])
        p = self.bash('ork_dispatch_gate "$1" t1 && echo GATE-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)
        # ask-every-step: the plan is not enough, the task id is needed too
        self.write_policy('autonomy = "ask-every-step"\n')
        p = self.bash('ork_dispatch_gate "$1" t1', rd)
        self.assertEqual(p.returncode, 9, p.stderr)
        self.assertIn("task approval for 't1'", p.stderr)
        self.sh([sys.executable, APPROVE, rd, "task", "t1", "go"])
        p = self.bash('ork_dispatch_gate "$1" t1 && echo GATE-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)
        # a different task is still missing
        p = self.bash('ork_dispatch_gate "$1" t2', rd)
        self.assertEqual(p.returncode, 9)

    def test_need_approval_helper(self):
        rd = self.run_dir()
        p = self.bash('ork_need_approval "$1" push feature/x', rd)
        self.assertEqual(p.returncode, 9)
        self.assertIn("NEEDS APPROVAL", p.stderr)
        self.assertIn("ork-approve", p.stderr)
        self.sh([sys.executable, APPROVE, rd, "push", "feature/x", "push it"])
        p = self.bash('ork_need_approval "$1" push feature/x && echo NEED-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("NEED-OK", p.stdout)

    def test_writer_slots_ignore_dead_pids_and_wait(self):
        self.write_policy("max_parallel_writers = 1\n")
        writers = os.path.join(self.conf, "writers")
        os.makedirs(writers)
        # a dead pid must not count, so the slot is free even at the limit
        with open(os.path.join(writers, "999999.ork-codex"), "w") as fh:
            fh.write("999999\n")
        p = self.bash('ork_writer_slot_acquire ork-ui; echo "SLOT=$ORK_WRITER_SLOT"; '
                      'ork_writer_slot_release; [ ! -e "$ORK_CONF/writers/$$.ork-ui" ] || echo LEAK')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("SLOT=" + writers, p.stdout)
        self.assertNotIn("LEAK", p.stdout)
        self.assertFalse(os.path.exists(os.path.join(writers, "999999.ork-codex")),
                         "the dead marker was not cleaned up")
        self.assertEqual(os.listdir(writers), [])

    def test_writer_slot_waits_for_a_live_pid_then_reroutes(self):
        self.write_policy("max_parallel_writers = 1\n")
        writers = os.path.join(self.conf, "writers")
        os.makedirs(writers)
        # a live pid holds the one slot: the acquire must wait, then reroute with exit 7
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        with open(os.path.join(writers, "%d.ork-ds" % holder.pid), "w") as fh:
            fh.write(str(holder.pid))
        start = time.monotonic()
        p = self.bash("ork_writer_slot_acquire ork-ui", ORK_WRITER_WAIT="2")
        elapsed = time.monotonic() - start
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertIn("REROUTE writers:", p.stderr)
        # the wait loop counts whole seconds (SECONDS), so the wall time is not exact: only require that it
        # waited at least one iteration (a reroute at once would take far less) and did not hang
        self.assertGreaterEqual(elapsed, 0.5)
        self.assertLess(elapsed, 30)
        self.assertEqual(os.listdir(writers), ["%d.ork-ds" % holder.pid])  # no slot leaked

    def test_writer_release_runs_via_trap(self):
        self.write_policy("max_parallel_writers = 2\n")
        p = self.bash('ork_writer_slot_acquire ork-ds; ls "$ORK_CONF/writers"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(".ork-ds", p.stdout)  # marker existed while the script ran
        self.assertEqual(os.listdir(os.path.join(self.conf, "writers")), [])  # trap released it

    def test_expensive_quota_with_three_justify_lines(self):
        rd = self.run_dir()
        self.write_policy("[budget]\nexpensive_calls_per_run = 3\n")
        for name, n in (("codex_justify.log", 2), ("ds_justify.log", 1)):
            with open(os.path.join(rd, name), "w") as fh:
                fh.write("line\n" * n)
        p = self.bash('ork_expensive_quota "$1"', rd)
        self.assertEqual(p.returncode, 9, p.stderr)
        self.assertIn("NEEDS APPROVAL", p.stderr)
        self.assertIn("ork-approve", p.stderr)
        # the matching *_USER_OK env var passes the check and is logged, never printed as a secret
        p = self.bash('ork_expensive_quota "$1" && echo QUOTA-OK', rd, ORK_DS_USER_OK="user approved one more")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("QUOTA-OK", p.stdout)
        with open(os.path.join(rd, "ds_overrides.log")) as fh:
            self.assertIn("user approved one more", fh.read())
        # under the limit it passes without any approval
        with open(os.path.join(rd, "ds_justify.log"), "w") as fh:
            fh.write("")
        p = self.bash('ork_expensive_quota "$1" && echo QUOTA-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_expensive_quota_accepts_a_recorded_override_approval(self):
        rd = self.run_dir()
        self.write_policy("[budget]\nexpensive_calls_per_run = 1\n")
        with open(os.path.join(rd, "codex_justify.log"), "w") as fh:
            fh.write("line\n")
        p = self.bash('ork_expensive_quota "$1"', rd)
        self.assertEqual(p.returncode, 9)
        # the documented `override expensive` approval satisfies the quota, like the env var does
        self.sh([sys.executable, APPROVE, rd, "override", "expensive", "one more expensive call"])
        p = self.bash('ork_expensive_quota "$1" && echo QUOTA-OK', rd)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("QUOTA-OK", p.stdout)


if __name__ == "__main__":
    unittest.main()
