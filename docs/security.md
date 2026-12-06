# Security

## What instruments can see

Writing instruments receive a brief, usually with shared run context, and work in a Git worktree. The brief lists files the worker should edit. A worker with file tools can read beyond that list. Reviewers receive the review scope and can read surrounding code for context.

| Instrument | Access |
| --- | --- |
| Codex | The task or review prompt and files available to Codex. The wrapper uses its workspace-write sandbox for coding and read-only sandbox for review. |
| Antigravity and Gemini CLI | The task and files reachable through the host CLI's tools. The Antigravity wrapper enables its sandbox by default. The Gemini registry entry handles coding, while the built-in UI review path uses Antigravity. |
| DeepSeek, Deploy bridge, and custom API-backed workers | Headless Claude Code can read worktree contents and send relevant code to the endpoint. The runner requires its sandbox and sets deny rules for common credential paths. |
| Text wrapper | Deploy or the free OpenRouter fallback receives the text supplied to the wrapper. The wrapper checks for secret-looking input. |
| Claude agents | The conductor supplies context and a path. The scout is configured for read-only reconnaissance. The builder can edit using its host's tools and permissions. |
| Generic CLI | The CLI receives the files and inputs specified by its template. The runner executes that template through Bash. Its access depends on the program, inherited environment, and any sandbox you configure. |

Worktrees isolate edits and branches. They share Git metadata, and project setup can copy files or link directories into them. Keep customer code, secrets, and credential-bearing files out of worktrees and prompts used by third-party instruments. Review `worktree_copy` and `worktree_link` in the [project configuration](../templates/project-config.md).

## Third-party code

Mark external workers with `third_party = true` in the registry so the dispatch gate applies `third_party_code`.

- `off` rejects third-party dispatches with exit 7.
- `ask` is the default. It requires a recorded `override third_party` approval unless the project explicitly says `deepseek: on`.
- `on` lets third-party dispatches pass this gate. A project setting of `deepseek: off` also blocks the DeepSeek runner and third-party CLI workflows under normal dispatch.

Use `ork-policy show` to inspect the effective settings. Project settings and supported environment overrides can tighten user policy. [Example policy](../examples/policy.example.toml)

## Secrets

The runner checks the configured environment variable first, then looks up the service in macOS Keychain, Linux Secret Service via `secret-tool`, and finally `$ORK_CONF/secrets` (default `~/.config/orkestra/secrets`). The fallback file must be a regular file owned by the current user with mode `0600`.

Use `ork-secret set <service>` to enter a value at a hidden terminal prompt or supply it over standard input. Use `ork-secret state <service>` to check the store without revealing the value. Keep keys out of chat, command-line arguments, URLs, briefs, and logs. API authentication goes through the runner or local proxy so it can authenticate to its configured endpoint.

## Approvals, merge, and push

The default `plan-approve` policy requires a recorded plan approval before worktree creation and writing dispatch. `ask-every-step` also requires approval for each writing task. `auto-local` omits the script-level checks for plan and task approval. The conductor protocol still asks you to approve the plan.

If a script prints `NEEDS APPROVAL` and returns exit 9, read the reason. When policy allows the action after approval, the conductor asks you and records your own words in the run's `approvals.log` using `ork-approve`. A policy of `never` can also return exit 9 and forbids the action even with an approval record.

The conductor records a merge approval before `ork-wt finish <run-id>` merges into the base branch. For shipping it records approval for the branch, then uses `ork-ship <run-dir> <branch>` from a clean checkout. The default `push = "never"` blocks shipping. Under `ask`, the script requires a recorded approval. With `allowed-branches`, the script allows matching non-default branches and checks approval for the default branch and the reserved names `main`, `master`, and `HEAD`. The conductor's rule to record user approval applies to every push. [Conductor protocol](../protocol/CONDUCTOR.md)

Report vulnerabilities privately through [the security reporting process](../SECURITY.md).
