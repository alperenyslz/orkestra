# Orkestra project config

name: <project name>
stack: <e.g. Next.js 15 + TypeScript + Tailwind, FastAPI + Postgres>
main_branch: main
verify: <e.g. npm run lint && npm test && npm run build>
dev_run: <how to try it locally, e.g. npm run dev -> http://localhost:3000>
# Run in every new worktree (agents' copies). Empty = nothing. e.g. pnpm install --frozen-lockfile
worktree_setup:
# Git-ignored files copied into every worktree, space-separated. Empty = none. e.g. .env.local
# Every enabled instrument can read these files and their contents reach that instrument's provider.
# Only list what tests/dev really need.
worktree_copy:
# Git-ignored dependency dirs linked (not installed) into every worktree, space-separated. e.g. node_modules
# (monorepo: also packages/web/node_modules). One symlink per entry into the main checkout's copy; tool caches
# (.vite, .cache) stay per worktree. Install once in the main checkout first; then leave worktree_setup empty
# for that install. A task that changes dependencies runs the install inside its worktree.
worktree_link:

# Extra risky paths (globs, space-separated) on top of ~/.orkestra/risky.txt words (auth, token, payment, migration...).
# Risky files: written by the instrument with the `risky` strength, every diff touching them is reviewed
# with security focus (ork-gate never skips).
risky_paths:

# Merge driver for orkestra's own merges: auto (weave if installed, else git) | weave | git
merge_driver: auto

## Routing overrides (optional)
# ork-route reads `ui:` and `backend:`; ork-gate reads neither. A value is an instrument name, label or
# tool id from the registry (case-insensitive; `claude` = ork-builder, `antigravity` = agy).
# ui: <instrument>            (empty/unset = the registry default for the ui / ui-small strength)
# backend: auto | <instrument>   (auto = the ROUTING.md difficulty split by strength; empty = auto;
#                                 applies to code rows only, not UI or text)
# review: <ignored>           (ork-route and ork-gate do NOT read `review:`; review picks come from
#                              ork-gate using the registry `review` role + size thresholds + family rule)
# third_party: on | off      (off = the generic switch that excludes every third-party instrument from
#                              automatic work -- code, commit messages, digests, report drafts -- e.g. client
#                              code, NDA. A conductor may still dispatch a text task manually; set
#                              cheap_text: off to refuse those too.)
# deepseek: on | off         (legacy alias for third_party: kept for old configs; third_party wins if both set)
# cheap_text: on | off       (off = no third-party cheap-text instrument for this repo, manual included)

## Conventions
- <style, folder layout, naming, anything agents must follow>

## Never touch
- <paths agents must not edit, e.g. migrations/, .env*>
