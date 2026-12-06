# Orkestra routing guide (read by the conductor)

The conductor writes no project code (SKILL.md Hard rule 8): every code change below goes to an instrument.
Concrete owners, models and efforts come from the registry and the scripts (`ork-registry`, `ork-route`,
`ork-gate`) — never from this file. This file explains how they choose.

## Instruments
Your instruments live in the registry (`~/.config/orkestra/instruments.toml`; the kit ships a fallback at
`examples/instruments.example.toml`). `ork-registry list` shows them; `ork-registry routing-table` shows,
per strength, the enabled instruments in routing order. Every instrument carries: name, kind
(builtin|cli|openai-api|anthropic-api|claude-code-proxy|claude-agent), roles (code|review|text|recon),
family, tier (free|cheap|subscription-limited), third_party (bool), strengths, models {default, expensive},
efforts {default, expensive}, justify_env, commits, enabled.

Refer to instruments by what they are, never by a hard-coded name:
- the cheapest enabled instrument with the needed strength (cheap default first),
- an instrument with the `text` role for low-risk text (third_party ok only there),
- a reviewer from a family that did not build the work,
- an instrument with `third_party = true` only for low-risk text, or when the repo allows it.

## Cost tiers (every plan row names one)
| Tier | What |
|---|---|
| free | registry tier `free` |
| cheap pay-as-you-go | registry tier `cheap` |
| subscription-limited | registry tier `subscription-limited` |
| expensive | any model/effort listed in the instrument's `models.expensive` / `efforts.expensive` |
Cheap is the default: every instrument's `models.default` / `efforts.default` (cheap first). An expensive
pick needs a one-line reason in the plan, and the conductor tells the user before dispatch. The scripts
refuse an expensive pick without the instrument's justify env (`ORK_RUN_JUSTIFY` maps to it) — exit 2 — and
log the reason to the run folder.

## Enforced limits (scripts, not conductor attention)
The policy file (`$ORK_POLICY` > `$ORK_CONF/policy.toml` > built-in defaults = `examples/policy.example.toml`)
says how much the conductor may do alone. `<repo>/.orkestra/config.md` lines and the `ORK_*` env overrides
can only TIGHTEN it (strictest wins; a looser value is ignored with one stderr note), and an invalid policy
file stops every script (exit 1). `ork-policy show [--repo P]` prints the effective value and its source per
key; `ork-policy validate [FILE]` checks a file.
| Policy key | Default | Effect |
|---|---|---|
| `autonomy` | `plan-approve` | `auto-local` < `plan-approve` < `ask-every-step`: which recorded approvals (`ork-approve` -> `<run-dir>/approvals.log`) a writing dispatch needs |
| `push` | `never` | `allowed-branches` < `ask` < `never`: the only way to push is `ork-ship <run-dir> <branch>` |
| `push_branches` | `[]` | globs for `allowed-branches`; the main branch never matches |
| `merge_main` | `ask` | `ask` < `never`: `ork-wt finish` needs a recorded `merge <run-id>` approval |
| `max_parallel_writers` | `4` | smaller is stricter: concurrent writers, waits `ORK_WRITER_WAIT` (600 s) then reroutes |
| `third_party_code` | `ask` | `on` < `ask` < `off`: sending code to an instrument with `third_party = true` (`ork-run`) |
| `codex_limit_pct` | `80` | smaller is stricter: plan usage above which the plan-limited builtin adapter reroutes (key name kept for compatibility) |
| `budget.paid_usd_per_run` | `1.50` | smaller is stricter: paid API spend per run |
| `budget.paid_usd_per_day` | `5.00` | smaller is stricter: paid API spend per rolling day |
| `budget.expensive_calls_per_run` | `3` | smaller is stricter: expensive picks per run (0 = none without approval) |

| Limit | Script | Exit | Override (only after the user approved that call in chat) |
|---|---|---|---|
| Expensive pick without reason | `ork-run` / builtin adapters | 2 | the instrument's justify env (generic: `ORK_RUN_JUSTIFY`) |
| Plan usage above `codex_limit_pct` in any window | the plan-limited builtin adapter | 7 | that adapter's `*_USER_OK` |
| More than 4 run calls by one adapter in a run | the plan-limited builtin adapter | 7 | its `*_USER_OK` |
| More than 2 reviews by one reviewer in a run | the plan-limited builtin adapter | 7 | its `*_USER_OK` |
| Large-diff reviewer asked to review a diff under 150 lines | the plan-limited builtin adapter | 7 | none |
| Paid spend over `paid_usd_per_run` / `paid_usd_per_day` | the paid adapters | 7 | the paid adapter's `*_USER_OK` |
| More expensive calls than `expensive_calls_per_run` in a run | `ork-run` / builtin adapters | 9 | `ork-approve <run-dir> override expensive "<words>"` or the matching `*_USER_OK` |
| Writing brief without a runnable `## Acceptance check` command | `ork-run` run | 8 | `ORK_ACCEPT=0` (result is then `done-unchecked`: say so in the report) |
Exit 2: drop to the cheap default or state the reason. Exit 7: reroute as the message says, never retry the same call; its prefix names the reason: `REROUTE budget:` (paid spend), `REROUTE policy:` (third-party code / repo config), `REROUTE writers:` (all writer slots busy). Exit 8: add the acceptance command to the brief. Exit 9 = NEEDS APPROVAL: the message starts with `NEEDS APPROVAL:` and names the exact `ork-approve` command: ask the user, record their own words, rerun; never invent an approval.
Every override and reason is logged in the run folder (`*_justify.log`, `*_overrides.log`) and goes into the report.
Not enforceable by scripts: `claude-agent` instruments and the conductor itself, and calls to an instrument made outside orkestra. Those rely on SKILL.md rules.

Upgrading the kit: let running dispatches finish first (drain them). The writer-lock protocol changed (an `fcntl` flock held by a helper, released when the holder exits); mixing an old kit's marker-based writers with a new kit's flock writers in one run can leave two writers believing they hold the lock.

## Decision rules (first match wins)
1. Risky FILES (security, auth, tokens, secrets, payments, migrations, permissions: `risky.txt` words in the path, or config `risky_paths:`): only those files go to the instrument with the `risky` strength, as their own subtask (`<id>-risky`). The rest of the same feature is routed by rules 2-4. Every diff touching a risky file gets a security-focused review (`ork-gate` decision `review-risky`, never skipped). Concurrency logic with an unclear solution: the `backend-hard` strength (rule 4, hard). A fuzzy spec: ask the user (max 3 questions) before routing; the `risky` instrument only if it stays fuzzy.
   `ork-route` applies rules 1-4 deterministically: pipe the subtasks into it (`id<TAB>text<TAB>files`), paste its rows into the plan and change only what is wrong (say why).
2. Low-risk text (summary, docs, commit msg, boilerplate, test skeleton): an instrument with the `text` role/strength (third_party ok). Check the output.
3. UI work: an instrument with the `ui` / `ui-small` strength (config `ui:` overrides). No runnable UI instrument: the `backend-hard` strength.
4. Backend by difficulty:
   - Hard (algorithms, performance, cross-cutting logic whose solution is unclear): an instrument with the `backend-hard` strength. NOT hard: foundational/scaffold code with fully specified contracts, however many files; that is medium.
   - Medium with a clear spec: alternate among the enabled `backend-medium` instruments in registry priority order, in turn across the run's subtasks.
   - Simple (one area, clear contract), tiny edits (under ~20 lines), fix loops: an instrument with the `backend-simple` / `fix-loop` strength.
5. A plan-limited instrument's usage above its threshold in any window, or it hits its limit: its share moves to the cheaper enabled instruments (alternate); only rule-1 work stays on the `risky` instrument. Enforced: the scripts check `ork-usage --limits --check 80` and exit 7 with a reroute message. The matching `*_USER_OK` bypasses it only after the user approved that exact call in chat.
5b. Idle subscription quota ("use it or lose it", quota-boss): unused weekly quota on a subscription-limited plan instrument is gone at its reset. When `ork-usage --idle` reports a high idle share (week mostly unused, reset near, short window calm, snapshot under 6h old), `ork-route` moves up to 3 cheap rows per batch to that instrument's default (free that week; the cheap instruments are paid). Never its expensive tier. `ORK_IDLE=0` turns it off, `ORK_IDLE_MIN` sets the threshold.
5c. Unavailable instruments: when a dispatch fails without any change and the tool's own output says it cannot run (model not supported for the plan, not logged in, CLI too old), the scripts record it in `~/.config/orkestra/unavailable.jsonl` and print `UNAVAILABLE:`. `ork-route` skips that instrument+model for 24h. Fix the cause (login, update), then `ork-route --clear-unavailable`. `ork-route --unavailable` lists them.
6. Merge conflicts from `ork-wt integrate`: the instrument with the `risky` strength in the integration worktree, with the contracts in the brief.

## Model choice (conductor picks per subtask, writes it in the plan table)
Concrete model/effort come from `ork-route` and the registry: `ork-registry get <instrument>` shows `models.default` (cheap first) and `models.expensive`, and `efforts.default` / `efforts.expensive`. Set `ORK_RUN_MODEL` / `ORK_RUN_EFFORT` only to leave the default; an expensive pick needs `ORK_RUN_JUSTIFY` (mapped to the instrument's justify env).
| Work | Pick |
|---|---|
| Medium backend, tests, scripts, scaffold / foundational code with fully specified contracts | the instrument's cheap default (`models.default` / `efforts.default`) |
| Simple / mechanical | the instrument's cheap default (its `low` effort when it has one) |
| Hard: algorithms, perf, cross-cutting logic with an unclear solution | the instrument's expensive model/effort + `ORK_RUN_JUSTIFY`; the highest effort only for a second attempt |
| First review of the run (full diff, 150+ lines) | the large-diff reviewer's expensive default (automatic, reason logged) |
| Re-review (incremental, 150+ new lines; max 2 reviews by that reviewer per run) | its cheap default |
"When in doubt, escalate" is about quality risk (route risky work to a stronger tier, escalate after failures), not a reason to pick the expensive tier up front.
Never the auto-delegating highest effort without the user's OK (the scripts refuse it).
Escalating a failed subtask: raise the model/effort one step on the same instrument first, then move one tier. A raise into the expensive tier still needs a reason and a line to the user.

## Review gate (run before every review)
`ork-gate <worktree> <base> <run-dir>` decides, and prints the next command:
| Decision | When | Action |
|---|---|---|
| `none` | HEAD already reviewed | nothing |
| `review-risky` | diff touches a risky file | the printed command (security focus; small-diff reviewer <150 lines, large-diff reviewer 150+) |
| `skip` | <=30 lines, no risky file, `ork-verify check` pass/fail-preexisting at this HEAD | gate marks it reviewed itself; no reviewer |
| `verify-first` | <=30 lines and no risky file, but no ork-verify result at this HEAD | `ork-verify check <wt>`, then the gate again |
| `review` | under 150 / 150+ lines | the printed reviewer |
The gate replaces the old "conductor reads diffs under 30 lines" step: the conductor no longer reviews small diffs itself.
Reviewer family rule: the reviewer is never from a model family that actually built the reviewed work. The gate reads who built it from `results.jsonl` (on a re-review only work after the last review) plus `--builder <family>` for work done outside the scripts (a `claude-agent` builder → `--builder anthropic`). Preference order and size split come from the registry (`review` role, `review-small` / `review-large` strengths, priority). If every family built something: the last reviewer in the order, flagged "same-family": tell the user.

## Fix tasks
- One fix task per review (and per failing verify), never one per finding: `ork-fixbrief <run-dir> <fix-id> [--note "..."]` writes the brief from the last review's BLOCKING items with evidence + the NEW verify failures, acceptance = verify command. Owner it suggests: the `fix-loop` instrument, or the `risky` instrument if a risky file is involved.
- Fix tasks run directly in the integration worktree (`ork-run <instrument> run <integration-wt> <brief> <out.md>`): no new worktree, no integrate step. One writer at a time there.

## Review (incremental, sized by the diff)
Reviews are incremental per run: `<run-dir>/last_reviewed` holds the last reviewed HEAD. The first review covers `git diff <base>...HEAD`; each later one covers only `git diff <last_reviewed>...HEAD`. The reviewers compute the range, skip when nothing is new, and update `last_reviewed` on success. `--full` forces the whole diff (rarely needed: history rewritten, or the user asks). Run `ork-gate` before every review; on `skip` it marks the range reviewed itself.
Review contract (one prompt for every reviewer, built by `ork_review_prompt` in `_ork_common.sh`):
- BLOCKING needs evidence: a failing test/command, or a concrete input/sequence -> wrong result. No evidence = ADVISORY.
- New BLOCKING only for code inside the reviewed diff; older code is ADVISORY unless the diff breaks it.
- A re-review first rules on the previous review's BLOCKING items (`PREVIOUS: FIXED | STILL OPEN`), read from `<run-dir>/last_review_out`.
- The conductor treats a BLOCKING item without evidence as ADVISORY, whoever wrote it. The `risky` instrument in review mode follows the same contract.
Who reviews (by the changed lines of that range):
| Diff | Reviewer | Command |
|---|---|---|
| <=30 lines, verified, no risky file | nobody (`ork-gate` skip) | `ork-gate` marks it |
| under 150 lines | the small-diff reviewer | the command `ork-gate` printed |
| 150+ lines | the large-diff reviewer | the command `ork-gate` printed (first: expensive default; re-review: cheap default) |
The large-diff reviewer never reviews a diff under 150 lines (the scripts refuse). Max 2 reviews by that reviewer per run (exit 7 beyond; the matching `*_USER_OK` only with the user's approval).

## Review fallback (reviewer at its limit, capped or unavailable)
Run the next reviewer `ork-gate` names: read-only, same format (`BLOCKING:` / `ADVISORY:` / `VERDICT:`), incremental. It refuses a dirty worktree and discards any file it writes; if it moves HEAD it fails, inspect before continuing.
The `risky` instrument in review mode only if the other reviewers are unavailable too.

## Escalation (same issue failed twice)
Cheap text → cheap code → subscription-limited code → the instrument with the `risky` strength → (user approval) conductor.
A paid code instrument that fails before touching the worktree falls back to its next provider automatically where the adapter supports it.

## Measuring a kit change (A/B)
A ratio under 1.15x (cost, time or tokens) is inside run-to-run spread: report it as "no measurable difference", not a saving. Claim a gain only at 1.15x or more, on at least 2 tasks of the kind it targets.

## Paid-API cost accounting
Paid usage is logged per call with token counts and the price in force; `ork-usage` (and so the budget guards, `ork-report`, `ork-wake`) prices cache hits at the cached rate where the provider publishes one, off-peak at half where the provider has peak pricing, and unknown/published-miss rates otherwise. `ork-usage` shows a `cache` column (hit share of input tokens). A paid instrument without a published cache-hit price is billed as misses (upper bound).
Brief text order is stable-first (context.md, frozen tests, tablet, then the task). Cache hits come from each adapter's own constant prefix and the earlier turns of the same task.

## Limits and fallbacks
- A plan/usage limit (usage limit / 429) or exit 7: reroute pending tasks per rule 5 / the message, tell the user.
- Peak pricing hours for a paid provider: the scripts apply them; you do not compute them by hand.
- Fix tasks (`ork-fixbrief` briefs carry `<!-- ork:fix -->`; or a brief file named `fix*`) run on the `fix-loop` instrument's fastest provider first: the user waits on fix loops.
- Paid budget reached (exit 7): route to a non-paid instrument, or ask the user. `ork-usage --spent --run <run-id>` shows the run's spend.
- Never send secrets, `.env` files, keys or customer data to any instrument with `third_party = true`. The text adapter refuses inputs that look like secrets. The builtin third-party adapters that enforce a sandbox (the `ork-ds` API runners) are sandboxed (writes only to the worktree + git dir; no reads of `~/.ssh`, keychains, `~/.codex`, `~/.gemini`, `~/.claude`, `~/.config/orkestra`); a `kind = "cli"` third-party instrument runs its template through an ordinary `bash -c` with the caller's filesystem permissions, so treat it as unsandboxed. Every third-party instrument sees the whole worktree and has network access: keep secret files out of `worktree_copy`, and honor `third_party: off` in config (the generic switch; legacy alias `deepseek: off`; the scripts refuse with exit 6/7 and the text adapter skips its paid provider). A third-party instrument that cannot read `.env*` files under `~` means tasks that need `worktree_copy` secrets go to non-third-party instruments.
- Keys live in macOS Keychain or env; never print them.

## Brief quality checklist
Run-wide facts (stack, contracts, conventions, never-touch, verify) go once into `<run-dir>/context.md`; the scripts prepend it to every brief. A brief is a delta: goal, files allowed, task-specific context, ONE acceptance command. Target 15-25 lines. If the goal, files or acceptance command is missing, the brief is not ready. Every instrument gets the same brief format; a `claude-agent` builder gets the brief text plus "read <run-dir>/context.md first".

## Cheap text work runs automatically (scripts call the text adapter)
- Failed task (`ORK_RESULT` not pass): the script writes `<out>.digest.md` (<=12 lines: tried, exact errors, files, cause, left) and prints it. Read the digest, not the log. `ORK_DIGEST=0` off.
- `ork-wt commit <worktree>` without a message: the message is written from the staged diff (`commit-msg`).
- `ork-report <run-dir>`: facts file + report draft for step 7.
- The text adapter never accepts a reply cut at `max_tokens`: same model once more with 2x tokens, then the next model. Default `--max-tokens` 8000.
All of these honor `cheap_text: off` / `third_party: off` (legacy `deepseek: off`) and the secret filter; when refused they fall back to plain text (log tail, generic commit message, facts file).

## Task results (scripts, not transcripts)
Every `run` ends with one line: `ORK_RESULT {"result": "pass|accept-fail|holdout-fail|no-change|tool-fail|done-unchecked|tests-tampered", "lines", "files", ...}`.
The script itself runs the brief's acceptance command in the worktree (`ORK_ACCEPT=0` skips it, e.g. a slow build already covered by verify). The same JSON is saved as `<out>.status.json` and appended to `<run-dir>/results.jsonl`.
- `pass`: do not open `out.md`; go on.
- `accept-fail`: the script prints the last 15 lines of `<out>.accept.log`; route the fix with those lines.
- `accept-fail` / `no-change` / `tool-fail`: the script prints `<out>.digest.md`; route the fix from it. Open `out.md` or the log only if the digest is unclear.
- `done-unchecked`: no acceptance command; read the diff stat.
- `holdout-fail`: the brief's acceptance passed, the held-out check did not (below). Fix brief: the broken behaviour as input -> expected, never the held-out command or test.

## Held-out acceptance (loop-kit)
An agent that sees its acceptance check can write code that passes only that check. For hard or spec-heavy tasks (rule 4 hard, tests-first runs, anything that failed review once), the conductor writes a second check the agent never sees: `~/.config/orkestra/holdout/<run-id>/<task>.holdout.md`, same `## Acceptance check` fenced block as a brief (a different input set, an edge case from the spec, a behavioural script). Keep its test files in that folder too and call them by absolute path, so they never enter the worktree. The scripts run it after a `pass` (`holdout_rc` in the result). Unseen, not secret: non-sandboxed instruments could read the folder, the sandboxed third-party adapter cannot. Skip it for small tasks (`ORK_HOLDOUT=0` turns it off).

## Parallel worktrees: early conflicts and merge driver
- `ork-wt overlap <run-id>` while tasks run (after each finishes, before the next dispatch): `OVERLAP a b: files` = those branches will conflict; `TOUCH a b: files` = two worktrees changed the same file (committed or not). On an OVERLAP: make the later task depend on the earlier (`--from`), narrow its files, or plan the resolver; do not wait for integrate to find out.
- `ork-wt integrate` prints the same prediction (`predicted:`) before merging.
- weave (Ataraxy-Labs/weave, `brew install weave`): entity-level merge driver, 38 languages, plain git for the rest. When `weave-driver` is on PATH, orkestra's merges use it (config `merge_driver: auto|weave|git`, default auto): two agents adding different functions or keys to one file merge cleanly. Applied per command (`git -c`), the user's repo config is untouched. Real conflicts carry a `refused_by:` reason; the `risky`-instrument resolver brief adds `weave explain <file>` before and `weave check` after resolving.

## Frozen acceptance tests
When task `t0` (tests-first) finishes, `ork_task_result` freezes the test files it wrote (`<run-dir>/frozen.json`, sha256). Every later brief lists them as do-not-edit, and any task or `ork-verify check` that changed one gets `tests-tampered` (not pass). Route the task back to implement; never edit tests to pass. Wrong tests: ask the user, then `ork-freeze clear <run-dir>` (or `ORK_ALLOW_TEST_EDIT=1` for one call), and say it in the report. Manual freeze for other test tasks: `ork-freeze save <wt> <run-dir> --since <ref> --task <id>`.

## Project tablet
`<repo>/.orkestra/tablet.jsonl` (git-excluded, kept across runs, max 40): decisions, constraints, recurring defects. `ork-fixbrief` adds every evidenced review defect (repeats bump a counter); the scripts append the index (12 lines) to every brief. The conductor adds only what the user decides: `ork-tablet add decision "<one line>"`. No secrets (briefs go to third-party models).

## Tests-first and baseline verify
- When acceptance criteria are testable, the plan's first subtask `t0` (cheap, `tests` strength) writes them as failing tests. Implementation tasks start from its branch (`ork-wt new <run> <task> --from t0`) and their acceptance command is those tests. Skip t0 for pure UI/visual work or when tests already cover the change.
- `ork-verify baseline <first worktree>` right after the first `ork-wt new` (before t0 or any agent runs). At integration, `ork-verify check <integration-wt>`: `pass`, `fail-preexisting` (all failures were there before: not this run's fault, list in report, no fix loop) or `fail` with only the NEW failure lines (route those).
