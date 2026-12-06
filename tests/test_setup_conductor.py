"""Tests for bin/_ork_setup_conductor.py: install/uninstall/status for every host."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

KIT = Path(__file__).resolve().parents[1]
BIN = KIT / "bin"
sys.path.insert(0, str(BIN))

import _ork_setup_conductor as conductor  # noqa: E402


BEGIN = b"<!-- orkestra:begin -->"
END = b"<!-- orkestra:end -->"


def load_toml(path):
    try:
        import tomllib as toml
    except ImportError:
        vendor = str(BIN / "_vendor")
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        import tomli as toml
    return toml.loads(Path(path).read_text(encoding="utf-8"))


def parse_frontmatter(raw):
    text = raw.decode("utf-8")
    if not text.startswith("---\n"):
        raise AssertionError("missing YAML frontmatter")
    header, body = text[4:].split("\n---\n", 1)
    fields = {}
    for line in header.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields, body.lstrip("\n")


class ConductorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "ORK_HOME": str(self.root / "ork-home"),
            "ORK_CONF": str(self.root / "conf"),
            "ORK_SECRET_BACKENDS": "file",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("CODEX_HOME", None)

    def path(self, *parts):
        return self.home.joinpath(*parts)

    def backups(self, path):
        return sorted(path.parent.glob(path.name + ".bak-*"))

    def codex_skill(self):
        return self.path(".agents", "skills", "orkestra", "SKILL.md")

    def installed_block(self, host):
        target = {"codex": self.path(".codex", "AGENTS.md"),
                  "gemini": self.path(".gemini", "GEMINI.md")}[host]
        raw = target.read_bytes()
        begin = raw.index(BEGIN)
        end = raw.index(END) + len(END)
        return raw[begin:end]

    # -- install ---------------------------------------------------------

    def test_install_claude_code(self):
        lines = conductor.install("claude-code", home=self.home)
        self.assertTrue(lines, "install returned no lines")

        skill = self.path(".claude", "skills", "orkestra", "SKILL.md")
        self.assertTrue(skill.is_file())
        self.assertIn(b"# Orkestra", skill.read_bytes())
        for source in sorted((KIT / "agents").glob("*.md")):
            copied = self.path(".claude", "agents", source.name)
            self.assertEqual(copied.read_bytes(), source.read_bytes())

    def test_codex_installs_skill_with_frontmatter(self):
        lines = conductor.install("codex", home=self.home)
        self.assertTrue(lines, "install returned no lines")

        skill = self.codex_skill()
        self.assertTrue(skill.is_file())
        fields, body = parse_frontmatter(skill.read_bytes())
        self.assertEqual(fields["name"], "orkestra")
        self.assertTrue(fields["description"])
        self.assertNotIn("\n", fields["description"])
        self.assertTrue(body.startswith("# Orkestra"))

        source_fields, _ = parse_frontmatter((KIT / "skill" / "SKILL.md").read_bytes())
        self.assertEqual(fields["description"], source_fields["description"])

    def test_codex_default_writes_no_agents_md(self):
        conductor.install("codex", home=self.home)
        self.assertFalse(self.path(".codex", "AGENTS.md").exists())

    def test_codex_agents_md_opt_in(self):
        conductor.install("codex", home=self.home, agents_md=True)

        self.assertTrue(self.codex_skill().is_file())
        raw = self.path(".codex", "AGENTS.md").read_bytes()
        self.assertIn(BEGIN, raw)
        self.assertIn(END, raw)
        self.assertIn(b"# Orkestra", raw)

    def test_codex_home_honored(self):
        custom = self.root / "codex-home"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(custom)}):
            conductor.install("codex", home=self.home, agents_md=True)
            self.assertEqual(conductor.status(home=self.home)["codex"], "installed")

        # Codex 0.169 loads user skills from $HOME/.agents/skills, not CODEX_HOME.
        self.assertTrue(self.codex_skill().is_file())
        self.assertTrue((custom / "AGENTS.md").is_file())
        self.assertFalse((custom / "skills").exists())
        self.assertFalse(self.path(".codex").exists())

        with mock.patch.dict(os.environ, {"CODEX_HOME": str(custom)}):
            conductor.uninstall("codex", home=self.home)
        self.assertFalse(self.path(".agents", "skills", "orkestra").exists())
        self.assertFalse((custom / "AGENTS.md").exists())

    def test_gemini_installs_block_and_command(self):
        lines = conductor.install("gemini", home=self.home)
        self.assertTrue(lines, "install returned no lines")

        raw = self.path(".gemini", "GEMINI.md").read_bytes()
        self.assertIn(BEGIN, raw)
        self.assertIn(END, raw)
        self.assertIn(b"# Orkestra", raw)
        self.assertTrue(self.path(".gemini", "commands", "orkestra.toml").is_file())

    def test_gemini_command_toml(self):
        conductor.install("gemini", home=self.home)
        command = self.path(".gemini", "commands", "orkestra.toml")
        data = load_toml(command)
        self.assertEqual(
            data["description"],
            "Orkestra conductor: plan, route and review a coding task across your AI instruments",
        )
        self.assertIn("{{args}}", data["prompt"])
        self.assertIn("GEMINI.md", data["prompt"])
        for subcommand in ("init", "doctor", "status", "clean", "ship"):
            self.assertIn(subcommand, data["prompt"])

    def test_second_install_is_idempotent(self):
        hosts = ("claude-code", "codex", "gemini")
        for host in hosts:
            conductor.install(host, home=self.home, agents_md=(host == "codex"))

        watched = [
            self.path(".claude", "skills", "orkestra", "SKILL.md"),
            self.codex_skill(),
            self.path(".codex", "AGENTS.md"),
            self.path(".gemini", "GEMINI.md"),
            self.path(".gemini", "commands", "orkestra.toml"),
        ]
        before = [len(self.backups(p)) for p in watched]
        data = [p.read_bytes() for p in watched]

        lines = []
        for host in hosts:
            lines.extend(conductor.install(host, home=self.home, agents_md=(host == "codex")))

        self.assertEqual([len(self.backups(p)) for p in watched], before)
        self.assertEqual([p.read_bytes() for p in watched], data)
        self.assertTrue(any("unchanged" in line for line in lines), lines)

    def test_existing_different_skill_gets_backup(self):
        for host, skill in (
            ("claude-code", self.path(".claude", "skills", "orkestra", "SKILL.md")),
            ("codex", self.codex_skill()),
        ):
            with self.subTest(host=host):
                skill.parent.mkdir(parents=True, exist_ok=True)
                skill.write_bytes(b"user's old skill\n")

                conductor.install(host, home=self.home)

                backups = self.backups(skill)
                self.assertEqual(len(backups), 1, backups)
                self.assertEqual(backups[0].read_bytes(), b"user's old skill\n")
                self.assertNotEqual(skill.read_bytes(), b"user's old skill\n")

    def test_existing_different_gemini_command_gets_backup(self):
        command = self.path(".gemini", "commands", "orkestra.toml")
        command.parent.mkdir(parents=True)
        command.write_text('description = "mine"\n')

        conductor.install("gemini", home=self.home)

        backups = self.backups(command)
        self.assertEqual(len(backups), 1, backups)
        self.assertEqual(backups[0].read_text(), 'description = "mine"\n')
        self.assertIn("{{args}}", load_toml(command)["prompt"])

    def test_text_outside_block_is_byte_identical(self):
        target = self.path(".codex", "AGENTS.md")
        target.parent.mkdir(parents=True)
        before = b"# User notes\r\nkeep this\r\n"
        after = b"\r\nuser tail without final newline"
        old_block = BEGIN + b"\nSTALE\n" + END
        target.write_bytes(before + old_block + after)

        conductor.install("codex", home=self.home, agents_md=True)

        raw = target.read_bytes()
        self.assertTrue(raw.startswith(before))
        self.assertTrue(raw.endswith(after))
        self.assertNotIn(b"STALE", raw)
        self.assertIn(BEGIN, raw)

    def test_dry_run_writes_nothing(self):
        for host in ("claude-code", "codex", "gemini"):
            lines = conductor.install(host, home=self.home, dry_run=True, agents_md=True)
            self.assertTrue(lines)
        self.assertFalse(self.path(".claude").exists())
        self.assertFalse(self.path(".agents").exists())
        self.assertFalse(self.path(".codex").exists())
        self.assertFalse(self.path(".gemini").exists())

    def test_unbalanced_markers_refused(self):
        target = self.path(".gemini", "GEMINI.md")
        target.parent.mkdir(parents=True)
        original = b"before\n" + BEGIN + b"\nno end marker\n"
        target.write_bytes(original)

        with self.assertRaises(ValueError):
            conductor.install("gemini", home=self.home)

        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.backups(target), [])

    def test_duplicate_markers_refused(self):
        target = self.path(".codex", "AGENTS.md")
        target.parent.mkdir(parents=True)
        original = BEGIN + b"\none\n" + END + BEGIN + b"\ntwo\n" + END
        target.write_bytes(original)

        with self.assertRaises(ValueError):
            conductor.install("codex", home=self.home, agents_md=True)

        self.assertEqual(target.read_bytes(), original)

    def test_unknown_host_rejected(self):
        with self.assertRaises(ValueError):
            conductor.install("vim", home=self.home)

    # -- uninstall -------------------------------------------------------

    def test_uninstall_claude_code_removes_only_our_files(self):
        conductor.install("claude-code", home=self.home)
        other = self.path(".claude", "agents", "someone-else.md")
        other.write_bytes(b"keep me\n")

        conductor.uninstall("claude-code", home=self.home)

        self.assertFalse(self.path(".claude", "skills", "orkestra", "SKILL.md").exists())
        for source in (KIT / "agents").glob("*.md"):
            self.assertFalse(self.path(".claude", "agents", source.name).exists())
        self.assertEqual(other.read_bytes(), b"keep me\n")

    def test_uninstall_codex_removes_skill_dir_only(self):
        conductor.install("codex", home=self.home, agents_md=True)
        other_skill = self.path(".agents", "skills", "other", "SKILL.md")
        other_skill.parent.mkdir(parents=True)
        other_skill.write_bytes(b"keep\n")

        conductor.uninstall("codex", home=self.home)

        self.assertFalse(self.codex_skill().exists())
        self.assertFalse(self.path(".agents", "skills", "orkestra").exists())
        self.assertEqual(other_skill.read_bytes(), b"keep\n")
        self.assertFalse(self.path(".codex", "AGENTS.md").exists())

    def test_uninstall_codex_keeps_user_agents_md_text(self):
        target = self.path(".codex", "AGENTS.md")
        target.parent.mkdir(parents=True)
        target.write_bytes(b"BEFORE\n")
        conductor.install("codex", home=self.home, agents_md=True)

        conductor.uninstall("codex", home=self.home)

        self.assertEqual(target.read_bytes(), b"BEFORE\n")

    def test_uninstall_gemini_removes_command_and_block_only(self):
        conductor.install("gemini", home=self.home)
        other = self.path(".gemini", "commands", "other.toml")
        other.write_text('description = "keep"\n')

        conductor.uninstall("gemini", home=self.home)

        self.assertFalse(self.path(".gemini", "commands", "orkestra.toml").exists())
        self.assertFalse(self.path(".gemini", "GEMINI.md").exists())
        self.assertEqual(other.read_text(), 'description = "keep"\n')

    def test_uninstall_missing_file_is_noop(self):
        lines = conductor.uninstall("gemini", home=self.home)
        self.assertEqual(len(lines), 1)
        self.assertIn("absent", lines[0])

    def test_uninstall_refuses_broken_markers(self):
        target = self.path(".gemini", "GEMINI.md")
        target.parent.mkdir(parents=True)
        original = BEGIN + b"\nmissing end\n"
        target.write_bytes(original)
        with self.assertRaises(ValueError):
            conductor.uninstall("gemini", home=self.home)
        self.assertEqual(target.read_bytes(), original)

    # -- status ----------------------------------------------------------

    def test_status_values(self):
        self.assertEqual(
            conductor.status(home=self.home),
            {"claude-code": "absent", "codex": "absent", "gemini": "absent"},
        )

        for host in ("claude-code", "codex", "gemini"):
            conductor.install(host, home=self.home)
        self.assertEqual(
            conductor.status(home=self.home),
            {"claude-code": "installed", "codex": "installed", "gemini": "installed"},
        )

        skill = self.path(".claude", "skills", "orkestra", "SKILL.md")
        skill.write_bytes(skill.read_bytes() + b"user edit\n")
        self.codex_skill().write_bytes(self.codex_skill().read_bytes() + b"user edit\n")
        command = self.path(".gemini", "commands", "orkestra.toml")
        command.write_bytes(command.read_bytes() + b"# user edit\n")

        status = conductor.status(home=self.home)
        self.assertEqual(status["claude-code"], "modified")
        self.assertEqual(status["codex"], "modified")
        self.assertEqual(status["gemini"], "modified")

    def test_status_codex_agents_md_opt_in(self):
        conductor.install("codex", home=self.home, agents_md=True)
        self.assertEqual(conductor.status(home=self.home)["codex"], "installed")

        target = self.path(".codex", "AGENTS.md")
        target.write_bytes(target.read_bytes().replace(b"conductor protocol", b"changed", 1))
        self.assertEqual(conductor.status(home=self.home)["codex"], "modified")

    def test_status_after_uninstall_is_absent(self):
        for host in ("claude-code", "codex", "gemini"):
            conductor.install(host, home=self.home, agents_md=(host == "codex"))
            conductor.uninstall(host, home=self.home)
        self.assertEqual(
            conductor.status(home=self.home),
            {"claude-code": "absent", "codex": "absent", "gemini": "absent"},
        )


if __name__ == "__main__":
    unittest.main()
