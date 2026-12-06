#!/usr/bin/env python3
"""Conductor authority policy for the orkestra kit: one TOML file says how much the conductor may do alone.

Resolution (first hit wins):
  1. an explicit path argument,
  2. $ORK_POLICY,
  3. $ORK_CONF/policy.toml        ($ORK_CONF defaults to ~/.config/orkestra),
  4. the built-in defaults (= examples/policy.example.toml, hard-coded in DEFAULTS below).
An explicit path or $ORK_POLICY that does not exist is an error; a missing $ORK_CONF/policy.toml is
not: with no file the built-in defaults apply.

Effective value per key = the STRICTEST of the policy file, the project's .orkestra/config.md line
`<key>: <value>` (budget keys as `budget_run:`, `budget_day:`, `expensive_calls_per_run:`) and the env
override (ORK_AUTONOMY, ORK_PUSH, ORK_MERGE_MAIN, ORK_MAX_WRITERS, ORK_CODEX_LIMIT_PCT,
ORK_DS_BUDGET_RUN, ORK_DS_BUDGET_DAY, ORK_EXPENSIVE_PER_RUN). A looser project/env value is ignored
with one stderr note: the project and the environment can tighten the user's policy, never loosen it.

Strictness (loosest first; "stricter" is the value further right / the smaller number):
  autonomy              plan-approve   auto-local < plan-approve < ask-every-step
  push                  never          allowed-branches < ask < never
  push_branches         []             fewer globs is stricter (exact-glob intersection); "main" never matches
  merge_main            ask            ask < never
  max_parallel_writers  4              smaller is stricter (>= 1)
  third_party_code      ask            on < ask < off
  codex_limit_pct       80             smaller is stricter (finite, 0..100)
  [budget]
  paid_usd_per_run      1.50           smaller is stricter (finite, >= 0)
  paid_usd_per_day      5.00           smaller is stricter (finite, >= 0)
  expensive_calls_per_run 3            smaller is stricter (int >= 0; 0 = none without user approval)

Python API (imported by the other bin/ scripts; nobody parses policy TOML on their own):
  PolicyError                                   the policy file / project value / env value is invalid
  DEFAULTS                                      the built-in defaults (the example file's values)
  load(path=None, env=None) -> dict             all keys, defaults filled, plus "source"
  effective(repo_path=None, env=None) -> dict   the strictest merge, plus "why" {key: source} and "source"
  stricter(key, a, b) -> value                  the stricter of two valid values
  path_of(env=None) -> str|None                 the policy file load() would use (None = built-in defaults)
  branch_allowed(push_branches, branch)         push_branches globs; the main branch never matches

TOML reading: tomllib on Python 3.11+, else the vendored tomli in bin/_vendor (like _ork_registry.py).
"""
import fnmatch
import math
import os
import re
import subprocess
import sys

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
VENDOR = os.path.join(BIN, "_vendor")
EXAMPLE = os.path.join(KIT, "examples", "policy.example.toml")

AUTONOMY = ("auto-local", "plan-approve", "ask-every-step")
PUSH = ("allowed-branches", "ask", "never")
MERGE_MAIN = ("ask", "never")
THIRD_PARTY = ("on", "ask", "off")
ENUMS = {
    "autonomy": AUTONOMY,
    "push": PUSH,
    "merge_main": MERGE_MAIN,
    "third_party_code": THIRD_PARTY,
}

# Every key of the effective policy, in display order (the [budget] keys are flattened).
KEYS = ("autonomy", "push", "push_branches", "merge_main", "max_parallel_writers",
        "third_party_code", "codex_limit_pct", "paid_usd_per_run", "paid_usd_per_day",
        "expensive_calls_per_run")
BUDGET_KEYS = ("paid_usd_per_run", "paid_usd_per_day", "expensive_calls_per_run")

INT_KEYS = ("max_parallel_writers",)          # positive integers
COUNT_KEYS = ("expensive_calls_per_run",)     # integers >= 0
PCT_KEYS = ("codex_limit_pct",)               # finite number, 0..100
USD_KEYS = ("paid_usd_per_run", "paid_usd_per_day")  # finite number >= 0
NUMERIC_KEYS = INT_KEYS + COUNT_KEYS + PCT_KEYS + USD_KEYS

# Built-in defaults: exactly the values of examples/policy.example.toml (today's behaviour and limits).
DEFAULTS = {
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

# Env variables that may tighten the policy (an unset/empty variable is ignored).
ENV_KEYS = {
    "ORK_AUTONOMY": "autonomy",
    "ORK_PUSH": "push",
    "ORK_MERGE_MAIN": "merge_main",
    "ORK_MAX_WRITERS": "max_parallel_writers",
    "ORK_CODEX_LIMIT_PCT": "codex_limit_pct",
    "ORK_DS_BUDGET_RUN": "paid_usd_per_run",
    "ORK_DS_BUDGET_DAY": "paid_usd_per_day",
    "ORK_EXPENSIVE_PER_RUN": "expensive_calls_per_run",
}

# Project config.md names (the budget keys use their own names there).
CONFIG_KEYS = {
    "autonomy": "autonomy",
    "push": "push",
    "push_branches": "push_branches",
    "merge_main": "merge_main",
    "max_parallel_writers": "max_parallel_writers",
    "third_party_code": "third_party_code",
    "codex_limit_pct": "codex_limit_pct",
    "budget_run": "paid_usd_per_run",
    "budget_day": "paid_usd_per_day",
    "expensive_calls_per_run": "expensive_calls_per_run",
}

# The main branch (any spelling) is never pushed through push_branches, even when a glob matches it.
NEVER_PUSH = ("main", "master", "HEAD")


class PolicyError(Exception):
    """The policy file, a project value or an env override is unreadable or invalid."""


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


def _defaults():
    """A fresh copy of DEFAULTS (lists are copied so callers can mutate them)."""
    return dict((key, list(value) if isinstance(value, list) else value)
                for key, value in DEFAULTS.items())


def fmt(value):
    """One-line text form of a policy value (lists comma-joined)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(fmt(v) for v in value)
    return str(value)


# --- validation ------------------------------------------------------------

def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _check(key, value, where, errors):
    if key in ENUMS:
        allowed = ENUMS[key]
        if not isinstance(value, str):
            errors.append("%s: %s must be one of %s (a string)" % (where, key, ", ".join(allowed)))
        elif value not in allowed:
            errors.append("%s: unknown %s %r (expected one of %s)"
                          % (where, key, value, ", ".join(allowed)))
    elif key == "push_branches":
        if not isinstance(value, list) or not all(isinstance(g, str) and g.strip() for g in value):
            errors.append("%s: push_branches must be a list of non-empty glob strings" % where)
    elif key in INT_KEYS:
        if not _is_int(value) or value < 1:
            errors.append("%s: %s must be a positive integer" % (where, key))
    elif key in COUNT_KEYS:
        if not _is_int(value) or value < 0:
            errors.append("%s: %s must be a non-negative integer (0 = none without approval)"
                          % (where, key))
    elif key in PCT_KEYS:
        if not _is_num(value) or value < 0 or value > 100:
            errors.append("%s: %s must be a finite number between 0 and 100" % (where, key))
    elif key in USD_KEYS:
        if not _is_num(value) or value < 0:
            errors.append("%s: %s must be a finite, non-negative number" % (where, key))


def validate(raw):
    """Every problem in a raw policy dict, as human-readable strings ([] = valid)."""
    if not isinstance(raw, dict):
        return ["the policy file must be a TOML table"]
    errors = []
    for key, value in raw.items():
        if key == "budget":
            if not isinstance(value, dict):
                errors.append("[budget] must be a table")
                continue
            for bkey, bvalue in value.items():
                if bkey not in BUDGET_KEYS:
                    errors.append("[budget] has unknown key %r (expected %s)"
                                  % (bkey, ", ".join(BUDGET_KEYS)))
                else:
                    _check(bkey, bvalue, "[budget]", errors)
        elif key in BUDGET_KEYS:
            errors.append("%s belongs in the [budget] table" % key)
        elif key not in KEYS:
            errors.append("unknown policy key %r (known: %s)" % (key, ", ".join(KEYS)))
        else:
            _check(key, value, "policy", errors)
    return errors


# --- resolution + loading --------------------------------------------------

def path_of(env=None):
    """The policy file load() would use, or None for the built-in defaults (PolicyError if required)."""
    env = os.environ if env is None else env
    envpath = str(env.get("ORK_POLICY") or "").strip()
    if envpath:
        p = os.path.expanduser(envpath)
        if not os.path.isfile(p):
            raise PolicyError("policy file not found: %s ($ORK_POLICY)" % p)
        return os.path.realpath(p)
    conf = str(env.get("ORK_CONF") or "").strip() or os.path.expanduser("~/.config/orkestra")
    p = os.path.join(os.path.expanduser(conf), "policy.toml")
    if os.path.isfile(p):
        return os.path.realpath(p)
    return None


def _read(path=None, env=None):
    """(values, source, explicit_keys): values with defaults filled, source path or "defaults"."""
    env = os.environ if env is None else env
    if path:
        p = os.path.expanduser(str(path))
        if not os.path.isfile(p):
            raise PolicyError("policy file not found: %s" % p)
        src = os.path.realpath(p)
    else:
        src = path_of(env)
    if src is None:
        return _defaults(), "defaults", set()
    try:
        with open(src, "rb") as fh:
            raw = _toml().load(fh)
    except OSError as exc:
        raise PolicyError("cannot read policy file %s: %s" % (src, exc))
    except Exception as exc:  # TOMLDecodeError lives in tomllib/tomli, no shared base
        raise PolicyError("invalid TOML in policy file %s: %s" % (src, exc))
    errors = validate(raw)
    if errors:
        raise PolicyError("invalid policy file %s:\n  %s" % (src, "\n  ".join(errors)))
    values = _defaults()
    explicit = set()
    for key in KEYS:
        if key in raw:
            values[key] = raw[key]
            explicit.add(key)
    budget = raw.get("budget") or {}
    for key in BUDGET_KEYS:
        if key in budget:
            values[key] = budget[key]
            explicit.add(key)
    return values, src, explicit


def load(path=None, env=None):
    """Parse + validate the policy (defaults filled); PolicyError when it is invalid."""
    values, source, _explicit = _read(path, env)
    out = dict(values)
    out["source"] = source
    return out


# --- strictness merge ------------------------------------------------------

def stricter(key, a, b):
    """The stricter of two valid values for `key` (ties return `a`).

    Enums: the value further along the documented strictness order. Numbers: the smaller one.
    push_branches: the exact-glob intersection, so a source can drop globs but never add them.
    """
    if key in ENUMS:
        order = ENUMS[key]
        return a if order.index(a) >= order.index(b) else b
    if key == "push_branches":
        return [glob for glob in a if glob in b]
    if key in NUMERIC_KEYS:
        return a if a <= b else b
    raise KeyError(key)


def branch_allowed(push_branches, branch):
    """True when a push_branches glob allows `branch`; the main branch never matches."""
    name = str(branch or "").strip()
    for prefix in ("refs/heads/", "refs/remotes/origin/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    if not name or name in NEVER_PUSH:
        return False
    return any(fnmatch.fnmatch(name, glob) for glob in (push_branches or ()))


# --- project config --------------------------------------------------------

def _main_root(path):
    """Main checkout of the git repo holding `path` (worktrees share .orkestra/config.md)."""
    try:
        p = subprocess.run(["git", "-C", path, "rev-parse", "--path-format=absolute",
                            "--git-common-dir"], capture_output=True, text=True)
    except OSError:
        return None
    if p.returncode == 0 and p.stdout.strip():
        return os.path.dirname(p.stdout.strip())
    return None


def _config_line(text):
    """(name, value) of a `name: value` config.md line, or None; drops ` # comment` and <placeholders>."""
    if ":" not in text:
        return None
    name, rest = text.split(":", 1)
    name = name.strip()
    if not name or name.startswith("#"):
        return None
    value = re.sub(r"\s+#.*$", "", rest).strip()
    if not value or value.startswith("<"):
        return None
    return name, value


def _project_overrides(repo_path):
    """{policy key: (raw text, where)} from the repo's .orkestra/config.md ({} when there is none)."""
    if not repo_path:
        return {}
    path = None
    for root in (_main_root(repo_path), repo_path):
        if not root:
            continue
        cand = os.path.join(root, ".orkestra", "config.md")
        if os.path.isfile(cand):
            path = cand
            break
    if path is None:
        return {}
    out = {}
    try:
        with open(path) as fh:
            lines = fh.readlines()
    except OSError:
        return {}
    for line in lines:
        parsed = _config_line(line)
        if not parsed:
            continue
        name, value = parsed
        key = CONFIG_KEYS.get(name)
        if key and key not in out:  # first occurrence wins, like ork_cfg
            out[key] = (value, path)
    return out


def _parse_scalar(key, text, where):
    """A valid value for `key` from a config.md / env string (PolicyError when it is not)."""
    text = str(text).strip()
    if key == "push_branches":
        return [glob for glob in text.split() if glob]
    if key in ENUMS:
        value = text.lower()
        if value not in ENUMS[key]:
            raise PolicyError("invalid policy value in %s: %s = %r (expected one of %s)"
                              % (where, key, text, ", ".join(ENUMS[key])))
        return value
    if key in INT_KEYS or key in COUNT_KEYS:
        if not re.fullmatch(r"[+-]?\d+", text):
            raise PolicyError("invalid policy value in %s: %s = %r (expected an integer)"
                              % (where, key, text))
        value = int(text)
        errors = []
        _check(key, value, where, errors)
        if errors:
            raise PolicyError("; ".join(errors))
        return value
    # pct / usd keys: a plain number, kept as int when it is written as one
    try:
        value = int(text) if re.fullmatch(r"[+-]?\d+", text) else float(text)
    except ValueError:
        raise PolicyError("invalid policy value in %s: %s = %r (expected a number)"
                          % (where, key, text))
    errors = []
    _check(key, value, where, errors)
    if errors:
        raise PolicyError("; ".join(errors))
    return value


def _with_why(values, why, source):
    """The values plus the per-key origin map and the policy file the values started from."""
    out = dict(values)
    out["why"] = why
    out["source"] = source
    return out


def effective(repo_path=None, env=None):
    """The strictest merge of policy file, project config.md and env overrides.

    Returns every policy key plus "why" ({key: "defaults" | "policy" | "project" | "env"}) and
    "source" (the policy file the merge started from, or "defaults"). A looser project/env value is
    ignored and reported on stderr with one note, so the user sees why their relaxation did nothing.
    """
    env = os.environ if env is None else env
    values, source, explicit = _read(None, env)
    why = dict((key, "policy" if key in explicit else "defaults") for key in KEYS)
    notes = []

    overrides = []
    for key, (text, where) in _project_overrides(repo_path).items():
        overrides.append((key, _parse_scalar(key, text, where), "project",
                          "%s=%s" % (key, text), where))
    for envkey, key in ENV_KEYS.items():
        raw = str(env.get(envkey) or "").strip()
        if raw:
            overrides.append((key, _parse_scalar(key, raw, "environment (%s)" % envkey), "env",
                              "%s=%s" % (envkey, raw), "$" + envkey))

    for key, candidate, kind, shown, where in overrides:
        current = values[key]
        merged = stricter(key, current, candidate)
        if merged == current:
            if candidate != current:
                notes.append("ork-policy: ignoring looser %s value %s from %s "
                             "(keeping %s from %s)" % (kind, shown, where, fmt(current), why[key]))
            continue
        values[key] = merged
        why[key] = kind

    for note in notes:
        sys.stderr.write(note + "\n")
    return _with_why(values, why, source)
