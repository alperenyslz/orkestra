#!/usr/bin/env python3
"""Per-instrument account pool (helper, not a command).
  _ork_accounts.py <instrument> list                 name<TAB>home<TAB>busy<TAB>calls_5h<TAB>cool_left_min
  _ork_accounts.py <instrument> pick <want> [skip]   name<TAB>home  (want = auto | <name>)
  _ork_accounts.py <instrument> cool <name> <min>
  _ork_accounts.py <instrument> home <name>          home dir of one account
  _ork_accounts.py <instrument> add <name>           create the home (0700), print the sign-in command
Accounts: "a" = $HOME (default login); extra = $ORK_CONF/accounts/<instrument>/<name>/. For agy the legacy
  $ORK_CONF/agy-<name>/ homes (holding a token file) are found too.
Pool (registry `pool`, env ORK_<INSTRUMENT>_POOL=auto|off overrides): off = pick returns <want> if named, else "a";
  auto = not cooled, then least busy, then fewest calls in 5h. State: $ORK_CONF/accounts/<instrument>/.state/{busy,cool}."""
import json, os, re, sys, time, datetime

CONF = os.environ.get("ORK_CONF") or os.path.expanduser("~/.config/orkestra")
TOKEN = ".gemini/antigravity-cli/antigravity-oauth-token"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _inst_cfg(inst):
    """(pool, tools) from the registry; defaults when there is none or it fails to load."""
    pool, tools = "off", [inst]
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import _ork_registry
        i = _ork_registry.get(_ork_registry.load(), inst)
        pool, tools = i.get("pool") or "off", i.get("tools") or [inst]
    except Exception:
        if inst == "agy":
            tools = ["agy", "agy-review"]
    return pool, tools


def pool_mode(inst):
    env = os.environ.get("ORK_%s_POOL" % re.sub(r"[^A-Za-z0-9]", "_", inst).upper(), "").strip().lower()
    return env if env in ("auto", "off") else _inst_cfg(inst)[0]


def base(inst):
    return os.path.join(CONF, "accounts", inst)


def state_dirs(inst, kind):
    """First = where we write; the rest are legacy read-only locations."""
    d = [os.path.join(base(inst), ".state", kind)]
    if inst == "agy":
        d.append(os.path.join(CONF, "agy_" + kind))
    return d


def accounts(inst):
    out = [("a", os.path.expanduser("~"))]
    seen = {"a"}
    b = base(inst)
    for d in sorted(os.listdir(b)) if os.path.isdir(b) else []:
        p = os.path.join(b, d)
        if not d.startswith(".") and os.path.isdir(p) and d not in seen:
            out.append((d, p)); seen.add(d)
    if inst == "agy":
        for d in sorted(os.listdir(CONF)) if os.path.isdir(CONF) else []:
            p = os.path.join(CONF, d)
            if d.startswith("agy-") and d[4:] not in seen and os.path.isfile(os.path.join(p, TOKEN)):
                out.append((d[4:], p)); seen.add(d[4:])
    return out


def busy(inst, name):
    n = 0
    for bd in state_dirs(inst, "busy"):
        if not os.path.isdir(bd):
            continue
        for f in os.listdir(bd):
            acc, _, pid = f.rpartition(".")
            if acc != name:
                continue
            try:
                os.kill(int(pid), 0); n += 1
            except (ValueError, ProcessLookupError):
                try: os.remove(os.path.join(bd, f))
                except OSError: pass
            except PermissionError:
                n += 1
    return n


def cool_left(inst, name):
    best = 0
    for cd in state_dirs(inst, "cool"):
        try: until = float(open(os.path.join(cd, name)).read().strip())
        except (OSError, ValueError): continue
        best = max(best, int((until - time.time()) // 60) + (1 if until > time.time() else 0))
    return max(0, best)


def calls_5h(inst):
    c, since = {}, time.time() - 5 * 3600
    tools = set(_inst_cfg(inst)[1])
    try:
        for line in open(os.path.join(CONF, "usage.jsonl")):
            try: u = json.loads(line)
            except ValueError: continue
            if not isinstance(u, dict) or u.get("tool") not in tools: continue
            try: ts = datetime.datetime.strptime(u["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
            except (KeyError, ValueError): continue
            if ts >= since:
                a = u.get("account", "a"); c[a] = c.get(a, 0) + 1
    except OSError: pass
    return c


def valid_name(n):
    return bool(NAME_RE.match(n)) and n != "a"


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    inst, cmd = argv[0], argv[1]
    if not NAME_RE.match(inst):
        sys.exit("bad instrument name")
    args = argv[2:]
    if cmd == "list":
        calls = calls_5h(inst)
        for n, h in accounts(inst):
            print("%s\t%s\t%d\t%d\t%d" % (n, h, busy(inst, n), calls.get(n, 0), cool_left(inst, n)))
    elif cmd == "pick":
        want = args[0] if args else "auto"
        skip = args[1] if len(args) > 1 else ""
        accs = accounts(inst)
        if want not in ("", "auto"):
            hit = [a for a in accs if a[0] == want]
            if not hit: sys.exit("unknown %s account '%s'. known: %s" % (inst, want, " ".join(n for n, _ in accs)))
            print("\t".join(hit[0])); return
        if pool_mode(inst) != "auto":
            print("\t".join(accs[0])); return
        calls = calls_5h(inst)
        pool = [a for a in accs if a[0] != skip]
        if not pool: sys.exit(1)
        pool.sort(key=lambda a: (cool_left(inst, a[0]) > 0, cool_left(inst, a[0]), busy(inst, a[0]), calls.get(a[0], 0), a[0]))
        print("\t".join(pool[0]))
    elif cmd == "cool":
        if len(args) < 2 or not valid_name(args[0]) and args[0] != "a": sys.exit(__doc__)
        cd = state_dirs(inst, "cool")[0]
        os.makedirs(cd, exist_ok=True)
        with open(os.path.join(cd, args[0]), "w") as f: f.write(str(time.time() + 60 * float(args[1])))
    elif cmd == "home":
        if not args: sys.exit(__doc__)
        hit = [a for a in accounts(inst) if a[0] == args[0]]
        if not hit: sys.exit("unknown %s account '%s'" % (inst, args[0]))
        print(hit[0][1])
    elif cmd == "add":
        if not args or not valid_name(args[0]): sys.exit("add <name>: letters, digits, _ . - (not 'a')")
        name = args[0]
        home = os.path.join(base(inst), name)
        os.makedirs(os.path.join(CONF, "accounts"), exist_ok=True)
        os.makedirs(base(inst), exist_ok=True)
        os.makedirs(home, mode=0o700, exist_ok=True)
        os.chmod(home, 0o700)
        gc, link = os.path.expanduser("~/.gitconfig"), os.path.join(home, ".gitconfig")
        if os.path.exists(gc) and not os.path.lexists(link):
            os.symlink(gc, link)
        print("account '%s' home: %s" % (name, home))
        print("sign in once with:  HOME=%s %s" % (home, inst))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
