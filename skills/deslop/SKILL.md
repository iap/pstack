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

Resolve the consumer repo's trunk at runtime (per
[portable defaults](../../docs/agent/portable-defaults.md): the remote's
default branch for this repo, resolved at runtime — never hardcoded), then
work only on what the branch introduced:

```sh
git diff <trunk>...HEAD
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
