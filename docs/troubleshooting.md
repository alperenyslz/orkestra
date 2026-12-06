# Troubleshooting

Run `ork-doctor --report` from the affected project. It shows core tools, effective policy, registry entries, CLI and key state, account counts, pooling modes, and any live checks for enabled built-in providers. Report mode shortens home and Orkestra paths and reports key status and account counts. Review the output before sharing it, especially custom paths and diagnostic errors. [Bug report template](../.github/ISSUE_TEMPLATE/bug_report.md)

Use `ork-doctor --json` for a machine-readable summary without live pings. Use `ork-doctor --cached` to reuse a text report less than 24 hours old. A successful doctor exit means the report ran. Read the individual warnings to find missing tools or credentials.

## Setup and dispatch

- If the shell cannot find the commands, add `~/.local/bin` (or the bin directory selected during installation) to PATH. Check the selected integration with `ork-setup status` and reopen the host after installing it.
- Check the selected registry with `ork-registry path` and its syntax and schema with `ork-registry validate`. For an invalid policy, check `ork-policy validate` and use `ork-policy show` from the project to see effective values.
- If an instrument reports missing authentication, sign in to its CLI or check the configured key's variable and service. A key status check only indicates presence. For an OpenAI-compatible API instrument, make sure Claude Code and LiteLLM are both installed. [Instrument setup](instruments.md)
- If a dispatch reports `UNAVAILABLE:`, fix the named CLI, model, or sign-in issue. Use `ork-route --unavailable` to inspect the temporary exclusions or `ork-route --clear-unavailable` to clear them after fixing the cause.

## Known limitations

- No ripwire build is available for Intel macOS (`darwin-x86_64`); the installer skips it with a warning and the optional ripwire checks stay off.
- Drain running dispatches before upgrading the kit. The writer-lock protocol changed in 0.1.0, so a dispatch started by an older version may not see the new lock.
- `ps` (procps) is required. The writer-slot checks use `ps -o ppid= -p <pid>`, and minimal Linux images such as the `ubuntu` Docker image do not ship it. Install procps (Debian/Ubuntu: `sudo apt-get install -y procps`); `ork-doctor` reports when it is missing.
- Python 3.9 or later is required. Python 3.9 is tested on macOS only in CI.
- Windows is not supported; use WSL.

## Exit codes

Read the command's message alongside its exit code. These are the main conventions across the kit.

| Code | Meaning and next step |
| --- | --- |
| 0 | The command completed successfully. Check any reported warnings. |
| 1 | The command failed. Read the error or result summary for the cause. |
| 2 | An expensive model or effort needs a reason, or the command rejected its arguments. Use the default pick or supply the reason from the approved plan. For a usage error, check that command's help. |
| 3 | Antigravity IDE handoff. Complete the task in the opened worktree, then tell the conductor it is ready. |
| 4 | The runner cannot use the selected instrument, for example because a CLI, credential, or execution mode is missing. Check setup and route to an available instrument if needed. |
| 5 | Worktree setup failed. Read the log named by the command and fix the setup step before dispatching. |
| 7 | `REROUTE budget:`, `REROUTE policy:`, or `REROUTE writers:`. Use the message to pick an allowed instrument or wait for a writer slot. |
| 8 | A writing brief has no runnable acceptance command. Add a concrete check. |
| 9 | `NEEDS APPROVAL`. Check whether policy permits the action and whether the required approval was recorded. |
| 10 | The installer refused to touch an existing path, such as a dirty or unrelated checkout. Use a separate install destination or preserve your local changes before retrying. |

For an issue report, include the exact command, its exit code, a short reproduction, and the reviewed output of `ork-doctor --report`. [Private vulnerability reporting](../SECURITY.md)
