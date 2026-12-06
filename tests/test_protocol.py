import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "ork-protocol"


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.env = dict(
            os.environ,
            ORK_CONF=str(self.temp),
            ORK_INSTRUMENTS=str(self.temp / "instruments.toml"),
            ORK_IDLE="0",
        )

    def run_protocol(self, *args, check=True):
        return subprocess.run(
            [str(CLI), *args], cwd=self.temp, env=self.env, capture_output=True, check=check
        )

    def test_claude_code_matches_skill_byte_for_byte(self):
        result = self.run_protocol("render", "--host", "claude-code")
        self.assertEqual(result.stdout, (ROOT / "skill" / "SKILL.md").read_bytes())

    def test_codex_and_gemini_protocol(self):
        for host in ("codex", "gemini"):
            with self.subTest(host=host):
                content = self.run_protocol("render", "--host", host).stdout.decode("utf-8")
                self.assertTrue(content.startswith("# Orkestra — conductor protocol\n"))
                self.assertNotRegex(content, r"(?i)agent tool|askuserquestion|sub[- ]?agents?|ork-builder|ork-scout")
                self.assertIn("ork-registry", content)
                self.assertIn("ork-run <instrument> run <worktree> <brief> <out.md>", content)
                self.assertIn('"risky" strength', content)
                self.assertIn('"recon" strength', content)
                self.assertIn("plain chat", content)
                hard_rules = content.split("\n## Hard rules\n", 1)[1].split("\n## ", 1)[0]
                self.assertEqual(re.findall(r"^(\d+)\. ", hard_rules, re.MULTILINE),
                                 [str(number) for number in range(1, 11)])

    def test_provider_and_model_names_only_in_example_note(self):
        banned = re.compile(
            r"(?i)\b(deepseek|deploy|openrouter|agy|gpt-6|astra|deepseek-v4|gemini-pro)\b"
        )
        for host in ("claude-code", "codex", "gemini"):
            with self.subTest(host=host):
                content = self.run_protocol("render", "--host", host).stdout.decode("utf-8")
                note = re.search(r"^#+\s*Example setups\b", content, re.MULTILINE)
                self.assertIsNotNone(note, "missing 'Example setups' note")
                self.assertNotRegex(content[: note.start()], banned)
                for instruction in ("ork-ds run", "ork-ui run", "ork-or gen", "ork-codex run"):
                    self.assertNotIn(instruction, content)

    def test_unknown_host_exits_one(self):
        result = self.run_protocol("render", "--host", "unknown", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"unknown host", result.stderr)

    def test_hosts_lists_target_filenames(self):
        result = self.run_protocol("hosts")
        self.assertEqual(result.stdout.splitlines(), [
            b"claude-code\tSKILL.md", b"codex\tAGENTS.md", b"gemini\tGEMINI.md",
        ])

    def test_custom_source_and_output_preserve_shared_bytes(self):
        source = self.temp / "source.md"
        out = self.temp / "output.md"
        source.write_bytes(
            b"Shared\r\n"
            b"<!-- host:claude-code -->\r\nClaude\r\n<!-- /host -->\r\n"
            b"<!-- host:codex, gemini -->\r\nBoth\r\n<!-- /host -->\r\n"
            b"Before<!-- host:codex --> Codex<!-- /host --> after"
        )

        result = self.run_protocol("render", "--host", "codex", "--src", source, "--out", out)

        self.assertEqual(result.stdout, b"")
        self.assertEqual(out.read_bytes(), b"Shared\r\nBoth\r\nBefore Codex after")
        result = self.run_protocol("render", "--host", "gemini", "--src", source)
        self.assertEqual(result.stdout, b"Shared\r\nBoth\r\nBefore after")
