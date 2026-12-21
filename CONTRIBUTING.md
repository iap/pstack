<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:42b6141d38bacc37685835b7e9b858945dfa08a0743f5c7fe61c096a1dd30784 -->

<!-- coderabbit-ai-generated-section:v1:ebc283da134d7475cca68f35bb3583ad31c7e109d1b7de7f8bf52001bc95c7a6 -->

<!-- coderabbit-ai-generated-section:v1:f07db69766104967cc27b575968211c722f833bde62f42f3048e74bdde0d0575 -->

<!-- coderabbit-ai-generated-section:v1:e35bc2f6b95555feb97dcf319b0170b52dcd6e40c6e8aa7b01ff69a5e847b288 -->

<!-- coderabbit-ai-generated-section:v1:4d11144e6dca943b2c50a4192621fb844dce6ac8084b9f6b30a976eb3574d2a9 -->

# Contributing

Thanks for helping port and maintain pstack on hermes. The repo is small and
the contract is strict — read this once and the CI will never surprise you.

> [!NOTE]
> Coding agents work from [AGENTS.md](AGENTS.md) (work discipline, do-not
> rules, the docs router, and verify gates). Humans start here. Both describe
> the same contract; that file is the always-on contract, this file carries
> procedures (setup, common tasks, PRs, release).

## Orientation

| Read | For |
|---|---|
| [AGENTS.md](AGENTS.md) | triage (this repo vs hermes vs upstream), work loop, hermes verify, vocabulary |
| [README.md](README.md) | project identity, install, verification summary, naming table |
| [docs/standalone-decisions.md](docs/standalone-decisions.md) | standalone decisions (identity, versioning, provenance) |

One-sentence model of the repo: **the plugin package at the root is
hand-written source; `tools/validate.py` and CI keep it honest.** The upstream
converter was retired in #156 — there is no rebuild step.

## Setup

```sh
set -euo pipefail
uv sync --locked                          # pinned CPython 3.11 + dev group (pyyaml, pytest, ruff, actionlint-py, shellcheck-py)
uv run --frozen tools/validate.py         # must exit 0 before you start
uv run --frozen pytest -q                 # unit tests for the tooling
uv run --frozen ruff check tools          # lint
uv run --frozen python tools/check_docs.py  # docs drift gate
```

Python is pinned via `.python-version` and `uv.lock`; never commit interpreter
or dependency drift.

The poteto-mode checker scripts additionally need
[Bun](https://bun.sh) (CI runs the same suite):

```sh
bun run test                              # deps + `bun test orch watch-pr bootstrap.test.ts check-plan.test.ts host-env.test.ts` (run from skills/poteto-mode/scripts)
bun run typecheck                         # deps + tsc --noEmit --strict
```

The `check-plan` regressions in `pytest` call `node skills/poteto-mode/scripts/check-plan.mjs`, so
`node` must be on `PATH` for the full Python suite.

## The pipeline

1. **Edit** — change the package surfaces (`plugin.json`, `skills/`,
   `config/`, `README.md`, `LICENSE`, `NOTICE.md`) directly at the repository
   root. The final upstream SHA `c47b1284` survives as historical context in
   `CHANGELOG.md`; git history preserves the retired converter.
2. **Validate** — `tools/validate.py` runs the five-stage ladder (static →
   gold manifest → gold load → doctor → repo YAML). The static stage includes the
   **hermes adaptation contract** (no inert `persona:` blocks, no stale
   runtime claims, no Cursor tool names, no transcript paths, no cloud-worker
   wording, no Cursor-style auto selectors in shipped skills), the
   banned-construct scan, and the model-panel checks (panel == shipped
   `config/models.json`, provider-qualified slugs, per-role value shapes,
   no duplicate concrete slugs inside an array role). The expected skill
   count is **derived from the package**, not hardcoded — structural changes
   flow through automatically. Dependency installs (`node_modules/`) created
   by script verification are exempt from the scans.
3. **Doctor** — `hermes plugins doctor` for install-relevant changes
   (maintainer machine; needs the hermes venv). Select the target explicitly:
   from the repo root pass the branch tree (`hermes plugins doctor "$PWD"
   --ci`); for the installed package run `hermes plugins doctor pstack
   --ci` from outside the repo. The bare name is ambiguous when run inside the
   checkout.
4. **Release** — pushes to `master` validate the tree; nothing is published
   from a branch. A signed `v*` tag plus the dispatched `release` workflow is
   the only publishing path, and the GitHub Release is the artifact of record.

## Repository contract

- Target `master` for development PRs. There is no compatibility branch:
  the repository root is the package, and Releases are the only published
  artifacts. This pin is repository-owned; shipped playbooks and scripts must
  resolve the user's trunk and environment at runtime
  ([portable defaults](docs/agent/portable-defaults.md)).

- `plugin.json`, `skills/`, `config/`, `README.md`, `LICENSE` and
  `NOTICE.md` are **hand-written source** at the repository root — edit them
  directly, then validate.
- **Banned constructs** are defined once in `tools/bans.py` (6 security needles in 3 families: the `tailscale.com/install.sh` installer, the `FOR_AGENTS.md` persistence pattern, and the hardcoded loopback endpoint `127.0.0.1:4173` in `http`, `https`, `ws` and `wss` forms) and the narrower adaptation-pattern list `HERMES_ADAPTATION_BANS` in `tools/validate.py`. The security needles are enforced by `tools/validate.py` and the CI scanner gate (`tools/scanner_gate.py`); `HERMES_ADAPTATION_BANS` and the Phase-1 T9 checks run in `tools/validate.py`. The delegation/transcript vocabulary lists in `tools/bans.py` are intentionally empty (reverted): `scanner_gate.py --vocab-only` is a no-op, so aliases such as `Task` and `AskQuestion` are documented redirects, not gate-blocked tokens. Inline legacy model slugs in skill prose (e.g. a superseded default kept as fallback documentation) are intentional fallback documentation, not banned.
- Encoding: LF-only, no BOM (`.gitattributes` enforces; validate.py fails on
  drift).
- Attribution: upstream MIT (© Lauren Tan) is preserved everywhere; new port
  work is © the pstack-hermes-port contributors.
- Historical hermes-fork patches were retired with the standalone refactor;
  the drafted upstream PR text is
  [historical proposal](https://github.com/iap/pstack-hermes/issues/95).

## GitHub Actions & workflow policy

The `.github/` tree is hand-written and gated; these rules exist because each
one has already caught (or would have caught) a real defect here.

> [!IMPORTANT]
> **The real-loader gate has its own workflow.** `validate-gold.yml` pins
> `hermes-agent` by commit SHA, builds its environment, and runs
> `tools/validate.py --require-gold`, which exits 3 rather than reporting a green
> package when the required loader checks did not complete. It stays out of
> `ci.yml` on purpose: the network install should not be paid for by the 2-OS
> build matrix. `validate-gold` is already a required check in the `Master`
> ruleset; if that is ever removed, promote it back only after it has been green
> across unrelated PRs.

- **Every action is pinned to a full commit SHA** with a trailing `# vN`
  comment. `dependabot.yml` keeps them current: the weekly `github-actions`
  group PR updates both the SHA and the comment. Review SHA bumps like any
  dependency change - but Dependabot PRs may not trigger workflows at all
  (issue #271), so run the gates locally when they do not. Local results
  supplement, never replace, the required hosted checks: if they cannot be
  restored on the bot PR, land the bumps through the human-authored batch
  procedure (step 7 under Pull requests). The root entry does
  **not** cover `.github/actions/*/action.yml`, so each composite action with
  its own `uses:` needs a directory-scoped entry there.
- **The repository Actions allowlist is narrow, but not closed.** Settings ->
  Actions is `allowed_actions: selected` with `github_owned_allowed`,
  `sha_pinning_required` on, and a read-only default `GITHUB_TOKEN` (the policy
  lives in repository settings, not in this tree). Three channels admit an
  action: GitHub-owned (`actions/`, `github/`), the explicit
  `astral-sh/setup-uv@*` / `oven-sh/setup-bun@*` patterns, and
  **check-before-you-assume** — `verified_allowed` is `true`, so any action by a
  Marketplace-verified creator also runs without being listed. Verified live
  (run 46565893052): `docker/setup-buildx-action` starts green under this
  policy despite appearing in neither the patterns nor the GitHub-owned set.
  An action from an *unverified* publisher still fails at `Set up job` with
  "not allowed" until its `owner/repo` is added, deliberately, so introducing
  one is a decision rather than an accident. Read the live policy instead of
  trusting this prose: `gh api repos/<owner>/<repo>/actions/permissions` reports
  `allowed_actions` and `sha_pinning_required`, and
  `gh api repos/<owner>/<repo>/actions/permissions/selected-actions` reports the
  three admission flags above. Both need Administration read on a fine-grained
  token, so a contributor without that access cannot read them - ask a
  repository administrator for the current values rather than assuming this
  text is current. Treat widening the policy as a security change, not a
  routine edit. Dependabot keeps already-allowed pins current as usual.
- **`HERMES_PIN` is the hermes-agent commit pinned by `validate-gold.yml`.**
  It is a full lowercase 40-char SHA, declared exactly once, and moved
  deliberately (treat a bump as a re-pin).
- **Workflows must pass `actionlint`** (with `shellcheck`) - the `Lint
  workflows` CI step, runnable locally as `uv run --frozen actionlint`.
- **Action inputs must be declared by the action they target.** `tools/`
  `check_action_inputs.py` fails on a `with:` key the pinned action does not
  declare - the runner only warns and silently ignores such a key (the
  `syncLabels` / `sync-labels` defect), and actionlint cannot see it because it
  does not read remote action metadata.
- **Composite actions must pass `tools/check_action_shell.py`.** actionlint
  does not lint `.github/actions/*/action.yml` steps, so that file's run
  blocks get their own shellcheck pass in CI. If the gate flags something,
  fix it or add a targeted `# shellcheck disable=` with a comment saying why
  (see `drift-issue-upsert` for the jq `$ENV` case).
- **Reuse: composite action when callers continue afterwards; reusable
  workflow only when the shared thing is a whole job.** Both call sites and
  the rationale are documented in `.github/actions/build-package/action.yml`.
  Shared multi-step logic (build prologue, drift-issue upsert) lives in
  `.github/actions/`, and no workflow re-inlines it.
- **Minimal `permissions:` at workflow level**, widened only per job where a
  step needs it. Checkouts that never push set `persist-credentials: false`.
- **Runner images stay on `-latest`** (`ubuntu-latest`, `windows-latest`):
  they track GitHub's patched images, while the actions and tools the jobs
  consume are SHA-pinned or locked. Pinning an image would also rename every
  required check (`build (ubuntu-latest)`), so the Master ruleset must change
  in the same commit - a deliberate decision, not a drive-by edit.
- **Every job sets `timeout-minutes`.** A hung step otherwise burns the
  6-hour default before anyone notices.
- **The labeler and `.github/workflows/round-ledger.yml` run on `workflow_run` (when `ci` completes), not `pull_request_target`**, because every `pull_request_target` run in this repo failed at startup with zero jobs (issue #271). Both execute the base branch's copy of the workflow with a write token, read PR state via the API, and never check out or execute PR content; the labeler resolves its `pr-number` from the run (or the head branch for fork runs) and sweeps all open PRs on a schedule for conflicted PRs that never get a `ci` run. Never add a PR-head checkout to either job; put such work in a `pull_request` workflow instead.

## Common tasks

### Add or change a package surface

1. Edit the surface directly (`plugin.json`, `skills/`, `config/`,
   `README.md`, `LICENSE`, `NOTICE.md`).
2. Create a tracking issue recording the scope and **reviewer check**.
3. If the change has a checkable scope, add a unit test
   (`tools/tests/` holds the patterns).
4. Bump `plugin.json` version and add a `CHANGELOG.md` entry in the same
   PR (standalone versioning policy in
   [docs/standalone-decisions.md](docs/standalone-decisions.md)).
5. `uv run --frozen tools/validate.py` and the full local suite, then PR with
   the edited tree.

### Standalone maintenance

There is no upstream re-pin. See
[docs/standalone-decisions.md](docs/standalone-decisions.md).
The build prologue lives once, in the `.github/actions/build-package`
composite action, shared by `ci.yml` and `release.yml`.

### Dev-dependency ranges must admit Hermes core pins

Hermes admission unions every enabled plugin's `pyproject.toml` dev group into
one uv workspace alongside its own pins, so a floor above a core pin makes the
plugin unadmittable even though the shipped content needs no Python at all
(#205: `ruff>=0.16.4` against core's `ruff==0.15.10`). Keep each dev range wide
enough to include what the current Hermes pins, and let `uv.lock` decide the
version CI actually runs. When bumping a dev tool, check the core pin first;
`uv lock --check` confirms the lock still matches.

### Change the model panel

Edit `tools/assets/model-panel.json` (the single owner), derive the
shipped copy with `cp tools/assets/model-panel.json config/models.json`
(Stage-D checks they match), then confirm the weekly
[model-drift-watch](.github/workflows/model-drift-watch.yml) assumptions still
hold: slugs are provider-qualified `vendor/model[:variant]`, array roles hold
no duplicate concrete slugs, and per-role value shapes (string vs array)
match the panel shapes. Prose-only slug mentions are
informational (`tools/slug_drift.py --prose`).

### Update hermesbot

Edit `skills/hermesbot/SKILL.md` directly. Validate.

### Release

1. Merge the release changes to `master`, including the `CHANGELOG.md`
   section for the version. `plugin.json` version is locally owned since #156.
2. **Prove the artifact before tagging.** Run the installed-user lifecycle
   against the merged commit: `python tools/evals/install_smoke.py --ref
   <merged-sha>`. It installs with Hermes' default install scanning, enables,
   doctors, removes, re-pins and updates the tree users actually receive. A
   release that cannot be enabled is not releasable (#205 shipped because this
   step did not exist). If the install scan blocks the package, record an
   explicit release exception referencing #399 rather than overriding it
   silently.
3. Create a **signed, annotated** `v*` tag on that source commit and push it. The release is then **dispatched
   from `master` (`release` workflow → `Run workflow` → tag `vX.Y.Z`)**, not
   fired from the tag-push itself: workflows triggered by a tag push run the
   workflow definition from the tag's tree, so a tag pusher could rewrite the
   release gate itself. From `master`, `release.yml` fetches the tag by name,
   pins its object, requires the peeled commit to be an ancestor of `master`,
   and verifies the signature against OpenPGP keys registered on the repository
   owner's GitHub profile (fetched live at release time — no key material is
   committed), or fails closed before packaging. Unsigned tags, and `v0.4.3` / `v0.5.0`-style
   lightweight tags, cannot be released. GitHub tag-protection rules for
   `v*` (create/update → admins only) are the outer fence. SSH allowed_signers
   trust material was dropped; OpenPGP is the sole signer channel.

   ```sh
   # OpenPGP (sole signer channel — key 9166D30F6FE70F56, already registered on GitHub)
   git -c gpg.format=openpgp -c user.signingkey=9166D30F6FE70F56 \
     tag -s vX.Y.Z -m "vX.Y.Z" <source-sha>
   # verify before pushing
   git -c gpg.format=openpgp verify-tag vX.Y.Z
   git push origin vX.Y.Z
   ```

   To make signing the local default without touching the global config:
   `git config gpg.format openpgp && git config user.signingkey 9166D30F6FE70F56 && git config tag.gpgsign true` (repo-local).
   The OpenPGP key must be registered on the repository owner's GitHub profile
   (`$GITHUB_REPOSITORY_OWNER`) at Settings → SSH and GPG keys → New GPG key;
   the release gate imports keys only from that account, so a maintainer's own
   profile is not enough.
4. The dispatched `release.yml` validates the tagged tree, then
<!-- coderabbit-ai-generated:v1 -->
<!-- coderabbit-ai-generated-section:v1:9ad9535da30d31f95f6f7b2099158d95227e5463771f36b895a4222c9dcb07df -->
   creates a GitHub Release with ZIP, SHA-256 checksum, source SHA and immutable
   package install command.
<!-- /coderabbit-ai-generated:v1 -->
   A missing packaged path aborts before creation; there is no branch to wait for.
5. Close the milestone once all acceptance checks pass. Link issues and PRs
   in release notes. Never move an existing release tag.

### Plan and adaptation tracking

Create issues for proposals, implementation plans and adaptation decisions.
Each includes motivation, scope, acceptance criteria and reviewer checks.
Split independent work into native sub-issues and use milestones for outcomes.
Link the tracking issue in the PR. Do not keep parallel plans or
adaptation ledgers in `docs/`.

## Pull requests

Open with the repository template (`.github/PULL_REQUEST_TEMPLATE.md`). It carries the verification block and the `## Bot review (gate)` attestation section. Link the tracking issue, declare the affected surface, and paste each command's real output under its box. The bot review gate below is a pre-merge mandate.

## Bot review gate (pre-merge mandate)

1. **Qodo [bot] and Greptile [bot]** trigger automatically on PRs and can re-review a new head; do not trigger them manually for the initial review, and wait for a published current-head verdict before treating either as clean (post-fix re-reviews follow `docs/agent/bot-reviews.md`). Wait (bounded) per provider while its current-head output is unpublished — a busy placeholder, billing notice, or no-SHA comment is wait, never clean — then drain EVERY automatic reviewer's findings first (fix or reply with evidence; summary-only findings count even with zero threads; Greptile findings are inline threads bound by `originalCommit.oid`); findings that arrive later on the same head drain in the closure round, not by restarting the sequence.
2. **CodeRabbit** gets exactly one standing trigger per PR, only after every automatic reviewer is clean (each substantive current-head verdict, re-read in full, with no open findings - each fixed or answered with evidence - or ledger-waived) on the head: probe `@coderabbitai rate limit` first (free; a rate-limited attempt consumes no slot: at most one PR-wide retry after its ETA, only after confirming it consumed no review, every automatic reviewer is clean on the head, and the release classification is unchanged - a classification change or ambiguous consumption escalates instead), then post exactly `@coderabbitai review` — or, on a release PR (diff bumps `plugin.json` version with a matching `CHANGELOG.md` section), `@coderabbitai full review` instead, once only with no other Bot-2 trigger on that PR. Never re-trigger after fixes or on new heads; drain its findings in closure like Bot 1's. Automatic approvals are enabled; an approval never replaces this gate. See `docs/agent/bot-reviews.md` (Standing trigger).
3. When the single CodeRabbit review has run or Qodo re-reviews a fix head, reply in-thread to threaded findings with evidence (fix or justify) and resolve via the bots' own triggers; for summary-only findings with no thread, reply to the summary comment with `@qodo <reason>` and record evidence + disposition in a ledger row linked to that comment (no thread to resolve). Then verify the machine gate (`python tools/pr_merge_gate.py <n>`). The maintainer or bot resolves the threads.
4. **Merge only when every finding from every bot is triaged** (fixed or answered with evidence; late automatic-reviewer findings on the same head drain in the closure round; the single Bot-2 run is completed and ledger-attested (or exempt/dispositioned - the machine gate alone does not prove it) and its findings are likewise triaged, and an approval never replaces this gate), every review thread is resolved, and CI + local gates pass. Green CI alone is insufficient. A `skipping`/`neutral` CodeRabbit check means no verdict: before the standing Bot-2 trigger it is simply not yet triggered (never clean); after triggering, a skipped (missing seat, rate limit) or `pending` result follows the recovery/escalation path in `docs/agent/bot-reviews.md`, not silent proceed.
5. Reply to findings with comments explaining what/why (not just resolving). Cross-check for false positives before applying fixes.
6. **Bot-authored PRs** (e.g. dependabot) need no CodeRabbit review seat: the standing Bot-2 trigger does not apply (no seat reserved), so Bot 1 (Qodo) + CI carry them like any PR before its trigger fires (Greptile does not review bot-authored PRs, so its leg is exempt). Assign a seat only if the CODEOWNER wants CodeRabbit reviews on bot PRs. See `docs/agent/bot-reviews.md`.
7. **Weekly Dependabot batch** — run `python tools/dependabot_batch.py prepare --create-pr` locally (authenticated as you, so the batch PR is human-authored) to land all open bumps in one gated PR; once it merges, review the merged batch diff first, then `python tools/dependabot_batch.py close --batch-pr <n> --apply` closes the originals and deletes their branches (`close` trusts the merged commits, not the PR body: it refuses to close unless the body's supersedes marker matches the commit-bound pairs frozen in the merged batch commits). The tool is intentionally local, not a workflow: a `GITHUB_TOKEN` PR is `github-actions[bot]`, which no Bot-2 seat covers. See `tools/dependabot_batch.py`.

Qodo config: optional repo-level Qodo/PR-Agent config may live at `.pr_agent.toml` or `.qodo/pr-agent.toml`; this repo ships none. If added, keep it to a one-line pointer here and in `AGENTS.md`. See `docs/agent/bot-reviews.md`.


> [!TIP]
> **Draft content first.**
> Write messages and PR text in a scratch file or draft before publishing. Keep
> it short and technical, limited to what the change actually did. Re-read it once
> to drop or fix any claim you did not verify - a wrong "verified" is worse than a
> missing detail. On an open/draft PR, add a note telling reviewers what to check
> first.

The [PR template](.github/PULL_REQUEST_TEMPLATE.md) asks for pasted output
for the gates the change needs: validate exit 0 with `git status` showing
only the intended diff, `hermes plugins doctor <pkg> --ci` exit 0 for
install-relevant changes, and a clean banned-construct scan (output or CI
build link), plus the poteto-mode Bun suite (`bun run test` / `bun run typecheck`).
Install-relevant changes run doctor locally from the repo root or the
installed package (see [AGENTS.md](AGENTS.md)); no hosted runner has hermes,
so CI runs validate, the scanner, the Bun suite, unit tests, and lint
instead. A PR that changes a package surface (`skills/`, `config/`,
`README.md`, `LICENSE`, `plugin.json`) describes the change in
its body like any other source change. A weekly
[model-drift-watch](.github/workflows/model-drift-watch.yml) re-verifies
every configured model slug against the provider catalog
(`tools/slug_drift.py`), and a weekly
[statechart-full-suite](.github/workflows/statechart-full-suite.yml) runs the
full statechart suite, including the slow CLI suites the PR lane skips. PRs are
auto-labeled by path (the palette is create-or-updated via the
`labels-bootstrap` workflow after creating the repo or changing colors).

## Issue reports

Use the templates — the bug form requires the affected skill or surface and how
the plugin is installed; `hermes plugins doctor pstack --ci` output is the most
useful evidence you can attach.

## Document style

GitHub renders **alert callouts** in markdown, so use them in this repo's
hand-written docs (`CONTRIBUTING.md`, `README.md`, `SECURITY.md`, the PR
template, issue bodies). They carry more weight than a plain `> Note.` block.

```
> [!NOTE]
> Required context, or a non-obvious "yes, this is intended".

> [!IMPORTANT]
> A decision or constraint that changes what a correct change looks like.

> [!WARNING]
> Something that will silently break or mislead if skipped.

> [!TIP]
> A shortcut worth knowing, not required for correctness.
```

- One callout per point. Don't stack them; write the prose instead.
- `[!CAUTION]` is for *destructive or irreversible* steps — use it sparingly,
  and only where a reader could actually hit the action.
- Keep the first line short; the body carries the detail. GitHub truncates
  callouts to a preview in some views.

### Where alerts do **not** apply

- **Commit messages.** GitHub does not render markdown (including alerts) in
  commit messages — they stay plain text. Say it in the subject line or the
  body as normal prose. The `type(scope): summary` convention already carries
  the what/why; add a second line for the why if it doesn't fit.
- **The package surfaces.** `skills/`, `config/`, `README.md`,
  `LICENSE` and `plugin.json` are hand-written source. Follow the same
  callout convention in package prose as in hand-written docs.


<!-- /coderabbit-ai-generated:v1 -->