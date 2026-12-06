# Shared helpers for ork-* scripts. Sourced, not executed.
ORK_HOME="${ORK_HOME:-$HOME/.orkestra}"
ORK_CONF="${ORK_CONF:-$HOME/.config/orkestra}"
mkdir -p "$ORK_CONF"
[ -f "$ORK_CONF/env" ] && . "$ORK_CONF/env"

die() { echo "ork: $*" >&2; exit 1; }

# ork_cfg <path-inside-repo-or-worktree> <key> : value of "key:" in the main repo's .orkestra/config.md
# ("" if missing, commented or a <placeholder>; same format as ork-wt)
ork_cfg() {
  local common root v
  common="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 0
  root="$(dirname "$common")"
  v="$(sed -n "s/^$2:[[:space:]]*//p" "$root/.orkestra/config.md" 2>/dev/null | head -1 | awk '{print $1}')"
  case "$v" in "<"*) v="";; esac
  printf '%s' "$v"
}

# ork_cfg_third_party <path-inside-repo-or-worktree> : the effective provider-neutral third-party switch.
# `third_party: on|off` wins; `deepseek: on|off` is the legacy alias ("" when neither is set).
ork_cfg_third_party() {
  local v
  v="$(ork_cfg "$1" third_party)"
  [ -n "$v" ] || v="$(ork_cfg "$1" deepseek)"
  printf '%s' "$v"
}

# ork_secret <ENV_VAR> <service> : print a secret. Env var wins, else bin/_ork_secrets.py (macOS Keychain, then
# secret-tool, then the 0600 $ORK_CONF/secrets file; account "orkestra"). Prints nothing if missing. A refused
# (unsafe-mode) secrets file warns on stderr. The value only ever travels on stdout of this function.
ork_secret() {
  local v="${!1:-}"
  if [ -z "$v" ]; then
    v="$(python3 "${ORK_BIN_DIR:-$(dirname "${BASH_SOURCE[0]}")}/_ork_secrets.py" get "$2" || true)"
  fi
  printf '%s' "$v"
}

# Run id from a path like .../.orkestra/runs/<run>/... or $ORK_RUN
ork_run_from_path() {
  if [ -n "${ORK_RUN:-}" ]; then echo "$ORK_RUN"; return; fi
  echo "$1" | sed -n 's#.*\.orkestra/runs/\([^/]*\)/.*#\1#p'
}

# ork_run_dir <out-path> : the .orkestra/runs/<run> folder holding <out-path>, else its own directory.
# Per-run cost state lives here: last_reviewed, codex_reviews.log, codex_justify.log, codex_overrides.log.
ork_run_dir() {
  local d; d="$(printf '%s' "$1" | sed -n 's#^\(.*/\.orkestra/runs/[^/]*\)/.*#\1#p')"
  if [ -n "$d" ]; then printf '%s' "$d"; else dirname "$1"; fi
}

# Diffs smaller than this (added + deleted lines) are never reviewed by Codex (ROUTING.md "Review").
ORK_SMALL_DIFF="${ORK_SMALL_DIFF:-150}"

# ork_review_range <worktree> <base> <run-dir> <full:0|1>
# Picks what a review covers. Sets:
#   REV_KIND  full (no earlier review, or forced) | incremental (since last_reviewed) | none (HEAD already reviewed)
#   REV_FROM  base branch or last reviewed commit;  REV_RANGE "<from>...HEAD";  REV_HEAD  current HEAD
#   REV_LINES changed lines in REV_RANGE (added + deleted)
ork_review_range() {
  local wt="$1" base="$2" rd="$3" full="$4" last=""
  git -C "$wt" rev-parse --verify --quiet "$base^{commit}" >/dev/null || die "base '$base' is not a commit in $wt"
  REV_HEAD="$(git -C "$wt" rev-parse HEAD)"
  [ -f "$rd/last_reviewed" ] && last="$(tr -d '[:space:]' < "$rd/last_reviewed")"
  if [ "$full" = 1 ] || [ -z "$last" ]; then
    REV_KIND=full; REV_FROM="$base"
  elif ! git -C "$wt" merge-base --is-ancestor "$last" HEAD 2>/dev/null; then
    echo "ork: last_reviewed $last is not an ancestor of HEAD (history rewritten?); reviewing the full diff" >&2
    REV_KIND=full; REV_FROM="$base"
  elif [ "$last" = "$REV_HEAD" ]; then
    REV_KIND=none; REV_FROM="$last"
  else
    REV_KIND=incremental; REV_FROM="$last"
  fi
  REV_RANGE="$REV_FROM...HEAD"
  REV_LINES="$(git -C "$wt" diff --numstat "$REV_RANGE" | awk '{a+=($1=="-"?0:$1)+($2=="-"?0:$2)} END{print a+0}')"
}

# ork_mark_reviewed <run-dir> <commit> : record <commit> as reviewed (next review is incremental from here)
ork_mark_reviewed() { mkdir -p "$1"; printf '%s\n' "$2" > "$1/last_reviewed"; }

# ork_log_usage <tool> <model> <run> <seconds> <status>
ork_log_usage() {  # <tool> <model> <run> <seconds> <status> [account]
  local acc=""; [ -n "${6:-}" ] && acc=",\"account\":\"$6\""
  printf '{"ts":"%s","tool":"%s","model":"%s","run":"%s","seconds":%s,"status":"%s"%s}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" "$3" "$4" "$5" "$acc" >> "$ORK_CONF/usage.jsonl"
}

# ork_help_has <flag> <cmd...> : does "<cmd...> --help" mention <flag>?
ork_help_has() {
  local flag="$1"; shift
  "$@" --help 2>&1 | grep -q -- "$flag"
}


# Footer appended to every writing brief.
ORK_FOOTER='
---
Rules for this task:
- Work only inside the current directory (a git worktree). Touch only the files the brief allows.
- When done, run the acceptance check from the brief if possible.
- Commit your work: git add -A && git commit -m "<short message>". If the commit fails (sandbox), leave the changes uncommitted.
- Final message: 1) what you did, 2) files changed, 3) how you verified, 4) other places with the same bug or pattern
  (file:line, fixed or not; "none found" if you searched and found none), 5) anything left open. Keep it short.'

# ---------------------------------------------------------------------------------------------------
# Shared run context, one-line task results, converging reviews.

# ork_brief_text <brief.md> : the prompt body for an instrument. If the brief's run folder has context.md
# (written once per run by the conductor: contracts, conventions, stack), it goes first, so briefs stay deltas.
ork_brief_text() {
  local rd; rd="$(ork_run_dir "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")")"
  # Order = most stable first, the task's own brief LAST: providers cache the longest identical prompt prefix
  # (DeepSeek bills a cache hit at 1/50 of a miss), so every task of a run shares context + tests + tablet.
  if [ -s "$rd/context.md" ]; then
    printf '# Shared run context (applies to every task of this run)\n\n'
    cat "$rd/context.md"
    printf '\n'
  fi
  # frozen acceptance tests (tests-first t0) and the project tablet travel with every brief
  if [ -s "$rd/frozen.json" ]; then
    printf '\n## Frozen acceptance tests (do NOT edit or delete; add new tests in other files instead)\n'
    python3 -c 'import json,sys; [print("- "+f) for f in sorted(json.load(open(sys.argv[1]))["files"])]' "$rd/frozen.json" 2>/dev/null
  fi
  local tab; tab="$(python3 "$(dirname "$0")/ork-tablet" index --max 12 --repo "$rd" 2>/dev/null)"
  if [ -n "$tab" ]; then
    printf '\n## Project tablet (decisions, constraints, known defects: obey them, do not repeat them)\n%s\n' "$tab"
  fi
  printf '\n---\n\n# YOUR TASK (everything above is shared background)\n\n'
  cat "$1"
}

# ork_accept_cmd <brief.md> : the first fenced code block under the "## Acceptance check" heading ("" if none)
ork_accept_cmd() {
  awk '
    /^## /{ins = ($0 ~ /^## Acceptance/); next}
    ins && /^```/ { if (inb) exit; inb=1; next }
    ins && inb { print }
  ' "$1" 2>/dev/null
}

# ork_require_accept <brief.md> : refuse (exit 8) to dispatch a writing task whose brief has no runnable
# acceptance command (missing "## Acceptance check" block, empty, or still the <placeholder>). Without it the
# result can only be done-unchecked, so "done" would mean "the agent stopped talking" (looprail).
# ORK_ACCEPT=0 = dispatch knowingly unchecked (the result is then done-unchecked, say so in the report).
ork_require_accept() {
  [ "${ORK_ACCEPT:-1}" = 0 ] && return 0
  local c; c="$(ork_accept_cmd "$1" | sed '/^[[:space:]]*$/d')"
  case "$c" in ""|"<"*)
    echo "ork: REFUSED (exit 8): brief $1 has no runnable acceptance command under '## Acceptance check'." >&2
    echo "  add one command in a fenced block (a test, build or script that fails when the task is not done)," >&2
    echo "  or dispatch knowingly unchecked: ORK_ACCEPT=0 <same command>" >&2
    exit 8;;
  esac
}

# ork_unavail_note <tool> <model> <out.md> : after a tool-fail with no change, look for "this instrument cannot run
# at all" messages (plan/model not supported, not logged in, CLI missing or too old) in the tool's own output and
# record them in $ORK_CONF/unavailable.jsonl. ork-route skips that tool+model for 24h (quota-boss "unavailable").
# Only tool-ish phrases count, so a failing project test inside the log does not mark a tool unavailable.
ORK_UNAVAIL_RE='not supported (for|on|with) (your|this) (plan|account)|model.{0,60}(not found|does not exist|is not available|not supported)|requires a newer (version|cli)|please (upgrade|update) (the )?(cli|codex|agy)|not logged in|please (log ?in|sign ?in)|login required|invalid api key|unauthori[sz]ed|insufficient[_ ]quota|command not found: (codex|agy|claude|gemini)'
ork_unavail_note() {
  local tool="$1" model="$2" out="$3" hit
  hit="$( { tail -n 60 "${out%.md}.log" 2>/dev/null; tail -n 40 "$out" 2>/dev/null; } | grep -i -o -E "$ORK_UNAVAIL_RE" | head -1)"
  [ -n "$hit" ] || return 0
  printf '{"ts":"%s","epoch":%s,"tool":"%s","model":"%s","reason":"%s"}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(date +%s)" \
    "$tool" "$model" "$(printf '%s' "$hit" | tr -d '"\\' | cut -c1-120)" >> "$ORK_CONF/unavailable.jsonl"
  echo "UNAVAILABLE: $tool/$model looks unusable ($hit); ork-route skips it for 24h (ork-route --clear-unavailable to undo)"
}

# ork_task_result <tool> <wt> <head-before> <brief> <out> <tool-status: ok|fail>
# Checks what the instrument really did and runs the brief's acceptance check in the worktree.
# Writes <out%.md>.status.json, appends it to <run-dir>/results.jsonl and prints one line:
#   ORK_RESULT {"task":..,"result":"pass|accept-fail|no-change|tool-fail|done-unchecked|tests-tampered",...}
# tests-tampered = a frozen acceptance test (ork-freeze, saved when task t0 finishes) was changed or deleted.
# pass = acceptance passed; done-unchecked = changed, no acceptance command (or ORK_ACCEPT=0).
# holdout-fail = the visible acceptance passed but the conductor's held-out check failed (loop-kit "held-out acceptance
#   gate"): ~/.config/orkestra/holdout/<run-id>/<task>.holdout.md (outside the repo; ork-ds's sandbox cannot
#   read it), else <run-dir>/<task>.holdout.md; same "## Acceptance check" format, never in the brief, so the agent cannot
#   tune the code to it. Runs only after a pass. ORK_HOLDOUT=0 skips it. Output: <out%.md>.holdout.log.
# The conductor reads this line; it opens <out.md> only when result is not pass.
# Env: ORK_ACCEPT=0 skips the acceptance run; ORK_ACCEPT_TIMEOUT seconds (default 900).
ork_task_result() {
  local tool="$1" wt="$2" h0="$3" brief="$4" out="$5" tst="$6"
  local rd task h1 committed=0 dirty=0 lines files acmd arc=-1 result alog
  rd="$(ork_run_dir "$out")"; task="$(basename "${out%.out.md}")"; task="${task%.md}"
  h1="$(git -C "$wt" rev-parse HEAD 2>/dev/null || echo "$h0")"
  [ "$h1" != "$h0" ] && committed=1
  [ -n "$(git -C "$wt" status --porcelain 2>/dev/null)" ] && dirty=1
  # changed lines/files from the start commit, committed + uncommitted (tracked); untracked files counted as files
  lines="$(git -C "$wt" diff --numstat "$h0" 2>/dev/null | awk '{a+=($1=="-"?0:$1)+($2=="-"?0:$2)} END{print a+0}')"
  files="$( { git -C "$wt" diff --name-only "$h0" 2>/dev/null; git -C "$wt" ls-files --others --exclude-standard 2>/dev/null; } | sort -u | grep -c . || true)"
  acmd="$(ork_accept_cmd "$brief")"
  alog="${out%.md}.accept.log"
  if [ "$tst" != ok ] && [ "$committed" = 0 ] && [ "$dirty" = 0 ]; then
    result=tool-fail
  elif [ "$committed" = 0 ] && [ "$dirty" = 0 ]; then
    result=no-change
  elif [ -z "$acmd" ] || [ "${ORK_ACCEPT:-1}" = 0 ]; then
    result=done-unchecked
  else
    local to="${ORK_ACCEPT_TIMEOUT:-900}" tbin=""
    command -v timeout >/dev/null && tbin="timeout $to"; command -v gtimeout >/dev/null && tbin="gtimeout $to"
    arc=0; (cd "$wt" && $tbin bash -c "$acmd") >"$alog" 2>&1 || arc=$?
    if [ "$arc" = 0 ]; then result=pass; else result=accept-fail; fi
  fi
  local hof="$ORK_CONF/holdout/$(basename "$rd")/$task.holdout.md" hcmd hrc=-1 hlog="${out%.md}.holdout.log"
  [ -s "$hof" ] || hof="$rd/$task.holdout.md"
  if [ "$result" = pass ] && [ -s "$hof" ] && [ "${ORK_HOLDOUT:-1}" != 0 ]; then
    hcmd="$(ork_accept_cmd "$hof")"
    if [ -n "$hcmd" ]; then
      local hto="${ORK_ACCEPT_TIMEOUT:-900}" htb=""
      command -v timeout >/dev/null && htb="timeout $hto"; command -v gtimeout >/dev/null && htb="gtimeout $hto"
      hrc=0; (cd "$wt" && $htb bash -c "$hcmd") >"$hlog" 2>&1 || hrc=$?
      [ "$hrc" = 0 ] || result=holdout-fail
    fi
  fi
  # frozen acceptance tests: t0 freezes what it wrote; any later task that changes a frozen file fails
  local tampered="" fzb; fzb="$(dirname "$0")/ork-freeze"
  if [ "$task" = t0 ] && { [ "$committed" = 1 ] || [ "$dirty" = 1 ]; }; then
    python3 "$fzb" save "$wt" "$rd" --since "$h0" --task t0 || true
  elif [ -s "$rd/frozen.json" ] && [ "${ORK_ALLOW_TEST_EDIT:-0}" != 1 ]; then
    if ! python3 "$fzb" check "$wt" "$rd" > "${out%.md}.freeze.txt" 2>&1; then
      tampered="$(python3 -c 'import json,sys; print(" ".join(json.loads(open(sys.argv[1]).read().split(" ",1)[1])["tampered"]))' "${out%.md}.freeze.txt" 2>/dev/null)"
      result=tests-tampered
    fi
  fi
  local json digest=""
  case "$result" in tool-fail|no-change|accept-fail) digest="$(ork_digest "$out" "$alog")";; esac
  json="$(printf '{"ts":"%s","task":"%s","tool":"%s","tool_status":"%s","result":"%s","committed":%s,"dirty":%s,"lines":%s,"files":%s,"accept_rc":%s,"holdout_rc":%s,"out":"%s","digest":"%s","tampered":"%s"}' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$task" "$tool" "$tst" "$result" "$committed" "$dirty" "${lines:-0}" "${files:-0}" "$arc" "$hrc" "$out" "$digest" "$tampered")"
  printf '%s\n' "$json" > "${out%.md}.status.json"
  printf '%s\n' "$json" >> "$rd/results.jsonl"
  echo "ORK_RESULT $json"
  if [ "$result" = tool-fail ]; then
    local um
    case "$tool" in codex) um="${ORK_CODEX_MODEL:-gpt-6.2-sol}";; deepseek|deploy-code) um="${ORK_DS_MODEL:-deepseek-flash}";;
      agy) um="${ORK_AGY_MODEL:-gemini-pro-orchestrator-neon}";; *) um="${ORK_GEMINI_MODEL:-default}";; esac
    ork_unavail_note "$tool" "$um" "$out"
  fi
  if [ "$result" = tests-tampered ]; then echo "FROZEN acceptance tests were changed: $tampered (route back: implement, do not edit tests; ORK_ALLOW_TEST_EDIT=1 only with the user's OK)"
  elif [ -n "$digest" ] && [ -s "$digest" ]; then echo "digest ($digest):"; cat "$digest"
  elif [ "$result" = holdout-fail ]; then
    echo "HELD-OUT check failed (rc $hrc): the visible acceptance passed, the hidden one did not. Last lines of $hlog:"; tail -n 15 "$hlog"
    echo "Fix brief: describe the broken BEHAVIOUR (input -> expected), never paste the held-out command or test, so it stays held out."
  elif [ "$result" = accept-fail ]; then echo "acceptance failed (rc $arc), last lines of $alog:"; tail -n 15 "$alog"; fi
}

# ork_digest <out.md> <accept.log> : a <=12-line digest of a task that did not pass, written by a cheap text model
# (ork-or --task digest: Deploy GLM, then OpenRouter free), so the conductor never reads raw agent logs.
# Input = tail of <out%.md>.log (long JSON lines cut to 400 chars) + the agent's final message + acceptance output.
# ork-or refuses secret-looking input and honors cheap_text/third_party: off (legacy deepseek: off); then the digest is the plain tail.
# Prints the digest path. ORK_DIGEST=0 turns it off.
ork_digest() {
  local out="$1" alog="$2" log="${1%.md}.log" dg="${1%.md}.digest.md" tmp
  [ "${ORK_DIGEST:-1}" = 0 ] && return 0
  tmp="${1%.md}.digest.in"
  {
    echo "## Agent final message"; head -c 6000 "$out" 2>/dev/null; echo
    echo "## Log tail"; tail -n 200 "$log" 2>/dev/null | cut -c1-400 | tail -c 30000; echo
    [ -s "$alog" ] && { echo "## Acceptance check output"; tail -n 60 "$alog" | cut -c1-400; }
  } > "$tmp"
  local to="${ORK_DIGEST_TIMEOUT:-180}" tbin=""
  command -v timeout >/dev/null && tbin="timeout $to"; command -v gtimeout >/dev/null && tbin="gtimeout $to"
  if ! $tbin python3 "$(dirname "$0")/ork-or" gen --task digest --in "$tmp" --out "$dg" --max-tokens 4000 >/dev/null 2>&1 || [ ! -s "$dg" ]; then
    { echo "(no model digest: cheap text model refused or failed; plain tail)"; tail -n 20 "$alog" 2>/dev/null; tail -n 20 "$out"; } > "$dg"
  fi
  rm -f "$tmp"
  printf '%s' "$dg"
}

# ork_review_prompt <scope-text> <run-dir> <kind: full|incremental>   (ORK_REVIEW_FOCUS=security adds a security section)
# One review contract for every reviewer (Codex, agy, ork-builder). Built to converge:
# - BLOCKING needs evidence (a failing test/command, or a concrete input -> wrong result). No evidence: ADVISORY.
# - A re-review first rules on the previous review's BLOCKING items, then may add BLOCKING only for code in the new diff.
ork_review_prompt() {
  local scope="$1" rd="$2" kind="$3" prev="" pf
  if [ "$kind" = incremental ] && [ -s "$rd/last_review_out" ]; then
    pf="$(cat "$rd/last_review_out")"
    [ -s "$pf" ] && prev="$(awk '/^BLOCKING:/{f=1; next} /^(ADVISORY:|VERDICT:)/{f=0} f' "$pf" | grep -v -i '^[[:space:]]*-*[[:space:]]*none[[:space:]]*$' | head -40)"
  fi
  printf '%s\n' "You are a strict senior code reviewer. READ-ONLY task: do NOT create, edit or delete files, do NOT run git commit.
$scope

Review rules (they keep reviews from looping forever):
- BLOCKING is only for problems a real user or caller can hit: wrong results, crashes, security holes, data loss,
  broken contracts, failing build/tests. Each BLOCKING item MUST carry evidence: a failing test or command you ran,
  or a concrete input/sequence -> wrong result. If you cannot give evidence, it is ADVISORY.
- Hypothetical edge cases with no realistic trigger, style, naming, refactors, 'could be more robust': ADVISORY.
- Only code inside the diff in scope can get a new BLOCKING item. Older code: ADVISORY at most, unless the diff breaks it.
- Run the project's tests if you can, and say which command you ran."
  if [ "${ORK_REVIEW_FOCUS:-}" = security ]; then
    printf '%s\n' "
SECURITY FOCUS (the diff touches auth/token/secret/payment/migration/permission files): check secret handling
(never in logs, args, errors), authz checks, token refresh/rotation races, input validation, injection, data migration
safety and rollback. Security problems with a concrete exploit or failure sequence are BLOCKING."
  fi
  if [ -n "$prev" ]; then
    printf '%s\n' "
Previous review's BLOCKING items. Rule on each one first (FIXED or STILL OPEN, with file:line):
$prev"
  fi
  printf '%s\n' "
Report in this exact format:
PREVIOUS:            (only on a re-review; one line per earlier item: FIXED | STILL OPEN <file:line>)
BLOCKING:
- <file:line> <problem> -> <fix> | evidence: <test/command or input -> wrong result>
ADVISORY:
- <file:line> <problem> -> <fix>
TESTS: <command you ran and result, or 'not run'>
VERDICT: APPROVE | CHANGES_REQUESTED
If nothing is blocking, write 'BLOCKING: none' and VERDICT: APPROVE. Be concise, no praise."
}

# ork_review_done <run-dir> <head> <out.md> : mark reviewed + remember this review's report for the next re-review
ork_review_done() { ork_mark_reviewed "$1" "$2"; printf '%s\n' "$3" > "$1/last_review_out"; }

# ---------------------------------------------------------------------------------------------------
# Conductor authority policy (bin/_ork_policy_file.py) + recorded user approvals.

# Absolute path of bin/, whether this file is sourced or $0 is set.
ORK_BIN_DIR="${ORK_BIN_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]:-${0:-$PWD/x}}")" 2>/dev/null && pwd)}"
[ -n "$ORK_BIN_DIR" ] || ORK_BIN_DIR="$PWD/bin"

# ork_policy <key> [repo-path] : the effective value of one policy key (strictest of the policy file,
# the project's .orkestra/config.md and the ORK_* env overrides; see _ork_policy_file.effective).
# Unknown key or invalid policy file -> a note on stderr and exit 1, so a caller never runs on a guess.
ork_policy() {
  local key="${1:?ork_policy: needs a key}" repo="${2:-}" v
  if [ -n "$repo" ]; then
    v="$(python3 "$ORK_BIN_DIR/ork-policy" get "$key" --repo "$repo")" || return 1
  else
    v="$(python3 "$ORK_BIN_DIR/ork-policy" get "$key")" || return 1
  fi
  printf '%s\n' "$v"
}

# ork_approval_recorded <run-dir> <kind> <target> : 0 when <run-dir>/approvals.log holds that approval.
# One TSV line per approval: <iso-ts>\t<kind>\t<target>\t<user words>. The same format ork-approve writes;
# the words stay untouched (a quoted field can contain tabs, so it is not split).
ork_approval_recorded() {
  local rd="${1:?ork_approval_recorded: needs a run-dir}" kind="${2:?ork_approval_recorded: needs a kind}" target="${3:-}"
  [ -f "$rd/approvals.log" ] || return 1
  awk -F '\t' -v k="$kind" -v t="$target" '
    NF >= 4 && $2 == k && $3 == t { found = 1 }
    END { exit(found ? 0 : 1) }
  ' "$rd/approvals.log" 2>/dev/null
}

# ork_need_approval <run-dir> <kind> <target> : 0 when <run-dir>/approvals.log holds that approval; otherwise
# print "NEEDS APPROVAL:" with the exact ork-approve command and exit 9 (never continue past a missing one).
# An empty target and "-" are the same approval (plan approvals have no target).
ork_need_approval() {
  local rd="${1:-}" kind="${2:-}" target="${3:-}"
  [ -n "$rd" ] && [ -n "$kind" ] || { echo "ork: ork_need_approval needs <run-dir> <kind> <target>" >&2; return 1; }
  target="${target:--}"   # plan approvals have no target: the documented spelling is "-"
  ork_approval_recorded "$rd" "$kind" "$target" && return 0
  # stop here (set -e safe): the same NEEDS APPROVAL guidance ork-approve --check prints, then exit 9
  local shown="$target"
  {
    echo "NEEDS APPROVAL: no recorded $kind approval for '$shown' in $(cd "$rd" 2>/dev/null && pwd)/approvals.log."
    echo "  ask the user, then record their own words:"
    echo "    ork-approve $rd $kind $shown \"<what the user approved>\""
  } >&2
  exit 9
}

# ork_dispatch_gate <run-dir> <task-id> [repo-path] : the autonomy check before any WRITING dispatch (exit 9 when the
# approval is missing). plan-approve = one `plan` approval per run; ask-every-step = `plan` plus a
# `task <id>` approval; auto-local = nothing.
ork_dispatch_gate() {
  local rd="${1:-}" task="${2:-}" repo="${3:-}" autonomy
  [ -n "$rd" ] && [ -n "$task" ] || { echo "ork: ork_dispatch_gate needs <run-dir> <task-id> [repo-path]" >&2; return 1; }
  autonomy="$(ork_policy autonomy ${repo:+"$repo"})" || exit 1
  case "$autonomy" in
    auto-local) return 0;;
    plan-approve) ork_need_approval "$rd" plan -;;
    ask-every-step) ork_need_approval "$rd" plan -; ork_need_approval "$rd" task "$task";;
    *) echo "ork: unknown autonomy policy '$autonomy' (expected auto-local | plan-approve | ask-every-step)" >&2; exit 1;;
  esac
}

# ork_third_party_gate <instrument> <third_party true|false> <wt> <run-dir> : policy third_party_code (strictest of the
# policy file, the repo config and the env). off = REROUTE policy (exit 7); ask = needs a recorded `override third_party`
# approval (exit 9) unless the repo's .orkestra/config.md says `third_party: on` (legacy `deepseek: on`); on = allowed.
# First-party instruments (third_party not true) pass. Shared by ork-run (every kind) and ork-ds.
ork_third_party_gate() {
  local inst="$1" tp="$2" wt="$3" rd="$4" pol
  [ "$tp" = true ] || return 0
  pol="$(ork_policy third_party_code "$wt")" || exit 1
  case "$pol" in
    on) return 0;;
    off)
      echo "REROUTE policy: third_party_code = off: '$inst' is a third-party instrument and policy forbids sending code to it (exit 7); route to a first-party instrument" >&2
      exit 7;;
    ask)
      [ "$(ork_cfg_third_party "$wt")" = on ] && return 0
      ork_need_approval "$rd" override third_party;;
    *) echo "ork: unknown third_party_code policy '$pol'" >&2; exit 1;;
  esac
}

# ork_writer_slot_acquire <tool> [repo-path] : take one of $ORK_CONF/writers/<pid>.<tool> slots (max_parallel_writers of
# them; markers of dead or reused pids are ignored). Waits up to ORK_WRITER_WAIT (default 600 s) for a free
# slot, then "REROUTE writers:" and exit 7. The pid is our own, so a killed writer leaves a stale marker
# that the next acquire ignores. The check-and-claim runs under ork_writer_lock, so two acquires starting at
# the same moment cannot both take the last free slot.
ork_writer_slot_acquire() {
  local tool="${1:?ork_writer_slot_acquire: needs a tool}" repo="${2:-}" dir limit wait deadline busy
  # one slot per dispatch: the outermost script (ork-run) holds it and passes its marker path in ORK_WRITER_SLOT_HELD;
  # a bare "1", a stale path or a marker of a process that is not our ancestor is ignored (we take our own slot)
  ork_writer_slot_inherited && return 0
  dir="$ORK_CONF/writers"; mkdir -p "$dir" 2>/dev/null || true
  limit="$(ork_policy max_parallel_writers ${repo:+"$repo"})" || exit 1
  wait="${ORK_WRITER_WAIT:-600}"
  case "$wait" in ''|*[!0-9]*) wait=600;; esac
  deadline=$(( $(date +%s) + wait ))
  while :; do
    ork_writer_lock "$dir" || exit 1
    ork_writer_slots_live "$dir" "$limit"
    busy="$ORK_LIVE_WRITERS"
    if [ "$busy" -lt "$limit" ]; then
      if ! printf '%s\n' "$$" > "$dir/$$.$tool" 2>/dev/null; then
        ork_writer_unlock "$dir"
        echo "ork: cannot write a writer slot in $dir (check ORK_CONF permissions)" >&2
        exit 1
      fi
      ork_writer_unlock "$dir"
      ORK_WRITER_SLOT="$dir/$$.$tool"
      ork_writer_trap   # release on exit (chains the caller's own EXIT trap)
      return 0
    fi
    ork_writer_unlock "$dir"
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "REROUTE writers: all $limit writer slots are busy (${ORK_LIVE_TOOLS:-?}); waited ${wait}s." >&2
      echo "  wait for a running task to finish, or raise max_parallel_writers in the policy (smaller = stricter)." >&2
      exit 7
    fi
    sleep 1
  done
}

# ork_writer_slot_inherited : true only when ORK_WRITER_SLOT_HELD names a live marker $ORK_CONF/writers/<pid>.<tool>
# whose content is <pid> and whose pid is this process or one of its ancestors.
ork_writer_slot_inherited() {
  local v="${ORK_WRITER_SLOT_HELD:-}" dir="$ORK_CONF/writers" base pid p n=0
  [ -n "$v" ] || return 1
  case "$v" in "$dir"/*) ;; *) return 1;; esac
  base="${v#"$dir"/}"
  case "$base" in */*|.*|'') return 1;; esac
  pid="${base%%.*}"
  case "$pid" in ''|*[!0-9]*) return 1;; esac
  [ -f "$v" ] && [ "$(cat "$v" 2>/dev/null)" = "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  p="$$"
  while [ "$n" -lt 64 ]; do
    [ "$p" = "$pid" ] && return 0
    p="$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')"
    case "$p" in ''|*[!0-9]*|0|1) return 1;; esac
    n=$((n + 1))
  done
  return 1
}

# ork_writer_lock <writers-dir> : hold an exclusive advisory lock on <writers-dir> for the duration of this
# process (fcntl.flock via bin/_ork_lock.py, held until ork_writer_unlock or process exit). flock is released
# by the kernel when the holder exits, so a killed writer never leaves a stale lock and no stale-breaking can
# move a live owner's lock. A leftover <dir>/.lock DIRECTORY from the old mkdir-based lock is honored only as
# a transition shim: a fresh one is waited on, a stale one (dead owner or >= 60 s) is removed. Gives up
# (return 1) after 60 s of waiting. Always pair with ork_writer_unlock on every path.
ork_writer_lock() {
  local dir="$1" lock="$1/.lock" owner now mtime age stale deadline helper ready rel pid
  mkdir -p "$dir" 2>/dev/null || { echo "ork: cannot create the writer lock dir $dir (check ORK_CONF permissions)" >&2; return 1; }
  helper="${ORK_BIN_DIR:-$(dirname "${BASH_SOURCE[0]}")}/_ork_lock.py"
  deadline=$(( $(date +%s) + 60 ))
  while :; do
    if [ -d "$lock" ]; then
      # legacy mkdir lock: keep the old wait/break rules only until every writer is on the new code
      owner="$(cat "$lock/pid" 2>/dev/null || echo '')"
      case "$owner" in ''|*[!0-9]*|0|1) owner="";; esac
      now="$(date +%s)"
      mtime="$(stat -c %Y "$lock" 2>/dev/null || stat -f %m "$lock" 2>/dev/null || echo 0)"
      age=0
      [ "$mtime" -gt 0 ] 2>/dev/null && age=$(( now - mtime ))
      stale=0
      if [ -n "$owner" ] && ! kill -0 "$owner" 2>/dev/null; then stale=1; fi
      if [ "$stale" -eq 0 ] && [ "$age" -ge 60 ] 2>/dev/null; then stale=1; fi
      if [ "$stale" -eq 1 ]; then
        rm -rf "$lock" 2>/dev/null || true
      else
        if [ "$now" -ge "$deadline" ]; then
          echo "ork: writer lock $lock is still held after 60s; rerun the dispatch" >&2
          return 1
        fi
        sleep 0.1
        continue
      fi
    fi
    ready="$ORK_CONF/writers-lock.ready.$$"; rel="$ORK_CONF/writers-lock.release.$$"
    rm -f "$ready" "$rel" 2>/dev/null || true
    python3 "$helper" "$dir" "$ready" "$rel" "$$" "60" &
    pid=$!
    while :; do
      if [ -e "$ready" ]; then
        ORK_WRITER_LOCK_PID="$pid"; ORK_WRITER_LOCK_READY="$ready"; ORK_WRITER_LOCK_REL="$rel"
        return 0
      fi
      if ! kill -0 "$pid" 2>/dev/null; then
        wait "$pid" 2>/dev/null || true
        rm -f "$ready" "$rel" 2>/dev/null || true
        echo "ork: cannot acquire the writer lock $dir (check ORK_CONF permissions)" >&2
        return 1
      fi
      if [ "$(date +%s)" -ge "$deadline" ]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        rm -f "$ready" "$rel" 2>/dev/null || true
        echo "ork: writer lock $dir is still held after 60s; rerun the dispatch" >&2
        return 1
      fi
      sleep 0.1
    done
  done
}

# ork_writer_unlock <writers-dir> : release the writer lock held by this process (see ork_writer_lock).
# The helper sees the release marker and exits, which drops the flock; a release never removes a lock
# another acquire just claimed. If the marker cannot be written (a full/read-only config filesystem),
# terminate the helper directly and reap it: the flock is released when it exits, so the dispatch can
# never hang here while still holding the lock.
ork_writer_unlock() {
  local pid="${ORK_WRITER_LOCK_PID:-}" rel="${ORK_WRITER_LOCK_REL:-}" ready="${ORK_WRITER_LOCK_READY:-}"
  if [ -n "$pid" ]; then
    # braces so 2>/dev/null also covers the redirection's own open failure
    if ! { : > "$rel"; } 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
    wait "$pid" 2>/dev/null || true
    rm -f "$ready" "$rel" 2>/dev/null || true
  fi
  ORK_WRITER_LOCK_PID=""; ORK_WRITER_LOCK_REL=""; ORK_WRITER_LOCK_READY=""
  return 0
}

# ork_writer_slots_live <writers-dir> <limit> : set ORK_LIVE_WRITERS (live markers, capped at <limit>) and
# ORK_LIVE_TOOLS (their tool names); deletes the markers of dead or reused pids.
ork_writer_slots_live() {
  local dir="$1" limit="$2" f pid name n=0 tools=""
  for f in "$dir"/*; do
    [ -f "$f" ] || continue
    name="${f##*/}"; pid="${name%%.*}"
    case "$pid" in ''|*[!0-9]*) rm -f "$f" 2>/dev/null; continue;; esac
    if kill -0 "$pid" 2>/dev/null; then
      n=$((n + 1)); tools="$tools ${name#*.}"
    else
      rm -f "$f" 2>/dev/null
    fi
  done
  [ "$n" -le "$limit" ] || n="$limit"
  ORK_LIVE_WRITERS="$n"; ORK_LIVE_TOOLS="${tools# }"
}

# ork_writer_slot_release : drop this process's writer marker (also wired into the EXIT trap by the acquire).
ork_writer_slot_release() {
  local f
  for f in "$ORK_CONF/writers/$$".*; do
    [ -f "$f" ] && rm -f "$f" 2>/dev/null
  done
  ORK_WRITER_SLOT=""
  return 0
}

# ork_writer_trap : chain the slot release onto the caller's EXIT trap (the previous trap still runs).
ork_writer_trap() {
  local prev=""
  prev="$(trap -p EXIT 2>/dev/null)" || prev=""
  case "$prev" in trap\ --*) prev="${prev#trap -- }"; prev="${prev% EXIT}"; case "$prev" in \'*\') prev="${prev#\'}"; prev="${prev%\'}";; esac;; *) prev="";; esac
  if [ -n "$prev" ]; then
    trap "$prev; ork_writer_slot_release" EXIT
  else
    trap 'ork_writer_slot_release' EXIT
  fi
}

# ork_expensive_quota <run-dir> [repo-path] : count the lines of <run-dir>/*_justify.log (expensive picks this run has
# already justified) and refuse (exit 9) once they reach expensive_calls_per_run, unless the user approved
# this call: a recorded `override expensive` approval (ork-approve), or the matching ORK_*_USER_OK env var
# naming the user's words (logged to <run-dir>/<tool>_overrides.log, never printed as a value).
ork_expensive_quota() {
  local rd="${1:?ork_expensive_quota: needs a run-dir}" repo="${2:-}" limit used=0 f var val tool
  limit="$(ork_policy expensive_calls_per_run ${repo:+"$repo"})" || exit 1
  for f in "$rd"/*_justify.log; do
    [ -f "$f" ] || continue
    used=$((used + $(wc -l < "$f" | tr -d ' ')))
  done
  [ "$used" -lt "$limit" ] && return 0
  if ork_approval_recorded "$rd" override expensive; then
    echo "ork: expensive call passed with the recorded 'override expensive' approval (expensive calls $used >= $limit; $rd/approvals.log)" >&2
    return 0
  fi
  for var in ORK_CODEX_USER_OK ORK_AGY_USER_OK ORK_DS_USER_OK ORK_RUN_USER_OK ORK_ORM_USER_OK ORK_USER_OK; do
    val="${!var:-}"
    [ -n "$val" ] || continue
    tool="$(printf '%s' "${var%_USER_OK}" | sed 's/^ORK_//' | tr '[:upper:]' '[:lower:]')"
    # ORK_QUOTA_PRECHECK=1 (a precheck before the writer slot): side-effect free; the reservation logs the override once
    if [ "${ORK_QUOTA_PRECHECK:-0}" = 1 ]; then
      echo "ork: expensive call passes with user approval: $val (expensive calls $used >= $limit)" >&2
      return 0
    fi
    mkdir -p "$rd" 2>/dev/null || true
    printf '%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "expensive $used/$limit" "$val" >> "$rd/${tool}_overrides.log" 2>/dev/null || true
    echo "ork: expensive call passed with user approval: $val (expensive calls $used >= $limit; logged to $rd/${tool}_overrides.log)" >&2
    return 0
  done
  local cmd="ork-approve $rd override expensive \"<what the user approved>\""
  echo "NEEDS APPROVAL: $used expensive calls already this run (limit expensive_calls_per_run=$limit)." >&2
  echo "  ask the user, then record it and rerun: $cmd" >&2
  echo "  (or in chat-approved form: ORK_DS_USER_OK=\"<what the user approved>\" <the command>)" >&2
  exit 9
}

# ork_expensive_reserve <run-dir> <repo-path> <justify-log> <line> : under one lock, re-check expensive_calls_per_run
# (ork_expensive_quota: exit 9 when spent) and, only if it passes, append <line> to <justify-log>. Call it AFTER the
# writer slot is held, so a call that waits for (or never gets) a slot consumes no quota and queued calls cannot
# all pass a stale check.
ork_expensive_reserve() {
  local rd="${1:?ork_expensive_reserve: needs a run-dir}" repo="${2:-}" log="${3:?ork_expensive_reserve: needs a log}" line="${4:-}" rc=0
  mkdir -p "$rd" 2>/dev/null || true
  ork_writer_lock "$rd" || exit 1
  ( ORK_QUOTA_PRECHECK=0; ork_expensive_quota "$rd" "$repo" ) || rc=$?
  [ "$rc" -ne 0 ] || printf '%s\n' "$line" >> "$log" || rc=1
  ork_writer_unlock "$rd"
  [ "$rc" -eq 0 ] || exit "$rc"
  return 0
}
