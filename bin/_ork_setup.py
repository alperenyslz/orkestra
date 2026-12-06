#!/usr/bin/env python3
"""Non-interactive setup core for the Orkestra kit (used by ork-setup and the setup wizard).

The wizard (or a hand-written answers file) describes what the user wants; this module turns that
description into a concrete plan and applies it to $ORK_CONF without ever asking a question:

  detect(env) -> [detected CLI]
      Looks for claude, codex, gemini, agy, ollama and litellm on PATH and reports `<bin> --version`
      (5 s timeout; any failure is an empty version).
  suggest_instruments(detected) -> [registry entry]
      Registry-ready [instrument.<name>] tables for the detected CLIs. Entries come from
      examples/instruments.example.toml; ollama/litellm are synthesized as openai-api endpoints.
  load_answers(path) -> dict
      Parses + validates an ANSWERS file (TOML): [setup], [[instrument]], [[account]], [pool],
      [consent], [policy], [[secret]]. SetupError lists every problem at once. An answers file NEVER
      contains secret values: a key named value/key/token/password anywhere is an error, and
      [[secret]] only names a service and the environment variable the value is read from.
  plan(answers, conf_dir) -> [action]
      Actions {"op", "path", "detail"} (plus op-specific keys): "backup" (informational; the write
      backs up itself), "write", "secret", "account", "conductor". Existing instruments.toml entries
      with the same name are replaced, all others are kept.
  apply(plan, env) -> [line]
      Performs the actions. Instrument and policy files are validated BEFORE the old file is
      replaced (an invalid result raises SetupError and leaves the old file untouched).
  write_toml_safely(path, text) -> backup path|None
      Backs up `<path>.bak-<YYYYmmdd-HHMMSS>` when an existing file differs, then writes atomically
      (tmp + rename, 0600).
  toml_dump(data) -> str
      Minimal TOML writer: str, int, float, bool, list[str], nested tables, arrays of tables.

Secrets are read from os.environ[from_env] at apply time and handed to _ork_secrets.set() (never
argv, never printed). Accounts go through `_ork_accounts.py add`. The conductor protocol is installed
by _ork_setup_conductor.install(); when that module is absent the step is skipped with one line.

TOML reading: tomllib on Python 3.11+, else the vendored tomli in bin/_vendor (like _ork_registry.py).
"""
import copy
import importlib
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
VENDOR = os.path.join(BIN, "_vendor")
EXAMPLE = os.path.join(KIT, "examples", "instruments.example.toml")

if BIN not in sys.path:
    sys.path.insert(0, BIN)

import _ork_policy_file
import _ork_registry
import _ork_secrets

CONDUCTORS = tuple(_ork_registry.CONDUCTOR_HOSTS) + ("none",)
POOLS = ("off", "auto")

# name, kind_hint, family_hint for every CLI detect() looks for (in this order).
DETECT = (
    ("claude", "claude-agent", "anthropic"),
    ("codex", "builtin", "openai"),
    ("gemini", "builtin", "google"),
    ("agy", "builtin", "google"),
    ("ollama", "openai-api", "local"),
    ("litellm", "openai-api", "litellm"),
)
VERSION_TIMEOUT = 5

# Keys that must never appear in an answers file: they smell like a pasted secret VALUE.
SECRET_VALUE_KEYS = ("value", "key", "token", "password")
INSTRUMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

TOP_LEVEL_KEYS = ("setup", "instrument", "account", "pool", "consent", "policy", "secret")
SETUP_KEYS = ("conductor", "install_conductor")

CONDUCTOR_TARGETS = {
    "claude-code": "~/.claude/skills/orkestra/SKILL.md",
    "codex": "~/.agents/skills/orkestra/SKILL.md",
    "gemini": "~/.gemini/GEMINI.md",
}

BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


class SetupError(Exception):
    """The answers file, a plan or an apply step is invalid or failed (nothing was written)."""


# --- TOML reading ----------------------------------------------------------

def _toml():
    """tomllib when available, else the vendored tomli (imported from bin/_vendor)."""
    try:
        import tomllib
        return tomllib
    except ImportError:
        pass
    if VENDOR not in sys.path:
        sys.path.insert(0, VENDOR)
    import tomli
    return tomli


# --- detection -------------------------------------------------------------

def _version(binary_path, env):
    """First line of `<bin> --version` (bounded), or "" when the probe fails."""
    try:
        proc = subprocess.run([binary_path, "--version"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=VERSION_TIMEOUT,
                              env=None if env is None else dict(env))
    except (OSError, subprocess.SubprocessError):
        return ""
    raw = (proc.stdout or b"").strip() or (proc.stderr or b"").strip()
    if not raw:
        return ""
    line = raw.decode("utf-8", "replace").splitlines()[0].strip()
    return line[:120]


def detect(env=None):
    """Detected CLIs, in DETECT order: {name, binary, path, version, kind_hint, family_hint}."""
    env = os.environ if env is None else env
    path_env = env.get("PATH") or os.defpath
    found = []
    for name, kind_hint, family_hint in DETECT:
        binary_path = shutil.which(name, path=path_env)
        if not binary_path:
            continue
        found.append({
            "name": name,
            "binary": name,
            "path": binary_path,
            "version": _version(binary_path, env),
            "kind_hint": kind_hint,
            "family_hint": family_hint,
        })
    return found


def _synthesized(detected):
    """Registry entry for a detected API server that has no live entry in the example file."""
    name = detected["name"]
    family = detected.get("family_hint") or name
    if name == "ollama":
        base_url, model = "http://127.0.0.1:11434/v1", "qwen3-coder"
    elif name == "litellm":
        base_url, model = "http://127.0.0.1:4000/v1", "default"
    else:
        return None
    return {
        "name": name,
        "kind": detected.get("kind_hint") or "openai-api",
        "label": name,
        "family": family,
        "tier": "free",
        "roles": ["code"],
        "tools": [name],
        "strengths": ["backend-simple"],
        "base_url": base_url,
        "models": {"default": model},
    }


def suggest_instruments(detected):
    """Registry-ready [instrument.<name>] entries for the detected CLIs ([] for unmatched ones)."""
    try:
        with open(EXAMPLE, "rb") as fh:
            raw = _toml().load(fh)
    except (OSError, ValueError) as exc:
        raise SetupError("cannot read %s: %s" % (EXAMPLE, exc))
    entries = raw.get("instrument") if isinstance(raw, dict) else None
    entries = entries if isinstance(entries, dict) else {}
    suggestions = []
    seen = set()
    for item in detected or []:
        name = item.get("name")
        if not name or name in seen:
            continue
        body = entries.get(name)
        picked = name
        if not isinstance(body, dict):
            body = None
            for iname, ibody in entries.items():
                tools = ibody.get("tools") if isinstance(ibody, dict) else None
                if isinstance(tools, list) and name in tools:
                    picked, body = iname, ibody
                    break
        if body is None:
            body = _synthesized(item)
            picked = name
        if not isinstance(body, dict) or picked in seen:
            continue
        entry = copy.deepcopy(body)
        entry["name"] = picked
        body_without_name = dict((k, v) for k, v in entry.items() if k != "name")
        if _ork_registry.validate({"instrument": {picked: body_without_name}}):
            continue
        suggestions.append(entry)
        seen.add(picked)
    return suggestions


# --- answers validation ----------------------------------------------------

def _scan_secret_keys(node, where, errors):
    """Flag any key named value/key/token/password: answers never carry secret values."""
    if isinstance(node, dict):
        for key, value in node.items():
            label = str(key)
            if label.strip().lower() in SECRET_VALUE_KEYS:
                errors.append("%s: key %r may not hold a secret value (an answers file never "
                              "contains secret values; use [[secret]] from_env instead)" % (where, label))
            _scan_secret_keys(value, "%s.%s" % (where, label), errors)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _scan_secret_keys(value, "%s[%d]" % (where, index), errors)


def _check_setup(raw, errors):
    setup = raw.get("setup", {})
    if not isinstance(setup, dict):
        errors.append("[setup] must be a table")
        return {"conductor": "none", "install_conductor": False}
    for key in setup:
        if key not in SETUP_KEYS:
            errors.append("[setup] has unknown key %r (expected %s)"
                          % (key, ", ".join(SETUP_KEYS)))
    conductor = setup.get("conductor", "none")
    if not isinstance(conductor, str) or conductor not in CONDUCTORS:
        errors.append("[setup] conductor must be one of %s (got %r)"
                      % (", ".join(CONDUCTORS), conductor))
        conductor = "none"
    install = setup.get("install_conductor", True)
    if not isinstance(install, bool):
        errors.append("[setup] install_conductor must be true or false")
        install = True
    return {"conductor": conductor, "install_conductor": install}


def _check_instruments(raw, errors):
    items = raw.get("instrument", [])
    if not isinstance(items, list):
        errors.append("[[instrument]] must be an array of tables")
        return []
    out = []
    seen = set()
    for index, body in enumerate(items):
        where = "instrument[%d]" % index
        if not isinstance(body, dict):
            errors.append("%s: must be a table" % where)
            continue
        name = body.get("name")
        if not isinstance(name, str) or not INSTRUMENT_RE.match(name):
            errors.append("%s: name is required (letters, digits, _ . -)" % where)
            name = "<unnamed-%d>" % index
        elif name in seen:
            errors.append("instrument %r: duplicate name" % name)
            continue
        seen.add(name)
        fields = dict((k, v) for k, v in body.items() if k != "name")
        if url_has_credentials(fields.get("base_url", "")):
            errors.append("instrument %r: base_url: URL contains credentials; remove them" % name)
            fields.pop("base_url")
        for problem in _ork_registry.validate({"instrument": {name: fields}}):
            errors.append(problem)
        out.append(dict(body))
    return out


def _check_accounts(raw, errors):
    items = raw.get("account", [])
    if not isinstance(items, list):
        errors.append("[[account]] must be an array of tables")
        return []
    out = []
    for index, body in enumerate(items):
        where = "account[%d]" % index
        if not isinstance(body, dict):
            errors.append("%s: must be a table" % where)
            continue
        for key in body:
            if key not in ("instrument", "name"):
                errors.append("%s: unknown key %r (expected instrument, name)" % (where, key))
        instrument = body.get("instrument")
        if not isinstance(instrument, str) or not INSTRUMENT_RE.match(instrument):
            errors.append("%s: instrument is required (letters, digits, _ . -)" % where)
        name = body.get("name")
        if not isinstance(name, str) or not ACCOUNT_RE.match(name) or name == "a":
            errors.append("%s: name is required (letters, digits, _ . -, not 'a')" % where)
        out.append(dict(body))
    return out


def _check_pool(raw, errors):
    pool = raw.get("pool", {})
    if not isinstance(pool, dict):
        errors.append("[pool] must be a table of instrument = \"auto\"")
        return {}
    for name, mode in pool.items():
        if not isinstance(name, str) or not INSTRUMENT_RE.match(name):
            errors.append("[pool] has a bad instrument name %r" % (name,))
        if not isinstance(mode, str) or mode not in POOLS:
            errors.append("[pool] %s must be one of %s (got %r)"
                          % (name, ", ".join(POOLS), mode))
    return dict(pool)


def _check_consent(raw, errors):
    consent = raw.get("consent", {})
    if not isinstance(consent, dict):
        errors.append("[consent] must be a table")
        return {"pool_tos": False}
    for key in consent:
        if key != "pool_tos":
            errors.append("[consent] has unknown key %r (expected pool_tos)" % (key,))
    tos = consent.get("pool_tos", False)
    if not isinstance(tos, bool):
        errors.append("[consent] pool_tos must be true or false")
        tos = False
    return {"pool_tos": tos}


def _check_policy(raw, errors):
    policy = raw.get("policy", {})
    if not isinstance(policy, dict):
        errors.append("[policy] must be a table")
        return {}
    for problem in _ork_policy_file.validate(policy):
        errors.append("[policy] %s" % problem)
    return dict(policy)


def _check_secrets(raw, errors):
    items = raw.get("secret", [])
    if not isinstance(items, list):
        errors.append("[[secret]] must be an array of tables")
        return []
    out = []
    for index, body in enumerate(items):
        where = "secret[%d]" % index
        if not isinstance(body, dict):
            errors.append("%s: must be a table" % where)
            continue
        for key in body:
            if key not in ("service", "from_env"):
                errors.append("%s: unknown key %r (expected service, from_env)" % (where, key))
        service = body.get("service")
        try:
            _ork_secrets.check_service(service)
        except _ork_secrets.SecretError as exc:
            errors.append("%s: service: %s" % (where, exc))
        from_env = body.get("from_env")
        if not isinstance(from_env, str) or not ENV_RE.match(from_env):
            errors.append("%s: from_env must name an environment variable" % where)
        out.append(dict(body))
    return out


def load_answers(path):
    """Parse + validate an answers file; every problem at once in one SetupError."""
    src = os.path.expanduser(str(path))
    if not os.path.isfile(src):
        raise SetupError("answers file not found: %s" % src)
    try:
        with open(src, "rb") as fh:
            raw = _toml().load(fh)
    except OSError as exc:
        raise SetupError("cannot read answers file %s: %s" % (src, exc))
    except Exception as exc:  # TOMLDecodeError lives in tomllib/tomli, no shared base
        raise SetupError("invalid TOML in answers file %s: %s" % (src, exc))
    if not isinstance(raw, dict):
        raise SetupError("invalid answers file %s: the file must be a TOML table" % src)

    errors = []
    _scan_secret_keys(raw, "answers", errors)
    if errors:
        # stop here: later checks could interpolate the rejected field's value into a diagnostic
        raise SetupError("invalid answers file %s:\n  - %s" % (src, "\n  - ".join(errors)))
    for key in raw:
        if key not in TOP_LEVEL_KEYS:
            errors.append("unknown top-level key %r (expected %s)"
                          % (key, ", ".join(TOP_LEVEL_KEYS)))

    setup = _check_setup(raw, errors)
    instrument = _check_instruments(raw, errors)
    account = _check_accounts(raw, errors)
    pool = _check_pool(raw, errors)
    consent = _check_consent(raw, errors)
    policy = _check_policy(raw, errors)
    secret = _check_secrets(raw, errors)

    effective = effective_pool(instrument, pool)
    if any(mode == "auto" for mode in effective.values()) and not consent["pool_tos"]:
        errors.append("pool = auto requested (%s) but [consent] pool_tos is not true "
                      "(tell the user about the provider terms first)"
                      % ", ".join(sorted(n for n, m in effective.items() if m == "auto")))

    if errors:
        raise SetupError("invalid answers file %s:\n  - %s" % (src, "\n  - ".join(errors)))
    return {
        "setup": setup,
        "instrument": instrument,
        "account": account,
        "pool": pool,
        "consent": consent,
        "policy": policy,
        "secret": secret,
    }


# --- TOML writing ----------------------------------------------------------

def _key(key):
    return key if BARE_KEY.match(key) else _string(key)


_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def _string(text):
    """TOML basic string: real Unicode stays as is (json's surrogate-pair escapes are invalid TOML)."""
    out = []
    for ch in text:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append("\\u%04X" % ord(ch))
        elif 0xD800 <= ord(ch) <= 0xDFFF:
            raise SetupError("cannot serialize a lone surrogate in a TOML string")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return "nan"
        if value == float("inf"):
            return "inf"
        if value == float("-inf"):
            return "-inf"
        return repr(value)
    raise SetupError("cannot serialize %r as a TOML value" % (value,))


def _array(values):
    return "[" + ", ".join(_value(v) for v in values) + "]"


def _is_table_array(value):
    return isinstance(value, list) and bool(value) and all(isinstance(v, dict) for v in value)


def _header(lines, text):
    if lines and lines[-1] != "":
        lines.append("")
    lines.append(text)


def _dump_body(table, path, lines):
    tables, arrays = [], []
    for key, value in table.items():
        if isinstance(value, dict):
            tables.append((key, value))
        elif _is_table_array(value):
            arrays.append((key, value))
        elif isinstance(value, list):
            lines.append("%s = %s" % (_key(key), _array(value)))
        else:
            lines.append("%s = %s" % (_key(key), _value(value)))
    for key, value in tables:
        _header(lines, "[%s]" % ".".join(_key(p) for p in path + [key]))
        _dump_body(value, path + [key], lines)
    for key, items in arrays:
        for item in items:
            _header(lines, "[[%s]]" % ".".join(_key(p) for p in path + [key]))
            _dump_body(item, path + [key], lines)


def toml_dump(data):
    """Minimal TOML text for a dict (scalars, lists, nested tables, arrays of tables)."""
    if not isinstance(data, dict):
        raise SetupError("toml_dump expects a dict, got %s" % type(data).__name__)
    lines = []
    _dump_body(data, [], lines)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def _conf_dir(env=None):
    env = os.environ if env is None else env
    return os.path.expanduser(env.get("ORK_CONF") or "~/.config/orkestra")


def _backup_name(path):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = "%s.bak-%s" % (path, stamp)
    suffix = 0
    while os.path.exists(candidate):
        suffix += 1
        candidate = "%s.bak-%s-%d" % (path, stamp, suffix)
    return candidate


def _copy_private(src, dst):
    """Copy src to a NEW file dst (O_EXCL) that is never more permissive than src."""
    mode = os.stat(src).st_mode & 0o777
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode & 0o600)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as out, open(src, "rb") as fh:
            out.write(fh.read())
    except BaseException:
        try:
            os.unlink(dst)
        except OSError:
            pass
        raise


def write_toml_safely(path, text):
    """Write `text` atomically; back up an existing differing file first. Returns the backup path."""
    path = os.path.expanduser(str(path))
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    except OSError as exc:
        raise SetupError("cannot create %s: %s" % (directory, exc))
    backup = None
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                old = fh.read()
        except OSError as exc:
            raise SetupError("cannot read %s: %s" % (path, exc))
        if old == text:
            return None
        backup = _backup_name(path)
        try:
            _copy_private(path, backup)
        except OSError as exc:
            raise SetupError("cannot back up %s: %s" % (path, exc))
    try:
        fd, tmp = tempfile.mkstemp(prefix=".ork-setup-", suffix=".toml", dir=directory)
    except OSError as exc:
        raise SetupError("cannot write %s: %s" % (path, exc))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return backup


# --- validation of the serialized result -----------------------------------

def _check_instruments_text(text):
    fd, tmp = tempfile.mkstemp(prefix="ork-setup-instruments-", suffix=".toml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            _ork_registry.load(tmp)
        except _ork_registry.RegistryError as exc:
            raise SetupError("refusing to write instruments.toml: %s" % exc)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _check_policy_text(text):
    fd, tmp = tempfile.mkstemp(prefix="ork-setup-policy-", suffix=".toml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            _ork_policy_file.load(tmp)
        except _ork_policy_file.PolicyError as exc:
            raise SetupError("refusing to write policy.toml: %s" % exc)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# --- planning --------------------------------------------------------------

def _read_toml(path):
    try:
        with open(path, "rb") as fh:
            raw = _toml().load(fh)
    except OSError as exc:
        raise SetupError("cannot read %s: %s" % (path, exc))
    except Exception as exc:
        raise SetupError("invalid TOML in %s: %s" % (path, exc))
    if not isinstance(raw, dict):
        raise SetupError("invalid %s: the file must be a TOML table" % path)
    return raw


def url_has_credentials(url):
    """True when *url* carries userinfo (user[:password]@ before the host)."""
    text = str(url).strip()
    if "://" not in text:
        return False
    scheme, authority = text.split("://", 1)
    if scheme.lower() in ("http", "https", "ftp", "ftps") and "@" in authority:
        return True  # any '@' (a password may hold an unescaped '/' or '@'): refuse rather than guess
    for sep in "/?#":
        authority = authority.split(sep, 1)[0]
    if "@" in authority:
        return True
    try:
        parts = urlsplit(text)
        return parts.username is not None or parts.password is not None
    except ValueError:
        return False


def is_loopback_url(url):
    """True for an http(s) URL whose host is localhost, 127.0.0.0/8 or ::1 (no userinfo)."""
    if url_has_credentials(url):
        return False
    try:
        parts = urlsplit(str(url))
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if host in ("localhost", "::1"):
        return True
    try:
        return ipaddress.ip_address(host) in ipaddress.ip_network("127.0.0.0/8")
    except ValueError:
        return False


_local_url = is_loopback_url


def effective_pool(instruments, pool):
    """{instrument: mode}: inline `pool` of each [[instrument]] first, then the [pool] overrides."""
    out = {}
    for body in instruments or []:
        if isinstance(body, dict) and "pool" in body:
            out[str(body.get("name"))] = body["pool"]
    out.update(pool or {})
    return out


def _remote_api(fields):
    """An API-kind entry whose base_url is not on this machine."""
    return fields.get("kind") in ("openai-api", "anthropic-api", "claude-code-proxy") \
        and not _local_url(fields.get("base_url", ""))


def _merged_instruments(answers, conf_dir):
    """(path, text) of the merged instruments.toml, or None when there is nothing to write."""
    setup = answers.get("setup") or {}
    conductor = setup.get("conductor") or "none"
    instruments = answers.get("instrument") or []
    pool = answers.get("pool") or {}
    consent = answers.get("consent") or {}
    auto = any(mode == "auto" for mode in effective_pool(instruments, pool).values())
    if auto and not consent.get("pool_tos"):
        raise SetupError("pool = auto requested without [consent] pool_tos = true")
    if not instruments and not pool and conductor not in _ork_registry.CONDUCTOR_HOSTS:
        return None

    path = os.path.join(conf_dir, "instruments.toml")
    if os.path.isfile(path):
        raw = _read_toml(path)
    elif not instruments and os.path.isfile(_ork_registry.EXAMPLE):
        # no user registry: ork-registry falls back to the bundled one. Changing only the conductor/pool
        # must keep those instruments effective instead of shadowing them with an empty file.
        raw = copy.deepcopy(_read_toml(_ork_registry.EXAMPLE))
    else:
        raw = {}
    changed = False

    if instruments:
        tables = raw.get("instrument")
        if tables is None:
            tables = {}
        if not isinstance(tables, dict):
            raise SetupError("%s: [instrument] must be a table of [instrument.<name>] tables" % path)
        for body in instruments:
            name = body.get("name")
            if not isinstance(name, str) or not name:
                raise SetupError("an [[instrument]] entry has no name")
            fields = dict((k, v) for k, v in body.items() if k != "name")
            if url_has_credentials(fields.get("base_url", "")):
                raise SetupError("instrument %r: base_url: URL contains credentials; remove them" % name)
            if "third_party" not in fields and _remote_api(fields):
                fields["third_party"] = True  # code goes to an external service unless the user said it is trusted
            tables[name] = fields
            changed = True
        raw["instrument"] = tables

    if pool:
        tables = raw.get("instrument") or {}
        for name, mode in pool.items():
            if name not in tables:
                raise SetupError("[pool] names unknown instrument %r (not in answers or %s)"
                                 % (name, path))
            if tables[name].get("pool") != mode:
                tables[name]["pool"] = mode
                changed = True

    if conductor in _ork_registry.CONDUCTOR_HOSTS:
        existing = raw.get("conductor")
        current = dict(existing) if isinstance(existing, dict) else {}
        updated = dict(current)
        updated["host"] = conductor
        if updated != existing:
            raw["conductor"] = updated
            changed = True

    if not changed:
        return None
    text = toml_dump(raw)
    _check_instruments_text(text)
    return path, text


def _write_actions(path, text, check, label):
    """[backup?, write] for a file that would change; [] when it already has that exact content."""
    actions = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                old = fh.read()
        except OSError as exc:
            raise SetupError("cannot read %s: %s" % (path, exc))
        if old == text:
            return []
        actions.append({
            "op": "backup",
            "path": _backup_name(path),
            "detail": "existing %s differs; it will be backed up before the write" % label,
        })
    actions.append({
        "op": "write",
        "path": path,
        "detail": "write %s" % label,
        "text": text,
        "check": check,
    })
    return actions


def plan(answers, conf_dir):
    """Ordered actions for an answers dict (see module docstring); validates every serialized file."""
    conf_dir = os.path.expanduser(str(conf_dir))
    env = os.environ
    actions = []

    merged = _merged_instruments(answers, conf_dir)
    if merged is not None:
        path, text = merged
        actions.extend(_write_actions(path, text, "instruments", "instruments.toml"))

    policy = answers.get("policy") or {}
    if policy:
        path = os.path.join(conf_dir, "policy.toml")
        current = _read_toml(path) if os.path.isfile(path) else {}
        merged = copy.deepcopy(current)
        for key, value in policy.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)  # [budget]: merge field by field
            else:
                merged[key] = value
        text = toml_dump(merged)
        _check_policy_text(text)
        actions.extend(_write_actions(path, text, "policy", "policy.toml"))

    for secret in answers.get("secret") or []:
        actions.append({
            "op": "secret",
            "path": _ork_secrets.secrets_path(env),
            "detail": "store secret %s from $%s" % (secret["service"], secret["from_env"]),
            "service": secret["service"],
            "from_env": secret["from_env"],
        })

    for account in answers.get("account") or []:
        name, instrument = account.get("name"), account.get("instrument")
        actions.append({
            "op": "account",
            "path": os.path.join(conf_dir, "accounts", str(instrument), str(name)),
            "detail": "add account %r for %s" % (name, instrument),
            "instrument": instrument,
            "name": name,
        })

    setup = answers.get("setup") or {}
    conductor = setup.get("conductor") or "none"
    if setup.get("install_conductor") and conductor in _ork_registry.CONDUCTOR_HOSTS:
        path, detail = os.path.expanduser(CONDUCTOR_TARGETS.get(conductor, "")), ""
        try:
            module = importlib.import_module("_ork_setup_conductor")
            lines = [l for l in module.install(conductor, dry_run=True) if not l.startswith("unchanged ")]
        except ImportError:
            lines = []
        except Exception as exc:
            raise SetupError("conductor preview failed for %s: %s" % (conductor, exc))
        targets = [l.split(" ", 1)[1] for l in lines if l.startswith("write ")]
        if targets:
            path = targets[0]
            detail = "; ".join(lines)
        actions.append({
            "op": "conductor",
            "path": path,
            "detail": "install the conductor protocol for %s%s" % (conductor, (": " + detail) if detail else ""),
            "host": conductor,
        })
    return actions


# --- applying --------------------------------------------------------------

def _apply_account(action, env):
    script = os.path.join(BIN, "_ork_accounts.py")
    argv = [sys.executable, script, str(action["instrument"]), "add", str(action["name"])]
    try:
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=60, env=dict(env))
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetupError("account %r for %s: cannot run _ork_accounts.py: %s"
                         % (action["name"], action["instrument"], exc))
    if proc.returncode != 0:
        why = proc.stderr.decode("utf-8", "replace").strip() or "exit %d" % proc.returncode
        raise SetupError("account %r for %s: %s" % (action["name"], action["instrument"], why))
    return [line for line in proc.stdout.decode("utf-8", "replace").splitlines() if line.strip()]


def _apply_secret(action, env):
    service, from_env = action["service"], action["from_env"]
    value = env.get(from_env) or ""
    if not value:
        raise SetupError("secret %s: environment variable %s is not set (or empty)" % (service, from_env))
    try:
        backend = _ork_secrets.set(service, value, env=env)
    except _ork_secrets.SecretError as exc:
        raise SetupError("secret %s: %s" % (service, exc))
    return ["stored secret %s in %s" % (service, backend)]


def _apply_conductor(action):
    host = action["host"]
    try:
        module = importlib.import_module("_ork_setup_conductor")
    except ImportError:
        return ["conductor: skipped (bin/_ork_setup_conductor.py is not available)"]
    try:
        return list(module.install(host))
    except SetupError:
        raise
    except Exception as exc:  # the conductor installer owns its messages; keep the op atomic
        raise SetupError("conductor install failed for %s: %s" % (host, exc))


def apply(plan, env=None):
    """Perform a plan (validating files first); returns human lines. Never prints a secret value."""
    env = dict(os.environ if env is None else env)
    lines = []
    for action in plan or []:
        op = action.get("op")
        if op == "write":
            text = action.get("text")
            if not isinstance(text, str):
                raise SetupError("write action for %s carries no text" % action.get("path"))
            check = action.get("check")
            if check == "instruments":
                _check_instruments_text(text)
            elif check == "policy":
                _check_policy_text(text)
            backup = write_toml_safely(action["path"], text)
            if backup:
                lines.append("wrote %s (backup: %s)" % (action["path"], backup))
            else:
                lines.append("wrote %s" % action["path"])
        elif op == "backup":
            # informational only: the write action backs the file up through write_toml_safely()
            continue
        elif op == "secret":
            lines.extend(_apply_secret(action, env))
        elif op == "account":
            lines.extend(_apply_account(action, env))
        elif op == "conductor":
            lines.extend(_apply_conductor(action))
        else:
            raise SetupError("unknown plan action %r" % (op,))
    return lines


if __name__ == "__main__":
    sys.stderr.write(__doc__)
    sys.exit(2)
