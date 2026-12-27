---
name: deslop
description: "Strip AI code slop from the branch diff before commit: unnecessary comments, defensive checks abnormal for trusted paths, type-bypassing casts, deep nesting. Behavior unchanged, minimal edits."
disable-model-invocation: true
---

# Deslop

Run a slop-strip pass over the branch diff before committing. This is the
code-shape pass: `unslop` covers prose, `no-comments` does the deep comment
triage after this pass — run `deslop` first, then `no-comments`.

## Scope the diff

Resolve the base at runtime — never hardcode a branch name:

- Stacked PR: the child PR's parent branch (inherited parent commits are
  out of scope and must not be edited).
- Root or independent branch: the remote's default branch, discovered with
  `git remote show origin` (the `HEAD branch` line), then fetched by its
  named ref (`git fetch origin <base>`).
- If the base cannot be resolved or fetched, record the pass incomplete
  and stop — never guess a stale cached ref.

Scope covers committed changes, the index, working-tree edits, and new
files (a pre-commit run must inspect the code about to be committed):

```sh
git diff <base>...HEAD                        # committed branch changes
git diff <base>                               # staged + unstaged tracked edits
git ls-files --others --exclude-standard      # untracked new files: include them
```

## Focus areas

- Extra comments that are unnecessary or inconsistent with local style
- Defensive checks or try/catch blocks that are abnormal for trusted code paths
- Casts to `any` used only to bypass type issues
- Deeply nested code that should be simplified with early returns
- Other patterns inconsistent with the file and surrounding codebase

## Guardrails

- Keep behavior unchanged unless fixing a clear bug.
- Prefer minimal, focused edits over broad rewrites.
- Keep the final summary concise (1-3 sentences).

<sub>Adapted for Hermes Agent from the `deslop` skill in Cursor's
cursor-team-kit plugin (github.com/cursor/plugins, MIT, Copyright 2026
Cursor); see NOTICE.md.</sub>
