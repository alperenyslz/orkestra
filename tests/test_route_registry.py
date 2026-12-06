"""Registry-driven routing and gate tests for bin/ork-route and bin/ork-gate."""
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
ROUTE = os.path.join(BIN, "ork-route")
GATE = os.path.join(BIN, "ork-gate")

SCRUB = ("ORK_INSTRUMENTS", "ORK_IDLE", "ORK_IDLE_MIN", "ORK_SMALL_DIFF", "ORK_GATE_LINES",
         "ORK_DS_INSTRUMENT", "ORK_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
TS = "2026-01-01T00:00:00Z"


def clean_env(conf, registry_path=None):
    env = dict(os.environ)
    for key in SCRUB:
        env.pop(key, None)
    env.update(
        ORK_CONF=conf,
        ORK_IDLE="0",
        HOME=conf,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.path.join(conf, "gitconfig"),
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    if registry_path is not None:
        env["ORK_INSTRUMENTS"] = registry_path
    return env


def git(repo, env, *args):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def make_repo(root, env, name="repo", extra_conf="", diff_lines=0):
    repo = os.path.join(root, name)
    os.makedirs(os.path.join(repo, ".orkestra"))
    with open(os.path.join(repo, ".orkestra", "config.md"), "w", encoding="utf-8") as fh:
        fh.write("name: registry-test\n" + extra_conf)
    with open(os.path.join(repo, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("base = 0\n")
    git(repo, env, "init", "-q", "-b", "main")
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-qm", "base")
    if diff_lines > 0:
        git(repo, env, "checkout", "-q", "-b", "feature")
        with open(os.path.join(repo, "app.py"), "a", encoding="utf-8") as fh:
            fh.write("".join("x_%d = %d\n" % (i, i) for i in range(diff_lines)))
        git(repo, env, "add", "-A")
        git(repo, env, "commit", "-qm", "feature")
    return repo


def run_route(repo, env, tsv):
    p = subprocess.run([sys.executable, ROUTE, "--repo", repo], input=tsv,
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError("ork-route exited %d: %s" % (p.returncode, p.stderr))
    lines = p.stdout.strip().splitlines()
    marker = [ln for ln in lines if ln.startswith("ORK_ROUTE ")]
    if not marker:
        raise AssertionError("missing ORK_ROUTE line in %r" % p.stdout)
    return lines, json.loads(marker[-1][len("ORK_ROUTE "):])


def run_gate(wt, rd, env, extra=()):
    p = subprocess.run([sys.executable, GATE, wt, "main", rd, "--dry-run"] + list(extra),
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError("ork-gate exited %d: %s" % (p.returncode, p.stderr))
    line = p.stdout.strip().splitlines()[-1]
    if not line.startswith("ORK_GATE "):
        raise AssertionError("missing ORK_GATE line in %r" % p.stdout)
    return json.loads(line[len("ORK_GATE "):])


CUSTOM_MYCLI_TOML = textwrap.dedent("""
    [conductor]
    host = "claude-code"

    [instrument.codex]
    kind = "builtin"
    label = "Codex"
    command = "ork-codex"
    roles = ["code", "review"]
    tools = ["codex"]
    family = "openai"
    tier = "subscription-limited"
    strengths = ["backend-hard", "review-large"]
    priority = { backend-hard = 2, review-large = 2 }
    models = { default = "gpt-6.2-sol", expensive = ["gpt-6.2-astra"] }
    efforts = { default = "medium", expensive = ["high", "xhigh", "max"] }
    model_env = "ORK_CODEX_MODEL"
    effort_env = "ORK_CODEX_EFFORT"
    justify_env = "ORK_CODEX_JUSTIFY"

    [instrument.mycli]
    kind = "cli"
    label = "mycli"
    roles = ["code", "review"]
    tools = ["mycli"]
    family = "acme"
    tier = "subscription-limited"
    strengths = ["backend-hard", "review-large"]
    priority = { backend-hard = 1, review-large = 1 }
    run = "mycli --cwd {worktree} --prompt-file {prompt_file}"
    review = "mycli review --base {base}"
    models = { default = "mycli-1" }

    [instrument.ork-builder]
    kind = "claude-agent"
    label = "ork-builder"
    roles = ["code", "review"]
    tools = ["ork-builder"]
    family = "anthropic"
    tier = "subscription-limited"
    strengths = ["risky", "review-small", "review-large"]
    priority = { review-small = 3, review-large = 4 }
    models = { default = "sonnet" }
""").lstrip()


class RouteAndGateRegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-route-reg-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)

    def write_reg(self, content, name="instruments.toml"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return path

    def test_custom_cli_mycli_routing_and_gate(self):
        reg = self.write_reg(CUSTOM_MYCLI_TOML)
        env = clean_env(self.conf, reg)
        wt = make_repo(self.tmp, env, diff_lines=160)

        # ork-route sends a hard task to mycli
        _, rows = run_route(wt, env, "t1\toptimize the parser performance\tsrc/core/parser.py\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["owner"], "mycli")
        self.assertEqual(rows[0]["model"], "mycli-1")
        self.assertEqual(rows[0]["effort"], "—")

        # ork-gate on 150+ diff built by codex picks mycli (acme)
        rd1 = os.path.join(self.tmp, "rd-codex")
        os.makedirs(rd1)
        with open(os.path.join(rd1, "results.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": "codex", "committed": True, "dirty": False, "ts": TS}) + "\n")
        g1 = run_gate(wt, rd1, env)
        self.assertEqual(g1["decision"], "review")
        self.assertEqual(g1["built_by"], ["openai"])
        self.assertEqual(g1["reviewer_family"], "acme")
        self.assertIn("ork-run mycli review", g1["next"])
        self.assertIn("mycli", g1["reason"])

        # ork-gate on 150+ diff built by mycli avoids mycli / acme
        rd2 = os.path.join(self.tmp, "rd-case2")
        os.makedirs(rd2)
        with open(os.path.join(rd2, "results.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": "mycli", "committed": True, "dirty": False, "ts": TS}) + "\n")
        g2 = run_gate(wt, rd2, env)
        self.assertEqual(g2["decision"], "review")
        self.assertEqual(g2["built_by"], ["acme"])
        self.assertNotEqual(g2["reviewer_family"], "acme")
        self.assertEqual(g2["reviewer_family"], "openai")
        self.assertNotIn("mycli", g2["next"])

        # --builder acme on empty results.jsonl also avoids mycli
        rd3 = os.path.join(self.tmp, "rd-flag")
        os.makedirs(rd3)
        g3 = run_gate(wt, rd3, env, extra=("--builder", "acme"))
        self.assertEqual(g3["reviewer_family"], "openai")
        self.assertNotIn("mycli", g3["next"])

    def test_deepseek_off_skips_third_party_for_free_fallback(self):
        reg = self.write_reg(textwrap.dedent("""
            [conductor]
            host = "claude-code"

            [instrument.ext-tp]
            kind = "openai-api"
            label = "ExtTP"
            roles = ["code"]
            tools = ["ext-tp"]
            family = "ext"
            tier = "cheap"
            third_party = true
            strengths = ["backend-simple"]
            models = { default = "ext-fast" }

            [instrument.local-free]
            kind = "openai-api"
            label = "LocalFree"
            roles = ["code"]
            tools = ["local-free"]
            family = "local"
            tier = "free"
            third_party = false
            strengths = ["backend-simple"]
            models = { default = "qwen-local" }
        """).lstrip())
        env = clean_env(self.conf, reg)
        wt = make_repo(self.tmp, env, extra_conf="deepseek: off\n")
        lines, rows = run_route(wt, env, "t1\tfix typo in help text\tREADME.md\n")
        self.assertEqual(rows[0]["owner"], "LocalFree")
        self.assertEqual(rows[0]["model"], "qwen-local")
        self.assertIn("deepseek: off", rows[0]["why"])
        table_row = [ln for ln in lines if ln.startswith("| t1 | ")][0]
        self.assertIn("| free |", table_row)

    def test_missing_strengths_never_crash(self):
        reg = self.write_reg(textwrap.dedent("""
            [conductor]
            host = "claude-code"

            [instrument.solo]
            kind = "cli"
            label = "Solo"
            roles = ["code", "review"]
            tools = ["solo"]
            family = "solo-fam"
            tier = "free"
            strengths = ["backend-medium"]
            run = "solo --cwd {worktree} --prompt-file {prompt_file}"
            review = "solo review --base {base}"
            models = { default = "solo-v1" }
        """).lstrip())
        env = clean_env(self.conf, reg)
        wt = make_repo(self.tmp, env, diff_lines=60)
        tsv = "\n".join([
            "t1\tupdate auth login\tsrc/auth/login.py",
            "t2\twrite docs for cli\tdocs/cli.md",
            "t3\tbuild settings ui\tsrc/ui/page.tsx",
            "t4\ttweak button color\tsrc/ui/btn.css",
            "t5\toptimize parser algorithm\tsrc/parser.py",
            "t6\tfix small typo\tsrc/a.py",
            "t7\tadd config loader\tsrc/b.py",
        ]) + "\n"
        _, rows = run_route(wt, env, tsv)
        self.assertEqual(len(rows), 7)
        for row in rows:
            self.assertEqual(row["owner"], "Solo")
            self.assertEqual(row["model"], "solo-v1")

        rd = os.path.join(self.tmp, "rd-solo")
        os.makedirs(rd)
        g = run_gate(wt, rd, env)
        self.assertEqual(g["decision"], "review")
        self.assertEqual(g["reviewer_family"], "solo-fam")
        self.assertIn("ork-run solo review", g["next"])

    def test_unavailable_uses_registry_label_to_tools(self):
        reg = self.write_reg(CUSTOM_MYCLI_TOML)
        env = clean_env(self.conf, reg)
        wt = make_repo(self.tmp, env)
        unav = os.path.join(self.conf, "unavailable.jsonl")
        with open(unav, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "tool": "mycli",
                "model": "mycli-1",
                "epoch": 9999999999,
                "ts": TS,
                "reason": "down",
            }) + "\n")
        _, rows = run_route(wt, env, "t1\toptimize parser performance\tsrc/core/parser.py\n")
        self.assertEqual(rows[0]["owner"], "Codex")
        self.assertEqual(rows[0]["model"], "gpt-6.2-sol")
        self.assertEqual(rows[0]["effort"], "medium")
        self.assertTrue(any("mycli/mycli-1 unavailable" in f for f in rows[0]["flags"]))

    def test_ui_small_strength_model_and_medium_alternation(self):
        reg = self.write_reg(textwrap.dedent("""
            [conductor]
            host = "claude-code"

            [instrument.uibot]
            kind = "cli"
            label = "UIBot"
            roles = ["code"]
            strengths = ["ui", "ui-small"]
            run = "uibot --cwd {worktree} --prompt-file {prompt_file}"
            models = { default = "ui-large" }
            strength_models = { ui-small = "ui-tiny" }

            [instrument.m1]
            kind = "cli"
            label = "M1"
            roles = ["code"]
            strengths = ["backend-medium"]
            priority = { backend-medium = 1 }
            run = "m1 --cwd {worktree} --prompt-file {prompt_file}"
            models = { default = "m1-mod" }

            [instrument.m2]
            kind = "cli"
            label = "M2"
            roles = ["code"]
            strengths = ["backend-medium"]
            priority = { backend-medium = 2 }
            run = "m2 --cwd {worktree} --prompt-file {prompt_file}"
            models = { default = "m2-mod" }

            [instrument.m3]
            kind = "cli"
            label = "M3"
            roles = ["code"]
            strengths = ["backend-medium"]
            priority = { backend-medium = 3 }
            run = "m3 --cwd {worktree} --prompt-file {prompt_file}"
            models = { default = "m3-mod" }
        """).lstrip())
        env = clean_env(self.conf, reg)
        wt = make_repo(self.tmp, env)
        tsv = "\n".join([
            "u1\tbuild dashboard screen\tsrc/ui/dash.tsx",
            "u2\ttweak button padding and color\tsrc/ui/btn.css",
            "a1\tadd webhook handler\tsrc/a.py",
            "a2\tadd report exporter\tsrc/b.py",
            "a3\tadd job queue status\tsrc/c.py",
            "a4\tadd metrics summary endpoint\tsrc/d.py",
        ]) + "\n"
        _, rows = run_route(wt, env, tsv)
        self.assertEqual((rows[0]["owner"], rows[0]["model"]), ("UIBot", "ui-large"))
        self.assertEqual((rows[1]["owner"], rows[1]["model"]), ("UIBot", "ui-tiny"))
        self.assertEqual([r["owner"] for r in rows[2:]], ["M1", "M2", "M3", "M1"])
        self.assertIn("alternate M1/M2/M3", rows[2]["why"])


if __name__ == "__main__":
    unittest.main()
