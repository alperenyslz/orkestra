"""Regression tests for the fix1 review findings (policy, proxy reuse/lock, budget, dispatch, review cleanup).

No network: `claude`, `litellm` and `env` are fakes on PATH; keys are fake values. ORK_CONF / ORK_INSTRUMENTS
point into a temp dir so the user's real config is never read or written.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
sys.path.insert(0, BIN)
import _ork_registry  # noqa: E402

DS = os.path.join(BIN, "ork-ds")
RUN = os.path.join(BIN, "ork-run")
ROUTE = os.path.join(BIN, "ork-route")
USAGE = os.path.join(BIN, "ork-usage")
PROTO = os.path.join(BIN, "ork-protocol")
EXAMPLE = os.path.join(KIT, "examples", "instruments.example.toml")
KEY = "FAKE-fix1-secret-9876543210"
BRIEF = "# t\n\n## Acceptance check\n```\ntrue\n```\n"

FAKE_CLAUDE = """#!/usr/bin/env bash
{
  echo "ARGV $*"
  echo "MODEL=${ANTHROPIC_MODEL:-} BASE=${ANTHROPIC_BASE_URL:-} APIKEY=${ANTHROPIC_API_KEY:-} TOKEN=${ANTHROPIC_AUTH_TOKEN:-}"
} >> "$FAKE_LOG"
cat >/dev/null
echo '{"result":"done","usage":{"input_tokens":1,"output_tokens":1},"is_error":false}'
"""

FAKE_ENV = """#!/usr/bin/env bash
printf 'ENVARGV %s\\n' "$*" >> "$FAKE_LOG"
exec /usr/bin/env "$@"
"""

# serves 200 on any path; logs api_base from --config and the master key it was given
FAKE_LITELLM = """#!/usr/bin/env python3
import http.server, os, re, sys, threading, time
a = sys.argv
cfg = a[a.index("--config") + 1]
port = int(a[a.index("--port") + 1])
base = re.search(r"api_base: (\\S+)", open(cfg).read()).group(1)
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write("LITELLM base=%s master=%s argv=%s\\n" % (base, os.environ.get("LITELLM_MASTER_KEY"), " ".join(a)))
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *x): pass
srv = http.server.HTTPServer(("127.0.0.1", port), H)
threading.Timer(90, lambda: os._exit(0)).start()
srv.serve_forever()
"""


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def private_bin(root, name="bin"):
    """A writable copy of the kit's bin/ so a test can replace bin/ork-or.

    ork-run only treats a builtin as ork-or when `[ "$cmd" -ef "$BIN/ork-or" ]`, so a fake ork-or
    has to live at the same bin/ directory as the ork-run that dispatches it.
    """
    dst = os.path.join(root, name)
    shutil.copytree(BIN, dst)
    return dst


POLICY_TOML = """autonomy = "auto-local"
third_party_code = "on"
max_parallel_writers = 8
[budget]
paid_usd_per_run = 1.50
paid_usd_per_day = 5.00
expensive_calls_per_run = 100
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-fix1-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self.policy = os.path.join(self.tmp, "policy.toml")
        with open(self.policy, "w") as fh:
            fh.write(POLICY_TOML)
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.fakebin)
        self.log = os.path.join(self.tmp, "fake.log")
        open(self.log, "w").close()
        self.reg = os.path.join(self.tmp, "instruments.toml")
        self.gitenv = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gc"),
                           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid",
                           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid")
        self.addCleanup(self.kill_proxies)

    def kill_proxies(self):
        for pid in self.find_files("proxy.pid"):
            try:
                os.kill(int(open(pid).read().strip()), 9)
            except (OSError, ValueError):
                pass

    def find_files(self, name):
        out = []
        for root, _d, files in os.walk(self.conf):
            if name in files:
                out.append(os.path.join(root, name))
        return out

    def fake(self, name, body):
        p = os.path.join(self.fakebin, name)
        with open(p, "w") as fh:
            fh.write(body)
        os.chmod(p, 0o755)

    def write_reg(self, text):
        with open(self.reg, "w") as fh:
            fh.write('[conductor]\nhost = "claude-code"\n\n' + textwrap.dedent(text))

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ORK_", "ORKTEST_")) and k not in ("DEEPSEEK_API_KEY", "DEPLOY_API_KEY")}
        env.update(ORK_CONF=self.conf, ORK_POLICY=self.policy, ORK_INSTRUMENTS=self.reg, ORK_IDLE="0", ORK_DIGEST="0", ORK_HOLDOUT="0",
                   HOME=self.tmp, FAKE_LOG=self.log, PATH=self.fakebin + os.pathsep + env.get("PATH", ""),
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gc"),
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.invalid")
        env.update(extra)
        return env

    def sh(self, args, **extra):
        return subprocess.run(args, env=self.env(**extra), cwd=self.tmp, capture_output=True, text=True)

    def git(self, wt, *args):
        p = subprocess.run(["git", "-C", wt] + list(args), env=self.gitenv, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def repo(self, deepseek_off=False, name="repo"):
        root = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(root, ".orkestra"))
        with open(os.path.join(root, ".orkestra", "config.md"), "w") as fh:
            fh.write("deepseek: off\n" if deepseek_off else "deepseek: on\n")
        with open(os.path.join(root, "README.md"), "w") as fh:
            fh.write("base\n")
        with open(os.path.join(root, ".gitignore"), "w") as fh:
            fh.write(".orkestra/runs/\n")
        self.git_init(root)
        rd = os.path.join(root, ".orkestra", "runs", "r1")
        os.makedirs(rd)
        brief = os.path.join(rd, "t.brief.md")
        with open(brief, "w") as fh:
            fh.write(BRIEF)
        return root, brief

    def git_init(self, root):
        subprocess.check_call(["git", "init", "-q", "-b", "main", root], env=self.gitenv)
        self.git(root, "add", "-A")
        self.git(root, "commit", "-qm", "base")

    def log_text(self):
        with open(self.log) as fh:
            return fh.read()


# ---------------------------------------------------------------------------------------------------------
class PolicyTest(Base):
    CLI = """
        [instrument.tp]
        kind = "cli"
        roles = ["code", "review"]
        third_party = true
        run = "echo ran > {worktree}/ran.txt"
        review = "echo ran > {worktree}/ran.txt"
    """

    def test_cli_third_party_refused_when_deepseek_off(self):
        self.write_reg(self.CLI)
        root, brief = self.repo(deepseek_off=True)
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        p = self.sh(["bash", RUN, "tp", "run", root, brief, out])
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertTrue(p.stderr.lstrip().startswith("REROUTE policy:") or "\nREROUTE policy:" in p.stderr, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(root, "ran.txt")))
        p = self.sh(["bash", RUN, "tp", "review", root, "main", out])
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(root, "ran.txt")))

    def test_cli_third_party_allowed_when_deepseek_on(self):
        self.write_reg(self.CLI)
        root, brief = self.repo()
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        p = self.sh(["bash", RUN, "tp", "run", root, brief, out])
        self.assertTrue(os.path.exists(os.path.join(root, "ran.txt")), p.stderr)

    def test_route_never_picks_third_party_when_deepseek_off(self):
        self.write_reg(self.CLI.replace('roles = ["code", "review"]',
                                        'roles = ["code", "review", "text"]\n        strengths = ["backend-medium", "backend-simple", "text", "risky"]'))
        root, _ = self.repo(deepseek_off=True)
        for text, files in (("implement feature", "src/main.py"), ("fix auth", "src/auth.py"),
                            ("write docs summary", "")):
            args = [sys.executable, ROUTE, "--repo", root, text]
            if files:
                args += ["--files", files]
            p = self.sh(args)
            self.assertEqual(p.returncode, 0, p.stderr)
            rows = json.loads(p.stdout.split("ORK_ROUTE ", 1)[1])
            for r in rows:
                self.assertNotEqual(r["owner"], "tp", (text, rows))

    def test_ds_policy_message_prefix(self):
        self.write_reg("""
            [instrument.zed]
            kind = "anthropic-api"
            roles = ["code"]
            base_url = "https://api.zed.example/anthropic"
            secret = "ORKTEST_ZED_KEY"
            third_party = true
            models = { default = "zed-1" }
        """)
        root, brief = self.repo(deepseek_off=True)
        p = self.sh(["bash", DS, "run", root, brief, os.path.join(self.tmp, "o.md")],
                    ORK_DS_INSTRUMENT="zed", ORKTEST_ZED_KEY=KEY)
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertIn("\nREROUTE policy:", "\n" + p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)


# ---------------------------------------------------------------------------------------------------------
class ProxyTest(Base):
    def setUp(self):
        super().setUp()
        self.fake("claude", FAKE_CLAUDE)
        self.fake("litellm", FAKE_LITELLM)
        self.port = free_port()
        self.write_oai("https://hosted.example/v1")

    def write_oai(self, base, model="oai-model", extra=""):
        self.write_reg("""
            [instrument.oai]
            kind = "openai-api"
            roles = ["code", "review"]
            base_url = "%s"
            secret = "ORKTEST_OAI_KEY"
            proxy_port = %d
            models = { default = "%s"%s }
        """ % (base, self.port, model, extra))

    def ds_run(self, root, brief, n, **extra):
        e = dict(ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=KEY)
        e.update(extra)
        return self.sh(["bash", DS, "run", root, brief, os.path.join(self.tmp, "o%s.md" % n)], **e)

    def test_proxy_restarts_when_base_url_changes(self):
        root, brief = self.repo()
        p = self.ds_run(root, brief, 1)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.write_oai("http://127.0.0.1:9/v1")
        p = self.ds_run(root, brief, 2)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        starts = [l for l in self.log_text().splitlines() if l.startswith("LITELLM")]
        self.assertEqual(len(starts), 2, starts)
        self.assertIn("base=https://hosted.example/v1", starts[0])
        self.assertIn("base=http://127.0.0.1:9/v1", starts[1])

    def test_proxy_restarts_when_credential_changes_and_reuses_otherwise(self):
        root, brief = self.repo()
        self.ds_run(root, brief, 1)
        self.ds_run(root, brief, 2)
        self.assertEqual(self.log_text().count("LITELLM"), 1, "same config must reuse the proxy")
        self.ds_run(root, brief, 3, ORKTEST_OAI_KEY=KEY + "-rotated")
        self.assertEqual(self.log_text().count("LITELLM"), 2)

    def test_concurrent_starts_keep_one_master_key(self):
        root, brief = self.repo()
        env = self.env(ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=KEY)
        procs = [subprocess.Popen(["bash", DS, "run", root, brief, os.path.join(self.tmp, "c%d.md" % i)],
                                  env=env, cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  universal_newlines=True) for i in range(3)]
        for pr in procs:
            out, err = pr.communicate(timeout=120)
            self.assertEqual(pr.returncode, 0, out + err)
        lines = [l for l in self.log_text().splitlines() if l.startswith("LITELLM")]
        self.assertEqual(len(lines), 1, lines)
        mk = self.find_files("master.key")
        self.assertEqual(len(mk), 1)
        self.assertIn("master=" + open(mk[0]).read(), lines[0])
        tokens = [l.split("TOKEN=", 1)[1] for l in self.log_text().splitlines() if "TOKEN=" in l]
        self.assertEqual(len(tokens), 3)
        self.assertEqual(set(tokens), {open(mk[0]).read()})

    def test_no_key_in_argv_logs_or_config(self):
        root, brief = self.repo()
        p = self.ds_run(root, brief, 1)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)
        for line in self.log_text().splitlines():
            if line.startswith(("LITELLM", "ARGV")):
                self.assertNotIn(KEY, line)
        for name in ("config.yaml", "proxy.log", "proxy.fingerprint"):
            for f in self.find_files(name):
                self.assertNotIn(KEY, open(f).read())

    def test_review_expensive_guard(self):
        self.write_oai("https://hosted.example/v1", "pro", ', expensive = ["pro"]')
        root, _ = self.repo()
        out = os.path.join(self.tmp, "rv.md")
        p = self.sh(["bash", DS, "review", root, "main", out, "--dry-run"],
                    ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=KEY)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        p = self.sh(["bash", DS, "review", root, "main", out, "--dry-run"],
                    ORK_DS_INSTRUMENT="oai", ORKTEST_OAI_KEY=KEY, ORK_DS_JUSTIFY="because")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_run_model_and_justify_translate(self):
        self.write_oai("https://hosted.example/v1", "small", ', expensive = ["large"]')
        root, brief = self.repo()
        run = lambda n, **e: subprocess.run(
            ["bash", RUN, "oai", "run", root, brief, os.path.join(self.tmp, "r%d.md" % n)],
            env=self.env(ORKTEST_OAI_KEY=KEY, **e), cwd=self.tmp, capture_output=True, text=True)
        p = run(1, ORK_RUN_MODEL="large")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        p = run(2, ORK_RUN_MODEL="large", ORK_RUN_JUSTIFY="needed")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("MODEL=ork-oai", self.log_text())
        starts = self.log_text()
        self.assertIn("openai/large" if False else "LITELLM", starts)
        cfgs = self.find_files("config.yaml")
        self.assertIn("openai/large", open(cfgs[0]).read())


class BuiltinKeyArgvTest(Base):
    def test_builtin_deepseek_key_not_in_argv(self):
        self.fake("claude", FAKE_CLAUDE)
        self.fake("env", FAKE_ENV)
        self.write_reg("[instrument.other]\nkind = \"cli\"\nrun = \"true\"\n")
        root, brief = self.repo()
        p = self.sh(["bash", DS, "run", root, brief, os.path.join(self.tmp, "o.md")],
                    DEEPSEEK_API_KEY=KEY, ORK_DS_PROVIDER="deepseek", ORK_DS_BUDGET_RUN="100", ORK_DS_BUDGET_DAY="100")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        text = self.log_text()
        self.assertIn("ENVARGV", text)
        self.assertNotIn(KEY, "\n".join(l for l in text.splitlines() if l.startswith(("ENVARGV", "ARGV"))))
        self.assertIn("APIKEY=" + KEY, text, "claude must still get the key via its environment")
        self.assertNotIn(KEY, p.stdout + p.stderr)


class BudgetTest(Base):
    def usage(self, rows, *args, **extra):
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return self.sh([sys.executable, USAGE] + list(args), **extra)

    ROW = {"ts": "2026-01-01T00:00:00Z", "tool": "acme", "model": "acme/paid-model", "run": "r1",
           "prompt_tokens": 10**9, "completion_tokens": 0, "status": "ok"}
    REG = """
        [instrument.acme]
        kind = "openai-api"
        base_url = "https://acme.example/v1"
        secret = "ACME_KEY"
        models = { default = "paid-model" }%s
    """

    def test_registry_provider_with_price_counts(self):
        self.write_reg(self.REG % '\nprice = { input = 2.0, output = 4.0 }')
        p = self.usage([self.ROW], "--spent", "--run", "r1")
        self.assertEqual(p.stdout.strip(), "2000.0000", p.stderr)

    def test_registry_provider_without_price_is_conservative_not_free(self):
        self.write_reg(self.REG % "")
        p = self.usage([self.ROW], "--spent", "--run", "r1")
        self.assertGreater(float(p.stdout), 1000.0)
        self.assertIn("no price", p.stderr)
        p = self.usage([self.ROW], "--spent", "--run", "r1", ORK_UNKNOWN_PRICE="1,1")
        self.assertEqual(p.stdout.strip(), "1000.0000")

    def test_free_tier_and_other_runs_cost_nothing(self):
        self.write_reg((self.REG % "").replace('base_url', 'tier = "free"\n        base_url'))
        self.assertEqual(self.usage([self.ROW], "--spent", "--run", "r1").stdout.strip(), "0.0000")
        self.write_reg(self.REG % '\nprice = { input = 2.0, output = 4.0 }')
        self.assertEqual(self.usage([self.ROW], "--spent", "--run", "other").stdout.strip(), "0.0000")

    def test_ds_budget_guard_uses_registry_spend_and_reroute_prefix(self):
        self.fake("claude", FAKE_CLAUDE)
        self.write_reg(self.REG % '\nprice = { input = 2.0, output = 4.0 }\nroles = ["code"]')
        root, brief = self.repo()
        row = dict(self.ROW, run="r1")
        with open(os.path.join(self.conf, "usage.jsonl"), "w") as fh:
            fh.write(json.dumps(dict(row, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))) + "\n")
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        p = self.sh(["bash", DS, "run", root, brief, out, "--dry-run"], ORK_DS_INSTRUMENT="acme", ACME_KEY=KEY)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("\nREROUTE budget:", "\n" + p.stderr)

    def test_price_validation(self):
        bad = {"instrument": {"a": {"kind": "builtin", "command": "x", "price": {"input": "x"}}}}
        self.assertTrue(_ork_registry.validate(bad))
        ok = {"instrument": {"a": {"kind": "builtin", "command": "x", "price": {"input": 1, "output": 2}}}}
        self.assertEqual(_ork_registry.validate(ok), [])


class ReviewTest(Base):
    def test_staged_edit_is_restored_and_not_recorded_dirty(self):
        self.write_reg("""
            [instrument.rv]
            kind = "cli"
            roles = ["review"]
            run = "true"
            review = "echo evil >> README.md && git add README.md && echo report > {out}"
        """)
        root, _ = self.repo()
        out = os.path.join(root, ".orkestra", "runs", "r1", "rv.out.md")
        p = self.sh(["bash", RUN, "rv", "review", root, "main", out])
        self.assertEqual(self.git(root, "status", "--porcelain"), "", p.stdout + p.stderr)
        with open(os.path.join(root, "README.md")) as fh:
            self.assertEqual(fh.read(), "base\n")
        self.assertIn("discarded", open(out).read())

    def test_incremental_review_renders_base_from_last_reviewed(self):
        self.write_reg("""
            [instrument.rv]
            kind = "cli"
            roles = ["review"]
            run = "true"
            review = "echo base={base} > {out}"
        """)
        root, _ = self.repo()
        out = os.path.join(root, ".orkestra", "runs", "r1", "rv.out.md")
        for name in ("a", "b"):
            with open(os.path.join(root, name + ".txt"), "w") as fh:
                fh.write(name)
            self.git(root, "add", "-A")
            self.git(root, "commit", "-qm", name)
            if name == "a":
                a_sha = self.git(root, "rev-parse", "HEAD")
                p = self.sh(["bash", RUN, "rv", "review", root, "main", out])
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(open(out).read().strip(), "base=main")
        p = self.sh(["bash", RUN, "rv", "review", root, "main", out])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(open(out).read().strip(), "base=" + a_sha)


class BuiltinDispatchTest(Base):
    def test_ork_or_gets_gen_interface(self):
        kbin = private_bin(self.tmp)
        fake = os.path.join(kbin, "ork-or")
        os.unlink(fake)
        with open(fake, "w") as fh:
            fh.write("#!/usr/bin/env bash\necho \"args=$*\" > \"$FAKE_LOG\"\n")
        os.chmod(fake, 0o755)
        self.write_reg('[instrument.ork-or]\nkind = "builtin"\ncommand = "%s"\nroles = ["text"]\n' % fake)
        root, brief = self.repo()
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        p = self.sh(["bash", os.path.join(kbin, "ork-run"), "ork-or", "run", root, brief, out],
                    ORK_RUN_MODEL="m1")
        self.assertEqual(p.returncode, 0, p.stderr)
        args = self.log_text()
        self.assertIn("gen --task generic --in %s --out %s" % (brief, out), args)
        self.assertIn("--model m1", args)
        self.assertNotIn("args=run", args)
        p = self.sh(["bash", os.path.join(kbin, "ork-run"), "ork-or", "review", root, "main", out])
        self.assertEqual(p.returncode, 4)

    def test_shipped_ork_or_accepts_the_generated_args(self):
        p = subprocess.run([sys.executable, os.path.join(BIN, "ork-or"), "gen", "--help"], capture_output=True,
                           text=True, env=self.env())
        self.assertEqual(p.returncode, 0)
        self.assertIn("--run", p.stdout)

    def test_gemini_runs_its_backend_and_has_no_agy_review(self):
        root, brief = self.repo()
        out = os.path.join(root, ".orkestra", "runs", "r1", "t.out.md")
        env = dict(ORK_INSTRUMENTS=EXAMPLE, ORK_UI_DRY_RUN="1")
        p = self.sh(["bash", RUN, "gemini", "review", root, "main", out], **env)
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertNotIn("agy review", p.stdout + p.stderr)
        self.fake("gemini", "#!/usr/bin/env bash\necho \"gemini $*\" > \"$FAKE_LOG\"\n")
        self.fake("agy", "#!/usr/bin/env bash\n[ \"$1\" = models ] && exit 1\necho agy-called > \"$FAKE_LOG.agy\"\n")
        p = self.sh(["bash", RUN, "gemini", "run", root, brief, out], ORK_INSTRUMENTS=EXAMPLE)
        self.assertFalse(os.path.exists(self.log + ".agy"), p.stdout + p.stderr)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(self.log_text().startswith("gemini "), "fake gemini must have run: " + self.log_text())


class RegistryStrengthModelsTest(unittest.TestCase):
    def test_malformed_strength_models_is_a_validation_error(self):
        for bad in (["small"], "x", {"ui": 3}, {"nope": "m"}):
            raw = {"instrument": {"a": {"kind": "builtin", "command": "x", "strength_models": bad}}}
            errs = _ork_registry.validate(raw)
            self.assertTrue(any("strength_models" in e for e in errs), (bad, errs))
        raw = {"instrument": {"a": {"kind": "builtin", "command": "x", "strength_models": {"ui-small": "m"}}}}
        self.assertEqual(_ork_registry.validate(raw), [])


class ProtocolMarkerTest(unittest.TestCase):
    def render(self, src, host="codex"):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.md")
            with open(f, "wb") as fh:
                fh.write(src)
            return subprocess.run([sys.executable, PROTO, "render", "--host", host, "--src", f],
                                  capture_output=True)

    def test_no_skill_wording_for_codex_and_gemini(self):
        for host in ("codex", "gemini"):
            out = self.render(open(os.path.join(KIT, "protocol", "CONDUCTOR.md"), "rb").read(), host).stdout.decode()
            self.assertNotIn("this skill", out)
            self.assertIn("this protocol file", out)
        out = self.render(open(os.path.join(KIT, "protocol", "CONDUCTOR.md"), "rb").read(), "claude-code").stdout.decode()
        self.assertIn("this skill", out)

    def test_nested_unclosed_and_stray_markers_fail(self):
        cases = {
            b"<!-- host:codex -->\n<!-- host:gemini -->\nx\n<!-- /host -->\n<!-- /host -->\n": b"nested",
            b"a\n<!-- host:codex -->\nx\n": b"unclosed",
            b"a\n<!-- /host -->\n": b"closing",
            b"<!-- host:bogus -->\nx\n<!-- /host -->\n": b"unknown host",
        }
        for src, msg in cases.items():
            p = self.render(src)
            self.assertEqual(p.returncode, 1, src)
            self.assertEqual(p.stdout, b"")
            self.assertIn(msg, p.stderr)


if __name__ == "__main__":
    unittest.main()
