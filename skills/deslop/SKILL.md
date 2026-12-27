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

1. Base branch: a stacked PR's parent branch — PR metadata (`baseRefName`)
   when a PR exists, else the creation evidence in this branch's reflog
   (`git reflog show <branch>`, first entry names the branch/commit it was
   created from); otherwise the trunk — the default branch of the remote
   this branch actually forked from. Inherited parent commits are out of
   scope and must not be edited. Never heuristic-pick a candidate branch.
2. Remote: the one hosting `$BASE` — its upstream remote when the branch
   tracks one, else the single configured remote; `origin` is only a
   tiebreak (a fork `origin` can trail the `upstream` this branch forked
   from). Discover default branches with `git ls-remote --symref
   <remote> HEAD`; confirm the chosen trunk by fork-point evidence:
   its tip's history must contain `F` from step 4.
3. Fetch the base by its named ref; `$BASE` is the remote-tracking ref
   (`<remote>/<base>`) — a bare local branch name may be stale. A
   local-only parent (not on any remote) is used as-is by its local ref.
4. Fork-point guard (every base, trunk included): let `F` be the parent
   of the first commit in `<BASE>..HEAD` (a fresh branch with no commits
   yet has `F` = `HEAD`; after a restack the first commit's parent is the
   new base tip, so this re-derives cleanly). Proceed only if `F` is an
   ancestor of — or equal to — the current `$BASE` tip. Normal advances
   pass (the merge-base diff below excludes them); an amended, squashed,
   or rebased base fails — stop, record the pass incomplete, and require
   a restack onto the current base first. Known limit: a base rewound to
   an ancestor of the fork point (trunk reset behind this branch's first
   inherited commit) passes this test; the playbook restack step is the
   mitigation — note the limitation in the summary instead of claiming
   the guard proved more than it can.
5. `MB=$(git merge-base "$BASE" HEAD)` must succeed and be non-empty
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
