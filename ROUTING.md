# Orkestra routing guide (read by the conductor)

The conductor writes no project code (SKILL.md Hard rule 8): every code change below goes to an instrument.

## Instruments

| Instrument | Command | Cost | Strong at | Weak at |
|---|---|---|---|---|
| Conductor (Opus) | — | Claude plan, most expensive | contracts, routing, integration judgment | — (does not write code) |
| ork-builder (sonnet) | Agent tool | Claude plan | security, auth, payments, migrations, concurrency, merge conflicts, last-tier fixes | — |
| ork-scout (haiku) | Agent tool | Claude plan, cheap | read-only recon | writing |
| Codex | `ork-codex run/review` | ChatGPT plan limits (`gpt-6.2-sol/medium` default; astra or high+ = expensive) | hard backend, algorithms, independent review of large diffs | pixel-level UI, small-diff reviews |
| DeepSeek | `ork-ds run` | pay-as-you-go, cheap. Runs on the Deploy bridge first (`deepseek-v4.1-flash`, $0.10/$0.35 per M), DeepSeek API (`deepseek-flash`, $0.30/$1.20, 2x at peak) as fallback; `ORK_DS_MODEL=deepseek-v4-pro` goes to the DeepSeek API first | medium/simple backend, scripts, tests, small edits, fix loops | vague specs |
| Antigravity CLI (`agy`) | `ork-ui run` | Google plan, pooled accounts (`ork-ui accounts`) | frontend/UI, AND medium backend share, large context | — |
| Antigravity IDE handoff | `ork-ui run` with `ORK_UI=antigravity` | Google plan | UI with visual iteration (user drives the IDE) | needs user hands |
| Deploy.com | `ork-or gen` (default provider) | pay-as-you-go, cheapest (GLM-5.3-Flash text, DeepSeek-V4.1-Flash code) | summaries, boilerplate, test skeletons, docs, commit msgs | multi-file or risky work |
| Deploy DeepSeek bridge | `ork-ds run` first provider (auto) | Deploy prices | DeepSeek's default backend | needs `litellm` (missing: DeepSeek API runs) |
| OpenRouter free | `ork-or gen --provider openrouter` (auto fallback) | $0 | same as Deploy text work | quality varies |

## Cost tiers (every plan row names one)
| Tier | What |
|---|---|
| free | OpenRouter `:free` models (`ork-or --provider openrouter`) |
| cheap pay-as-you-go | DeepSeek (`ork-ds`, `deepseek-flash`; `deepseek-v4-pro` still cheap), Deploy (`ork-or`) |
| subscription-limited | Codex `gpt-6.2-sol` at low/medium, agy (non-xhigh), ork-builder, ork-scout |
| expensive | Codex `gpt-6.2-astra` or any effort `high`/`xhigh`/`max`; agy `*-xhigh`; DeepSeek `deepseek-v4-pro` (gated as expensive: ~4x flash) |
Cheap is the default. An expensive pick needs a one-line reason in the plan, and the conductor tells the user before dispatch.
`ork-codex` / `ork-ui` / `ork-ds` refuse an expensive pick without `ORK_CODEX_JUSTIFY` / `ORK_AGY_JUSTIFY` / `ORK_DS_JUSTIFY` (exit 2) and log the reason to the run folder.

## Enforced limits (scripts, not conductor attention)
The policy file (`$ORK_POLICY` > `$ORK_CONF/policy.toml` > built-in defaults = `examples/policy.example.toml`) says how much the conductor may do alone. `<repo>/.orkestra/config.md` lines and the `ORK_*` env overrides can only TIGHTEN it (strictest wins; a looser value is ignored with one stderr note), and an invalid policy file stops every script (exit 1). `ork-policy show [--repo P]` prints the effective value and its source per key; `ork-policy validate [FILE]` checks a file.
| Policy key | Default | Effect |
|---|---|---|
| `autonomy` | `plan-approve` | `auto-local` < `plan-approve` < `ask-every-step`: which recorded approvals (`ork-approve` -> `<run-dir>/approvals.log`) a writing dispatch needs |
| `push` | `never` | `allowed-branches` < `ask` < `never`: the only way to push is `ork-ship <run-dir> <branch>` |
| `push_branches` | `[]` | globs for `allowed-branches`; the main branch never matches |
| `merge_main` | `ask` | `ask` < `never`: `ork-wt finish` needs a recorded `merge <run-id>` approval |
| `max_parallel_writers` | `4` | smaller is stricter: concurrent writers, waits `ORK_WRITER_WAIT` (600 s) then reroutes |
| `third_party_code` | `ask` | `on` < `ask` < `off`: sending code to DeepSeek/Deploy (`ork-ds`, `ork-run`) |
| `codex_limit_pct` | `80` | smaller is stricter: Codex plan usage above which `ork-codex` reroutes |
| `budget.paid_usd_per_run` | `1.50` | smaller is stricter: paid API spend per run (`ORK_DS_BUDGET_RUN`) |
| `budget.paid_usd_per_day` | `5.00` | smaller is stricter: paid API spend per rolling day (`ORK_DS_BUDGET_DAY`) |
| `budget.expensive_calls_per_run` | `3` | smaller is stricter: expensive picks per run (`ORK_EXPENSIVE_PER_RUN`; 0 = none without approval) |

| Limit | Script | Exit | Override (only after the user approved that call in chat) |
|---|---|---|---|
| Expensive Codex pick without reason | `ork-codex` | 2 | `ORK_CODEX_JUSTIFY` |
| agy `*-xhigh` without reason | `ork-ui` | 2 | `ORK_AGY_JUSTIFY` |
| `deepseek-v4-pro` without reason | `ork-ds` | 2 | `ORK_DS_JUSTIFY` |
| Codex plan above `codex_limit_pct` in any window (65% if the snapshot is older than 2h) | `ork-codex` | 7 | `ORK_CODEX_USER_OK` |
| More than 4 `ork-codex run` calls in a run | `ork-codex` | 7 | `ORK_CODEX_USER_OK` |
| More than 2 Codex reviews in a run | `ork-codex` | 7 | `ORK_CODEX_USER_OK` |
| Codex review of a diff under 150 lines | `ork-codex` | 7 | none |
| DeepSeek/Deploy spend over `paid_usd_per_run` / `paid_usd_per_day` | `ork-ds` | 7 | `ORK_DS_USER_OK` |
| More expensive calls than `expensive_calls_per_run` in a run | `ork-codex` / `ork-ui` / `ork-ds` / `ork-run` | 9 | `ork-approve <run-dir> override expensive "<words>"` or the matching `*_USER_OK` |
| Writing brief without a runnable `## Acceptance check` command (missing, empty, `<placeholder>`) | `ork-codex` / `ork-ds` / `ork-ui` run | 8 | `ORK_ACCEPT=0` (result is then `done-unchecked`: say so in the report) |
Exit 2: drop to the cheap default or state the reason. Exit 7: reroute as the message says, never retry the same call; its prefix names the reason: `REROUTE budget:` (paid spend), `REROUTE policy:` (third-party code / repo config), `REROUTE writers:` (all writer slots busy). Exit 8: add the acceptance command to the brief (a fix brief gets the config `verify:`; set it). Exit 9 = NEEDS APPROVAL: the message starts with `NEEDS APPROVAL:` and names the exact `ork-approve` command: ask the user, record their own words, rerun; never invent an approval.
Every override and reason is logged in the run folder (`*_justify.log`, `*_overrides.log`) and goes into the report.
Not enforceable by scripts: Claude subagents and the conductor itself, and Codex calls made outside orkestra (e.g. other skills calling `codex exec`). Those rely on SKILL.md rules.

## Decision rules (first match wins)
1. Risky FILES (security, auth, tokens, secrets, payments, migrations, permissions: `risky.txt` words in the path, or config `risky_paths:`): only those files go to ork-builder, as their own subtask (`<id>-risky`). The rest of the same feature is routed by rules 2-4. Every diff touching a risky file gets a security-focused review (`ork-gate` decision `review-risky`, never skipped). Concurrency logic with an unclear solution: Codex (rule 4, hard). A fuzzy spec: ask the user (max 3 questions) before routing; ork-builder only if it stays fuzzy.
   `ork-route` applies rules 1-4 deterministically: pipe the subtasks into it (`id<TAB>text<TAB>files`), paste its rows into the plan and change only what is wrong (say why).
2. Low-risk text (summary, docs, commit msg, boilerplate, test skeleton): `ork-or` (Deploy, then OpenRouter free). Check the output.
3. UI work: `ork-ui` (agy). Exit 4 (no agy): Codex.
4. Backend by difficulty:
   - Hard (algorithms, performance, cross-cutting logic whose solution is unclear): Codex. NOT hard: foundational/scaffold code with fully specified contracts, however many files; that is medium.
   - Medium with a clear spec: alternate DeepSeek and agy (`ork-ds`, `ork-ui`), in turn across the run's subtasks.
   - Simple (one area, clear contract), tiny edits (under ~20 lines), fix loops: DeepSeek.
5. Codex plan above 80% used in any window or Codex hits its limit: Codex's share moves to DeepSeek and agy (alternate); only rule-1 work stays on ork-builder. Enforced: `ork-codex run|review` checks `ork-usage --limits --check 80` and exits 7 with a reroute message. `ORK_CODEX_USER_OK="<what the user approved>"` bypasses it only after the user approved that exact call in chat.
5b. Idle Codex quota ("use it or lose it", quota-boss): unused weekly Codex quota is gone at its reset. When `ork-usage --idle` reports `CODEX_IDLE` >= 0.35 (week mostly unused, reset near, short window calm, snapshot under 6h old), `ork-route` moves up to 3 DeepSeek rows per batch to Codex `gpt-6.2-sol`/`medium` (free that week; DeepSeek is paid). Never astra/high. `ORK_IDLE=0` turns it off, `ORK_IDLE_MIN` sets the threshold.
5c. Unavailable instruments: when a dispatch fails without any change and the tool's own output says it cannot run (model not supported for the plan, not logged in, CLI too old), the scripts record it in `~/.config/orkestra/unavailable.jsonl` and print `UNAVAILABLE:`. `ork-route` skips that tool+model for 24h (DeepSeek <-> agy, Codex -> DeepSeek). Fix the cause (login, update), then `ork-route --clear-unavailable`. `ork-route --unavailable` lists them.
6. Merge conflicts from `ork-wt integrate`: ork-builder in the integration worktree, with the contracts in the brief.

## Model choice (conductor picks per subtask, writes it in the plan table)
Codex: defaults are `gpt-6.2-sol` / `medium`; set `ORK_CODEX_MODEL` / `ORK_CODEX_EFFORT` only to leave them. `ork-codex models` lists what the account has.
| Codex work | Model | Effort | Tier |
|---|---|---|---|
| Medium backend, tests, scripts, scaffold / foundational code with fully specified contracts | `gpt-6.2-sol` | `medium` (default) | subscription-limited |
| Simple / mechanical when Codex is the only option | `gpt-6.2-sol` | `low` | subscription-limited |
| Hard: algorithms, perf, cross-cutting logic with an unclear solution | `gpt-6.2-astra` | `high` + `ORK_CODEX_JUSTIFY`; `xhigh` only for a second attempt | expensive |
| First review of the run (full diff, 150+ lines) | `gpt-6.2-astra` | `high` (automatic default, reason logged) | expensive |
| Re-review (incremental, 150+ new lines; max 2 Codex reviews per run) | `gpt-6.2-sol` | `medium` (default) | subscription-limited |
"When in doubt, escalate" is about quality risk (route risky work to a stronger tier, escalate after failures), not a reason to pick astra/high up front.
Never `ultra` (auto-delegates, burns limits; `ork-codex` refuses it). `max` only with the user's OK.
agy: set `ORK_AGY_MODEL` on each `ork-ui` call (effort is part of the id). `ork-ui models` lists usable ids.
| agy work | Model |
|---|---|
| Medium backend share, normal UI work | `gemini-pro-orchestrator-neon` (default: Neon plans, Hydrogen executes, fewer tokens) |
| Hard UI/backend (complex state, tricky layout logic, many files) | `gemini-4-neon-high`; `gemini-4-neon-xhigh` only for the hardest or a second attempt |
| Simple / mechanical (styling tweaks, boilerplate, small edits) | `gemini-4-hydrogen-medium` (`-low` for trivial) |
Do not route Claude models through agy (Claude work goes to ork-builder). Retiring on 2026-11-30, refused by `ork-ui`: Argon, Gemini 3.8 Flash, GPT-OSS.
DeepSeek: `ORK_DS_MODEL=deepseek-flash` (default) for routine work, `deepseek-v4-pro` (+ `ORK_DS_JUSTIFY`) for hard backend or a second attempt.
Escalating a failed subtask: raise the model/effort one step on the same instrument first, then move one tier. A raise into the expensive tier still needs a reason (Codex: `ORK_CODEX_JUSTIFY="second attempt: <what failed>"`) and a line to the user.

## Review gate (run before every review)
`ork-gate <worktree> <base> <run-dir>` decides, and prints the next command:
| Decision | When | Action |
|---|---|---|
| `none` | HEAD already reviewed | nothing |
| `review-risky` | diff touches a risky file | the printed command (security focus; agy neon-high <150 lines, Codex 150+) |
| `skip` | <=30 lines, no risky file, `ork-verify check` pass/fail-preexisting at this HEAD | gate marks it reviewed itself; no reviewer |
| `verify-first` | <=30 lines, no risky file, no verify at this HEAD | `ork-verify check <wt>`, then the gate again |
| `agy` / `codex` | <150 / 150+ lines | the printed command |
The gate replaces the old "conductor reads diffs under 30 lines" step: the conductor no longer reviews small diffs itself.
Reviewer family rule (kiln): the reviewer is never from a model family that actually built the reviewed work. The gate reads who built it from `results.jsonl` (on a re-review only work after the last review; codex=openai, deepseek/deploy-code=deepseek, agy=google). Work done by ork-builder is invisible to the scripts: pass `--builder anthropic`. Order: <150 lines agy, `ork-ds review`, ork-builder review mode; 150+ Codex, agy neon-high, `ork-ds review`, ork-builder. `same-family` flag = every family built part of it: tell the user.

## Fix tasks
- One fix task per review (and per failing verify), never one per finding: `ork-fixbrief <run-dir> <fix-id> [--note "..."]` writes the brief from the last review's BLOCKING items with evidence + the NEW verify failures, acceptance = verify command. Owner it suggests: DeepSeek, or ork-builder if a risky file is involved.
- Fix tasks run directly in the integration worktree (`ork-ds run <integration-wt> <brief> <out.md>`): no new worktree, no integrate step. One writer at a time there.

## Review (incremental, sized by the diff)
Reviews are incremental per run: `<run-dir>/last_reviewed` holds the last reviewed HEAD. The first review covers `git diff <base>...HEAD`; each later one covers only `git diff <last_reviewed>...HEAD`. `ork-codex review` and `ork-ui review` compute the range, skip when nothing is new, and update `last_reviewed` on success. `--full` forces the whole diff (rarely needed: history rewritten, or the user asks). Run `ork-gate` before every review; on `skip` it marks the range reviewed itself. (`ork-codex mark` is still there for a manual mark.)
Review contract (one prompt for every reviewer, built by `ork_review_prompt` in `_ork_common.sh`):
- BLOCKING needs evidence: a failing test/command, or a concrete input/sequence -> wrong result. No evidence = ADVISORY.
- New BLOCKING only for code inside the reviewed diff; older code is ADVISORY unless the diff breaks it.
- A re-review first rules on the previous review's BLOCKING items (`PREVIOUS: FIXED | STILL OPEN`), read from `<run-dir>/last_review_out`.
- The conductor treats a BLOCKING item without evidence as ADVISORY, whoever wrote it. ork-builder in review mode follows the same contract.
Who reviews (by the changed lines of that range):
| Diff | Reviewer | Command |
|---|---|---|
| <=30 lines, verified, no risky file | nobody (`ork-gate` skip) | `ork-gate` marks it |
| under 150 lines | agy | `ork-ui review <wt> <base> <out.md>` (`gemini-pro-orchestrator-neon`) |
| 150+ lines | Codex | `ork-codex review <wt> <base> <out.md>` (first: astra/high; re-review: sol/medium) |
Codex never reviews a diff under 150 lines (`ork-codex review` exits 7). Max 2 Codex reviews per run (exit 7 beyond; `ORK_CODEX_USER_OK` only with the user's approval).

## Review fallback (Codex at its limit, capped or unavailable)
`ork-ui review <integration-worktree> <base> <out.md>`: read-only agy review, same format (`BLOCKING:` / `ADVISORY:` / `VERDICT:`), incremental, `gemini-4-neon-high` for 150+ lines. It refuses a dirty worktree and discards any file agy writes; if agy moves HEAD it fails, inspect before continuing.
ork-builder in review mode only if agy is unavailable too.

## Escalation (same issue failed twice)
Deploy/OpenRouter text → DeepSeek / agy → Codex → ork-builder → (user approval) conductor.
`ork-ds` auto-falls back from DeepSeek API to the Deploy bridge only when the first attempt left the worktree untouched.

## Measuring a kit change (A/B)
A ratio under 1.15x (cost, time or tokens) is inside run-to-run spread: report it as "no measurable difference", not a saving. Claim a gain only at 1.15x or more, on at least 2 tasks of the kind it targets.

## Paid-API cost accounting
`ork-ds` logs `cache_hit_tokens` / `cache_write_tokens` per call; `ork-usage` (and so the `ork-ds` budget guard, `ork-report`, `ork-wake`) prices DeepSeek cache hits at the cache-hit rate (flash $0.006 vs $0.30 per 1M at peak, pro $0.044 vs $1.32; api-docs.deepseek.com pricing page) and off-peak calls at half. Deploy/GLM have no published cache-hit price: billed as misses. `ork-usage` shows a `cache` column (hit share of input tokens).
Brief text order is stable-first (context.md, frozen tests, tablet, then the task). Reordering did not change cache hits: the task prompt misses the cache, most likely because Claude Code's system prompt carries the per-worktree path before it. The hits come from Claude Code's own constant prefix and the earlier turns of the same task.

## Experimental (default off)
- `ORK_DS_SQZ=1`: sqz tool-output compression hook inside `ork-ds` (non-bare run with an isolated empty CLAUDE_CONFIG_DIR; `ORK_DS_SQZ=0` = same mode without sqz). No measurable gain on small tasks (most input tokens are Claude Code's own context re-sent each turn, not Bash output). Retry only on log-heavy tasks.

## Limits and fallbacks
- Codex limit ("usage limit" / 429) or `ork-codex` exit 7: reroute pending tasks per rule 5 / the message, tell the user.
- DeepSeek API peak hours (01:00–04:00 and 06:00–10:00 UTC, Mon–Fri) cost 2x. `ork-ds` runs on Deploy first, so this only matters for `deepseek-v4-pro` or when Deploy is down. `ORK_DS_PROVIDER=deepseek-first` restores the old order (e.g. if Deploy output quality drops).
- Fix tasks (`ork-fixbrief` briefs carry `<!-- ork:fix -->`; or a brief file named `fix*`) run on the DeepSeek API first: the user waits on fix loops, and the Deploy bridge is slower at equal quality. New feature work stays Deploy-first.
- DeepSeek/Deploy budget reached (`ork-ds` exit 7): route to agy, or ask the user. `ork-usage --spent --run <run-id>` shows the run's spend.
- Never send secrets, `.env` files, keys or customer data to Deploy, DeepSeek or OpenRouter. `ork-or` refuses inputs that look like secrets. `ork-ds` is sandboxed (writes only to the worktree + git dir; no reads of `~/.ssh`, keychains, `~/.codex`, `~/.gemini`, `~/.claude`, `~/.config/orkestra`), but it sees the whole worktree and has network access: keep secret files out of `worktree_copy`, and honor `deepseek: off` in config (`ork-ds` refuses with exit 6; `ork-or` then skips Deploy). `ork-ds` cannot read `.env*` files under `~`, so tasks that need `worktree_copy` secrets go to Codex/agy.
- Keys live in macOS Keychain (account `orkestra`, services `orkestra-deepseek`, `orkestra-deploy`) or env `DEEPSEEK_API_KEY` / `DEPLOY_API_KEY`. Never print them.

## Brief quality checklist
Run-wide facts (stack, contracts, conventions, never-touch, verify) go once into `<run-dir>/context.md`; `ork-codex`/`ork-ds`/`ork-ui` prepend it to every brief. A brief is a delta: goal, files allowed, task-specific context, ONE acceptance command. Target 15-25 lines. If the goal, files or acceptance command is missing, the brief is not ready. DeepSeek and agy get the same format as Codex; ork-builder gets the brief text plus "read <run-dir>/context.md first".

## Cheap text work runs automatically (scripts call `ork-or`, Deploy GLM first, OpenRouter free fallback)
- Failed task (`ORK_RESULT` not pass): the script writes `<out>.digest.md` (<=12 lines: tried, exact errors, files, cause, left) and prints it. Read the digest, not the log. `ORK_DIGEST=0` off.
- `ork-wt commit <worktree>` without a message: the message is written from the staged diff (`commit-msg`).
- `ork-report <run-dir>`: facts file + report draft for step 7.
- `ork-or` never accepts a reply cut at `max_tokens` (reasoning models): same model once more with 2x tokens, then the next model. Default `--max-tokens` 8000.
All of these honor `cheap_text: off` / `deepseek: off` and the secret filter; when refused they fall back to plain text (log tail, generic commit message, facts file).

## Task results (scripts, not transcripts)
Every `run` ends with one line: `ORK_RESULT {"result": "pass|accept-fail|holdout-fail|no-change|tool-fail|done-unchecked|tests-tampered", "lines", "files", ...}`.
The script itself runs the brief's acceptance command in the worktree (`ORK_ACCEPT=0` skips it, e.g. a slow build already covered by verify). The same JSON is saved as `<out>.status.json` and appended to `<run-dir>/results.jsonl`.
- `pass`: do not open `out.md`; go on.
- `accept-fail`: the script prints the last 15 lines of `<out>.accept.log`; route the fix with those lines.
- `accept-fail` / `no-change` / `tool-fail`: the script prints `<out>.digest.md`; route the fix from it. Open `out.md` or the log only if the digest is unclear.
- `done-unchecked`: no acceptance command; read the diff stat.
- `holdout-fail`: the brief's acceptance passed, the held-out check did not (below). Fix brief: the broken behaviour as input -> expected, never the held-out command or test.

## Held-out acceptance (loop-kit)
An agent that sees its acceptance check can write code that passes only that check. For hard or spec-heavy tasks (rule 4 hard, tests-first runs, anything that failed review once), the conductor writes a second check the agent never sees: `~/.config/orkestra/holdout/<run-id>/<task>.holdout.md`, same `## Acceptance check` fenced block as a brief (a different input set, an edge case from the spec, a behavioural script). Keep its test files in that folder too and call them by absolute path, so they never enter the worktree. The scripts run it after a `pass` (`holdout_rc` in the result). Unseen, not secret: Codex/agy could read the folder, `ork-ds` cannot. Skip it for small tasks (`ORK_HOLDOUT=0` turns it off).

## Parallel worktrees: early conflicts and merge driver
- `ork-wt overlap <run-id>` while tasks run (after each finishes, before the next dispatch): `OVERLAP a b: files` = those branches will conflict; `TOUCH a b: files` = two worktrees changed the same file (committed or not). On an OVERLAP: make the later task depend on the earlier (`--from`), narrow its files, or plan the resolver; do not wait for integrate to find out.
- `ork-wt integrate` prints the same prediction (`predicted:`) before merging.
- weave (Ataraxy-Labs/weave, `brew install weave`): entity-level merge driver, 38 languages, plain git for the rest. When `weave-driver` is on PATH, orkestra's merges use it (config `merge_driver: auto|weave|git`, default auto): two agents adding different functions or keys to one file merge cleanly. Applied per command (`git -c`), the user's repo config is untouched. Real conflicts carry a `refused_by:` reason; the ork-builder resolver brief adds `weave explain <file>` before and `weave check` after resolving.

## Frozen acceptance tests
When task `t0` (tests-first) finishes, `ork_task_result` freezes the test files it wrote (`<run-dir>/frozen.json`, sha256). Every later brief lists them as do-not-edit, and any task or `ork-verify check` that changed one gets `tests-tampered` (not pass). Route the task back to implement; never edit tests to pass. Wrong tests: ask the user, then `ork-freeze clear <run-dir>` (or `ORK_ALLOW_TEST_EDIT=1` for one call), and say it in the report. Manual freeze for other test tasks: `ork-freeze save <wt> <run-dir> --since <ref> --task <id>`.

## Project tablet
`<repo>/.orkestra/tablet.jsonl` (git-excluded, kept across runs, max 40): decisions, constraints, recurring defects. `ork-fixbrief` adds every evidenced review defect (repeats bump a counter); the scripts append the index (12 lines) to every brief. The conductor adds only what the user decides: `ork-tablet add decision "<one line>"`. No secrets (briefs go to third-party models).

## Tests-first and baseline verify
- When acceptance criteria are testable, the plan's first subtask `t0` (DeepSeek, cheap) writes them as failing tests. Implementation tasks start from its branch (`ork-wt new <run> <task> --from t0`) and their acceptance command is those tests. Skip t0 for pure UI/visual work or when tests already cover the change.
- `ork-verify baseline <first worktree>` right after the first `ork-wt new` (before t0 or any agent runs). At integration, `ork-verify check <integration-wt>`: `pass`, `fail-preexisting` (all failures were there before: not this run's fault, list in report, no fix loop) or `fail` with only the NEW failure lines (route those).
