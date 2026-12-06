# Orkestra project config

name: <project name>
stack: <e.g. Next.js 15 + TypeScript + Tailwind, FastAPI + Postgres>
main_branch: main
verify: <e.g. npm run lint && npm test && npm run build>
dev_run: <how to try it locally, e.g. npm run dev -> http://localhost:3000>
# Run in every new worktree (agents' copies). Empty = nothing. e.g. pnpm install --frozen-lockfile
worktree_setup:
# Git-ignored files copied into every worktree, space-separated. Empty = none. e.g. .env.local
# Agents (Codex, agy, DeepSeek) can read these files and their contents reach those providers.
# Only list what tests/dev really need.
worktree_copy:
# Git-ignored dependency dirs linked (not installed) into every worktree, space-separated. e.g. node_modules
# (monorepo: also packages/web/node_modules). One symlink per entry into the main checkout's copy; tool caches
# (.vite, .cache) stay per worktree. Install once in the main checkout first; then leave worktree_setup empty
# for that install. A task that changes dependencies runs the install inside its worktree.
worktree_link:

# Extra risky paths (globs, space-separated) on top of ~/.orkestra/risky.txt words (auth, token, payment, migration...).
# Risky files: written by ork-builder, every diff touching them is reviewed with security focus (ork-gate never skips).
risky_paths:

# Merge driver for orkestra's own merges: auto (weave if installed, else git) | weave | git
merge_driver: auto

## Routing overrides (optional)
# ui: agy | antigravity | codex | claude
# backend: auto | codex | deepseek | agy | claude    (auto = ROUTING.md difficulty split)
# review: codex | agy | claude   (size rule still applies: Codex only for 150+ changed lines, max 2 per run)
# deepseek: on | off        (off = keep this repo's code away from DeepSeek/Deploy; e.g. client code, NDA)
# cheap_text: on | off      (off = no Deploy/OpenRouter for this repo)

## Conventions
- <style, folder layout, naming, anything agents must follow>

## Never touch
- <paths agents must not edit, e.g. migrations/, .env*>
