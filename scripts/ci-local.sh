#!/usr/bin/env bash
# ci-local.sh — run the same checks as .github/workflows/ci.yml without GitHub.
#
# Usage: bash scripts/ci-local.sh
# The gitleaks secret scan is skipped when gitleaks is not installed. It scans the
# working tree only (--no-git) unless CI_LOCAL_HISTORY=1, which scans git history.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
export ORK_SECRET_BACKENDS=file

work=$(mktemp -d "${TMPDIR:-/tmp}/ork-ci-local.XXXXXX")
trap 'rm -rf "$work"' EXIT
export HOME="$work/home"
export ORK_HOME="$work/ork-home"
export ORK_CONF="$work/conf"
mkdir -p "$HOME" "$ORK_CONF"
export PYTHONPYCACHEPREFIX="$work/pycache"

say() { printf 'ci-local: %s\n' "$*"; }

say "syntax check"
bash -n install.sh
bash -n scripts/ci-local.sh
for f in bin/*; do
  [ -f "$f" ] || continue
  first=$(head -n 1 "$f")
  case "$first" in
    *python*) python3 -m py_compile "$f" ;;
    *bash*|*/sh*) bash -n "$f" ;;
    *)
      case "$f" in
        *.py) python3 -m py_compile "$f" ;;
        *.sh) bash -n "$f" ;;
      esac
      ;;
  esac
done

say "tests"
python3 -m unittest discover -s tests -v

say "tests (flake check)"
python3 -m unittest discover -s tests -v

say "install smoke"
bash install.sh --local "$ROOT" --no-ripwire --no-setup
export PATH="$HOME/.local/bin:$PATH"
ork-doctor --report
ork-setup --print-answers-template > "$work/a.toml"
ork-setup --answers "$work/a.toml" --dry-run

if command -v gitleaks >/dev/null 2>&1; then
  if [ "${CI_LOCAL_HISTORY:-0}" = "1" ]; then
    say "secret scan (gitleaks, git history)"
    gitleaks detect --source . --config .gitleaks.toml --redact --verbose
  else
    say "secret scan (gitleaks, working tree only; set CI_LOCAL_HISTORY=1 to scan git history)"
    gitleaks detect --no-git --source . --config .gitleaks.toml --redact --verbose
  fi
else
  say "secret scan skipped: gitleaks is not installed"
fi

say "ok"
