# Run <run-id>: <one-line goal>

## Goal and acceptance
- <testable criterion>

## Contracts
In `context.md` (written once, prepended to every brief by the scripts). Summarize here in 1-3 lines.

## Subtasks
<!-- Rows: start from `ork-route` output; change only what is wrong and say why. The `owner` column is the
     instrument name or display label `ork-route` printed; `ork-run` resolves an unambiguous label and rejects
     an ambiguous one (use `ork-registry list` for the canonical name). -->
| id | owner | model | effort | tier | why this pick (required if expensive) | files | depends | acceptance |
|---|---|---|---|---|---|---|---|---|
| t0 | DeepSeek | deepseek-flash | — | cheap pay-as-you-go | tests-first: acceptance criteria as failing tests (frozen automatically when t0 finishes) | <test paths> | — | tests compile, fail for the right reason |
| t1 | DeepSeek | deepseek-flash | — | cheap pay-as-you-go | | <paths> | t0 | <t0's tests for this part> |
| t2 | Codex | gpt-6.2-sol | medium | subscription-limited | | <paths> | t1 | <cmd> |
| t3 | Codex | gpt-6.2-astra | high | expensive | <one line: why medium is not enough> | <paths> | — | <cmd> |

Tiers: free / cheap pay-as-you-go / subscription-limited / expensive (ROUTING.md "Cost tiers").
Expensive = Codex gpt-6.2-astra or effort high+, agy *-xhigh. Each needs a reason here and is told to the user before dispatch.
Scaffold / foundational code with fully specified contracts is medium, not hard.

## Review plan
- Contract: BLOCKING needs evidence; re-review rules on earlier items + new diff only (scripts enforce the prompt).
- Per review: `ork-gate` decides (skip <=30 verified lines w/o risky files | agy <150 | Codex 150+ | risky = security review). Risky files in this run: <list or none>
- Re-reviews: incremental (`last_reviewed...HEAD`), same size rule; Codex re-review sol/medium; max 2 Codex reviews per run.

## Cost estimate
- Codex plan now: <`ork-usage --limits` line>. Above 80% in any window: no Codex (scripts exit 7).
- Codex calls planned: <n> (<n> expensive). agy: <n>. DeepSeek/Deploy: <n> (~$<x>). Free: <n>.

## Verify
<verify command from config>. Baseline: `ork-verify baseline <first worktree>` before dispatch; at integration `ork-verify check <integration-wt>` (only NEW failures count).
