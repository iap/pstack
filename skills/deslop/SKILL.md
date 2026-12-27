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

Resolve the base at runtime — never hardcode a branch name. Call the
resolved ref `$BASE`:

1. Remote: the remote hosting the base branch — its upstream remote when
   the branch tracks one, else `origin` when present, else the checkout's
   single configured remote. (A fork `origin` behind `upstream` resolves
   to the branch's actual upstream, not the fork.)
2. Base branch: a stacked PR's parent branch (inherited parent commits are
   out of scope and must not be edited); otherwise the remote's default
   branch, discovered via `git remote show <remote>` (`HEAD branch` line).
3. Fetch the base by its named ref; `$BASE` is the remote-tracking ref
   (`<remote>/<base>`) — a bare local branch name may be stale. A
   local-only parent (not on the remote) is used as-is by its local ref.
4. Stacked-parent guard: when `$BASE` is a parent branch, let `F` be the
   parent of the first commit in `<BASE>..HEAD` (the fork point this
   branch split at; a fresh child with no commits yet has `F` = `HEAD`).
   Proceed only if `F` is an ancestor of — or equal to — the current
   `$BASE` tip, in every case (fresh child included): a parent amended,
   squashed, or rewound after the split fails this test for a fresh child
   too, since the old tip is then not an ancestor of the rewritten tip. Otherwise the parent was amended, squashed,
   rebased, or rewound after the split (inherited commits are then
   indistinguishable from the child's own): stop, record the pass
   incomplete, and require a restack onto the current parent first. A
   trunk/default base that merely advanced is not a stop — the merge-base
   diff below already excludes its advances.
5. If the base cannot be resolved or fetched, record the pass incomplete
   and stop; never guess.

Scope covers committed changes, the index, working-tree edits, and new
files (a pre-commit run must inspect the code about to be committed).
Diff against the merge-base so base-only advances never enter scope:

```sh
MB=$(git merge-base "$BASE" HEAD)
git diff "$MB" HEAD                           # committed branch changes
git diff --cached "$MB"                       # staged edits
git diff "$MB"                                # unstaged tracked edits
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
