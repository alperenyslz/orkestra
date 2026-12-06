"""Golden parity for bin/ork-route: routing WITHOUT a registry file must stay byte-identical.

The goldens in tests/fixtures were generated from the pre-registry code (run this file with
``--write-golden`` to regenerate them intentionally). The first case is the kit default config;
the second is a temp git repo whose .orkestra/config.md says ``deepseek: off``.

The fixture pipeline sets ORK_CONF to an empty temp dir, HOME to the same dir, drops
ORK_INSTRUMENTS / ORK_* knobs from the environment and ORK_IDLE=0, so the user's real config is
never read, ork-usage is never called (no network, no timers) and the run is deterministic.
"""
import difflib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
ROUTE = os.path.join(BIN, "ork-route")
FIXTURES = os.path.join(os.path.dirname(os.path.realpath(__file__)), "fixtures")
TASKS = os.path.join(FIXTURES, "route_tasks.tsv")
GOLDEN = "route_golden.txt"
GOLDEN_DS_OFF = "route_golden_deepseek_off.txt"

# Env keys that would change routing and must not leak in from the runner's shell.
SCRUB = ("ORK_INSTRUMENTS", "ORK_IDLE", "ORK_IDLE_MIN", "ORK_SMALL_DIFF", "ORK_GATE_LINES",
         "ORK_DS_INSTRUMENT", "ORK_HOME", "GIT_DIR", "GIT_WORK_TREE")


def clean_env(conf):
    """Deterministic env: empty ORK_CONF, no registry override, idle quota off, no user git config."""
    env = dict(os.environ)
    for key in SCRUB:
        env.pop(key, None)
    env.update(
        ORK_CONF=conf,
        ORK_IDLE="0",
        HOME=conf,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.path.join(conf, "gitconfig"),
        GIT_AUTHOR_NAME="parity",
        GIT_AUTHOR_EMAIL="parity@example.invalid",
        GIT_COMMITTER_NAME="parity",
        GIT_COMMITTER_EMAIL="parity@example.invalid",
    )
    return env


def git(repo, env, *args):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, env=env)
    if p.returncode:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def make_repo(root, env, name="repo", extra_conf=""):
    """Temp git repo on main with a committed README and .orkestra/config.md."""
    repo = os.path.join(root, name)
    os.makedirs(os.path.join(repo, ".orkestra"))
    with open(os.path.join(repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
        fh.write("name: parity-fixture\n" + extra_conf)
    with open(os.path.join(repo, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("parity fixture\n")
    git(repo, env, "init", "-q", "-b", "main")
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-qm", "base")
    return repo


def run_route(repo, env):
    with open(TASKS, "rb") as fh:
        tasks = fh.read()
    p = subprocess.run([sys.executable, ROUTE, "--repo", repo], input=tasks,
                       capture_output=True, env=env)
    return p


class RouteParityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-route-parity-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = clean_env(self.tmp)

    def assert_route(self, repo, golden_name):
        p = run_route(repo, self.env)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        self.assertEqual(p.stderr, b"", "ork-route must stay silent on stderr")
        with open(os.path.join(FIXTURES, golden_name), "rb") as fh:
            want = fh.read()
        if p.stdout != want:
            diff = "".join(difflib.unified_diff(
                want.decode("utf-8").splitlines(True),
                p.stdout.decode("utf-8").splitlines(True),
                "golden/" + golden_name, "actual"))
            self.fail("ork-route output drifted from the golden file:\n" + diff)
        return p.stdout.decode("utf-8")

    def test_default_routing_matches_golden(self):
        repo = make_repo(self.tmp, self.env)
        self.assert_route(repo, GOLDEN)

    def test_deepseek_off_matches_golden(self):
        repo = make_repo(self.tmp, self.env, name="repo-off", extra_conf="deepseek: off\n")
        self.assert_route(repo, GOLDEN_DS_OFF)

    def test_fixture_covers_every_decision_rule(self):
        """The golden itself must exercise rules 1-4 so the parity test cannot go vacuous."""
        repo = make_repo(self.tmp, self.env)
        text = self.assert_route(repo, GOLDEN)
        checks = {
            "rule 1 risky file": "| login-flow | ork-builder | sonnet |",
            "rule 1 rest of task": "| refresh-tokens | DeepSeek | deepseek-flash |",
            "rule 1 risk words in text": "risk words in text",
            "rule 2 text": "| docs-cli | ork-or | deploy (auto) |",
            "rule 3 ui": "| ui-settings | agy | gemini-pro-orchestrator-neon |",
            "rule 3 ui small": "| ui-tweak | agy | gemini-4-hydrogen-medium |",
            "rule 4 hard": "| hard-parser | Codex | gpt-6.2-sol | medium |",
            "rule 4 simple": "| simple-typo | DeepSeek | deepseek-flash |",
            "rule 4 tests-first": "| tests-first | DeepSeek | deepseek-flash |",
            "ORK_ROUTE line": "\nORK_ROUTE [{",
        }
        for label, needle in checks.items():
            self.assertIn(needle, text, "fixture no longer exercises %s" % label)
        # several medium rows alternate DeepSeek/agy across the batch
        rows = [ln for ln in text.splitlines()
                if ln.startswith("| ") and "rule 4: medium, alternate DeepSeek/agy" in ln]
        owners = [ln.split(" | ")[1] for ln in rows]
        self.assertGreaterEqual(len(owners), 3)
        self.assertGreaterEqual(len(set(owners)), 2)
        for prev, cur in zip(owners, owners[1:]):
            self.assertNotEqual(prev, cur, "medium rows must alternate DeepSeek/agy")


def write_golden():
    """Regenerate the golden files from the current bin/ork-route (intentional changes only)."""
    tmp = tempfile.mkdtemp(prefix="ork-route-golden-")
    env = clean_env(tmp)
    try:
        for name, extra in ((GOLDEN, ""), (GOLDEN_DS_OFF, "deepseek: off\n")):
            repo = make_repo(tmp, env, name=name.replace(".", "-"), extra_conf=extra)
            p = run_route(repo, env)
            if p.returncode:
                raise SystemExit(p.stderr.decode("utf-8", "replace"))
            with open(os.path.join(FIXTURES, name), "wb") as fh:
                fh.write(p.stdout)
            print("wrote", os.path.join(FIXTURES, name))
    finally:
        shutil.rmtree(tmp, True)


if __name__ == "__main__":
    if "--write-golden" in sys.argv[1:]:
        write_golden()
    else:
        unittest.main()
