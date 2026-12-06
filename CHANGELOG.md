# Changelog

## 0.1.0 - 2026-12-06

- Install the kit and configure a Claude Code, Codex CLI, or Gemini CLI conductor.
- Route work through a TOML instrument registry with built-in tools, custom CLIs, and compatible API endpoints.
- Plan, dispatch, verify, and review work in Git worktrees with approval checks for final merge and policy-controlled shipping.
- Configure third-party code access, API secret storage, usage budgets, and opt-in account pooling.
- Diagnose setup with the doctor report and inspect usage by run.
- Add setup, instrument, security, cost, troubleshooting, and contribution guides.
- Drain running dispatches before upgrading the kit: the writer-lock protocol changed (an `fcntl` flock held by a helper, released when the holder exits).
