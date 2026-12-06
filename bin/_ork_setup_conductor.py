#!/usr/bin/env python3
"""Install, uninstall and inspect the Orkestra conductor protocol for a CLI host.

Hosts:
  claude-code  $HOME/.claude/skills/orkestra/SKILL.md  (whole file, rendered by ork-protocol)
               $HOME/.claude/agents/<agent>.md         (one copy per <kit>/agents/*.md)
  codex        $HOME/.agents/skills/orkestra/SKILL.md  (skill with YAML frontmatter; default)
               $CODEX_HOME/AGENTS.md                   (marker block; opt-in with agents_md=True)
               ($CODEX_HOME defaults to $HOME/.codex)
  gemini       $HOME/.gemini/GEMINI.md                 (marker block)
               $HOME/.gemini/commands/orkestra.toml    (slash-command definition, {{args}})

The marker block is exactly the text between "<!-- orkestra:begin -->" and
"<!-- orkestra:end -->".  Installing or uninstalling it never changes bytes outside the
block; replacing an existing different file first writes "<file>.bak-<YYYYmmdd-HHMMSS>".

Ownership: every whole file we write is recorded in $ORK_CONF/installed.json (path -> sha256 of the
bytes we wrote; $ORK_CONF defaults to $HOME/.config/orkestra). uninstall() removes only files whose
current hash still matches; unrecorded or locally modified files are kept. Backups are created
exclusively with the original file's permission bits (never broader).

Python API (used by ork-setup):
  install(host, home=None, kit=None, dry_run=False, agents_md=False) -> [human line]
  uninstall(host, home=None) -> [human line]
  status(home=None) -> {host: "installed"|"absent"|"modified"}
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

HOSTS = ("claude-code", "codex", "gemini")

BEGIN = "<!-- orkestra:begin -->"
END = "<!-- orkestra:end -->"
_BEGIN = BEGIN.encode("ascii")
_END = END.encode("ascii")

KIT = Path(__file__).resolve().parents[1]
_SKILL = Path(".claude") / "skills" / "orkestra" / "SKILL.md"
_AGENTS = Path(".claude") / "agents"
_CODEX_SKILL = Path(".agents") / "skills" / "orkestra" / "SKILL.md"
_GEMINI_COMMAND = Path(".gemini") / "commands" / "orkestra.toml"

_CODEX_DESCRIPTION_FALLBACK = (
    "Multi-agent orchestra. Claude is the conductor (brain only, writes no project code) "
    "and dispatches work to Codex CLI, DeepSeek (ork-ds), Antigravity CLI (agy), "
    "Deploy.com / free OpenRouter models and Claude subagents. Run ONLY when the user "
    "types /orkestra."
)
_GEMINI_COMMAND_TEXT = '''description = "Orkestra conductor: plan, route and review a coding task across your AI instruments"
prompt = """
Act as the Orkestra conductor and follow the Orkestra conductor protocol in GEMINI.md.
Treat {{args}} as the subcommand or task: init | doctor | status | clean | ship | <task>.
Plan the work, route it to the best-value instrument with the ~/.orkestra/bin scripts,
review the results and report back to the user. Never write project code yourself.
"""
'''


def _home(home):
    return Path(home).expanduser() if home is not None else Path(os.path.expanduser("~"))


def _kit(kit):
    return Path(kit) if kit is not None else KIT


def _codex_root(home_path):
    """Codex's config root: $CODEX_HOME when set, else $HOME/.codex."""
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(override).expanduser()
    return Path(home_path) / ".codex"


def _codex_skill_path(home_path):
    """Codex 0.169 loads user skills from $HOME/.agents/skills (not CODEX_HOME)."""
    return Path(home_path) / _CODEX_SKILL


def _block_path(host, home_path):
    if host == "codex":
        return _codex_root(home_path) / "AGENTS.md"
    return Path(home_path) / ".gemini" / "GEMINI.md"


def _skill_description(kit):
    """One-line description from skill/SKILL.md's frontmatter (same meaning as the skill)."""
    path = _kit(kit) / "skill" / "SKILL.md"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return _CODEX_DESCRIPTION_FALLBACK
    if not lines or lines[0].strip() != "---":
        return _CODEX_DESCRIPTION_FALLBACK
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, separator, value = line.partition(":")
        if separator and key.strip() == "description":
            value = " ".join(value.split())
            if value:
                return value
    return _CODEX_DESCRIPTION_FALLBACK


def _codex_skill(kit):
    """Codex render with the YAML frontmatter Codex skills require."""
    header = "---\nname: orkestra\ndescription: %s\n---\n\n" % _skill_description(kit)
    return header.encode("utf-8") + _render("codex", kit)


def _gemini_command():
    return _GEMINI_COMMAND_TEXT.encode("utf-8")


def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _atomic_write(path, data, mode=None):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_backup(path, data, mode):
    """Create '<path>.bak-<stamp>' exclusively (O_EXCL) with *mode*, never broader than the original."""
    stamp = _stamp()
    suffix = 0
    while True:
        name = path.name + ".bak-" + stamp + ("-%d" % suffix if suffix else "")
        backup = path.with_name(name)
        try:
            fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode & 0o600)
        except FileExistsError:
            suffix += 1
            continue
        break
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except BaseException:
        try:
            os.unlink(str(backup))
        except OSError:
            pass
        raise
    return backup


# --- ownership manifest ------------------------------------------------------

def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _manifest_path(home_path):
    conf = os.environ.get("ORK_CONF")
    base = Path(conf).expanduser() if conf else Path(home_path) / ".config" / "orkestra"
    return base / "installed.json"


def _manifest_read(home_path):
    try:
        data = json.loads(_manifest_path(home_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    return dict(files) if isinstance(files, dict) else {}


def _manifest_write(home_path, files):
    path = _manifest_path(home_path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "files": files}, indent=2, sort_keys=True) + "\n"
    _atomic_write(path, payload.encode("utf-8"), 0o600)


def _record(home_path, path, data):
    files = _manifest_read(home_path)
    files[str(path)] = {"sha256": _sha(data)}
    _manifest_write(home_path, files)


def _forget(home_path, path):
    files = _manifest_read(home_path)
    if str(path) in files:
        del files[str(path)]
        _manifest_write(home_path, files)


def _sync_file(path, data, dry_run, home_path=None, adopt=False):
    """Make *path* hold *data*; return the action lines.  No write at all when dry_run.

    A byte-identical file we do not own (legacy install) stays unowned unless *adopt*."""
    path = Path(path)
    lines = []
    mode = None
    if path.exists():
        if not path.is_file():
            raise IsADirectoryError(str(path))
        old = path.read_bytes()
        if old == data:
            if home_path is None or _manifest_read(home_path).get(str(path)) is not None:
                return ["unchanged %s" % path]
            if not adopt:
                return ["unchanged %s (legacy file, not owned by ork-setup; "
                        "run 'ork-setup conductor <host> --adopt' to adopt it)" % path]
            if not dry_run:
                _record(home_path, path, data)
            return ["adopt %s" % path]
        mode = stat.S_IMODE(path.stat().st_mode)
        backup = path.with_name(path.name + ".bak-" + _stamp())
        lines.append("backup %s" % backup)
        if not dry_run:
            lines[-1] = "backup %s" % _write_backup(path, old, mode)
    lines.append("write %s" % path)
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, data, mode)
        if home_path is not None:
            _record(home_path, path, data)
    return lines


def _render(host, kit):
    cli = _kit(kit) / "bin" / "ork-protocol"
    if not cli.is_file():
        raise RuntimeError("missing ork-protocol: %s" % cli)
    proc = subprocess.run(
        [sys.executable, str(cli), "render", "--host", host],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError("ork-protocol render failed for %s: %s" % (host, detail))
    return proc.stdout


def _make_block(rendered):
    body = rendered
    if body and not body.endswith(b"\n"):
        body += b"\n"
    return _BEGIN + b"\n" + body + _END


def _block_bounds(raw):
    """Return (begin, end) byte offsets, None when there is no marker block.

    Raises ValueError for duplicated or unbalanced markers so callers change nothing.
    """
    begins = raw.count(_BEGIN)
    ends = raw.count(_END)
    if begins == 0 and ends == 0:
        return None
    if begins != ends:
        raise ValueError("unbalanced orkestra markers: %d begin, %d end" % (begins, ends))
    if begins > 1:
        raise ValueError("duplicate orkestra markers: %d blocks" % begins)
    start = raw.index(_BEGIN)
    end = raw.index(_END)
    if end < start:
        raise ValueError("orkestra end marker before begin marker")
    return start, end


def _with_block(raw, block):
    bounds = _block_bounds(raw)
    if bounds is None:
        separator = b"" if not raw or raw.endswith(b"\n") else b"\n"
        return raw + separator + block
    start, end = bounds
    return raw[:start] + block + raw[end + len(_END):]


def _without_block(raw):
    """Return raw with our block removed, or None when the file had no block."""
    bounds = _block_bounds(raw)
    if bounds is None:
        return None
    start, end = bounds
    return raw[:start] + raw[end + len(_END):]


def _agent_sources(kit):
    directory = _kit(kit) / "agents"
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.md"))


def _install_skill(home_path, kit, dry_run, adopt=False):
    lines = _sync_file(home_path / _SKILL, _render("claude-code", kit), dry_run, home_path, adopt)
    if not dry_run:
        (home_path / _AGENTS).mkdir(parents=True, exist_ok=True)
    for source in _agent_sources(kit):
        lines.extend(_sync_file(home_path / _AGENTS / source.name, source.read_bytes(), dry_run, home_path, adopt))
    return lines


def _install_block(host, home_path, kit, dry_run):
    path = _block_path(host, home_path)
    block = _make_block(_render(host, kit))
    if path.exists():
        if not path.is_file():
            raise IsADirectoryError(str(path))
        target = _with_block(path.read_bytes(), block)
    else:
        target = block
    return _sync_file(path, target, dry_run)


def _install_codex(home_path, kit, dry_run, agents_md, adopt=False):
    lines = _sync_file(_codex_skill_path(home_path), _codex_skill(kit), dry_run, home_path, adopt)
    if agents_md:
        lines.extend(_install_block("codex", home_path, kit, dry_run))
    return lines


def _install_gemini(home_path, kit, dry_run, adopt=False):
    lines = _install_block("gemini", home_path, kit, dry_run)
    lines.extend(_sync_file(home_path / _GEMINI_COMMAND, _gemini_command(), dry_run, home_path, adopt))
    return lines


def install(host, home=None, kit=None, dry_run=False, agents_md=False, adopt=False):
    """Install the conductor protocol for *host*; return human-readable action lines.

    Codex gets a skill (``$orkestra <task>``) by default; ``agents_md=True`` also writes
    the AGENTS.md marker block.  Gemini always gets the GEMINI.md block plus the
    ``/orkestra`` command file.  ``adopt=True`` records byte-identical legacy files in the
    ownership manifest (default: they stay unowned and are kept on uninstall).
    """
    if host not in HOSTS:
        raise ValueError("unknown host: %s" % host)
    home_path = _home(home)
    if host == "claude-code":
        return _install_skill(home_path, kit, dry_run, adopt)
    if host == "codex":
        return _install_codex(home_path, kit, dry_run, agents_md, adopt)
    return _install_gemini(home_path, kit, dry_run, adopt)


def _remove_owned(home_path, path, lines):
    """Delete *path* only when the manifest says we wrote it and its bytes are still ours."""
    path = Path(path)
    if not (path.exists() or path.is_symlink()):
        _forget(home_path, path)
        return
    entry = _manifest_read(home_path).get(str(path))
    if not isinstance(entry, dict) or not entry.get("sha256"):
        lines.append("keep %s (not installed by Orkestra)" % path)
        return
    if path.is_symlink() or not path.is_file() or _sha(path.read_bytes()) != entry["sha256"]:
        lines.append("keep %s (modified since Orkestra wrote it)" % path)
        return
    path.unlink()
    _forget(home_path, path)
    lines.append("remove %s" % path)


def _uninstall_skill(home_path):
    lines = []
    skill = home_path / _SKILL
    _remove_owned(home_path, skill, lines)
    _remove_empty_dir(skill.parent, lines)
    for source in _agent_sources(None):
        _remove_owned(home_path, home_path / _AGENTS / source.name, lines)
    _remove_empty_dir(home_path / _AGENTS, lines)
    return lines


def _uninstall_block(host, home_path):
    path = _block_path(host, home_path)
    if not path.exists():
        return ["absent %s" % path]
    if not path.is_file():
        raise IsADirectoryError(str(path))
    raw = path.read_bytes()
    stripped = _without_block(raw)
    if stripped is None:
        return ["unchanged %s" % path]
    if stripped == b"":
        path.unlink()
        return ["remove %s" % path]
    _atomic_write(path, stripped, stat.S_IMODE(path.stat().st_mode))
    return ["edit %s" % path]


def _remove_empty_dir(path, lines):
    path = Path(path)
    if path.is_dir():
        try:
            path.rmdir()
            lines.append("remove %s" % path)
        except OSError:
            pass


def _uninstall_codex(home_path):
    lines = []
    skill = _codex_skill_path(home_path)
    _remove_owned(home_path, skill, lines)
    _remove_empty_dir(skill.parent, lines)
    lines.extend(_uninstall_block("codex", home_path))
    return lines


def _uninstall_gemini(home_path):
    lines = []
    command = home_path / _GEMINI_COMMAND
    _remove_owned(home_path, command, lines)
    _remove_empty_dir(command.parent, lines)
    lines.extend(_uninstall_block("gemini", home_path))
    return lines


def uninstall(host, home=None):
    """Remove only the file/block this module installs for *host*."""
    if host not in HOSTS:
        raise ValueError("unknown host: %s" % host)
    home_path = _home(home)
    if host == "claude-code":
        return _uninstall_skill(home_path)
    if host == "codex":
        return _uninstall_codex(home_path)
    return _uninstall_gemini(home_path)


def _skill_status(home_path):
    skill = home_path / _SKILL
    expected = _render("claude-code", KIT)
    present = skill.exists() or any((home_path / _AGENTS / s.name).exists() for s in _agent_sources(None))
    if not present:
        return "absent"
    if not skill.is_file() or skill.read_bytes() != expected:
        return "modified"
    for source in _agent_sources(None):
        path = home_path / _AGENTS / source.name
        if not path.is_file() or path.read_bytes() != source.read_bytes():
            return "modified"
    return "installed"


def _block_state(host, home_path):
    """Return (present, matches_expected) for *host*'s marker block; never raises."""
    path = _block_path(host, home_path)
    if not path.exists():
        return False, False
    if not path.is_file():
        return True, False
    raw = path.read_bytes()
    try:
        bounds = _block_bounds(raw)
    except ValueError:
        return True, False
    if bounds is None:
        return False, False
    start, end = bounds
    expected = _make_block(_render(host, KIT))
    return True, raw[start:end + len(_END)] == expected


def _block_status(host, home_path):
    present, matches = _block_state(host, home_path)
    if not present:
        return "absent"
    return "installed" if matches else "modified"


def _codex_status(home_path):
    skill = _codex_skill_path(home_path)
    skill_present = skill.exists()
    skill_ok = skill.is_file() and skill.read_bytes() == _codex_skill(KIT)
    block_present, block_ok = _block_state("codex", home_path)
    if not skill_present and not block_present:
        return "absent"
    if (not skill_present or skill_ok) and (not block_present or block_ok):
        return "installed"
    return "modified"


def _gemini_status(home_path):
    command = home_path / _GEMINI_COMMAND
    command_present = command.exists()
    command_ok = command.is_file() and command.read_bytes() == _gemini_command()
    block_present, block_ok = _block_state("gemini", home_path)
    if not command_present and not block_present:
        return "absent"
    if command_ok and block_ok:
        return "installed"
    return "modified"


def status(home=None):
    """Return {host: "installed"|"absent"|"modified"} for every supported host."""
    home_path = _home(home)
    result = {}
    for host in HOSTS:
        if host == "claude-code":
            result[host] = _skill_status(home_path)
        elif host == "codex":
            result[host] = _codex_status(home_path)
        else:
            result[host] = _gemini_status(home_path)
    return result
