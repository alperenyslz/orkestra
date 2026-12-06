# Instruments

The registry lists the workers the conductor can route tasks to. Use `ork-registry path` to find the active file. The default search order is `ORK_INSTRUMENTS`, `$ORK_CONF/instruments.toml`, then the kit's example registry. By default, `ORK_CONF` is `~/.config/orkestra`. When creating your own file, start with the example so you retain the built-in entries you want. [Example registry](../examples/instruments.example.toml)

## Registry schema

Use one `[instrument.<name>]` table per worker. An optional `[conductor]` table sets `host` to `claude-code`, `codex`, or `gemini`. The default host is `claude-code`.

| Field | Meaning |
| --- | --- |
| `kind` | Required. One of `builtin`, `claude-agent`, `cli`, `openai-api`, `anthropic-api`, or `claude-code-proxy`. A built-in needs a `command`. A Claude agent uses Claude Code's Agent tool. |
| `label`, `enabled`, `roles` | Display name, whether the entry is active, and supported work such as `code`, `review`, `text`, or `recon`. The defaults are the entry name, `true`, and `["code"]`. |
| `family`, `tools` | Model family and tool IDs recorded for review selection. They default to the entry name and a list containing that name. Use the same family for entries backed by the same model family. |
| `strengths`, `priority`, `strength_models` | Routing categories and optional per-strength ranks or models. Lower integer ranks come first. Ties and unranked entries follow file order. |
| `tier`, `third_party` | Tier is `free`, `cheap`, or `subscription-limited` (the default). Set `third_party = true` for an external instrument that should be subject to the code-sharing policy. The built-in DeepSeek and text wrappers default to third party. |
| `models`, `efforts` | Tables with a `default` string and optional `expensive` glob list. `model_env`, `effort_env`, and `justify_env` name environment variables used by wrappers that support them. |
| `run`, `review`, `timeout`, `commits` | CLI shell templates, timeout in seconds (default 1800, applied when a timeout utility is available), and whether the run prompt asks the worker to commit (default `true`). The `run` template is required for a CLI. |
| `binary`, `env` | Optional binary override for doctor checks and environment settings for a built-in wrapper, such as `env = { ORK_UI = "gemini" }`. |
| `base_url`, `secret`, `secret_service` | API endpoint, environment variable name for the key, and optional secret-store lookup name. The service defaults to `orkestra-<name>`. Use a URL without credentials. |
| `proxy_port` | Optional local LiteLLM port for an `openai-api` entry. The runner derives a port from the instrument name by default. |
| `price` | Optional USD per million tokens with `input` and `output` rates and an optional `cache_hit` rate. |
| `accounts`, `pool` | Extra account names and pool mode (`off` by default or `auto`). The runner must support using the accounts. |

Supported strengths are `ui`, `ui-small`, `backend-hard`, `backend-medium`, `backend-simple`, `tests`, `fix-loop`, `text`, `review-small`, `review-large`, `risky`, and `recon`.

## CLI

This example wraps Codex CLI and requires a signed-in Codex installation. The runner executes the template in the worktree. It shell-quotes the substituted values for `{worktree}`, `{brief}`, `{prompt_file}`, `{out}`, `{model}`, `{effort}`, and `{base}`. The generated prompt file includes the task brief and the runner's instructions.

```toml
[instrument.codex-cli]
kind = "cli"
family = "openai"
roles = ["code"]
strengths = ["backend-simple"]
commits = false
run = 'codex exec --sandbox workspace-write --output-last-message {out} "$(cat {prompt_file})"'
```

## OpenAI-compatible API

API-backed instruments use headless Claude Code. The `openai-api` kind also needs `litellm` on PATH to run a local proxy. This example points to an Ollama server on the same machine. Start the server and use a model it has installed. Loopback endpoints can omit `secret` when the server needs no key.

```toml
[instrument.local]
kind = "openai-api"
base_url = "http://127.0.0.1:11434/v1"
family = "local"
tier = "free"
strengths = ["backend-simple"]
models = { default = "qwen3-coder" }
```

## Anthropic-compatible API

Set the endpoint, a model available to your account, and the name of the key variable. For this example the secret-store service is `orkestra-anthropic-api`.

```toml
[instrument.anthropic-api]
kind = "anthropic-api"
base_url = "https://api.anthropic.com"
secret = "ANTHROPIC_API_KEY"
family = "anthropic"
tier = "cheap"
third_party = true
roles = ["code", "review"]
strengths = ["backend-medium", "review-small"]
models = { default = "claude-sonnet-4-5" }
```

## Claude Code proxy

This kind points headless Claude Code directly at an endpoint that accepts Anthropic-style requests. Replace the example URL, model, and family with values for your provider. The two direct kinds, `anthropic-api` and `claude-code-proxy`, use the same transport.

```toml
[instrument.bridge]
kind = "claude-code-proxy"
base_url = "https://api.example.com/anthropic"
secret = "BRIDGE_API_KEY"
family = "example"
tier = "cheap"
third_party = true
strengths = ["backend-medium", "fix-loop"]
models = { default = "example-flash" }
```

Use `ork-setup instrument add` to add either API kind supported by the wizard (`openai-api` or `anthropic-api`). For manual changes, run `ork-registry validate` and `ork-registry routing-table` to check the file and inspect routing. Use `ork-doctor` to check the installed tools and key state. [Store API keys](security.md#secrets)

## Accounts and pooling

Use `ork-setup accounts add <instrument> <name>` to register an extra account. Extra accounts have separate directories under `$ORK_CONF/accounts/<instrument>/<name>/` and need their own authentication. The Antigravity runner uses the normal login by default and supports automatic selection from the pool. Inspect its accounts with `ork-ui accounts`.

Pooling can rotate between logins and may violate your provider's terms of service. Enable `pool = "auto"` only for accounts you own and where the provider's terms allow it. The setup wizard asks for explicit consent. With an answers file, auto pooling requires `pool_tos = true` under `[consent]`.
