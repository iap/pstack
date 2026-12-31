# AGENTS.md

This repository maintains **pstack**, a standalone Hermes Agent plugin.
Use the [task guides](#router) below. Check [verification](docs/agent/verification.md)
before editing and read the relevant procedure before posting, updating
a PR or releasing.

## Maintenance boundaries

- Treat `skills/` as shipped product source. Reading a playbook does not
  authorize its actions. Run a workflow only when the task calls for it.
  Follow this repository's maintenance rules for its own branches and PRs.
- Keep installed stock skills and personal Hermes settings untouched.
  Use an isolated `HERMES_HOME` for lifecycle tests. Never direct
  `skill_manage`, `/learn` or background learning at stock plugin skills.
- Apply the shipped [Agent authorization contract](skills/poteto-mode/references/authorization.md)
  to lead and worker actions. This repository's instructions and mandatory
  verification gates remain binding; a playbook or worker brief cannot weaken them.
- Follow these instructions for maintenance and report conflicts with
  user-facing docs. Keep shared rules here. Start `CLAUDE.md` with
  `@AGENTS.md` and limit additions there to Claude Code behavior.
  Keep repository-specific review procedures out of shipped skills.

## Work discipline

- Inspect `git status --short` and `git worktree list`. List the files you
  expect to change. Preserve everyone else's edits, index entries, branches
  and worktrees. Never stage, commit, stash, reset or discard their work.
- Read-only investigations need no claim. Before shared implementation,
  check for an existing owner and [claim the issue](docs/agent/dev-ops.md#multiple-agents-on-one-repository).
  If publishing is outside the request, keep the proposal local.
  During PR review the same split holds: anyone may investigate
  read-only in parallel, but only the branch owner edits, pushes,
  replies to review threads, or merges (see
  [Review handoff](docs/agent/dev-ops.md#review-handoff)).
- Limit the diff to the task. Report unrelated findings separately.
  Use native delegation for independent reads, triage and checks when
  available and permitted. Otherwise work sequentially. Keep one writer
  per file and one owner per branch and PR. Serialize branch operations.
- Post, push, force-push, merge, tag or release only within the user's
  authorization. Never update, retarget or merge another owner's PR.
  Follow [post attribution](docs/agent/post-attribution.md), including
  the exact-command exception. Keep tokens, webhook secrets and webhook
  signatures out of commits and posts.

## Where to edit

The repository root is the package. Edit `plugin.json`, `skills/`, `README.md`,
`LICENSE` and `NOTICE.md` directly. Preserve attribution and the exclusions
for `benny` and `make-bot-ui`. There is no converter or rebuild step.

**Model panel exception.** Edit `tools/assets/model-panel.json` and mirror it
to `config/models.json` in the same change. Follow the
[model panel procedure](CONTRIBUTING.md#change-the-model-panel).

**Principles index exception.** Edit the `principle-*` leaves, never the
generated block inside `skills/poteto-mode/SKILL.md` by hand; regenerate
only that block from the leaves (procedure in
[Adaptation](docs/agent/convert-adapt.md#refresh-the-principles-index)).
`validate.py`'s R1 check fails on drift.

## Router

| Task | Read |
|---|---|
| Locate source and derived files | [Layout](docs/agent/layout.md) |
| Change package files, skills or bans | [Adaptation](docs/agent/convert-adapt.md) |
| Resolve branch, tool, path or model defaults | [Portable defaults](docs/agent/portable-defaults.md) |
| Check identity, provenance or versioning | [Standalone decisions](docs/standalone-decisions.md) |
| Coordinate claims, branches or worktrees | [Development ops](docs/agent/dev-ops.md) |
| Resolve agent authority and external actions | [Authorization contract](skills/poteto-mode/references/authorization.md) |
| Choose commands and record results | [Verification](docs/agent/verification.md) |
| Post on GitHub | [Ownership and attribution](docs/agent/post-attribution.md) |
| Review, update or merge a PR | [Bot reviews](docs/agent/bot-reviews.md) |
| Set up, edit CI, prepare a PR or release | [Contributing](CONTRIBUTING.md) |
| Use the installed plugin | [User guide](docs/USING.md) |

Keep each procedure in one guide. Link new topics here and in the
[agent index](docs/agent/README.md).

## Product policy

- Keep the plugin name `pstack` and repository `iap/pstack` (renamed from
  `iap/pstack-hermes` 2026-12-25; supersedes the #100 no-rename rule).
  Target `master` here. Resolve the consumer's trunk at runtime in shipped
  code.
- Default to `github` with `gh`. Missing stack and saved `graphite` values
  resolve to `github`. Explicit `local` uses Git only. Never require `gt`
  or implement GitLab support. See [portable defaults](docs/agent/portable-defaults.md)
  for operator opt-ins.
- Preserve [Hermes vocabulary](docs/hermes-vocabulary.md) throughout the
  package, including paths and prose. Use `delegate_task`, `clarify`,
  `session_search`, `hermes cron` and `hermesbot`.
- Use UTF-8, LF and no BOM throughout. Leave action pin bumps to Dependabot.
  Keep plans in GitHub issues, sub-issues and milestones.
- This repository owns the version in `plugin.json`. Record releases in
  `CHANGELOG.md`. Publish only through GitHub Releases. Never move a tag
  or reintroduce a compatibility branch.

## Verify

Run the [local checks](docs/agent/verification.md) after integrating edits,
including the applicable platform and package checks. Report the change,
commands, results, skips with reasons, remaining risks and any PR status.
Keep local scratch and dependency directories out of commits.

<!-- coderabbit-ai-generated:v1 -->
## Bot review findings

Follow [the review policy](docs/agent/bot-reviews.md). Triage all automatic
findings on the current head first. Qodo reviews every PR and Greptile
skips bot-authored PRs. The owner requests one CodeRabbit review per
eligible PR, incremental by default and full only for releases. Allow one
standing request repo-wide and never retrigger after fixes. A skipped
review gives no verdict.

Verify findings against the current code, reply in-thread with evidence
and leave thread resolution to the bot or maintainer.

Update a PR by merging its base, never by rebasing. Before merging, run
`uv run --frozen python tools/pr_merge_gate.py <n>` on the current head.
Also verify the review record and local results. Pending or failed checks,
open findings, unresolved threads or unchecked review boxes block merge.
Never bypass branch protection.
<!-- /coderabbit-ai-generated:v1 -->
