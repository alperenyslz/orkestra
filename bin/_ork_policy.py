"""Shared policy helpers for ork-route, ork-gate, ork-fixbrief (imported, not executed).

Risky paths = built-in words (risky.txt in the kit root, matched against the path's words) + `risky_paths:`
globs from the project's .orkestra/config.md (case-insensitive fnmatch on the repo-relative path).
"""
import fnmatch, json, os, re, subprocess

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SMALL_DIFF = int(os.environ.get("ORK_SMALL_DIFF", "150"))
GATE_LINES = int(os.environ.get("ORK_GATE_LINES", "30"))


def git(wt, *a, check=False):
    p = subprocess.run(["git", "-C", wt, *a], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise SystemExit(f"ork: git {' '.join(a)} failed: {p.stderr.strip()}")
    return p.stdout.strip(), p.returncode


def main_root(path):
    common, rc = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.dirname(common) if rc == 0 and common else None


def cfg(path, key):
    """Full value of `key:` in the main repo's .orkestra/config.md ('' if missing or a <placeholder>)."""
    root = main_root(path) or path
    try:
        for line in open(os.path.join(root, ".orkestra", "config.md")):
            if line.startswith(key + ":"):
                v = line.split(":", 1)[1].strip()
                return "" if v.startswith("<") else v
    except OSError:
        pass
    return ""


def third_party(path):
    """Effective provider-neutral third-party switch: `third_party:` wins, `deepseek:` is the legacy alias.
    Returns the first token ('on' / 'off') or '' when neither key is set."""
    for key in ("third_party", "deepseek"):
        v = cfg(path, key).split()
        if v:
            return v[0]
    return ""


def risky_words():
    words = set()
    for p in (os.path.join(os.path.dirname(os.path.realpath(__file__)), "risky.txt"), os.path.join(KIT, "risky.txt")):
        if os.path.exists(p):
            for line in open(p):
                words.update(line.split("#", 1)[0].lower().split())
            break
    return words


def path_words(path):
    parts = re.split(r"[/._\-\s]+", path)
    out = []
    for p in parts:
        out += [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", p)]
    return out


def risky_patterns(path):
    """(builtin words, project globs from `risky_paths:`)"""
    return risky_words(), [g.lower() for g in cfg(path, "risky_paths").split()]


def risky_files(files, pats):
    words, globs = pats
    hit = []
    for f in files:
        if any(fnmatch.fnmatch(f.lower(), g) for g in globs) or words.intersection(path_words(f)):
            hit.append(f)
    return hit


def run_dir_of(path):
    m = re.search(r"^(.*/\.orkestra/runs/[^/]+)(/|$)", path)
    if m: return m.group(1)
    m = re.search(r"^(.*)/\.orkestra/wt/([^/]+)(/[^/]+)?/?$", path)
    if m: return f"{m.group(1)}/.orkestra/runs/{m.group(2)}"
    return None


def review_range(wt, base, rd, full=False):
    """Same rules as ork_review_range in _ork_common.sh. Returns dict kind/from/range/head/lines/files."""
    head, _ = git(wt, "rev-parse", "HEAD", check=True)
    last = ""
    lr = os.path.join(rd, "last_reviewed")
    if os.path.exists(lr): last = open(lr).read().strip()
    if full or not last:
        kind, frm = "full", base
    elif git(wt, "merge-base", "--is-ancestor", last, "HEAD")[1] != 0:
        kind, frm = "full", base
    elif last == head:
        kind, frm = "none", last
    else:
        kind, frm = "incremental", last
    rng = f"{frm}...HEAD"
    num, _ = git(wt, "diff", "--numstat", rng)
    lines, files = 0, []
    for row in num.splitlines():
        a, d, f = row.split("\t", 2)
        lines += (0 if a == "-" else int(a)) + (0 if d == "-" else int(d))
        files.append(f.split(" => ")[-1].rstrip("}"))
    return {"kind": kind, "from": frm, "range": rng, "head": head, "lines": lines, "files": files}


def latest_verify(rd, wt, head):
    """ork-verify check result for this worktree, only if it was taken at <head>."""
    p = os.path.join(rd, f"verify.{os.path.basename(wt.rstrip('/'))}.json")
    try:
        d = json.load(open(p))
    except (OSError, ValueError):
        return None
    return d if d.get("head") == head else None
