#!/usr/bin/env bash
# install.sh — install the Orkestra kit without sudo.
#
# Clones (or fast-forwards) the kit into --home, symlinks every bin/ork-*
# command into --bin-dir, optionally vendors ripwire, then hands over to
# ork-setup. Refuses (exit 10) to touch a directory that is not our checkout.
set -euo pipefail

REPO_DEFAULT="https://github.com/alperenyslz/orkestra.git"
RIPWIRE_VERSION="0.7.0"

HOME_DIR="${ORK_HOME:-${HOME:-}/.orkestra}"
BIN_DIR="${HOME:-}/.local/bin"
REPO="$REPO_DEFAULT"
LOCAL=""
REF=""
DO_RIPWIRE=1
DO_SETUP=1
UNINSTALL=0

usage() {
  printf '%s\n' \
    'usage: ./install.sh [options]' \
    '' \
    'Install Orkestra into a kit directory and link its commands onto PATH.' \
    '' \
    'Options:' \
    '  --home DIR       kit directory (default: $ORK_HOME or ~/.orkestra)' \
    '  --repo URL       git remote to clone (default: https://github.com/alperenyslz/orkestra.git)' \
    '  --local PATH     copy/clone from a local checkout instead of --repo (offline installs)' \
    '  --ref REF        git ref (branch, tag or commit) to install' \
    '  --bin-dir DIR    where to put the command symlinks (default: ~/.local/bin)' \
    '  --no-ripwire     do not download the optional ripwire vendor binary' \
    '  --no-setup       do not exec ork-setup at the end' \
    '  --uninstall      remove the symlinks that point into the kit (keeps the kit)' \
    '  -h, --help       show this help' \
    '' \
    'Offline install (no network): --local PATH --no-ripwire' \
    '' \
    'Exit codes: 0 ok, 1 error, 2 bad usage, 4 missing tool,' \
    '            10 refused to touch an unrelated or dirty directory.'
}

info() { printf '%s\n' "$*"; }
warn() { printf 'install.sh: warning: %s\n' "$*" >&2; }
die() {
  _code=$1
  shift
  printf 'install.sh: %s\n' "$*" >&2
  exit "$_code"
}

usage_error() {
  printf 'install.sh: %s\n' "$*" >&2
  printf "Try './install.sh --help'.\n" >&2
  exit 2
}

install_hints() {
  printf '%s\n' \
    'Install hints:' \
    '  macOS (Homebrew):     brew install git python' \
    '  Debian/Ubuntu (apt):  sudo apt-get update && sudo apt-get install -y git python3 procps' \
    '  (bash ships with macOS and Debian/Ubuntu; no sudo is needed for this installer.)' >&2
}

expand_home() {
  case "$1" in
    "~") printf '%s\n' "$HOME" ;;
    "~/"*) printf '%s/%s\n' "$HOME" "${1#\~/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

absolutize() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$PWD" "$1" ;;
  esac
}

canonical_path() {
  # Best-effort physical absolute path; never fails the script.
  _p=$1
  [ -n "$_p" ] || { printf '\n'; return 0; }
  case "$_p" in
    /*) ;;
    *) _p="$PWD/$_p" ;;
  esac
  if [ -d "$_p" ]; then
    ( cd "$_p" 2>/dev/null && pwd -P ) || printf '%s\n' "$_p"
  elif [ -e "$_p" ] || [ -L "$_p" ]; then
    _d=$(dirname "$_p")
    _b=$(basename "$_p")
    if [ -d "$_d" ]; then
      printf '%s/%s\n' "$(cd "$_d" 2>/dev/null && pwd -P)" "$_b"
    else
      printf '%s\n' "$_p"
    fi
  else
    printf '%s\n' "$_p"
  fi
}

normalize_url() {
  _u=$1
  [ -n "$_u" ] || { printf '\n'; return 0; }
  while [ "${_u%/}" != "$_u" ]; do _u=${_u%/}; done
  case "$_u" in
    *.git) _u=${_u%.git} ;;
  esac
  printf '%s\n' "$_u"
}

redact_url() {
  # scheme://user:secret@host/... -> scheme://host/... Strip everything up to the LAST '@' so an unescaped '@'
  # (or '/') inside a password leaks no fragment. Only for displaying stored remotes, never for rejected input.
  case "$1" in
    *://*@*) printf '%s://%s\n' "${1%%://*}" "${1##*@}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

has_url_credentials() {
  # http(s)/ftp with any userinfo, or any other scheme with user:password@ in the authority.
  # Trim surrounding whitespace first so a pasted " https://user:secret@..." is still caught.
  _url=${1#"${1%%[![:space:]]*}"}
  _url=${_url%"${_url##*[![:space:]]}"}
  _rest=${_url#*://}
  [ "$_rest" != "$_url" ] || return 1
  _scheme=$(printf '%s' "${_url%%://*}" | tr '[:upper:]' '[:lower:]')
  case "$_scheme://$_rest" in
    http://*@*|https://*@*|ftp://*@*|ftps://*@*) return 0 ;;
  esac
  _auth=${_rest%%/*}
  case "$_auth" in
    *@*) ;;
    *) return 1 ;;
  esac
  case "${_auth%@*}" in
    *:*) return 0 ;;
  esac
  return 1
}

display_path() {
  # Prefer $HOME/... in printed PATH snippets.
  case "$1" in
    "$HOME"/*) printf '$HOME/%s\n' "${1#"$HOME"/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

# --- parse arguments ---------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    --home)
      [ $# -ge 2 ] || usage_error "--home requires a directory"
      HOME_DIR=$2; shift 2 ;;
    --home=*) HOME_DIR=${1#*=}; shift ;;
    --repo)
      [ $# -ge 2 ] || usage_error "--repo requires a URL"
      REPO=$2; shift 2 ;;
    --repo=*) REPO=${1#*=}; shift ;;
    --local)
      [ $# -ge 2 ] || usage_error "--local requires a path"
      LOCAL=$2; shift 2 ;;
    --local=*) LOCAL=${1#*=}; shift ;;
    --ref)
      [ $# -ge 2 ] || usage_error "--ref requires a ref"
      REF=$2; shift 2 ;;
    --ref=*) REF=${1#*=}; shift ;;
    --bin-dir)
      [ $# -ge 2 ] || usage_error "--bin-dir requires a directory"
      BIN_DIR=$2; shift 2 ;;
    --bin-dir=*) BIN_DIR=${1#*=}; shift ;;
    --no-ripwire) DO_RIPWIRE=0; shift ;;
    --no-setup) DO_SETUP=0; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) usage_error "unknown option: $1" ;;
    *) usage_error "unexpected argument: $1" ;;
  esac
done
[ $# -eq 0 ] || usage_error "unexpected argument: $1"

if has_url_credentials "$REPO"; then
  die 2 "--repo URL contains credentials; remove them (use a credential helper or an ssh remote instead)"
fi

HOME_DIR=$(absolutize "$(expand_home "$HOME_DIR")")
BIN_DIR=$(absolutize "$(expand_home "$BIN_DIR")")

# --- uninstall (needs only bash) --------------------------------------------
if [ "$UNINSTALL" -eq 1 ]; then
  home_c=$(canonical_path "$HOME_DIR")
  removed=0
  if [ -d "$BIN_DIR" ]; then
    for entry in "$BIN_DIR"/*; do
      [ -e "$entry" ] || [ -L "$entry" ] || continue
      [ -L "$entry" ] || continue
      target=$(readlink "$entry")
      case "$target" in
        /*) abs=$target ;;
        *) abs="$BIN_DIR/$target" ;;
      esac
      abs_c=$(canonical_path "$abs")
      case "$abs_c" in
        "$home_c"/*)
          rm -f "$entry"
          info "removed $entry"
          removed=$((removed + 1))
          ;;
      esac
    done
  fi
  info "Removed $removed Orkestra link(s) from $BIN_DIR."
  info "The kit directory was left in place. To delete it yourself:"
  info "  rm -rf '$HOME_DIR'"
  exit 0
fi

# --- required tools ----------------------------------------------------------
missing=0
for tool in git python3 bash; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    printf 'install.sh: missing required tool: %s\n' "$tool" >&2
    missing=1
  fi
done
if [ "$missing" -ne 0 ]; then
  install_hints
  exit 4
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 9) else 1)' 2>/dev/null; then
  printf 'install.sh: python3 >= 3.9 is required (found: %s)\n' "$(python3 --version 2>&1 || true)" >&2
  install_hints
  exit 4
fi
if [ -n "$LOCAL" ]; then
  LOCAL=$(absolutize "$(expand_home "$LOCAL")")
  [ -d "$LOCAL" ] || die 1 "--local path does not exist: $LOCAL"
  git -C "$LOCAL" rev-parse --git-dir >/dev/null 2>&1 \
    || die 1 "--local path is not a git checkout: $LOCAL"
fi

is_git_checkout() {
  _top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || return 1
  [ "$(canonical_path "$_top")" = "$(canonical_path "$1")" ]
}

origin_matches() {
  _origin=$(git -C "$1" config --get remote.origin.url 2>/dev/null || true)
  [ -n "$_origin" ] || return 1
  if [ -n "$LOCAL" ]; then
    [ "$(canonical_path "$LOCAL")" = "$(canonical_path "$_origin")" ]
  else
    [ "$(normalize_url "$REPO")" = "$(normalize_url "$_origin")" ]
  fi
}

checkout_ref() {
  _dir=$1
  if git -C "$_dir" rev-parse --verify --quiet "refs/remotes/origin/$REF" >/dev/null 2>&1; then
    # a branch: check it out, then fast-forward the local branch to the fetched origin/<ref>
    git -C "$_dir" checkout --quiet "$REF" 2>/dev/null || return 1
    if git -C "$_dir" rev-parse --verify --quiet "refs/heads/$REF" >/dev/null 2>&1; then
      git -C "$_dir" merge --ff-only --quiet "origin/$REF" >/dev/null 2>&1 || return 1
    fi
    return 0
  fi
  git -C "$_dir" checkout --quiet "$REF" 2>/dev/null && return 0
  git -C "$_dir" fetch --quiet origin "$REF" 2>/dev/null || true
  git -C "$_dir" checkout --quiet FETCH_HEAD 2>/dev/null && return 0
  return 1
}

# --- clone or fast-forward the kit ------------------------------------------
if [ -e "$HOME_DIR" ] || [ -L "$HOME_DIR" ]; then
  [ -d "$HOME_DIR" ] || die 10 "$HOME_DIR exists and is not a directory; refusing to touch it (use --home DIR)"
  is_git_checkout "$HOME_DIR" \
    || die 10 "$HOME_DIR exists but is not a git checkout; refusing to modify it (choose another --home DIR)"
  origin_matches "$HOME_DIR" \
    || die 10 "$HOME_DIR is a git checkout of '$(redact_url "$(git -C "$HOME_DIR" config --get remote.origin.url 2>/dev/null || true)")', not '$(redact_url "${LOCAL:-$REPO}")'; refusing to modify it (choose another --home DIR)"
  if [ -n "$(git -C "$HOME_DIR" status --porcelain 2>/dev/null)" ]; then
    die 10 "$HOME_DIR has local changes; refusing to modify it (commit/stash them or choose another --home DIR)"
  fi
  if [ -n "$REF" ]; then
    git -C "$HOME_DIR" fetch --quiet origin 2>/dev/null || die 1 "git fetch failed in $HOME_DIR"
    checkout_ref "$HOME_DIR" || die 1 "cannot checkout '$REF' in $HOME_DIR"
  else
    git -C "$HOME_DIR" pull --ff-only --quiet 2>/dev/null || die 1 "git pull --ff-only failed in $HOME_DIR"
  fi
  info "updated $HOME_DIR"
else
  src=$REPO
  [ -n "$LOCAL" ] && src=$LOCAL
  git clone --quiet "$src" "$HOME_DIR" || die 1 "git clone of '$(redact_url "$src")' failed"
  if [ -n "$REF" ]; then
    checkout_ref "$HOME_DIR" || die 1 "cannot checkout '$REF' in $HOME_DIR"
  fi
  info "cloned $(redact_url "$src") into $HOME_DIR"
fi

# --- link bin/ork-* into BIN_DIR --------------------------------------------
mkdir -p "$BIN_DIR" || die 1 "cannot create $BIN_DIR"
linked=0
skipped=0
for src in "$HOME_DIR"/bin/ork-*; do
  [ -e "$src" ] || continue
  name=$(basename "$src")
  dest="$BIN_DIR/$name"
  if [ -L "$dest" ]; then
    rm -f "$dest"
  elif [ -e "$dest" ]; then
    warn "$dest exists and is not a symlink; leaving it untouched"
    skipped=$((skipped + 1))
    continue
  fi
  ln -s "$src" "$dest" || die 1 "cannot create symlink $dest"
  linked=$((linked + 1))
done
if [ "$skipped" -gt 0 ]; then
  info "linked $linked command(s) into $BIN_DIR ($skipped existing file(s) left untouched)"
else
  info "linked $linked command(s) into $BIN_DIR"
fi

case ":${PATH:-}:" in
  *":$BIN_DIR:"*) ;;
  *)
    printf '\n%s is not on your PATH. Add this line:\n' "$BIN_DIR"
    printf '  bash (~/.bashrc):  export PATH="%s:$PATH"\n' "$(display_path "$BIN_DIR")"
    printf '  zsh  (~/.zshrc):   export PATH="%s:$PATH"\n' "$(display_path "$BIN_DIR")"
    ;;
esac

# --- optional ripwire vendoring ---------------------------------------------
sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 "$1" | awk '{print $NF}'
  else
    printf '\n'
  fi
}

symlink_into_kit() {
  # $1 symlink, $2 canonical kit dir: true only when the whole link chain ends inside the kit.
  # Resolve hop by hop (readlink -f is not portable on macOS) so a link that leaves the kit
  # through another link is not mistaken for a kit-owned entry.
  _cur=$1
  _hops=0
  while [ -L "$_cur" ]; do
    _t=$(readlink "$_cur") || return 1
    case "$_t" in
      /*) _cur=$_t ;;
      *) _cur="$(dirname "$_cur")/$_t" ;;
    esac
    _hops=$((_hops + 1))
    [ "$_hops" -le 40 ] || return 1
  done
  case "$(canonical_path "$_cur")" in
    "$2"/*) return 0 ;;
  esac
  return 1
}

setup_ripwire() {
  [ "$DO_RIPWIRE" -eq 1 ] || return 0
  _os=$(uname -s 2>/dev/null | tr '[:upper:]' '[:lower:]')
  case "$_os" in
    darwin|linux) ;;
    *) warn "ripwire: unsupported OS '$_os'; skipping"; return 0 ;;
  esac
  _arch=$(uname -m 2>/dev/null || true)
  case "$_arch" in
    x86_64|amd64) _arch=x86_64 ;;
    arm64|aarch64) _arch=arm64 ;;
    *) warn "ripwire: unsupported architecture '$_arch'; skipping"; return 0 ;;
  esac

  # Map uname names onto the release asset names (macos/linux + arm64/x64).
  # There is no Intel macOS asset, so that combination is skipped.
  case "${_os}-${_arch}" in
    darwin-arm64)  _plat=macos-arm64 ;;
    linux-x86_64)  _plat=linux-x64 ;;
    linux-arm64)   _plat=linux-arm64 ;;
    darwin-x86_64) warn "no ripwire build for darwin-x86_64; skipping"; return 0 ;;
    *)             warn "no ripwire build for ${_os}-${_arch}; skipping"; return 0 ;;
  esac

  # Pinned SHA256 of the release tarballs (from the GitHub release API).
  case "$_plat" in
    macos-arm64) _sha=32e0fcd96ece495b7ab23274e5f14d9d275767ab498299c3c2cd49379e1fcff7 ;;
    linux-arm64) _sha=127e79428f0f0b7eeffedeee7b462c041c7066e8c645702999be8903ea659f6d ;;
    linux-x64)   _sha=480494c9a0606088bec95f9fcceca82add9e5c9e3e98b60961fba012773117a3 ;;
    *)           warn "no ripwire build for ${_os}-${_arch}; skipping"; return 0 ;;
  esac
  # Tests only: override the pinned hash with one for a locally built tarball.
  if [ -n "${ORK_TEST_RIPWIRE_SHA:-}" ]; then
    _sha=$ORK_TEST_RIPWIRE_SHA
  fi

  command -v curl >/dev/null 2>&1 || { warn "ripwire: curl not found; skipping"; return 0; }
  command -v tar >/dev/null 2>&1 || { warn "ripwire: tar not found; skipping"; return 0; }

  _url="https://github.com/redhat-et/ripwire/releases/download/v${RIPWIRE_VERSION}/ripwire-${RIPWIRE_VERSION}-${_plat}.tar.gz"
  _tmp=$(mktemp -d 2>/dev/null || true)
  [ -n "$_tmp" ] || { warn "ripwire: mktemp failed; skipping"; return 0; }
  if ! curl -fsSL --retry 2 -o "$_tmp/ripwire.tar.gz" "$_url"; then
    warn "ripwire: download failed ($_url); skipping"
    rm -rf "$_tmp"
    return 0
  fi
  _actual=$(sha256_of "$_tmp/ripwire.tar.gz")
  if [ -z "$_actual" ]; then
    warn "ripwire: no SHA256 tool (sha256sum/shasum/openssl); skipping"
    rm -rf "$_tmp"
    return 0
  fi
  if [ "$_actual" != "$_sha" ]; then
    warn "ripwire: SHA256 mismatch (expected $_sha, got $_actual); skipping"
    rm -rf "$_tmp"
    return 0
  fi

  # The tarball holds a single top-level directory; flatten it into vendor/ripwire.
  # Extract and verify in a staging directory first, so a failed reinstall leaves the
  # working copy (and the PATH link to it) in place.
  mkdir -p "$HOME_DIR/vendor" || { warn "ripwire: cannot create $HOME_DIR/vendor; skipping"; rm -rf "$_tmp"; return 0; }
  _stage="$HOME_DIR/vendor/.ripwire-stage.$$"
  rm -rf "$_stage"
  if ! mkdir -p "$_stage" \
     || ! tar -xzf "$_tmp/ripwire.tar.gz" -C "$_stage" --strip-components=1; then
    warn "ripwire: unpack failed; keeping the existing copy; skipping"
    rm -rf "$_stage" "$_tmp"
    return 0
  fi
  rm -f "$_tmp/ripwire.tar.gz"
  if [ ! -f "$_stage/ripwire" ]; then
    warn "ripwire: tarball has no ripwire binary; skipping"
    rm -rf "$_stage" "$_tmp"
    return 0
  fi
  _old=""
  if [ -e "$HOME_DIR/vendor/ripwire" ] || [ -L "$HOME_DIR/vendor/ripwire" ]; then
    _old="$HOME_DIR/vendor/.ripwire-old.$$"
    rm -rf "$_old"
    if ! mv "$HOME_DIR/vendor/ripwire" "$_old"; then
      warn "ripwire: cannot move the existing copy aside; skipping"
      rm -rf "$_stage" "$_tmp"
      return 0
    fi
  fi
  if ! mv "$_stage" "$HOME_DIR/vendor/ripwire"; then
    warn "ripwire: cannot install the new copy; restoring the previous one"
    if [ -n "$_old" ]; then mv "$_old" "$HOME_DIR/vendor/ripwire" 2>/dev/null || true; fi
    rm -rf "$_stage" "$_tmp"
    return 0
  fi
  if [ -n "$_old" ]; then rm -rf "$_old"; fi
  rm -rf "$_tmp"

  # Link it onto PATH with the same safety rules as the ork-* commands.
  _dest="$BIN_DIR/ripwire"
  _home_c=$(canonical_path "$HOME_DIR")
  if [ -L "$_dest" ]; then
    if symlink_into_kit "$_dest" "$_home_c"; then
      rm -f "$_dest"
    else
      warn "$_dest is a symlink outside the kit; leaving it untouched"
      info "vendored ripwire into $HOME_DIR/vendor/ripwire"
      return 0
    fi
  elif [ -e "$_dest" ]; then
    warn "$_dest exists and is not a symlink; leaving it untouched"
    info "vendored ripwire into $HOME_DIR/vendor/ripwire"
    return 0
  fi
  ln -s "$HOME_DIR/vendor/ripwire/ripwire" "$_dest" \
    || { warn "cannot create symlink $_dest"; return 0; }
  info "vendored ripwire into $HOME_DIR/vendor/ripwire"
}

setup_ripwire

# --- hand over to ork-setup --------------------------------------------------
# When piped (curl | bash) stdin is not a TTY, but ork-setup can still run if a
# controlling terminal exists: reattach stdin to /dev/tty. The wizard also needs
# stdout to be a TTY: with stdout redirected it would exit 2 and make a successful
# install look like a failure, so skip the handoff in that case.
if [ "$DO_SETUP" -eq 1 ]; then
  if [ -x "$HOME_DIR/bin/ork-setup" ]; then
    if [ -t 1 ] && [ -t 0 ]; then
      exec "$HOME_DIR/bin/ork-setup"
    elif [ -t 1 ] && { : </dev/tty; } 2>/dev/null; then
      exec "$HOME_DIR/bin/ork-setup" </dev/tty
    fi
  else
    warn "ork-setup is not present in $HOME_DIR/bin"
  fi
fi
info "next: ork-setup"
