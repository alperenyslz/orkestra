# Orkestra.sh

**One conductor. Every model.**

![Install, register your own instruments, route a plan](docs/assets/demo.gif)

Give a coding task to Claude Code, Codex CLI, or Gemini CLI. That session acts as the conductor. It breaks the task into a plan you can approve, then sends the work to instruments such as Codex, Antigravity, DeepSeek, or your own endpoint. Instruments work in separate Git worktrees. The conductor verifies the integrated changes, routes review to a different model family when the review gate calls for it, and reports the results and usage. You decide whether to merge.

## How it works

```mermaid
flowchart LR
    You --> Conductor --> Approval[Plan approval]
    Approval --> Instruments[Instruments in worktrees]
    Instruments --> Verify
    Verify --> Review[Cross-family review when required]
    Review --> Report --> Merge[Your merge decision]
```

When the requirements can be tested, the conductor can plan a tests-first task and use its branch as the starting point for implementation.

## Requirements

- Git, Python 3.9 or later, and Bash.
- An installed and authenticated conductor host. Choose Claude Code, Codex CLI, or Gemini CLI.
- The CLI or API credentials for each instrument you enable. The installer one-liner also uses curl.

## Install

Run the installer.

```sh
curl -fsSL https://raw.githubusercontent.com/alperenyslz/orkestra/main/install.sh | bash
```

You can also install from a Git clone.

```sh
git clone https://github.com/alperenyslz/orkestra.git
cd orkestra
bash install.sh --local .
```

The installer puts the kit in `~/.orkestra` and links commands into `~/.local/bin` by default. If the installer prints a PATH instruction, follow it in your shell. Run `ork-setup` in a terminal if setup did not already run. With the conductor integration installed, you can also run the setup flow from chat as described in the [quickstart](docs/quickstart.md).

## First run

Open the selected host from your project directory. Initialize the project with `/orkestra init` in Claude Code or Gemini CLI, or `$orkestra init` in Codex. Then enter a task.

| Host | Task |
| --- | --- |
| Claude Code | `/orkestra <task>` |
| Codex CLI | `$orkestra <task>` |
| Gemini CLI | `/orkestra <task>` |

For setup from chat, use `/orkestra setup` in Claude Code or Gemini CLI, or `$orkestra setup` in Codex.

## Safety and cost

The conductor asks before dispatching writing work and records your approval. Merging requires your recorded approval, and the conductor asks before pushing. Pushes are disabled by default. Worktrees keep task edits in separate branches. Keep secrets out of briefs and chat, and use the third-party policy to control which instruments may receive code. [Security and approvals](docs/security.md)

Plans show the instrument, model, effort, and cost tier for each task. Expensive picks require a reason. Policy controls paid API budgets, expensive calls per run, and the Codex subscription usage threshold. Use `ork-usage` to inspect recorded usage. [Costs and limits](docs/cost.md)

## Add an instrument

Run `ork-setup instrument add` for an OpenAI-compatible or Anthropic-compatible endpoint. For a CLI or a Claude Code proxy, edit `~/.config/orkestra/instruments.toml` and validate it with `ork-registry validate`. [Registry schema and examples](docs/instruments.md)

## Status

Orkestra is an early release for macOS and Linux. Windows via WSL is untested. Instrument availability depends on your installed CLIs, accounts, and endpoints. Use `ork-doctor --report` to diagnose setup and routing problems. [Troubleshooting](docs/troubleshooting.md)

Platform limits, required tools, and upgrade notes are listed under [Known limitations](docs/troubleshooting.md#known-limitations).

[Read in Turkish](README.tr.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
