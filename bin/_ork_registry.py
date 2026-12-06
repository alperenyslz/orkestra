#!/usr/bin/env python3
"""Instrument registry for the orkestra kit: one TOML file describes every instrument.

Resolution order (first hit wins):
  1. an explicit path argument,
  2. $ORK_INSTRUMENTS,
  3. $ORK_CONF/instruments.toml        ($ORK_CONF defaults to ~/.config/orkestra),
  4. <kit>/examples/instruments.example.toml  (kit = the parent directory of bin/).
With none of them present every ork-* command keeps its built-in behaviour, so a missing user
registry is never an error here: the shipped example is the last fallback.

Python API (imported by the other bin/ scripts; nobody parses TOML on their own):
  RegistryError                        raised by load() when the file cannot be read / is invalid
  load(path=None) -> {"source", "conductor", "instruments"}
  validate(raw) -> [str]               human-readable problems, [] when the raw TOML is fine
  instruments(reg, role=None, strength=None, enabled_only=True) -> [instrument dict]
                                       ordered by priority[strength], then file order
  get(reg, name) -> dict               KeyError for an unknown name
  by_tool(reg, tool_id) -> dict|None   the instrument whose tools list contains tool_id
  family_of(reg, tool_id) -> str       family via by_tool, else the tool id itself
  is_expensive(inst, model, effort)    fnmatch against models.expensive / efforts.expensive
  secret_names(inst) -> (env_var, keychain_service)

Every normalized instrument carries every key below (absent keys get the documented default) plus
"name" (its table name) and any extra keys the file had (e.g. description, secret_service).

TOML reading: tomllib on Python 3.11+, else the vendored tomli 2.0.1 in bin/_vendor (MIT).
"""
import fnmatch
import math
import os
import sys

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
EXAMPLE = os.path.join(KIT, "examples", "instruments.example.toml")
VENDOR = os.path.join(BIN, "_vendor")

KINDS = ("builtin", "claude-agent", "cli", "claude-code-proxy", "openai-api", "anthropic-api")
TIERS = ("free", "cheap", "subscription-limited")
POOLS = ("off", "auto")
CONDUCTOR_HOSTS = ("claude-code", "codex", "gemini")
STRENGTHS = ("ui", "ui-small", "backend-hard", "backend-medium", "backend-simple", "tests",
             "fix-loop", "text", "review-small", "review-large", "risky", "recon")

# Scalars copied from the file with their default when absent.
_SCALAR_DEFAULTS = (
    ("kind", ""),
    ("enabled", True),
    ("tier", "subscription-limited"),
    ("third_party", False),
    ("commits", True),
    ("timeout", 1800),
    ("command", ""),
    ("model_env", ""),
    ("effort_env", ""),
    ("justify_env", ""),
    ("run", ""),
    ("review", ""),
    ("base_url", ""),
    ("secret", ""),
    ("secret_service", ""),
    ("pool", "off"),
)
# Lists copied from the file (entry-wise strings) with their default when absent.
_LIST_DEFAULTS = (
    ("roles", ["code"]),
    ("strengths", []),
    ("accounts", []),
)
# Tables copied from the file with their default when absent.
_TABLE_DEFAULTS = (("priority", {}), ("strength_models", {}))


class RegistryError(Exception):
    """The registry file is missing, unreadable or invalid (load() raised)."""


class AmbiguousLookup(KeyError):
    """A name/label/tool lookup matched more than one instrument; the caller must use a canonical name."""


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


def resolve(path=None):
    """Absolute path of the registry file that load() would use; RegistryError when none exists."""
    candidates = []
    if path:
        candidates.append((os.path.expanduser(str(path)), True))
    else:
        env = os.environ.get("ORK_INSTRUMENTS", "")
        if env:
            candidates.append((os.path.expanduser(env), True))
        conf = os.environ.get("ORK_CONF") or os.path.expanduser("~/.config/orkestra")
        candidates.append((os.path.join(os.path.expanduser(conf), "instruments.toml"), False))
        candidates.append((EXAMPLE, False))
    for cand, required in candidates:
        if os.path.isfile(cand):
            return os.path.realpath(cand)
        if required:
            raise RegistryError("registry file not found: %s" % cand)
    raise RegistryError("no instrument registry found (looked for $ORK_INSTRUMENTS, "
                        "$ORK_CONF/instruments.toml and %s)" % EXAMPLE)


# --- validation ------------------------------------------------------------

def _is_bool(x):
    return isinstance(x, bool)


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_str_list(x):
    return isinstance(x, list) and all(isinstance(i, str) for i in x)


def _check_scalars(name, body, errors):
    for field, _default in _SCALAR_DEFAULTS:
        if field not in body:
            continue
        value = body[field]
        if field in ("enabled", "third_party", "commits"):
            if not _is_bool(value):
                errors.append("instrument %r: %s must be true or false" % (name, field))
        elif field == "timeout":
            if not _is_int(value) or value <= 0:
                errors.append("instrument %r: timeout must be a positive integer" % name)
        elif not isinstance(value, str):
            errors.append("instrument %r: %s must be a string" % (name, field))


def _check_lists(name, body, errors):
    for field, _default in _LIST_DEFAULTS:
        if field in body and not _is_str_list(body[field]):
            errors.append("instrument %r: %s must be a list of strings" % (name, field))


def _check_tables(name, body, errors):
    if "tools" in body and not _is_str_list(body["tools"]):
        errors.append("instrument %r: tools must be a list of strings" % name)
    if "label" in body and not isinstance(body["label"], str):
        errors.append("instrument %r: label must be a string" % name)
    if "family" in body and not isinstance(body["family"], str):
        errors.append("instrument %r: family must be a string" % name)
    for field in ("models", "efforts"):
        if field not in body:
            continue
        value = body[field]
        if not isinstance(value, dict):
            errors.append("instrument %r: %s must be a table" % (name, field))
            continue
        if "default" in value and not isinstance(value["default"], str):
            errors.append("instrument %r: %s.default must be a string" % (name, field))
        if "expensive" in value and not _is_str_list(value["expensive"]):
            errors.append("instrument %r: %s.expensive must be a list of strings" % (name, field))


def _check_vocab(name, body, errors):
    kind = body.get("kind")
    if kind is None:
        errors.append("instrument %r: kind is required (%s)" % (name, " | ".join(KINDS)))
    elif not isinstance(kind, str):
        errors.append("instrument %r: kind must be a string" % name)
    elif kind not in KINDS:
        errors.append("instrument %r: unknown kind %r (expected one of %s)"
                      % (name, kind, ", ".join(KINDS)))
    tier = body.get("tier")
    if tier is not None:
        if not isinstance(tier, str):
            errors.append("instrument %r: tier must be a string" % name)
        elif tier not in TIERS:
            errors.append("instrument %r: unknown tier %r (expected one of %s)"
                          % (name, tier, ", ".join(TIERS)))
    pool = body.get("pool")
    if pool is not None:
        if not isinstance(pool, str):
            errors.append("instrument %r: pool must be a string" % name)
        elif pool not in POOLS:
            errors.append("instrument %r: unknown pool %r (expected one of %s)"
                          % (name, pool, ", ".join(POOLS)))
    strengths = body.get("strengths")
    if strengths is not None and isinstance(strengths, list):
        for s in strengths:
            if not isinstance(s, str):
                errors.append("instrument %r: strengths must be strings" % name)
            elif s not in STRENGTHS:
                errors.append("instrument %r: unknown strength %r (expected one of %s)"
                              % (name, s, ", ".join(STRENGTHS)))
    strength_models = body.get("strength_models")
    if strength_models is not None:
        if not isinstance(strength_models, dict):
            errors.append("instrument %r: strength_models must be a table of strength = model string" % name)
        else:
            for s, model in strength_models.items():
                if s not in STRENGTHS:
                    errors.append("instrument %r: strength_models names unknown strength %r" % (name, s))
                if not isinstance(model, str):
                    errors.append("instrument %r: strength_models[%r] must be a string" % (name, s))
    price = body.get("price")
    if price is not None:
        if not isinstance(price, dict):
            errors.append("instrument %r: price must be a table { input = USD/M, output = USD/M }" % name)
        else:
            for k, v in price.items():
                if k not in ("input", "output", "cache_hit"):
                    errors.append("instrument %r: price has unknown key %r" % (name, k))
                elif isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    errors.append("instrument %r: price.%s must be a finite, non-negative number" % (name, k))
            for k in ("input", "output"):
                if k not in price:
                    errors.append("instrument %r: price needs %s" % (name, k))
    priority = body.get("priority")
    if priority is not None:
        if not isinstance(priority, dict):
            errors.append("instrument %r: priority must be a table of strength = integer" % name)
        else:
            for s, rank in priority.items():
                if s not in STRENGTHS:
                    errors.append("instrument %r: priority names unknown strength %r" % (name, s))
                if not _is_int(rank):
                    errors.append("instrument %r: priority[%r] must be an integer" % (name, s))


def _newline_paths(value, path):
    """`path` (and nested paths) of every string in `value` that holds a newline."""
    if isinstance(value, str):
        if "\n" in value or "\r" in value:
            yield path
    elif isinstance(value, list):
        for index, item in enumerate(value):
            for found in _newline_paths(item, "%s[%d]" % (path, index)):
                yield found
    elif isinstance(value, dict):
        for key, item in value.items():
            for found in _newline_paths(item, "%s.%s" % (path, key)):
                yield found


def _check_newlines(name, body, errors):
    # One `key<TAB>value` line per field: a newline would truncate it, and ork-run renders the
    # cut template with bash -c (unexpected EOF). Reject it here so setup and every loader agree.
    # Check the normalized instrument, which is what `ork-registry` dumps: the table name is
    # included and wins over a body `name` key, while fields validation ignores are not dumped.
    try:
        inst = _normalize(name, body)
    except (TypeError, ValueError):
        # A malformed field type is already reported; fall back to the raw fields minus the
        # shadowed `name` so this check never turns an invalid registry into a crash.
        inst = dict(body)
        inst.pop("name", None)
        inst["name"] = name
    for field, value in inst.items():
        for path in _newline_paths(value, field):
            errors.append("instrument '%s' field '%s' contains a newline; "
                          "put multi-line commands in a script and call it" % (name, path))


def _check_kind_requirements(name, body, errors):
    kind = body.get("kind")
    if kind == "cli" and not (isinstance(body.get("run"), str) and body.get("run").strip()):
        errors.append("instrument %r: kind 'cli' needs a non-empty run template" % name)
    if kind == "builtin" and not (isinstance(body.get("command"), str) and body.get("command").strip()):
        errors.append("instrument %r: kind 'builtin' needs a command (a script in bin/)" % name)


def validate(raw):
    """Every problem in a raw registry dict, as human-readable strings ([] = valid)."""
    errors = []
    if not isinstance(raw, dict):
        return ["registry must be a TOML table"]
    conductor = raw.get("conductor")
    if conductor is not None:
        if not isinstance(conductor, dict):
            errors.append("[conductor] must be a table")
        else:
            host = conductor.get("host")
            if host is None:
                errors.append("[conductor] host is required (%s)" % " | ".join(CONDUCTOR_HOSTS))
            elif not isinstance(host, str):
                errors.append("[conductor] host must be a string")
            elif host not in CONDUCTOR_HOSTS:
                errors.append("[conductor] unknown host %r (expected one of %s)"
                              % (host, ", ".join(CONDUCTOR_HOSTS)))
    instruments = raw.get("instrument")
    if instruments is None:
        return errors
    if not isinstance(instruments, dict):
        return errors + ["[instrument] must be a table of [instrument.<name>] tables"]
    for name, body in instruments.items():
        if not isinstance(body, dict):
            errors.append("instrument %r: must be a table" % (name,))
            continue
        _check_vocab(name, body, errors)
        _check_scalars(name, body, errors)
        _check_lists(name, body, errors)
        _check_tables(name, body, errors)
        _check_kind_requirements(name, body, errors)
        _check_newlines(name, body, errors)
    return errors


# --- normalization ---------------------------------------------------------

def _normalize(name, body):
    inst = {"name": name}
    inst["kind"] = body.get("kind", "")
    inst["label"] = body.get("label") or name
    inst["family"] = body.get("family") or name
    for field, default in _SCALAR_DEFAULTS:
        inst[field] = body[field] if field in body else default
    # builtin third-party APIs (ork-ds: DeepSeek/Deploy, ork-or) are third party unless the entry says otherwise
    if (inst["kind"] == "builtin" and "third_party" not in body
            and os.path.basename(str(inst["command"])) in ("ork-ds", "ork-or")):
        inst["third_party"] = True
    for field, default in _LIST_DEFAULTS:
        inst[field] = list(body[field]) if field in body else list(default)
    inst["tools"] = list(body["tools"]) if "tools" in body else [name]
    for field, default in _TABLE_DEFAULTS:
        inst[field] = dict(body[field]) if field in body else dict(default)
    for field in ("models", "efforts"):
        merged = {"default": "", "expensive": []}
        raw = body.get(field)
        if isinstance(raw, dict):
            merged.update(raw)
            merged["default"] = raw.get("default", "")
            merged["expensive"] = list(raw.get("expensive", []))
        inst[field] = merged
    # keep extra keys the file may carry (description, usage_probe, ...) without letting them
    # shadow the normalized ones
    for key, value in body.items():
        if key not in inst:
            inst[key] = value
    return inst


def _normalize_conductor(raw):
    conductor = raw.get("conductor") if isinstance(raw, dict) else None
    out = {"host": "claude-code"}
    if isinstance(conductor, dict):
        out.update(conductor)
    return out


def load(path=None):
    """Parse + validate the registry; RegistryError listing every problem, or the registry dict."""
    src = resolve(path)
    try:
        with open(src, "rb") as fh:
            raw = _toml().load(fh)
    except OSError as exc:
        raise RegistryError("cannot read registry %s: %s" % (src, exc))
    except Exception as exc:  # TOMLDecodeError lives in tomllib/tomli, no shared base
        raise RegistryError("invalid TOML in %s: %s" % (src, exc))
    if not isinstance(raw, dict):
        raise RegistryError("invalid registry %s: the file must be a TOML table" % src)
    errors = validate(raw)
    if errors:
        raise RegistryError("invalid instrument registry %s:\n  %s" % (src, "\n  ".join(errors)))
    instruments = raw.get("instrument") or {}
    return {
        "source": src,
        "conductor": _normalize_conductor(raw),
        "instruments": dict((name, _normalize(name, body)) for name, body in instruments.items()),
    }


# --- queries ---------------------------------------------------------------

def instruments(reg, role=None, strength=None, enabled_only=True):
    """Instruments matching the filters, ordered by priority[strength] then file order."""
    picked = []
    for index, inst in enumerate(reg.get("instruments", {}).values()):
        if enabled_only and not inst.get("enabled", True):
            continue
        if role is not None and role not in inst.get("roles", ()):
            continue
        if strength is not None and strength not in inst.get("strengths", ()):
            continue
        rank = None
        if strength is not None:
            rank = inst.get("priority", {}).get(strength)
        picked.append((0, rank, index, inst) if _is_int(rank) else (1, 0, index, inst))
    picked.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in picked]


def get(reg, name):
    """The normalized instrument named `name`; KeyError when it does not exist.

    Also resolves a display label (case-insensitive) or a tool id to the registry name, so the
    `owner` value ork-route prints (e.g. ``DeepSeek``) works directly with ``ork-registry get``
    and ``ork-run``. A label (or case-insensitive name, or tool id) shared by more than one
    instrument is rejected with AmbiguousLookup: silently returning the first would let a plan row
    dispatch the wrong instrument. A case-insensitive name is only accepted when no label collides
    with it either, so the name and label matches are checked together.
    """
    instruments = reg.get("instruments", {})
    if name in instruments:
        return instruments[name]
    low = name.lower()
    # One pass over names AND labels: a case-insensitive name match is only safe when no label (of any
    # instrument, including this one) collides with it, so both kinds of match must be counted together.
    by_name_or_label = {}
    for inst in instruments.values():
        if inst["name"].lower() == low or inst.get("label", "").lower() == low:
            by_name_or_label.setdefault(inst["name"], inst)
    if len(by_name_or_label) == 1:
        return next(iter(by_name_or_label.values()))
    if len(by_name_or_label) > 1:
        raise AmbiguousLookup("%r matches %d instruments by name or label (%s); use the canonical name"
                              % (name, len(by_name_or_label), ", ".join(sorted(by_name_or_label))))
    by_tool = [inst for inst in instruments.values()
               if any(tool.lower() == low for tool in inst.get("tools", ()))]
    if len(by_tool) == 1:
        return by_tool[0]
    if len(by_tool) > 1:
        raise AmbiguousLookup("tool %r matches %d instruments (%s); use the canonical name"
                              % (name, len(by_tool), ", ".join(sorted(i["name"] for i in by_tool))))
    raise KeyError(name)


def by_tool(reg, tool_id):
    """The first instrument (file order) whose tools list contains `tool_id`, else None."""
    for inst in reg.get("instruments", {}).values():
        if tool_id in inst.get("tools", ()):
            return inst
    return None


def family_of(reg, tool_id):
    """Model family for a tool id (for the review rule); unknown tools map to themselves."""
    inst = by_tool(reg, tool_id)
    return inst["family"] if inst else tool_id


def is_expensive(inst, model, effort):
    """True when model/effort matches the instrument's expensive globs (fnmatch)."""
    model = model or ""
    effort = effort or ""
    for glob in inst.get("models", {}).get("expensive", ()):
        if model and fnmatch.fnmatch(model, glob):
            return True
    for glob in inst.get("efforts", {}).get("expensive", ()):
        if effort and fnmatch.fnmatch(effort, glob):
            return True
    return False


def secret_names(inst):
    """(env var name, macOS Keychain service) for an instrument's API secret."""
    env_var = inst.get("secret") or ""
    service = inst.get("secret_service") or "orkestra-" + inst.get("name", "")
    return env_var, service
