# AGENTS.md

> [!IMPORTANT]
> This repository is **pstack-hermes** — a standalone Hermes Agent package
> (historical port of Cursor's *pstack* agent method, now detached from
> upstream; see [docs/standalone-decisions.md](docs/standalone-decisions.md)).

This file is the always-on contract: read it, then open **one** row of the
router. Humans contributing start at [CONTRIBUTING.md](CONTRIBUTING.md); end
users at [docs/USING.md](docs/USING.md).

## The one rule

> [!WARNING]
> **The package is hand-written source and lives at the repository root.**
> `plugin.json`, `skills/`, `config/`, `README.md`, `LICENSE` and
> `NOTICE.md` are edited directly. The upstream converter and the
> pinned-upstream rebuild were retired in the standalone refactor (#156);
> there is no rebuild step. Validate every package change with
> `tools/validate.py` and CI.

Everything below follows from that rule.

## Work discipline

- Agent-authored GitHub posts follow [post attribution](docs/agent/post-attribution.md),
  including its exception for exact-command comments.
- Keep the diff scoped: touch only files the task or finding requires;
  out-of-scope work becomes an issue or a separate PR.
- Parallelize independent reads/triage/verification with `delegate_task`
  workers; keep one writer per file, and never parallelize rebase, rebuild, or
  push. Details: [docs/agent/dev-ops.md](docs/agent/dev-ops.md).
- **Don't touch other work unless the user asks.** Never stage, commit, stash,
  clean, reset, or discard dirty/staged/untracked files, other branches, or
  other worktrees you did not create. Report what you found and work around it.
  Details: [docs/agent/dev-ops.md](docs/agent/dev-ops.md).
- **Claim before you start; one owner per PR.** Post a claim on the issue,
  keep at most one standing CodeRabbit review in flight repo-wide across devices
  (triggered once per PR by its owner after every automatic reviewer's findings
  are triaged; Qodo reviews every PR automatically, Greptile every PR except
  bot-authored ones), and never push
  to, retarget, or merge another agent's PR.
  Details: [docs/agent/dev-ops.md](docs/agent/dev-ops.md).

## Do not

- Merge a PR while any check is `pending`/failed, or with an unchecked box
  in the PR body's bot-review section. A `skipping` CodeRabbit check is never
  a clean verdict: before the single standing trigger it is simply not yet
  triggered; after triggering, a skipped result follows the recovery path in
  [docs/agent/bot-reviews.md](docs/agent/bot-reviews.md).
  Run `uv run --frozen python tools/pr_merge_gate.py <n>` first — green CI
  alone is not the merge gate.

- Do not run a converter or rebuild step to produce the package surfaces.
  Edit `plugin.json`, `skills/`, `config/`, `README.md`,
  `LICENSE` and `NOTICE.md` directly.
- Keep hermes primitives as-is — `delegate_task`, `clarify`, `session_search`,
  `hermes cron`, `hermesbot`. Do not substitute Cursor terms for them. Single
  mapping home: [docs/hermes-vocabulary.md](docs/hermes-vocabulary.md) (issue
  #157). The `DELEGATION_VOCAB_BANS` / `TRANSCRIPT_VOCAB_BANS` lists in
  `tools/bans.py` are intentionally empty (reverted), so
  `scanner_gate.py --vocab-only` is a no-op; `HERMES_ADAPTATION_BANS` in
  `tools/validate.py` still covers the Hermes-adaptation contract across every
  decodable package file (skills of any suffix, README/NOTICE, `config/`,
  `plugin.json`). The rule also covers prose and paths the gates do not scan.
- Never point hermes `skill_manage`, `/learn`, or background learning at
  **stock** plugin skills. Personal procedure → local skills, skill tap, or a
  fork.
- Implement GitLab (`glab`).
- Require `gt`: `github` and `local` use `gh`/git only (`graphite` was
  removed in 1.0.0), and a missing Graphite must never fail a task that
  GitHub/git can satisfy.
- Reintroduce a compatibility branch: the repository root is the package and
  Releases are the only published artifacts.
- "Clean up" attribution, or re-add the excluded `benny` / `make-bot-ui`
  slots — that is the scanner / publisher contract.

## Router

| If you need to… | Read |
|---|---|
| Know which paths are hand-written | [docs/agent/layout.md](docs/agent/layout.md) |
| Adapt package surfaces, bans, verify | [docs/agent/convert-adapt.md](docs/agent/convert-adapt.md) |
| Standalone decisions (identity, versioning, provenance) | [docs/standalone-decisions.md](docs/standalone-decisions.md) |
| Scope and parallel-work discipline | [docs/agent/dev-ops.md](docs/agent/dev-ops.md) |
| Portable defaults (branch, path, tool, model) | [docs/agent/portable-defaults.md](docs/agent/portable-defaults.md) |
| Bot review gate, flow, and policy (SSOT) | [docs/agent/bot-reviews.md](docs/agent/bot-reviews.md) |
| Ownership, CODEOWNERS, post attribution | [docs/agent/post-attribution.md](docs/agent/post-attribution.md) |
| Setup, CI/Actions policy, PR, release | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Invoke or configure the installed package | [docs/USING.md](docs/USING.md) |

**Scale rule:** one owner per fact. A new deep-ops topic gets a router row plus
a focused file under `docs/agent/`. Do not grow this file.

## Verify

```sh
uv sync --locked && \
uv run --frozen tools/validate.py && \
uv run --frozen pytest -q && \
uv run --frozen ruff check tools && \
uv run --frozen python tools/check_docs.py
```

Docs-only changes need no rebuild. Package-shaped changes validate the
edited tree directly before the block above; there is no rebuild step.

Install-relevant changes (manifest, skill discovery, package layout) also run
`hermes plugins doctor`:

- branch-local tree, from the repo root: `hermes plugins doctor "$PWD" --ci`
- installed package, from outside the repo: `hermes plugins doctor pstack --ci`

Poteto-mode checkers (CI runs these), from `skills/poteto-mode/scripts/`:

```sh
bun run test        # deps + bun test orch watch-pr bootstrap.test.ts check-plan.test.ts host-env.test.ts
bun run typecheck   # deps + tsc for both watch-pr and orch/bootstrap projects
```

## Product policy (do not invert)

| Area | Decision |
|---|---|
| Stack provider | Preset in setup-pstack panel (`stack` field): `github` (`gh` only, default; absent field = `github`; saved `graphite` resolves as `github`) / `local` (git-native, explicit only); GitLab (`glab`) halted |
| Package identity | Plugin/repo name `pstack`; keep the `iap/pstack-hermes` repository — never create or rename one for an install alias (#100); update mechanics live in the package README |
| Versioning | `plugin.json` version is locally owned since the standalone refactor (#156) |
| Releases | Tooling releases recorded in `CHANGELOG.md`; never move an existing tag |
| Planning | GitHub issues, native sub-issues and milestones own plans; `docs/` holds instructions only |
| Encoding | LF-only, no BOM, UTF-8 — package content (incl. `skills/poteto-mode/scripts/`) **and** `.github/`, `tools/`, `docs/`, root docs (CI-enforced) |
| Default branch | `master` |

## Where to edit

| Path | Kind |
|---|---|
| `tools/`, `tools/assets/` | hand-written source of package truth |
| `skills/poteto-mode/scripts/package.json`, `skills/poteto-mode/scripts/bun.lock`, `skills/poteto-mode/scripts/` | hand-written tooling (`@iap/poteto-mode-tools`) |
| `docs/`, `AGENTS.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, `NOTICE.md` | hand-written docs |
| `.github/` | hand-written CI; action pins are bumped by dependabot, not by hand |
| `plugin.json`, `skills/`, `config/`, `README.md`, `LICENSE`, `NOTICE.md` | hand-written package source — edit directly (`NOTICE.md` ships in the release ZIP and is scanned as package content) |
| `.venv/`, `.pytest-tmp/`, `.validate-data/` | local scratch; never commit |

<!-- coderabbit-ai-generated:v1 -->
## Bot review findings

Follow [docs/agent/bot-reviews.md](docs/agent/bot-reviews.md). Verify every
finding against the contract and current code before changing behavior, reply
in the same thread with evidence, and never resolve threads yourself.
Gate order: automatic reviewers first (Qodo + Greptile), triage ALL their
findings; then exactly one CodeRabbit review per PR from its owner
(incremental, or full review only on a release PR), never re-triggered; drain
CodeRabbit's findings afterwards.
<!-- /coderabbit-ai-generated:v1 -->
