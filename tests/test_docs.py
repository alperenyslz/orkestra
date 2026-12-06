"""Check CLI references and relative links in repository Markdown."""
from collections import defaultdict
from pathlib import Path
import re
import subprocess
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
COMMAND = re.compile(r"(?<![\w/.-])(?:\./bin/|bin/)?(ork-[a-z0-9]+(?:-[a-z0-9]+)*)(?![\w-]|\.\w)")
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?![\w-])")
# Quoted Markdown examples, shell pipes/operators, and prose delimiters end an invocation.
COMMAND_END = re.compile(r"`|\s(?:&&|\|\||\|\s)|[;,]|[—–]|:\s")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
DESTINATION = r"<([^>\n]+)>|((?:\\.|[^\s()]|\([^()\n]*\))+)"
INLINE_LINK = re.compile(r"(?<!\\)\]\(\s*(?:" + DESTINATION + r")")
REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:" + DESTINATION + r")")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$")
SHELL_FENCES = {"", "bash", "console", "sh", "shell", "zsh"}


def markdown_files():
    # Include new docs before staging them. Ignore generated run artifacts and local dependencies.
    entries = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    )
    return sorted({
        path for name in entries.decode().split("\0") if name
        if (path := ROOT / name).suffix.lower() == ".md" and path.is_file()
    })


def markdown_lines(content):
    """Yield numbered lines with their fenced code language, or None for prose."""
    fence = language = None
    for number, line in enumerate(content.splitlines(), 1):
        marker = FENCE.match(line)
        if marker and fence is None:
            fence = marker[1]
            language = marker[2].strip().split(maxsplit=1)[0] if marker[2].strip() else ""
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = language = None
        else:
            yield number, line, language


def command_references(line):
    matches = list(COMMAND.finditer(line))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
        arguments = COMMAND_END.split(line[match.end():end], maxsplit=1)[0]
        yield match[1], FLAG.findall(arguments)


def command_lines(lines):
    """Join shell continuations so flags stay with their command."""
    pending = ""
    for number, line, language in lines:
        if not pending:
            first_number = number
        if language in SHELL_FENCES and line.endswith("\\"):
            pending += line[:-1] + " "
        else:
            yield first_number, pending + line, language
            pending = ""
    if pending:
        yield first_number, pending, language


def relative_links(line):
    # Markdown in an inline code example is literal text.
    line = INLINE_CODE.sub("", line)
    for pattern in (INLINE_LINK, REFERENCE):
        for match in pattern.finditer(line):
            destination = match[1] or match[2]
            parts = urlsplit(destination.replace(r"\(", "(").replace(r"\)", ")"))
            if not (parts.scheme or parts.netloc or destination.startswith("/")):
                yield destination, unquote(parts.path), unquote(parts.fragment)


def heading_ids(path):
    counts = defaultdict(int)
    for _, line, language in markdown_lines(path.read_text(encoding="utf-8")):
        match = HEADING.match(line) if language is None else None
        if match:
            title = re.sub(r"[^\w -]", "", match[1].lower()).replace(" ", "-")
            count = counts[title]
            counts[title] += 1
            yield title if count == 0 else f"{title}-{count}"


class DocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = {
            path: list(markdown_lines(path.read_text(encoding="utf-8")))
            for path in markdown_files()
        }

    def test_commands_and_flags(self):
        sources = {}
        # These labels refer to the Agent tool's Markdown definitions, not shell commands.
        agent_names = {path.stem for path in (ROOT / "agents").glob("ork-*.md")}
        for path, lines in self.docs.items():
            for number, line, language in command_lines(lines):
                for command, flags in command_references(line):
                    if command in agent_names and not flags and language is None:
                        continue
                    with self.subTest(file=path.relative_to(ROOT), line=number, command=command):
                        script = ROOT / "bin" / command
                        self.assertTrue(script.is_file(), f"Missing command: bin/{command}")
                        if command not in sources:
                            sources[command] = set(FLAG.findall(script.read_text(encoding="utf-8")))
                        for flag in flags:
                            self.assertIn(flag, sources[command], f"{flag} is absent from bin/{command}")

    def test_relative_links(self):
        for path, lines in self.docs.items():
            for number, line, language in lines:
                if language is not None:
                    continue
                for destination, relative_path, fragment in relative_links(line):
                    with self.subTest(file=path.relative_to(ROOT), line=number, link=destination):
                        target = path.parent / relative_path if relative_path else path
                        self.assertTrue(target.exists(), f"Missing link target: {destination}")
                        if fragment and target.suffix.lower() == ".md" and target.is_file():
                            self.assertIn(fragment, set(heading_ids(target)), f"Missing heading: {destination}")
