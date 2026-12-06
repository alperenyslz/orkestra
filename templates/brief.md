# Task <task-id>: <one-line goal>
<!-- Delta brief: shared stack/contracts/conventions live in <run-dir>/context.md (prepended by the scripts).
     Target 15-25 lines. Only what is specific to this task. -->

## Goal
<what must exist/work when done, 2-5 lines>

## Files
- Edit/create: <paths/globs>
- Do NOT touch: <paths beyond context.md's list, if any>

## Task-specific context
<only what context.md does not say: relevant file:line, the failing test, the edge case>

## Acceptance check
```
<one command; the script runs it after the agent and reports pass/accept-fail. REQUIRED: without it the dispatch
 scripts refuse (exit 8); ORK_ACCEPT=0 dispatches knowingly unchecked>
```
