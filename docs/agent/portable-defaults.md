# Portable defaults

This file owns how agents treat environment-dependent defaults in hand-written
source. `AGENTS.md` product policy remains the owner of contractual values;
`CONTRIBUTING.md` owns this repository's `master` PR target.

## Decision rule

A literal value is allowed only when it is a product-policy or repository-contract
entry: `master` for this repository's CI and release gates, GitHub (`gh`) as the
default stack, LF-only encoding, the `pstack` identity, the hermes
vocabulary, and the shipped reference panel in `config/models.json`. The
runtime panel is `pstack-models.json` beside hermes `config.yaml`, written by
`setup-pstack`; the shipped file is only its reference. Everything else is
environment-dependent and must be resolved at runtime.

## Stack provider (canonical)

The panel's `stack` field (`github` | `local`, chosen in `setup-pstack`,
absent = `github`) resolves the forge once per program. `github` is the
default: `gh` chains and PR operations only, and `gt` is never invoked.
PR operations use `gh` on forge-backed stacks. A saved `graphite` value
is retired: it resolves as `github` with restacks incomplete, never a
hard failure and never a substitute invented on the spot. `local`:
git-native frontier, branch-only - no push or forge command;
gateway/tailnet access is manual user setup, never auto-installed.
Playbooks carry this short form verbatim (they ship in the release
archive without `docs/`); keep it identical here when the policy changes:

> Resolve the stack from the panel `stack` field when present
> (`github`/`graphite`/`local`); absent means `github`, and a saved
> `graphite` value resolves as `github`; restacks are incomplete on
> `github`/`local`. `github` uses only `gh` and never invokes `gt`. PR operations use `gh`
> on forge-backed stacks. Under `local`, stay branch-only: no push or
> forge command; when a request has no local equivalent, stop and explain
> which action is unavailable.

Removal (1.0.0): `graphite`/`gt` are removed - `setup-pstack` no longer
offers `graphite`, the orch CLI dropped its `auto`/`graphite` providers
(stage 1), and the playbook short form keeps only the saved-value
migration sentence above. Saved `graphite` panels keep working as
`github` with restacks incomplete; no panel migration is required.

Origin is an explicit operator opt-in, never a default: use it only when the
operator asks for it and `command -v origin` succeeds. Otherwise stay on `gh`
and record the fallback.

## Shipped surfaces

The release ZIP ships `skills/` (including `skills/poteto-mode/scripts/` with its
`package.json` / `bun.lock`), `config/`, `README.md`, `LICENSE`,
`NOTICE.md` and `plugin.json`. A branch, path, tool or model those files assume
belongs to the user's environment, not to this repository.

- Default branch: resolve the trunk remote first, then derive
  `<repository>` from `git remote get-url <trunk-remote>` and query the forge
  default with `git ls-remote --symref <trunk-remote> HEAD` (or
  `gh repo view <repository> --json defaultBranchRef` when GitHub access is
  available). Report discovery as incomplete when neither source answers. Never
  trust a cached `refs/remotes/<trunk-remote>/HEAD` alias: after a remote default
  rename it resolves and fetches the wrong branch, so discovery must never
  count a resolving alias as success. Fetch the discovered branch into its named
  remote-tracking ref with
  `git fetch <trunk-remote> +refs/heads/<branch>:refs/remotes/<trunk-remote>/<branch>`,
  and use
  `refs/remotes/<trunk-remote>/<branch>` for every read. Re-resolve and fetch at
  every audit tick so reads use the current default. Never assume a branch or
  remote name, and never use bare `HEAD`, `refs/heads/...` or the current
  checkout as trunk.
- Remote: the trunk remote must hold the trunk, not merely be the upstream of
  whichever branch the main worktree has checked out. Use the main worktree's
  upstream only when that branch is its remote's default; otherwise take the
  first configured remote, then `origin`. The value `.` means a local upstream,
  not a remote: skip it and use the configured-remote fallback. Remote names may
  contain
  a slash; do not split an upstream ref at its first slash. For per-branch
  pushed/ahead checks, use that branch's own upstream remote and its configured
  upstream ref, which may differ in name from the local branch and from the trunk
  remote in a fork.
- Paths: use `HERMES_HOME`, `hermes profile show`, `TMPDIR` or `mktemp`. A
  `~/.cursor/...` path is only a compatibility probe that skips gracefully; never
  use a machine-local absolute path as a live default.
- Tools: guard optional binaries with `command -v`, keep the portable GNU/BSD
  `stat`/`date` shims, and provide a documented fallback instead of a hard
  requirement.
- Line endings: the repo is LF-only, no BOM (`.gitattributes` `* text=auto
  eol=lf`; `validate.py` and CI fail on CRLF/BOM drift). The `eol=lf` attribute
  pins tracked text to LF on checkout regardless of `core.autocrlf`, so that
  setting cannot corrupt a checkout; the real hazard is an editor or tool
  writing CRLF or a BOM into a file. Save files as UTF-8 without BOM and never
  commit a line-ending-only diff.
- Models: panel entries are requested roles, not raw `model` arguments. Follow
  the shipped `hermes-agent` skill's `Delegation decision` before dispatch:
  send only fields the active `delegate_task` schema lists, omit unsupported
  route fields on stock Hermes, and compare requested with effective models.
  The shipped `config/models.json` is a reference, not a runtime fallback. A
  callable model in an example is an example, not a universal default.

## Fail closed

If discovery or the required fetch fails, report an unknown or incomplete result,
even when a cached ref resolves. Do not read or reset to stale refs. Never substitute the
current checkout branch for the trunk: that can compare a branch with itself and
call it merged. `skills/poteto-mode/scripts/worktree-audit.sh` is the reference pattern (`merged=unknown`
plus a stderr warning).

## Tests and evaluation

Every dynamic resolver needs tests for a `master` default, a `main` default, and a
missing or undiscoverable default. See `tools/tests/test_worktree_audit.py` and
`tools/tests/test_check_plan.py`. The narrow gate in `tools/check_docs.py` rejects
literal trunk refs in shipped playbooks. Do not add a blanket model or path regex:
it would flag intentional examples in the eval docs and other docs.
