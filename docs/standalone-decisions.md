# Standalone project decisions (issue #160)

Decisions locked before the standalone refactor touches code. Each entry states the decision, why, and what it unblocks. These are inputs to sub-issues #157 (vocabulary), #158 (poteto extract), and #159 (agent instructions).

> [!NOTE]
> Status: the converter drop landed (#164, #166). Sections below marked
> "effective when the converter is dropped" are now in force; historical
> "until then" framing in §2/§3/§4/§6/§7 describes the pre-drop state and
> is kept as the decision record, not current instructions. §3's
> distribution gap is closed: the release ZIP includes the tooling under
> `skills/poteto-mode/scripts/` (`package.json`, `bun.lock`, `orch`, `watch-pr`)
> as part of `skills/`.

> [!NOTE]
> This file is hand-written and durable. Later PRs point here instead of re-litigating these calls.

## 1. Package identity — name stays `pstack`

> [!IMPORTANT]
> The install noun stays `pstack`. `plugin.json` `name` remains `"pstack"`; directory, `hermes plugins doctor pstack`, and existing installs are unaffected.

Rationale: renaming the package now would churn every install and doc reference for zero user benefit. Revisit only if the project later wants to field its own brand — at that point `plugin.json` moves.

**Manifest URLs.** `plugin.json` `homepage` and `repository` point at
`https://github.com/iap/pstack`. The earlier decision kept them on
`cursor/plugins` as upstream attribution until a brand change; that change has
landed, and upstream attribution now lives in `NOTICE.md`, not the manifest
URL. The repository was renamed from `iap/pstack-hermes` to `iap/pstack` on
2026-12-25 (supersedes #100); GitHub redirects the old name, and it stays
vacant — never recreate it.

**Tooling label + publish policy.** The uv `[project]` name in
`pyproject.toml` is also `pstack` (tooling-only, #592;
`[tool.uv] package = false`, so nothing is published under either name).
PyPI: `pstack` is taken, `pstack-hermes` is free — irrelevant while nothing
ships, but record it if this ever becomes an installable package. Two
install-identity collisions to monitor, not to rename around: (a) the skill
`hermes-agent` shares a name with Hermes's bundled
`skills/autonomous-ai-agents/hermes-agent` — invoke it by registered id
`pstack:hermes-agent` on current Hermes (`agent-plugin-pstack-<digest>:hermes-agent`
on older releases; see `README.md` and `docs/USING.md`); (b) manifest name `pstack`
equals Cloeille/pstack's `plugin.yaml` name `pstack`, so both target
`$HERMES_HOME/plugins/pstack` and `resolve_manifest_winners` keeps the later
silently — keep manifest name `pstack` per this section and monitor.

On `skills.external_dirs`-only installs the plugin namespace is not
registered, so `pstack:hermes-agent` does not load there; load the checkout's
`skills/hermes-agent/SKILL.md` instead (see `docs/USING.md`).

## 2. `plugin.json` version — locally owned

> [!IMPORTANT]
> Version `0.15.5` is the last upstream version. From the drop PR onward, `plugin.json` `version` is owned by this repo.

**Effective when the converter is dropped.** Until then, `tools/convert.py` regenerates the root `plugin.json` from the upstream manifest on every run, so a hand-bumped version is reverted on the next rebuild and the reproducibility gate fails. The first standalone bump therefore lands in or after the drop PR — never before.

Policy:

- **Minor** (`0.16.0`) — new skills, new tools, new playbooks.
- **Patch** (`0.15.6`) — fixes, vocabulary corrections, doc fixes that ship in the package.
- **Major** (`1.0.0`) — one-way function: only when a standalone breaking change lands (e.g. skill removal or invocation-path changes).

Bump the version in the same PR as the change that justifies it. `CHANGELOG.md` records the mapping (version → change) for every bump.

> [!WARNING]
> Before the first standalone bump, update or retire the `NOTICE.md` ↔ `plugin.json` version check in `tools/check_pins.py` — left as-is, CI fails the standalone bump because the upstream notice still reads `0.15.5`. That update lands in the drop PR (see §7): the first standalone bump happens in or after the drop PR, so §2 and §7 share one timeline.

## 3. Poteto tooling — `@iap/poteto-mode-tools`, lives in `skills/poteto-mode/`

> [!IMPORTANT]
> Confirmed: the extracted tooling package is named `@iap/poteto-mode-tools` and lives under `skills/poteto-mode/` (`scripts/package.json`, `scripts/bun.lock`, and `scripts/`).

Rationale: `skills/poteto-mode/` keeps the Node tooling co-located with the skill that drives it, and the scoped `@iap/` name is the maintainer's org scope. Root `scripts/` was deleted on move-in; the playbooks in `skills/poteto-mode/playbooks/` reference the skill-relative `scripts/` path. Because `skills/` ships as part of the package, no separate distribution routing is required — the release ZIP already includes `skills/`.

**Distribution.** `scripts/package.json`, `scripts/bun.lock`, and `scripts/` live under `skills/poteto-mode/` and are shipped as part of the `skills/` subtree in the release ZIP. Installed-package users get `orch`, `watch-pr`, and `worktree-audit.sh` from `skills/poteto-mode/scripts/` alongside every other skill. "Source lives in skills/" ships a complete install — no vendored copy needed at root.

## 4. README — hand-owned at the repo root

> [!IMPORTANT]
> **Effective when the converter is dropped.** From the drop PR, `README.md` is a hand-written file and the converter's README template in `tools/convert.py` is deleted. Until then, the generated-output rule in `AGENTS.md` and `CLAUDE.md` stands unchanged; sub-issue #159 updates those files in step with the drop.

The README owns install, verification summary, and naming-table sections. Keep the existing sections; remove any "generated from upstream" framing.

## 5. LICENSE — standalone MIT, attribution intact

> [!IMPORTANT]
> `LICENSE` stays MIT. It now carries the port distribution copyright line
> (2019-present, Iko); upstream attribution (© Lauren Tan) is preserved in
> `NOTICE.md`.

The copyright-holder line was aligned in the brand PR - a deliberate change with
a reviewer check, not a drive-by. Any further change to it stays a deliberate PR.

## 6. Provenance — retired with the converter

The standalone refactor (#156) removed the converter and its provenance machinery. `.build-provenance.txt` no longer exists, and no PR checklist, template or release step reads `source_commit` or `converted_at`.

The ordering that made it safe is kept as the record: retire the gates that consume the fields first, then delete the fields, then the file. Never the reverse.

The final upstream SHA `c47b1284` is recorded in `CHANGELOG.md`, so the history survives the file.

## 7. Releases — unchanged dispatch

Signed-tag → `release.yml` from `master`. The append-only `dist` channel this
section described was retired in #201: the repository root is the package and
the Release is the only published artifact. No step in the release path needs an upstream pin; the `UPSTREAM_PIN` declarations and their reproducibility gate are gone, and `tools/check_pins.py` keeps only its Hermes pin checks.

## 8. Workflow — forge-native branches

Development uses ordinary `git` branches with `gh` for pull requests. Graphite
(`gt`) was removed from the product in 1.0.0; a saved `graphite` panel value
resolves as `github` with restacks incomplete. That is the maintainer's local
workflow and does not change any decision in this file.
