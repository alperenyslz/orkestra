# Cost and usage

The conductor includes a cost tier in the plan for each task. The registry has three base tiers. An expensive model or effort is marked separately.

| Tier | How it is counted |
| --- | --- |
| Free | Calls to a free endpoint or a local model, with no provider usage charge. |
| Cheap | Pay-as-you-go calls, such as DeepSeek and the Deploy bridge. |
| Subscription-limited | Calls use a plan allowance, such as Codex or Antigravity. |
| Expensive pick | A model or effort matching the instrument's expensive patterns. It can use more of a plan allowance or cost more per API call. |

## Expensive picks

Start with the default model and effort. For example, the built-in Codex entry starts at `gpt-6.2-sol` with `medium` effort for coding. The conductor gives a one-line reason for each expensive choice. Supply the reason in `ORK_CODEX_JUSTIFY`, `ORK_AGY_JUSTIFY`, or `ORK_DS_JUSTIFY`, as appropriate. For custom CLI and API entries, `ork-run` supports `ORK_RUN_JUSTIFY`. A missing reason can return exit 2. The wrappers log reasons for expensive calls. For the default model and effort on an initial full Codex review, the Codex wrapper supplies its own reason.

## Default limits

| Policy key | Default |
| --- | --- |
| `budget.paid_usd_per_run` | USD 1.50 per run |
| `budget.paid_usd_per_day` | USD 5.00 over the last 24 hours |
| `budget.expensive_calls_per_run` | 3 per run |
| `codex_limit_pct` | 80% used in any reported Codex window |

The DeepSeek runner checks logged paid API spend before dispatch. It can reroute at the threshold with exit 7. A call can add spend after this check, so the budget is a dispatch threshold. Codex can also return exit 7 when its plan limit check trips. A stale usage snapshot can make that check more conservative. Once the expensive-call limit is reached, a further expensive call requires user approval (exit 9). [Example policy](../examples/policy.example.toml)

## Inspect a run

- `ork-usage --run <run-id>` shows recorded calls and available usage information for the run.
- `ork-usage --spent --run <run-id>` prints the estimated paid API spend in USD. Use the provider's billing records for actual charges.
- `ork-usage --limits` shows the last known Codex plan windows and account usage where available.
- `ork-policy show` shows the effective limits and their sources.

For a custom paid API instrument, set `price` in its registry entry so Orkestra can estimate spend from recorded usage. [Registry schema](instruments.md#registry-schema)
