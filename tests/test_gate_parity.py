"""Golden parity for bin/ork-gate: the review decision WITHOUT a registry file must stay identical.

Each case builds a throwaway git repo (main + one branch with N changed lines, optionally a risky
file), a temp run dir with zero or more results.jsonl rows, and runs
``bin/ork-gate <wt> main <run-dir> --dry-run``. The printed ORK_GATE JSON is normalized (the
per-case temp paths become ``<WT>`` / ``<RD>``) and compared to tests/fixtures/gate_golden.json.

Regenerate the golden intentionally with ``python3 -m tests.test_gate_parity --write-golden``.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
GATE = os.path.join(KIT, "bin", "ork-gate")
FIXTURES = os.path.join(os.path.dirname(os.path.realpath(__file__)), "fixtures")
GOLDEN = os.path.join(FIXTURES, "gate_golden.json")

SCRUB = ("ORK_INSTRUMENTS", "ORK_IDLE", "ORK_IDLE_MIN", "ORK_SMALL_DIFF", "ORK_GATE_LINES",
         "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")

TS = "2026-01-01T00:00:00Z"


def clean_env(conf):
    env = dict(os.environ)
    for key in SCRUB:
        env.pop(key, None)
    env.update(
        ORK_CONF=conf,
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


def make_repo(root, env, lines, risky=False):
    """Repo with main at the base commit and a `feature` branch that changes `lines` lines."""
    repo = os.path.join(root, "wt")
    os.makedirs(os.path.join(repo, ".orkestra"))
    with open(os.path.join(repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
        fh.write("name: gate-fixture\n")
    with open(os.path.join(repo, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("base = 0\n")
    git(repo, env, "init", "-q", "-b", "main")
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-qm", "base")
    git(repo, env, "checkout", "-q", "-b", "feature")
    if risky:
        rel = os.path.join("src", "auth", "login.py")
        os.makedirs(os.path.join(repo, "src", "auth"))
        body = "".join("secret_%d = %d\n" % (i, i) for i in range(lines))
    else:
        rel = "app.py"
        body = "".join("added_%d = %d\n" % (i, i) for i in range(lines))
        # append so the diff shows exactly `lines` additions
    with open(os.path.join(repo, rel), "a", encoding="utf-8") as fh:
        fh.write(body)
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-qm", "change")
    return repo


def write_results(rd, tools):
    """results.jsonl rows marking each tool as having committed code at a stable timestamp."""
    os.makedirs(rd, exist_ok=True)
    with open(os.path.join(rd, "results.jsonl"), "w", encoding="utf-8") as fh:
        for tool in tools:
            fh.write(json.dumps({"tool": tool, "committed": True, "dirty": False, "ts": TS}) + "\n")


def write_verify(rd, repo, env, result):
    """ork-verify result taken at the current HEAD (skips review when <= 30 lines)."""
    head = git(repo, env, "rev-parse", "HEAD")
    name = os.path.basename(repo.rstrip("/"))
    with open(os.path.join(rd, "verify.%s.json" % name), "w", encoding="utf-8") as fh:
        json.dump({"head": head, "result": result}, fh)


def normalize(value, wt, rd):
    """Replace the per-case temp paths so the golden is machine independent."""
    if isinstance(value, str):
        return value.replace(rd, "<RD>").replace(wt, "<WT>")
    if isinstance(value, list):
        return [normalize(v, wt, rd) for v in value]
    if isinstance(value, dict):
        return {k: normalize(v, wt, rd) for k, v in value.items()}
    return value


def run_gate(env, wt, rd, extra=()):
    p = subprocess.run([sys.executable, GATE, wt, "main", rd, "--dry-run"] + list(extra),
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError("ork-gate exited %d: %s" % (p.returncode, p.stderr))
    line = p.stdout.strip().splitlines()[-1]
    if not line.startswith("ORK_GATE "):
        raise AssertionError("ork-gate did not print an ORK_GATE line: %r" % p.stdout)
    out = json.loads(line[len("ORK_GATE "):])
    return out, normalize(out, wt, rd)


# Each case: name -> (changed lines, risky file, results.jsonl tools, extra gate args, verify result)
CASES = {
    "small_no_verify": (20, False, [], (), None),
    "small_built_by_deepseek": (60, False, ["deploy-code"], (), None),
    "small_built_by_agy": (60, False, ["agy"], (), None),
    "large_built_by_codex": (200, False, ["codex"], (), None),
    "risky_small": (10, True, [], (), None),
    "all_families_built": (60, False, ["codex", "deepseek", "deploy-code", "agy"], ("--builder", "anthropic"), None),
    "small_verified": (20, False, [], (), "pass"),
    "large_risky": (200, True, [], (), None),
}


def build_case(tmp, name):
    lines, risky, tools, extra, verify = CASES[name]
    conf = os.path.join(tmp, name, "conf")
    os.makedirs(conf)
    env = clean_env(conf)
    root = os.path.join(tmp, name, "repo")
    os.makedirs(root)
    wt = make_repo(root, env, lines, risky)
    rd = os.path.join(tmp, name, "run")
    write_results(rd, tools)
    if verify:
        write_verify(rd, wt, env, verify)
    return env, wt, rd, extra


class GateParityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-gate-parity-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        with open(GOLDEN, encoding="utf-8") as fh:
            self.golden = json.load(fh)
        self.assertEqual(sorted(self.golden), sorted(CASES),
                         "gate_golden.json is out of sync with the test cases")

    def test_cases_match_golden(self):
        for name in CASES:
            with self.subTest(case=name):
                env, wt, rd, extra = build_case(self.tmp, name)
                _, norm = run_gate(env, wt, rd, extra)
                self.assertEqual(norm, self.golden[name])
                # normalization really removed the per-case temp paths
                self.assertNotIn(wt, json.dumps(norm))
                self.assertNotIn(rd, json.dumps(norm))

    def test_decisions_cover_every_branch(self):
        g = self.golden
        self.assertEqual(g["small_no_verify"]["decision"], "verify-first")
        self.assertEqual(g["small_verified"]["decision"], "skip")
        self.assertEqual(g["risky_small"]["decision"], "review-risky")
        self.assertEqual(g["large_risky"]["decision"], "review-risky")
        self.assertEqual(g["small_built_by_deepseek"]["decision"], "review")
        self.assertEqual(g["small_built_by_agy"]["decision"], "review")
        self.assertEqual(g["large_built_by_codex"]["decision"], "review")
        # the reviewer never comes from the family that built the diff
        self.assertEqual(g["small_built_by_deepseek"]["reviewer_family"], "google")
        self.assertEqual(g["small_built_by_agy"]["reviewer_family"], "deepseek")
        self.assertEqual(g["large_built_by_codex"]["reviewer_family"], "google")
        self.assertEqual(g["all_families_built"]["reviewer_family"], "anthropic")
        self.assertEqual(g["all_families_built"]["flag"],
                         "same-family: every family built part of this; tell the user")


def write_golden():
    tmp = tempfile.mkdtemp(prefix="ork-gate-golden-")
    out = {}
    try:
        for name in CASES:
            env, wt, rd, extra = build_case(tmp, name)
            _, norm = run_gate(env, wt, rd, extra)
            out[name] = norm
    finally:
        shutil.rmtree(tmp, True)
    with open(GOLDEN, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print("wrote", GOLDEN)


if __name__ == "__main__":
    if "--write-golden" in sys.argv[1:]:
        write_golden()
    else:
        unittest.main()
