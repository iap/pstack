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

1. Base — always a current named ref, fetched fresh (a creation commit
   is evidence for step 4, never the base itself: after a restack it is
   stale and would pull new-base commits into scope):
   (a) a PR's `baseRefName` ref when a PR exists;
   (b) otherwise the local stack parent: among local branches other than
   the current one, the one whose merge-base with `HEAD` equals this
   branch's reflog creation commit (a descendant/grandchild branch's
   merge-base is newer than the creation commit and never qualifies;
   a merely advanced parent still qualifies, its merge-base being the
   fork point);
   (c) otherwise the trunk: the default branch of the remote this branch
   forked from (upstream-aware: the base branch's upstream remote when
   set, else the single configured remote; `origin` is only a tiebreak —
   a fork `origin` can trail the `upstream` this branch forked from;
   discover defaults with `git ls-remote --symref <remote> HEAD`).
   Inherited parent commits are out of scope and must not be edited.
2. Fetch the base by its named ref; `$BASE` is the remote-tracking ref
   (`<remote>/<base>`) — a bare local branch name may be stale. A
   local-only parent is used as-is by its local ref.
3. Fork-point guard: let `F` be this branch's creation commit from its
   reflog when available, else the parent of the first commit in
   `<BASE>..HEAD` (a fresh branch with no commits yet has `F` = `HEAD`;
   after a restack onto the current base the first commit's parent is
   that tip). Proceed only if `F` is an ancestor of — or equal to — the
   current `$BASE` tip. Normal advances pass (the merge-base diff below
   excludes them); an amended, squashed, rebased, or rewound base fails
   — stop, record the pass incomplete, and require a restack onto the
   current base first. Without reflog evidence a base rewound to an
   ancestor of the fork point is indistinguishable from an advance;
   note that limitation in the summary instead of claiming the guard
   proved more than it can.
4. `MB=$(git merge-base "$BASE" HEAD)` must succeed and be non-empty
   (orphan or unborn `HEAD` has none): otherwise record the pass
   incomplete and stop. Any base that cannot be resolved or fetched is
   likewise incomplete — never guess.

Scope covers committed changes, the index, working-tree edits, and new
files (a pre-commit run must inspect the code about to be committed).
Diff against the merge-base so base-only advances never enter scope:

```sh
git diff "$MB" HEAD                           # committed branch changes
git diff --cached "$MB"                       # staged edits
git diff "$MB"                                # unstaged tracked edits
git ls-files --others --exclude-standard      # untracked: read each file's contents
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
