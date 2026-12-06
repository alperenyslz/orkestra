# Quickstart

1. Install Git, Bash, Python 3.9 or later, and at least one of Claude Code, Codex CLI, or Gemini CLI. Sign in to the conductor host and any instrument CLIs you plan to use. [Install Orkestra](../README.md#install)
2. Add `~/.local/bin` to your PATH if the installer asks. If setup did not start during installation, run `ork-setup` from an interactive terminal. Choose a conductor, enable the instruments you want, and review the policy before confirming. The wizard can add OpenAI-compatible and Anthropic-compatible endpoints. Use the hidden terminal prompt for API keys. [Secrets](security.md#secrets)
3. To configure from chat after the host integration is installed, use `/orkestra setup` in Claude Code or Gemini CLI, or `$orkestra setup` in Codex. The conductor shows a dry run before applying the configuration. Check your setup in the terminal with `ork-setup status` and `ork-doctor`.
4. Start the host in a clean Git checkout. In Claude Code or Gemini CLI, enter `/orkestra init`. In Codex CLI, enter `$orkestra init`. Supply your project's verify command and any worktree setup it needs. The conductor writes `.orkestra/config.md`. [Project configuration template](../templates/project-config.md)
5. Describe one concrete task and how to check it. For example, replace `<task>` with “Add a regression test for empty input and fix the behavior.” In Claude Code or Gemini CLI, enter `/orkestra <task>`. In Codex CLI, enter `$orkestra <task>`.
6. Review the proposed files, instruments, cost tiers, and acceptance commands. Approve the plan or ask for changes. When the conductor reports verification and review results, decide whether to merge.

## Configuration files

The default config directory is `~/.config/orkestra`. Set `ORK_CONF` to use a different directory.

| File | Purpose |
| --- | --- |
| `instruments.toml` | Enabled instruments, models, routing strengths, and account settings. [Example](../examples/instruments.example.toml) |
| `policy.toml` | Approval rules, third-party access, writer slots, and budgets. [Example](../examples/policy.example.toml) |
| `secrets` | The private fallback file used by the secret store. [Lookup order](security.md#secrets) |

Use `ork-registry list` to see configured instruments and `ork-policy show` to see the effective policy in the current project. [Troubleshooting](troubleshooting.md)
