# Development ops

How to change this repo without collateral damage, and when to parallelize.
Layout paths: [layout.md](layout.md). Review loop: [bot-reviews.md](bot-reviews.md).

## Scope discipline

- **Work the issue/PR scope.** Before editing, list the files you expect to
  touch. If the list keeps growing, stop and re-scope.
- **No drive-by changes.** No renames, reformatting, comment cleanup,
  dependency bumps, or unrelated refactors in a focused PR — they make review
  and revert harder.
- **Package surfaces are hand-written source.** `plugin.json`, `skills/`,
  `config/`, `README.md`, `LICENSE` are edited directly (see
  [layout.md](layout.md)); there is no converter or rebuild step.
- **Out-of-scope finding → issue or separate PR.** Link it; do not silently
  widen the diff.
- **Never touch** attribution, or re-add the excluded `benny` /
  `make-bot-ui` slots.
- **Two fixes in one file for different reasons:** land them separately so each
  can be reverted on its own.

## Parallel work

Prefer parallel `delegate_task` workers for independent, read-mostly work:

- triaging multiple review findings, exploring call sites, running tests/lint,
  reading logs, cross-checking docs.

Keep **one writer per file**:

- The coordinator owns the branch: edits, rebase, push, thread replies.
- Partition edits by file or area; integrate serially; run the full gate once
  after integration.
- Delegated workers return commands and outputs, never "it works". They do not
  push, resolve threads, or edit the same file.

Do **not** parallelize:

- rebase / force-push / branch switching;
- `CHANGELOG.md` and shared config (`.github/`, `tools/check_*.py` lists);
- anything that touches the same file.

Stop spawning when the remaining work is one file or one command.

## Foreign work and shared trees

- **Don't touch other work unless the user asks.** That includes dirty,
  staged, or untracked files, other local branches, other worktrees, and
  another agent's or person's in-progress session. Leave it as it is, name what
  you found (`git status --short`, `git worktree list`), and work around it.
- **No cleanup commands to unblock yourself.** Do not run `git add -A`/`-a`,
  `git stash`, `git clean`, `git reset --hard`, `git checkout -- .`, or
  `git restore` on paths you did not edit. Stage explicit paths only, and never
  commit while the index holds entries you did not stage: use an isolated
  worktree, or stop and report.
- **One branch per worktree.** A branch checked out in another worktree cannot
  be checked out here; do not switch, remove, or prune a worktree you do not
  own. Each worktree owns its `.venv`/`node_modules`, and leave
  `git fetch --prune`, `git gc`, and `worktree prune` alone while another
  worktree is active.
- **Another agent active: add a worktree on the right branch.** Do not switch
  the main checkout's branch. Resolve the trunk per
  [portable-defaults.md](portable-defaults.md), never assuming `master` or
  `main`. For a new task, fetch it explicitly
  (`git fetch --no-prune --no-prune-tags <trunk-remote> +refs/heads/<branch>:refs/remotes/<trunk-remote>/<branch>`)
  and create the worktree branch from that ref
  (`git worktree add -b <new-branch> <dir> refs/remotes/<trunk-remote>/<branch>`).
  For a fix to an open PR:
  - Check `git worktree list` and `git branch -vv`. If another worktree already
    has the PR's owning branch checked out, stop and report. If the branch
    exists but belongs to another session (you did not create it and did not set
    its upstream), require explicit user permission before fast-forwarding it.
  - Fetch the PR head into its tracking ref
    (`git fetch --no-prune --no-prune-tags <remote> +refs/heads/<branch>:refs/remotes/<remote>/<branch>`)
    and set `<pr-ref>=refs/remotes/<remote>/<branch>`.
    In a single-branch clone this updates the ref but not `<remote>.fetch`, so
    add the refspec
    (`git config --add remote.<remote>.fetch +refs/heads/<branch>:refs/remotes/<remote>/<branch>`)
    only when the config is yours to change; otherwise stop and report.
  - If `git config --get-all remote.<remote>.url` lists more than one URL,
    worktrees share the remote name with different URLs, so that fetch could
    overwrite their tracking ref: instead fetch into an isolated ref
    (`git fetch --no-tags --no-prune --no-prune-tags <url> +refs/heads/<branch>:refs/pr-heads/<branch>`) and set
    `<pr-ref>=refs/pr-heads/<branch>`, or stop and report.
  - Re-check `git worktree list` immediately before updating: another session can
    claim the branch during the fetch, and moving a checked-out branch would
    desync its index. If ownership changed, stop and report.
  - If the local owning branch exists, fast-forward it to `<pr-ref>`; ensure it
    has an upstream first
    (`git branch --set-upstream-to=<pr-ref> <owning-branch>`, passing the branch
    explicitly - without it the command retargets the checked-out branch; skip
    this when `<pr-ref>` is isolated), and if the fast-forward is not clean, stop
    and report. If it does not exist, create it from `<pr-ref>` with tracking
    (`git branch --track <owning-branch> <pr-ref>`, or `git branch` without
    `--track` for an isolated ref).
  - Then add a worktree on that owning branch (`git worktree add <dir> <owning-branch>`).
    Confirm from inside `<dir>` that `git remote -v` reaches the intended PR
    remote: a worktree-local remote in the invoking checkout is not inherited.
    On the isolated-ref path the new branch has no upstream by construction, so
    `@{upstream}` cannot resolve there: either configure an authorized,
    non-conflicting remote after creation and set tracking from inside `<dir>`,
    or — when no authorized tracking setup exists — take the stop-and-report
    path *before* creating or updating the owning branch or adding the worktree.
- **Cleanup audit is not read-only.** `worktree-audit.sh` walks every linked
  worktree and fetches shared remote-tracking refs. Do not run it while a
  foreign linked worktree exists unless the user explicitly asks; list that
  worktree with `git worktree list` and defer cleanup instead. The helper
  never deletes worktrees or refs; its fetches are non-pruning
  (`--no-prune --no-prune-tags`).
- **Shared refs are not yours.** Do not force-push, delete, or retag a branch
  or tag you did not create, and never move an existing tag.
- **Parallel machines.** Each machine or worktree owns its checkout and
  `HERMES_HOME`; fetch the trunk before reads and never treat a stale local
  checkout as current ([portable-defaults.md](portable-defaults.md)).
  Out-of-scope or foreign findings become an issue or a separate PR, not an
  edit in this diff.

### Multiple agents on one repository

Two agents can work this repository at once from different devices, OSes, or
worktrees, and both run as the same GitHub account. Coordinate through the
issue, not through refs.

- **Claim first.** Check the issue's assignees, open PRs and recent comments;
  if it is already claimed, take another issue or ask the user. Otherwise post
  one claim comment naming the branch/PR (the post-attribution footer
  supplies the agent + os label), re-read the
  issue, and start only if no earlier active claim exists (lower comment id).
  If one does, withdraw yours and take another issue - the earliest claim wins,
  except that a confirmed handoff transfers the claim to the successor.
- **One owner per branch and PR.** Only the owner pushes (force or not), edits
  the PR body, replies to review threads, or merges. Hand off with an explicit
  comment plus user confirmation.
- **One standing CodeRabbit review at a time.** Bot 2 gets exactly one
  trigger per PR from its owner, only after Bot 1 is clean on the head
  ([bot-reviews.md](bot-reviews.md) Standing trigger); post it only on a PR
  you own, probe capacity first (`@coderabbitai rate limit`), and record the
  review type, run id, and outcome in the round ledger (on a fork PR, in the
  PR conversation). One in-flight requested review holds the repo-wide
  capacity; a rate-limited request reserves nothing. Bot-authored PRs keep
  no seat unless the CODEOWNER assigns one.
- **Shared trunk.** Fetch before you branch or rebase. Never merge trunk into
  another agent's PR or rebase it yourself; leave `master` fast-forwardable for
  the next `git pull --ff-only`.
- **One owner per stack.** A stack's branches are shared state: only the
  stack owner pushes to or restacks them, and independent issues do not stack
  at all - a single branch is the default.
- **Different environments.** Agents may run different OSes: never assume
  paths, `bash`, or line endings ([portable-defaults.md](portable-defaults.md)).
  Concrete hazards: (1) the repo is LF-only (`.gitattributes` pins `* text=auto
  eol=lf`; `validate.py` fails on CRLF/BOM). That attribute keeps tracked text
  at LF on checkout regardless of `core.autocrlf`, so the real risk is an
  editor or tool writing CRLF or a BOM into a file - save files as UTF-8
  without BOM and never commit a line-ending-only diff; (2) POSIX-shell tests
  carry the `needs_bash` marker and are deselected on Windows - run
  `uv run --frozen pytest -q -m "not needs_bash"` there, because a Git-Bash
  launcher on those tests can hang; (3) the Verify block below uses bash `\`
  continuations - in cmd/PowerShell run each command separately; (4) each
  worktree on a different OS needs its own `uv sync --locked` and its own
  `bun install --frozen-lockfile` in `skills/poteto-mode/scripts/` - never copy
  `.venv`/`node_modules` across OSes.

## Verify

```sh
uv sync --locked && \
uv run --frozen tools/validate.py && \
uv run --frozen pytest -q && \
uv run --frozen ruff check tools && \
uv run --frozen python tools/check_docs.py
```

On Windows, use `uv run --frozen pytest -q -m "not needs_bash"` in place of the
third command - the unfiltered run includes the `needs_bash` tests, which are
deselected there (see hazard (2) above).

Run the gate after integration, not per subagent (see
[AGENTS.md](../../AGENTS.md)).

## Review handoff

Push, then drive [bot-reviews.md](bot-reviews.md) to clean. Do not merge while a
bot finding or a CI failure is open on the head SHA.
