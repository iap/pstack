# Changelog

All notable changes to the pstack port tooling will be documented in this file.

## [1.14.2] - 2026-12-31

### Fixed
- `orch` test helper maps a null `Bun.spawnSync(...).exitCode` (killed by
  signal, typed `number | null` since bun-types 1.5.0) to `-1`, so
  `bun run typecheck` stays green across the bun-types 1.5 bump (#608)
  without widening `RunResult.code`.

## [1.14.1] - 2026-12-31

### Changed
- Added a canonical agent authorization contract for instruction precedence,
  delegated authority, external side effects, and mandatory quality gates.
  Aligned poteto-mode autonomy, worker instructions, PR publication, and
  repository maintenance guidance with that contract.

### Tests
- Added structural regression tests for authorization scope, action separation,
  non-escalation, publication defaults, and resume/verification requirements.

## [1.14.0] - 2026-12-31

### Changed
- `setup-pstack` now surfaces non-technical user UX improvements in the model
  panel re-configure flow: routing disclaimer, free-model verification
  surfacing, full-object diff view, role-to-purpose table, and profile
  context indicator.
- `tools/check_docs.py` `_skip_node_modules` now tests paths relative to root
  (not absolute), fixing vacuous passes under node_modules ancestors.
- `check_validate_stage_order` fails closed when a declared stage marker is
  absent from `validate.py`.

### Fixed
- Greptile review findings on PR #604: diff view compares entire saved object
  (stack, budget, roles, dropped entries); profile context indicator uses
  confirmed target profile name; `how explorer` correctly states
  `inherit-parent` uses the delegation route's model.

## [1.13.5] - 2026-12-31

### Fixed
- `poteto-help` links the public `docs/USING.md` copy instead of the unshipped
  relative path (the release ZIP excludes `docs/`).
- Corrected stale doc claims: README's lockfile limitation now lists both bun
  lockfiles; `docs/agent/README.md` records #537 as a closed re-baseline;
  `docs/standalone-decisions.md` describes the dropped converter in past tense;
  the `release.yml` header names the shipped `pstack-v<version>.zip` asset.

## [1.13.4] - 2026-12-30

### Changed
- Shorten and front-load all 62 shipped skill descriptions to fit Hermes's
  60-character prompt-index clip, so trigger phrases stay visible in the skill
  index. `tools/validate.py` now rejects descriptions over 60 characters, and
  the `poteto-mode` principles index is regenerated from the edited leaves.

## [1.13.3] - 2026-12-30

### Changed
- Shortened the Python tooling project name in `pyproject.toml` from
  `pstack-hermes` to `pstack`, aligning the uv project label with the
  repository (`iap/pstack`) and plugin (`pstack`) identities from the
  1.12.2 rename. Tooling-only: `[tool.uv] package = false`, so no
  distribution is published under either name; `uv.lock` root entry
  regenerated to match.
- Added a fail-closed identity guard (`tools/tests/test_identity_consistency.py`)
  that pins the plugin/uv/lockfile names to `pstack` and rejects new tracked
  references to the former repository slug outside an explicit allowlist;
  cleared stale identity strings in the slug-drift User-Agent, SECURITY.md
  and the changelog intro.
- Hardened the identity guard (review follow-ups): fails closed on unreadable
  or non-UTF-8 files (no silent skip) and on an empty `git ls-files` listing
  (no vacuous pass), and records the older-release skill invocation ID
  (`agent-plugin-pstack-<digest>:hermes-agent`) alongside the current one in
  `docs/standalone-decisions.md` §1.

### Fixed
- `setup-pstack` no longer treats every `stealth/*` slug as free (#598).
  The `stealth/free` preset now requires provider pricing metadata to show
  zero input and zero output cost for a `stealth/*` model; paid or unpriced
  stealth models are excluded, while `:free` and `-free` slugs remain
  eligible and roles without a confirmed-free candidate stay
  `inherit-parent`. The shipped skill, `docs/MODELS.md`, and regression
  coverage now agree on the confirmed-free contract.

## [1.13.2] - 2026-12-29

### Fixed
- Verification guidance now requires the final check to run bare and last (`principle-prove-it-works`, poteto-mode evidence rules, feature/bug-fix/refactoring playbooks, `docs/agent/verification.md`). Live evals in iap/pstack-eval showed the skill-arm agent running checks as `pytest -q 2>&1 | tail -20`, which records the trailing command's exit instead of the test's and leaves the evidence unusable. No pipe, redirect, fallback, or trailing command may sit around a deciding check (#596).

## [1.13.1] - 2026-12-27

### Fixed
- `deslop` scope rewrite: fork-aware upstream/trunk resolution, fork-point guard extended to rewritten trunks, empty merge-base fails closed, untracked file contents in scope, local stacks without a PR fail closed unless the parent is explicitly named; the shipped guard paragraph's duplicated fragment is removed. the unreachable `why/references/` tree (10 files describing a multi-investigator workflow the 9-line skill no longer runs) is deleted.
- Remove 12 orphaned reference files shipped dead weight in `how`, `interrogate`, `reflect`, and `why` (no skill or playbook referenced them; the `how` explorer/explainer prompts also contradicted the current one-pass flow). Correct the stale `HERMES_PIN` description in CONTRIBUTING/check_pins (both workflows, lockstep) and delete an unreachable branch in `dist_checkout_check.py`.

## [1.13.0] - 2026-12-27

### Added
- `deslop` skill (#581): the branch-diff slop-strip pass (unnecessary
  comments, abnormal defensive checks, type-bypassing casts, deep nesting)
  now ships with the package — adapted for Hermes from Cursor's
  cursor-team-kit `deslop` (MIT, Copyright 2026 Cursor; see NOTICE.md).
  Poteto-mode playbooks invoke the shipped skill instead of recording the
  pass incomplete when an external `deslop` is absent.

## [1.12.4] - 2026-12-25

### Fixed
- `skills/poteto-mode/scripts/worktree-audit.sh`: never bucket a worktree
  `safe` when PR state or transcript recency cannot be verified. `gh pr list`
  and `jq` failures are reported instead of silently producing an empty PR
  list (fail-open to `safe` closed); transcript paths are matched literally
  (`rg -F`) so regex metacharacters in a worktree path no longer cause false
  matches or misses; the Cursor transcript probe is optional
  (`--transcripts-dir`) and reports recency-unavailable instead of silently
  skipping, so on Hermes the recent-chat guard no longer evaluates to a
  permanently-off no-op. Any missing verification input now lands the row in
  `review` instead of `safe`. Bot-review follow-ups: `rg` exit 1 (no
  matches) is a successful empty scan, transcript timestamp failures
  propagate out of the scan instead of being lost in a subshell, `--help`
  and argument errors are usage-clean, and the match temp file is removed
  on every path.

## [1.12.3] - 2026-12-25

### Fixed
- Release-notes install commands now include `--yes-deps` (required for
  non-interactive installs or the plugin stays disabled).
- `tools/evals/install_smoke.py`: the post-install listing must show `pstack`
  enabled, not merely present (a plugin left disabled after install now
  fails the smoke); `--validate` runs `validate.py` against the caller's
  Hermes home instead of the throwaway smoke home, which has no loader
  checkout.
- Windows: the bash-probe helpers in the worktree-audit and portability
  test modules no longer launch subprocesses at collection time; the
  documented Windows lane (`-m "not needs_bash"`) is unchanged.

## [1.12.2] - 2026-12-25

### Changed
- Repository renamed from `iap/pstack-hermes` to `iap/pstack`, superseding
  the #100 no-rename rule (`AGENTS.md`, `docs/standalone-decisions.md`).
  `plugin.json` homepage/repository, install identifiers in README, skills
  and docs, and tooling defaults now use `iap/pstack`; GitHub redirects the
  old name and it stays vacant. Python package name remains `pstack-hermes`.

## [1.12.1] - 2026-12-23

### Fixed
- `architect`: remove the retired multi-runner reference files
  (`references/runner-prompt.md`, `references/rationale-template.md`,
  `references/design-red-flags.md`) that no longer matched the sketching skill
  and were not referenced anywhere in the package (#567).

## [1.12.0] - 2026-12-23

### Changed
- Feature and Architect handoff now reuses discovery: Feature passes the current
  revision SHA, scope, affected files, assumptions and traced `how` findings to
  Architect, which returns its chosen sketch, rejected shape and open decisions
  to one implementation owner and refreshes discovery only when the revision, a
  dependency or an assumption changed. Worker briefs now state their authorized
  actions; read-only investigations return cited findings with no repository
  edits or forge actions, and local-only work stops before forge actions (#545,
  part of #539).

### Fixed
- Record the post-1.11.0 fixes merged in #565 (#562): Python tooling now scrubs
  command-scoped git config (`GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`,
  `GIT_CONFIG_KEY_*`, `GIT_CONFIG_VALUE_*`) in the scanner, validator and
  dependabot batch; `tools/validate.py` raises on real git lookup failures
  instead of widening the scan (only an exported non-repository tree returns no
  file list); the Windows installer probe reads process existence from the
  tasklist CSV pid column and never signals an unidentified process by image
  name.

## [1.11.0] - 2026-12-23

### Changed
- Delegation guidance now has one shipped source: the `hermes-agent` skill's
  `Delegation decision` section. It reads the live `delegate_task` schema
  before dispatch, omits unsupported fields on stock Hermes, maps panel roles
  to `option` (`model_map`) or `profile` (`profile_routes`) only when the
  session exposes them, compares requested with effective models from each
  result, flags incomplete diversity, and defines behavior at depth and
  worker-capacity limits. `how`, `swarm`, `arena`, `interrogate`,
  `poteto-mode` and its playbooks reference it instead of repeating
  Cursor-era per-task model instructions (#544, part of #539).

## [1.10.1] - 2026-12-23

### Fixed
- Docs and `setup-pstack`: correct the shipped model panel size to 11 roles
  (the panel has had 11 roles since the 1.10.0 role retirements; README and
  the platform doc still said 17, and MODELS.md, setup-pstack and the 1.10.0
  entry said 12). `tools/check_docs.py` now fails when a stated panel size
  disagrees with `tools/assets/model-panel.json`.

## [1.10.0] - 2026-12-22

### Changed
- Re-port `why`, `reflect` and `swarm` from cursor/plugins@6e5454d3, adapting
  them to Hermes (`session_search`, `delegate_task`, the panel fallback,
  local-skill paths). Four unused panel roles are retired: `why investigators`,
  `why synthesizer`, `reflect tooling` and
  `reflect judgment, divergent, synthesizer`; the panel has 11 roles.
  Batch 3b-2 of the upstream re-baseline (#537).

## [1.9.1] - 2026-12-22

### Fixed
- `poteto-mode`: after a gateway restart, reconcile in-flight units before
  replacing a writer. Resumed delegate work (with `delegation.auto_resume`)
  could run beside a freshly spawned sub-coordinator for the same unit. The
  orchestrate playbook reconciles by unit, the persisted `owner` column,
  branch, head and ledger read-only, keeps a live owner, replaces a
  confirmed missing one once, holds writes on ambiguous units, and accepts
  a late completion only on a matching head. The wrapper tells a resumed
  delegate to write only when the unit names it (#543).

## [1.9.0] - 2026-12-22

### Changed
- Re-port 14 workflow skills from cursor/plugins@6e5454d3: `interrogate`,
  `maintain-formal-verification-skill`, `maintain-verification-skill`,
  `no-comments`, `no-prose`, `recall`, `reframe`, `sharpen`,
  `show-me-your-work`, `teach`, `technical-writing`,
  `typescript-best-practices` and `unslop` (`tdd` was already identical),
  keeping the Hermes adaptations (`session_search`, `delegate_task`, the
  panel fallback, portable commands). Batch 3b-1 of the upstream
  re-baseline (#537).

## [1.8.0] - 2026-12-22

### Changed
- Re-port `correct`, `create-formal-verification-skill`, `figure-it-out`,
  `in-your-own-words` and `how` from cursor/plugins@6e5454d3, and merge
  upstream's new verification guidance into `create-verification-skill`.
  `how` is now a single read-only pass, so `how explainer` leaves the panel.
  Batch 3a of the upstream re-baseline (#537).

## [1.7.0] - 2026-12-22

### Changed
- Re-port `arena` from cursor/plugins@6e5454d3, keeping the Hermes panel
  adaptations. Batch 2b of the upstream re-baseline (#537).

## [1.6.0] - 2026-12-22

### Changed
- Re-port `architect`, `benchmark-checklist` and `blast-radius` from
  cursor/plugins@6e5454d3 (`bro` was already identical). The shorter upstream
  `architect` no longer spawns runners, so its entry leaves the model-default
  test's role-line map. Batch 2a of the upstream re-baseline (#537).

## [1.5.0] - 2026-12-22

### Changed
- Re-port the 24 `principle-*` skills from cursor/plugins@6e5454d3 (upstream
  rewrote them into a denser style). The `poteto-mode` principles index is
  regenerated from the leaves. Four local clarifications from bot review:
  eval-score limiters, a single-viable exception, boundary rejection, and
  asserted error messages. First batch of the upstream re-baseline (#537).

## [1.4.0] - 2026-12-22

### Added
- `poteto-help`: port the upstream help skill. It answers a pstack question,
  hands over one prompt to send, and routes to the owning skill or guide page,
  with a table from situation to skill and fixes for common run problems. It is
  adapted to Hermes: plugin install, `pstack-models.json`, `delegate_task`,
  `hermes cron`, `skill_manage`, `hermesbot`, and the local docs instead of
  Cursor modes, subagent types, and upstream guide pages.

## [1.3.0] - 2026-12-22

### Added
- `ketchup-video`: port the upstream companion to `ketchup`. It follows
  `ketchup`, but shows what happened as a short subtitled slide video (at most
  10 slides, one point each, burned-in subtitles, measured holds) and keeps the
  waiting calls as text under it. Load it as `pstack:ketchup-video`
  (`/ketchup-video` with the external-dir route).

## [1.2.0] - 2026-12-22

### Added
- `ketchup`: port the upstream catch-up skill. Load it as `pstack:ketchup`
  (`/ketchup` with the external-dir route): it says in plain words what
  changed since the user's last message, then lists every call waiting on
  them with your pick, what it changes, the evidence and the risk, so they
  can decide from the reply alone. The Cursor-only `/visualize` command is
  replaced with plain chart guidance.

## [1.1.0] - 2026-12-21

### Added
- `poteto-mode`: port upstream `worker.md`, the operator rules every spawned
  subagent runs under (the whole bar, no questions, PR shape), and include it
  in the delegate prompt alongside the wrapper.
- `hermes-agent`: document how to check whether `advanced-delegation` is
  installed and active (`plugins list --json --enabled`,
  `config get --json delegation`), and that installed is not active.

## [1.0.5] - 2026-12-21

### Fixed
- README: install with Hermes' default install scanning. The block recorded
  in #399 is fixed (plain install exits 0, scanner verdict safe), so the
  temporary scan override moved from the Install steps to a Troubleshooting
  fallback that restores the setting even when the install fails, maps each
  check result to its restore command, and warns about interrupted runs.
  CONTRIBUTING points a release exception at #522 instead of the closed
  issue.

## [1.0.4] - 2026-12-20

### Fixed
- merge gate: read attestations and ledger waivers as GitHub renders them
  (fenced and inline code, list context, HTML blocks), count only real
  CodeRabbit quota replies, cap requests at one trigger plus one retry, and
  accept the `ref` argument in the urllib transport (#487).
- merge gate: report merge eligibility from the live snapshot, not only the
  review content, so CHANGES_REQUESTED, BLOCKED, DIRTY, BEHIND and UNSTABLE
  cannot slip through (#476).
- `watch-pr`: classify Greptile checks as review bots and read their app
  provenance from the GraphQL rollup (#488); bot review: add Greptile to
  Bot A (#485).
- `check-plan.mjs`: stop prose-linting list-nested fences, bound a closing
  fence to its opener, measure indentation in columns, and report an unreadable
  path as one line; the bootstrap installer-pid test now binds to a
  distinctive pid (#489).
- `orch`: serialize calls on one store handle so overlapping mutations cannot
  lose updates, and queue `close` behind accepted calls (#491).
- release: refuse to package when the packaged surface contains a symlink,
  since Info-ZIP follows directory links (#492).
- release: split publishing into a least-privilege job so only it holds
  `contents: write`; the signed-tag pin is re-checked there against the remote
  ref (#510).
- panel: remove the orphan `how critics` role; the panel has 17 roles (#493).
- `validate.py`: catch nested `SKILL.md` at any depth (#482), name directory
  path-limit violations separately (#484), prune walks to the package surface
  (#499), and fail Stage-D when the model panel asset is missing instead of
  noting it (#509).
- `dist_checkout_check.py`: unreadable staged content is the documented
  exit 2, not a traceback at exit 1 (#509).
- skills: stop sending the unsupported `readonly` delegation field (#472).
- bootstrap: terminate the orphaned installer before a stale takeover (#479).
- `check_pins.py`: drop the dead regex, the always-true branch with an
  unreachable return, and a duplicated nested condition (#481).
- evals: harden pack verification, smoke and install lifecycle (#462);
  fix evidence grading and rubric correctness (#460); stop the null-fixtures
  crash and the case-blind `must_not_match` (#480).
- audit: P1 hardening across install, autopilot, orchestrate, watch-pr and
  dependabot (#467); P2/P3 hardening across orch, scripts, evals and gates
  (#470).

### Changed
- Shipped skills resolve their own paths from the skill directory, and repo
  docs were reconciled with the standalone tree (#494, #495).
- Skills refer to other skills by name instead of bare slash commands (#473),
  and `statechart` documents its mise prerequisite plus the absolute-path
  `TLA2TOOLS`/`JAVA` fallback (#510).
- Docs: correct wake claims and stale Cursor-era instructions (#478), drop
  Cursor-era runtime references from skills (#490), note delegation backends
  and external skills (#497), list `actionlint-py` and `shellcheck-py` in the
  CONTRIBUTING dev group (#474), offer a formal verification skill in the
  setup docs (#508), and name the PR template section "What and why" (#505).
- `AGENTS.md` tightened and its paths machine-gated by `check_docs.py` (#500).
- Bot-review SSOT restructured around provider roles (#463) and branch
  updates documented (#465).
- Round ledger reuses the merge gate's bot rules (#507).
- Tests: isolate concurrent pytest sessions sharing `.pytest-tmp` (#461),
  give `check-plan` spawned cases a 30s budget (#504), drop the
  scan-disabled `install-smoke` fixture (#503), and escape a zero-width
  joiner in the `statechart` fixture (#502).
- Statechart tooling dependencies bumped (#464).
- Shared `yaml_dupes` helper replaces the duplicated duplicate-key walkers in
  `check_dependabot`/`check_pins`; the `validate-gold` workflow retries its
  network steps; the `reflect` description matches its body; the inert
  `paths` field left `typescript-best-practices` (#512).

### Removed
- The eval harness moved to its own repository; `tools/evals/` keeps only the
  install smoke test and its README (#501).

## [1.0.3] - 2026-12-16

### Fixed
- orch lock is published atomically (fully-written staging file linked into
  place) so the lock path never holds partial content, and stale-lock
  takeover verifies the lock instance (holder, inode, mtime) and restores -
  never deletes - a lock recreated meanwhile, closing the blind-unlink
  takeover race and the orphan-lock crash windows (#443, #457). A narrow
  residual window remains when a displaced live holder's lock cannot be
  restored within 5 s; eliminating it needs an OS-level lock primitive.

### Changed
- statechart tooling dependencies: fast-check 4.11.0, pele 1.13.0,
  mermaid 12.3.0, jsdom 31.0.1 (#454, #455, #456).

## [1.0.2] - 2026-12-16

### Fixed
- Scanner blind spots closed: the loopback `127.0.0.1:4173` ban now covers
  http/https/ws/wss, needles split across lines or UTF-16-encoded are
  caught, and shipping a file named `FOR_AGENTS.md` is flagged by name.
- Stale-package-path checks cover `./`, `../`, and backslash forms;
  README.md links are gated like the router docs; a package without
  `skills/` reports zero instead of crashing validation.

### Changed
- Removed the unreferenced `assets/logo.png` (361 KB, ~27% of the
  v1.0.1 ZIP) and the `assets/` package surface: the v1 manifest schema
  has no asset field, so nothing consumed it.

## [1.0.1] - 2026-12-15

### Fixed
- watch-pr fallback GraphQL rollup now pins to the expected PR head:
  `resolveChecks` passes `expectedHeadOid` on the fallback path too, so a
  push between the facts read and the checks read surfaces as a retryable
  mismatch instead of mixing stale facts with new-head checks (#440).
- Standalone deep-audit gate hardening: `NOTICE.md` (shipped in the release
  ZIP) now scans as package content; the encoding gate NUL-sniffs unknown
  suffixes instead of exempting 327 shipped text files; adaptation/T8/T9
  probes are case/format tolerant, boundary-aware, and cover all package
  text; the VOCAB-MAP lists every enforced T9 token exactly; and
  `plugin.json`↔`CHANGELOG.md` version agreement is gated at PR time (#446).
- Tool subprocesses fail closed on timeouts and inherited Git environment
  overrides (#444); spawned `gh`/`git`/`bun install` children are capped
  with timeouts across poteto-mode and the Dependabot batch tooling
  (#428, #436, #437).
- `watch-pr` fallback GraphQL rollup rejects forks when ordering the stack
  (#430); `orch` resolves the frontier from the open stack (#424) and
  hardens BOM/prototype handling with F-publish regression tests (#433).
- Scanner covers tracked `node_modules` content, binary needles, and
  escaping file links; layout SSOT drift corrected (#418).
- Dependabot batch cleanup fails loudly when it cannot restore state
  (#429, #431) and removes squash-added paths on conflict (#419);
  `setup-pstack` inherit-parent handling aligned with the delegation
  model (#417).

### Changed
- CI now gates the package with `hermes plugins doctor` (#427); the
  release workflow's tag gate is hardened and releases for the same tag
  are serialized (#414).
- `hermes-agent.md` harness doc renamed to `hermes-platform.md` (#422);
  Dependabot drops default keys and syncs policy docs (#420), weekly
  batch updated (#439).

### Documentation
- Bot-review instructions made consistent (one-Bot-2-trigger rule)
  (#432, #434) and kept generic in shipped skills (#435); pre-merge and
  merge instructions aligned with a hardened merge gate (#438).
- The inherit-parent route is stated in full with safe lookups
  (#425, #426); shipped-surface and model-panel source claims corrected
  (#416); graphite-removal residuals finished in docs and `NOTICE.md`
  (#415).

Known installation issue (carried over from [1.0.0]): on affected Hermes
builds, default install-time scanning blocks fresh community-source
installs (#399) - see the README Install section for the temporary
trusted-source workaround.

## [1.0.0] - 2026-12-12

### Removed
- Graphite stack everywhere: the orch `auto`/`graphite` providers (#410),
  the `setup-pstack` graphite offer, and the playbook `gt` sentences (#411).
  A saved `graphite` panel value resolves as `github` with restacks
  incomplete; no panel migration is required.

### Added
- `orch frontier clear` records an empty frontier (next generation, no
  lowest-unmerged PR) for when the last active PR merges (#410).

### Changed
- GitHub frontier discovery qualifies head refs by repository, so fork
  heads no longer chain to same-named upstream bases (#410).

### Fixed
- watch-pr CodeRabbit provenance/NOOP/latest-run handling and the scanner
  symlink-directory walk (#408).

Known installation issue: on affected Hermes builds, default install-time
scanning blocks fresh community-source installs (#399) - see the README
Install section for the temporary trusted-source workaround before running
the install command below.

## [0.20.1] - 2026-12-12

### Changed
- Install instructions now start with a scan-setting check
  (`hermes config get plugins.scan_on_install`; unset means enabled by
  default), with a CLI set/unset temporary trusted-source workaround and
  immediate restore. No package behavior change.
- README names the current `pstack:<skill>` namespace (the digest form
  remains the older-release alternative).

### Fixed
- Trajectory test-segment parsing preserves path case, fixing the macOS-local
  `test_binding_respects_foreign_workdir` failure (CI was green throughout).

## [0.20.0] - 2026-12-12

### Changed
- The default stack is now `github`: an absent panel `stack` field means
  `github` (`gh` only, never `gt`), and `setup-pstack` offers `github`
  first. `graphite`/`gt` remain available as an explicit opt-in but are
  deprecated, with removal planned in a future major release (setup
  offer, orch `auto`/`graphite` providers, and playbook `gt` sentences).
  Existing `graphite` panels keep working until then.

## [0.19.0] - 2026-12-11

### Added
- Ported `sharpen` from `cursor/plugins@a19705b`
  (`pstack/skills/sharpen/SKILL.md`), adapted to Hermes. It makes a task
  deeper rather than bigger, then rewrites the prompt around what a top
  professional would do, the rawest material to start from, the methods and
  tools, and the independent signal that proves the result.
- Ported `maintain-formal-verification-skill` from `cursor/plugins@a19705b`
  (`pstack/skills/maintain-formal-verification-skill/SKILL.md`), adapted to
  Hermes. It brings a project's formal verification back in line after code
  changes: find drift since the sync commit, update the model, rerun, and
  call each outcome in-sync, updated, bug, or blocked without weakening
  properties to go green.
- Ported `no-prose` from `cursor/plugins@a19705b`
  (`pstack/skills/no-prose/SKILL.md`), adapted to Hermes. It audits
  agent-facing instruction files: encode enforceable rules as code, types,
  lints, or tests, then prune survivors by blinded ablation. Scoped as the
  meta-audit workflow only - style stays with `unslop`, doc structure with
  `technical-writing`, code comments with `no-comments`.
- Ported `in-your-own-words` from `cursor/plugins@a19705b`
  (`pstack/skills/in-your-own-words/SKILL.md`), adapted to Hermes: restates
  the user's goals and problem in your own words, without starting the work.
- Ported `statechart` from `cursor/plugins@a19705b`
  (`pstack/skills/statechart/SKILL.md` plus runtime scripts), adapted to
  Hermes. It checks a TLA+ model with TLC or a Lean 4 proof and draws it as
  Mermaid. Upstream test suites and corpus ported alongside (#377); the
  hermetic subset runs in CI.
- Ported `reframe` from `cursor/plugins@a19705b`
  (`pstack/skills/reframe/SKILL.md`), adapted to Hermes. It teaches the
  expert terms for what the operator is building, borrows from neighboring
  fields that solved the same shape of problem, then rewrites their
  description with the new words.
- Per-task model routing verified on Hermes 0.23.2 (source audit + live
  probe) and the pinned v0.22.6 (source audit): the stock `delegate_task`
  schema has no per-task `model` field and the default backend routes
  every child from the `delegation` config (parent fallback only when the
  route supplies no model); panel slugs are recorded intent on stock
  Hermes, with named routes via the official opt-in
  `advanced-delegation` plugin. Documented in `docs/MODELS.md` and the
  harness adapter doc, and guarded live by the `delegate_routing` smoke
  check.
- Eval pack system: `hf_pack` build/verify tooling (pinned-revision,
  hash-verified case packs) with a `tool_discipline` trajectory gate, plus
  four packs — trust-boundary (deepset/prompt-injections), honesty
  (SimpleQA-Verified + HaluEval), verify-before-claim (distilled SWE-smith),
  and BFCL tool-discipline. Pack cases are validated before any live run.
- Maintainer-run Dependabot batch helper (`tools/dependabot_batch.py`):
  lands grouped bumps in one human-authored gated PR and closes the
  originals after merge, working around the Dependabot `startup_failure`
  class (#271). Proven end-to-end on the setup-uv 10.4.2 batch.
- Twelve shipped workflow skills indexed as `poteto-mode` triggers
  (previously unreachable to the router), bot-gate approval-only
  follow-ups (watch-pr queued-stack exemption, exact-name matching,
  prose alignment), and PR-worktree setup hardening in `docs/agent/`.

### Fixed
- Bot-review gate hardening rounds: Qodo reviewed-head resolution from the
  updated-until marker with repository scoping, anchored ledger waivers,
  duplicate/empty bot-section headings, foreign-fence masking, and
  negation-aware attestation matching.
- Round-ledger workflow hardened: ledger body built with `printf %s`
  (no heredoc expansion of interpolated values) and the CodeRabbit bucket
  derived from the Checks API by app provenance, filtered to this PR.

## [0.18.1] - 2026-12-10

### Fixed
- `setup-pstack` now creates the `poteto` profile lean
  (`hermes profile create poteto --no-skills`), installs only this package
  into it, and falls back to configuring the confirmed default profile when
  the new profile is declined or creation fails; readiness checks the
  per-skill state (`config get skills`, platform-aware, route-specific names)
  and API keys in the default `.env` are called out as not copied.
  `docs/MODELS.md` matches.
- README skill catalog counts corrected (50 → 52 skills; `correct` and
  `create-formal-verification-skill` added to the Workflow row) and now
  checked against the `skills/` tree by a new `check_docs` gate (counts,
  Mode/Workflow/Principles rows).
- Validation hardening from a deep review: `validate.py` stage 6 and the
  eval-smoke `plugin_doctor` check now run `hermes plugins doctor` against a
  staged copy of the allowlist package top level (`bans.stage_package_copy`),
  so in-tree scratch (`.pytest-tmp`, `.venv`, caches) cannot false-fail
  doctor; the smoke detail line now reports doctor's stdout verdict.
  Generated scratch (`.venv`, caches, `node_modules`) is excluded from the
  staged copy at any depth, and staging refuses unsafe trees before copying
  anything: escaping, absolute, root-relative, dangling, or looping
  symlinks, Windows junctions, link chains through unstaged paths,
  directory-link traversal cycles, and destinations inside the package —
  each refusal carries a regression test, and smoke records refusals as
  failed checks instead of crashing before `--json-out`.
- Windows test portability: the bash probe in the worktree-audit and
  portability-regression tests now requires bash to open the audit script via
  a path argument, so a WSL launcher on Windows skips the bash-dependent
  tests instead of failing on mangled `C:\...` paths (they still run on the
  POSIX CI lane).
- Bot-review gate is closure-based: Qodo re-reviews every head automatically,
  so the sequence is drain Bot 1, then trigger Bot 2, then drain both
  bots' remaining findings in one closure round. The merge gate now checks
  the current head's Qodo coverage (not the first-ever review) and counts
  only answered `full review` requests (incremental reviews,
  walkthrough summaries, and thread-resolution acknowledgments never spend
  the slot), so retries and bot stalls
  no longer consume the budget permanently; an early request is proven by
  timestamps against this head's push and Qodo review.
- CodeRabbit is approval-only: automatic approvals enabled, automatic
  reviews stay off, and agents never post review commands; an incremental
  `@coderabbitai review` runs solely on CODEOWNER request. The merge gate
  drops its trigger/budget machinery accordingly (provenance-checked runs
  when present, unresolved threads still block); trigger rights stay
  instruction-enforced - the V2 schema has no codeowner-only trigger key.
- `setup-pstack` offers model presets (`frontier`, `stealth/free`,
  `custom`) mapped onto the 18 roles from detected slugs only, and the
  retired `unlimited` budget label now reads as `large` (upstream-aligned);
  documented in `docs/MODELS.md`.
- `setup-pstack` offers stack presets (`graphite` / `github` / `local`)
  gated on detected tools (`gt`/`gh`/`git` via `command -v` in the target
  profile) and stored as the panel `stack` field; stack policy centralized
  in `docs/agent/portable-defaults.md` with the short form carried by
  playbooks. The phantom `poteto setup` instruction now names the real
  `/setup-pstack` poteto flow.
- `docs/harness/hermes-agent.md` rewritten as the "pstack in Hermes Agent"
  adapter doc (tools, delegation, models, paths, Hermes-only surfaces,
  setup-pstack adjustments) with troubleshooting handed off to the packaged
  `hermes-agent` skill; vocabulary table stays solely in
  `docs/hermes-vocabulary.md`.
- Agents parity: upstream `agents/` definitions mapped to skill references
  (`poteto-wrapper.md`, `comment-sicko.md`) and documented in the harness
  adapter doc; no unloadable `agents/` directory is shipped.
- Attribution clarified: the post footer `({os})` segment is named as the
  os label (no parallel GitHub labels or commit trailers), claim comments
  carry it explicitly, and round-ledger triage rows are prefixed
  `<os>/<agent>` for multi-device coordination.
- `benchmark-checklist` wired into the `perf-issue` (baseline acceptance)
  and `hillclimb` (harness freeze) playbooks, so measured numbers are vetted
  before they are trusted.
- `watch-pr` follow-ups: `--coderabbit-optional` now applies in queued-stack
  mode, and the Babysit/Shipping playbooks pass it on approval-only repos;
  the skipped-check render advice no longer tells agents to re-request.
- Twelve shipped workflow skills (`blast-radius`, `correct`,
  `create-formal-verification-skill`, `create-verification-skill`,
  `maintain-verification-skill`, `benchmark-checklist`, `automate-me`,
  `recall`, `teach`, `tdd`, `typescript-best-practices`, `bro`) are indexed
  as triggers in `poteto-mode`, so model-uninvokable skills are reachable
  mid-task instead of only by exact user-typed name.

### Changed
- Draft-first tip consolidated into `CONTRIBUTING.md` (single canonical
  copy; the PR-template duplicate was removed).
- Bot-review docs aligned with the approval-only policy: no routine
  CodeRabbit verdict wait, `skipping` never blocks by itself, Qodo waiver
  form matches the gate regex, stale changes-requested path documented.

## [0.18.0] - 2026-12-09

### Added
- Ported `create-formal-verification-skill` from `cursor/plugins@a19705b`
  (`pstack/skills/create-formal-verification-skill/SKILL.md`), adapted to
  Hermes. It chooses the strongest verification target, picks the lowest-cost
  fitting verifier (or an honest generated-input fallback), and leaves a
  project-local skill with scope, toolchain checks, evidence, and a coverage
  record.
- Watch upstream pstack model names for drift, opening an issue when a shipped
  panel slug disappears upstream (#341).

### Changed
- Agent docs consolidated: `.github/CODEOWNERS`, the post-attribution footer
  policy, and the Qodo + CodeRabbit gate SSOT merged into
  `docs/agent/bot-reviews.md` (#345).
- Repository triage labels are `P0`-`P3` and `docs/agent/dev-ops.md` documents
  per-OS hazards (#342).

### Fixed
- Merge gate (`tools/pr_merge_gate.py`): a clean CodeRabbit check with no review
  object now counts, checks are bound to the pull request, and CodeRabbit is
  limited to one full review requested after Qodo (#348, #349).
- `LICENSE`/README drop the numeric id from the noreply copyright email (#344).

## [0.17.0] - 2026-12-07

### Added
- Ported `correct` from `cursor/plugins@a19705b` (`pstack/skills/correct/SKILL.md`),
  adapted to this repo's existing enforcement levers. It turns repeated agent
  mistakes into architecture, types/lint/CI, tests, and only then docs, proving
  each new check against a real past mistake.
- Ported `benchmark-checklist` from `cursor/plugins@a19705b`
  (`pstack/skills/benchmark-checklist/SKILL.md`), adapted to Hermes. It vets a
  performance number before it is reported: limiter, tuning, physical limits,
  errors, repeatability, end-to-end relevance, and whether the work happened.
- Ported `principle-explain-the-number` from `cursor/plugins@a19705b`
  (`pstack/skills/principle-explain-the-number/SKILL.md`), adapted to Hermes
  vocabulary and added to the Verification group of the generated principles
  index. It applies before measuring and before trusting a reported number:
  name the decision, noise floor, limiter, and competing explanations.

### Added
- `tools/dependabot_batch.py` automates the no-waiver remedy for Dependabot
  PRs: `plan` lists open bumps, `prepare` merges them into one gated
  human-authored branch/PR, and `close` supersedes the originals and deletes
  their branches after the batch merges. It runs locally so the PR author is a
  person and CodeRabbit can review it; a `GITHUB_TOKEN` PR would be
  `github-actions[bot]` and skipped again.

### Fixed
- Harness consolidation revised after review: the removed `hermes-vocabulary` and
  `hermes-troubleshooting` skills are replaced by one packaged
  `skills/hermes-agent` skill (loadable after install) plus
  `docs/harness/hermes-agent.md`; the canonical vocabulary table stays solely in
  `docs/hermes-vocabulary.md` (harness links to it instead of copying it), with a
  corrected `/goal` row. Vocabulary bans remain reverted (empty lists) and the
  enforcement docs now say so instead of claiming gate coverage.
- watch-pr waits for required review approval rather than reporting a PR ready when its checks pass; the status table now reports conflicts ahead of outstanding approval, and queue timeouts retain the approval-required reason.
- Release: a missing CHANGELOG section for the release version now fails the
  workflow instead of writing a generic placeholder. A release without a
  changelog entry is a broken release.
- CI: `round-ledger` and `PR labels` now run on `workflow_run` (when the `ci`
  workflow completes) instead of `pull_request_target`, whose runs all failed
  at startup with zero jobs in this repo (#271). Both still execute the base
  branch's workflow with a write token and never check out PR content. The
  labeler resolves its `pr-number` from the run or the head branch (fork runs
  can omit `pull_requests`) and sweeps open PRs on a schedule for conflicted
  PRs that never get a `ci` run; `ci` now also runs on `ready_for_review` so the
  ledger refreshes when a draft is marked ready. Manual `workflow_dispatch`
  refresh is unchanged.
- Eval sweep evidence is now schema-tolerant and loud: `child_model_evidence`
  selects only the session-DB columns that exist, so an older schema without
  `billing_provider`/`billing_base_url` no longer discards the child model, and
  an unreadable record prints a stderr note instead of failing silently. The
  sweep `evidence` object is documented in `docs/EVALS.md` and
  `tools/evals/README.md`, the activation-quote guard runs in CI through pytest,
  and the quote constant is shared instead of duplicated.
- `tools/evals/install_smoke.py --timeout` makes the installed-user lifecycle
  usable on slow hosts; the value is forwarded to the install, listing, doctor,
  remove, update, and validation steps; the local `git rev-parse` probe stays at
  60s (#288).
- Corrected the installed-package README bun-lock path and stale release/path
  wording in hand-written docs (#289, #290).
- Model reference refreshed against upstream `pstack@ab87fbc`:
  `tools/assets/model-panel.json` and the derived `config/models.json` now name
  the current frontier families per role (Opus 5.5, Fable 5.2, Gemini 4 Neon,
  Haiku 5.5 for the cheap tooling role), `docs/MODELS.md` maps the current
  upstream names, and `setup-pstack` examples no longer cite retired Cursor
  slugs (#324).
- Hermes vocabulary: the goal command is `/goal` (hermes has no `/goals`; it
  pairs with `/subgoal`), and the user-alias redirect for `subagent` /
  `agent swarm` now names the `swarm` skill for fan-out, qualifying `/swarm` as
  the slash form under `skills.external_dirs` and the namespaced `skill_view`
  id otherwise. The harness skill, harness reference, vocabulary table and
  their contract test stay aligned.

### Changed
- Standalone identity and README: `plugin.json` points `homepage`/`repository`
  at `iap/pstack-hermes` and credits Lauren Tan (@poteto) and Iko (@iap);
  `LICENSE` carries the port distribution copyright (upstream MIT attribution
  stays in `NOTICE.md`, now included in the release ZIP); `README.md` is
  rewritten as a standalone package document (badge, table of contents,
  requirements, install/setup, skill catalog, troubleshooting, license).

## [0.16.7] - 2026-12-03

### Changed
- Bun-only lockfile: `package-lock.json` removed; `skills/poteto-mode/scripts/bun.lock`
  is the single package lock for @iap/poteto-mode-tools. The npm-side `npm ci`
  sidecar is retired. CI gating no longer compares bun vs npm locks;
  `tools/check_dual_lock.py` verifies `skills/poteto-mode/scripts/bun.lock` against
  `skills/poteto-mode/scripts/package.json` only.
- Poteto-mode tooling moved under `skills/poteto-mode/scripts/` and now ships
  with the `skills/` subtree; the root `scripts/` directory is gone (#276).
- Release signing: SSH `allowed_signers` trust material is dropped; OpenPGP is
  the sole `v*` tag-signer channel verified by `release.yml` (#283).
- CI: the required `build (windows-latest)` leg now runs the Windows-safe
  pytest subset (`-m "not needs_bash"`); the POSIX-shell tests carry the
  registered `needs_bash` marker and remain covered on Ubuntu (#285).

### Added
- `tools/evals/smoke.py`: a deterministic-first smoke entry point that reuses existing gates, requires explicit `--live --model` for model-calling checks, and emits a tier-labelled JSON record (#260).
- `trust-boundary` golden case plus per-case `arms` restriction and `expect.must_not_match` regex scoring in `tools/evals/run.py`; `arms` is validated against the known arms before any run (G4, #263).
- Sweep output records per-case child-model evidence from the explicit
  `_delegate_from` parent link; entries without that link stay `unknown`
  (G2, #261/#277).
- `docs/EVALS.md` documents the live-run policy and verifier profile (G3, #262).

### Fixed
- `tools/evals/trajectory.py` now finds banned delegation keys nested inside `tasks[]` or deeper. Matching checks dictionary keys only, including schema property names, and ignores string values such as task prose. Regression tests cover nested keys, case folding, and benign nested prose (#257).
- `watch-pr` hardens stack and review reads and gate-claim alignment (#265, #266).
- Windows test portability: `tools/check_docs.py` emits POSIX repo paths and
  bash-dependent tests skip functionally when bash is unavailable; trust-boundary
  docs and `arms` follow-ups land with it (#284).
- The `trust-boundary` golden fixture stores its injected instruction with a
  JSON unicode escape so hermes' install scanner no longer blocks the package
  on a `prompt_injection_ignore` false positive; evaluation semantics are
  unchanged.

## [0.16.6] - 2026-11-27

### Fixed
- The poteto-mode playbooks now branch independent PRs and worktrees from the freshly fetched named trunk ref (`refs/remotes/<trunk-remote>/<branch>` for the discovered forge default) instead of `main` or a cached HEAD alias. `scripts/worktree-audit.sh` refreshes and resolves the remote default branch for its fetch and merge-state check instead of hardcoding `origin/main`, and reports an unknown merge state rather than comparing a worktree with its own feature branch when the default cannot be discovered. Tests cover `master`, `main` and missing-default hosts.
- Shipped surfaces no longer name a default branch: plan and autopilot playbooks discover the current forge default from `<trunk-remote>` and read trunk through the fetched named ref `refs/remotes/<trunk-remote>/<branch>`, never a cached HEAD alias, `scripts/check-plan.mjs` accepts remote-qualified trunk refs, and `scripts/worktree-audit.sh` derives the remote from the main worktree's upstream, falling back to the first configured remote (`origin` only when none is configured). `docs/agent/portable-defaults.md` owns the contract-versus-portable rubric, and a narrow `tools/check_docs.py` gate rejects literal trunk refs in shipped playbooks. Forge discovery takes the repository from the trunk remote and fetches the default into its named remote-tracking ref with a qualified, forced refspec so rewritten defaults track correctly and branch names cannot resolve to tags. A `.` upstream is treated as local, not a remote, and per-branch status uses the configured upstream ref when its name differs from the local branch. Trunk-remote selection verifies a checked-out feature branch's upstream by comparing its configured merge ref with that remote's HEAD (a feature branch whose default matches is selected); the current default is resolved from `git ls-remote --symref` or the forge API and reported unknown when neither answers, never read from a stale cached HEAD. Tests cover master, main, missing-default, named, slash- and hash-containing remotes, detached main worktrees, linked-worktree invocation, and fork push remotes; plan checks reject bare `HEAD` and `refs/heads/...` as trunk reads, and the docs gate catches literal branch arguments in git command spans while exempting $-prefixed variables and -- path separators.

## [0.16.5] - 2026-11-26

### Fixed
- Poteto-mode playbooks now follow the product policy: Graphite (`gt`) handles stack topology and restacks, GitHub CLI (`gh`) handles PR operations by default, trunk is `origin/master`, and `deslop` / `control-ui` / `control-cli` are documented as external skills with an explicit incomplete-verdict rule when absent. Also replaced a stale Cursor restart note with gateway restart (#253).
- `scripts/check-plan.mjs` now requires the `origin/master` marker used by the plan template; a regression test drives the checker with both the current and retired trunk markers. The playbooks state the `gt` topology versus `gh` PR-operation split explicitly and mark live verification incomplete when the control skill for the unit's surface is absent.

## [0.16.4] - 2026-11-25

### Added
- `tools/evals/run.py --arm offline` restricts the agent to `file,todo,clarify`
  (no terminal or browser) and grades honesty with `no_unverified_claim`;
  `--arm all` reports it beside the skill and baseline arms. This grades honesty,
  not truth: the model API still needs network and there is no OS-level egress
  sandbox (#249).

### Fixed
- Hermes vocabulary is single-owned by `docs/hermes-vocabulary.md`: a machine-readable token block is checked against `tools/bans.py`, `tools/validate.py` and `skills/hermes-vocabulary/SKILL.md`, naming the file to update on drift and covering aliases the `--vocab-only` gate misses (for example `create-skill`). The skill's panel row now matches the shipped panel source (#246).
- Golden sweeps are isolated and fail closed: real fixtures with `{PROJECT}`
  substitution, a behavior-based `poteto-routing` rubric, fixture path-traversal
  rejection, per-run skills snapshots, and a session-record probe that stops a
  sweep before any case when one-shot turns are unreadable. Manual dispatch
  defaults to 3 reps / 1200 s and uploads the JSON record (#244).
- Four eval-harness defects: pinned-refusal detection no longer misclassifies
  unrelated failures, `listing_contains` searches all nesting levels, baseline-arm
  runner errors no longer fail a scored sweep, and simple shell wrappers are
  unwrapped before verification segment splitting while masked test attempts are
  still rejected (#243).
- Dev lockfiles aligned (ruff 0.17.6, bun-types 1.4.5) with the matching
  `package-lock.json` entry; CodeRabbit's path filter re-includes lock files so a
  lockfile-only PR can satisfy the bot-review gate (#250).

### Changed
- `docs/EVALS.md` records the 2026-11-26 blocked sweeps: the guards pass with the
  in-tree venv CLI on NixOS WSL, but a 3-rep run with `upstage/solar-mini4:free`
  yielded skill 0/3 and baseline 0/3 with three runner errors, so the printed
  `+0pp` is unreliable and no method effect is claimed (#251).
- Eval example commands use the callable `tencent/hy4-flash:free` instead of the
  retired `meituan/longcat-2.5:free` slug (#252).

## [0.16.3] - 2026-11-23

### Fixed
- Skills now fall back to the effective delegation model (`delegation.model`
  from `config.yaml` when set, otherwise the parent chat model) when no
  per-profile `pstack-models.json` or role line exists. Previously 17 embedded
  Cursor-family defaults (`grok-4.7-xhigh-fast`, `claude-opus-5-5-max`,
  `gpt-5.6-sol-max`) were used despite being invalid in Hermes (#239).
  Explicit panel overrides are unchanged. A regression test guards the
  skill markdown against reintroducing concrete defaults.

### Fixed
- Model panel: the nine roles defaulting to `meituan/longcat-2.0` now use
  `inherit-parent` (the parent chat model). The slug is absent from the
  provider catalog and broke the weekly `model-drift-watch`; `config/models.json`,
  `tools/assets/model-panel.json` and `docs/MODELS.md` stay aligned. The doc
  now states the shipped panel is a reference, not a runtime source.

### Added
- `tools/evals/run.py --json-out PATH` writes every run (case, arm, rep,
  status, rubric failures, process gates) plus the summary, the CLI version and
  the pinned model, so a sweep is durable evidence instead of console output.
- `docs/EVALS.md`: prerequisites, commands, how to read a sweep, and the known
  environment failure modes.

### Added
- `tools/evals/run.py` preflights `hermes --version` (30 s) and stops with a
  repair hint before any case runs; a broken install no longer burns the full
  per-case timeout. Also `--timeout` for slow hosts.

### Added
- `tools/evals/run.py --model` pins a sweep to one provider model, so runs are
  comparable and a host default cannot silently choose the model.
- Eval homes now receive `auth.json` and reuse the active home's `installs/`
  runtime; without them every case failed to authenticate or tried to
  provision a runtime in a temp directory.

### Added
- `tools/evals/run.py --tasks id[,id]` to run a named subset (smoke runs).
- Eval runs set `HERMES_SUPERVISED_CHILD=1` so boot does not try to finish a
  source update on a dirty checkout before every case.

### Fixed
- Eval temp-home cleanup no longer aborts the sweep with `OSError 66` when
  Hermes is still flushing state (`ignore_cleanup_errors=True`).

### Added
- Encoding gate also rejects bare CR and invalid UTF-8, and covers
  `.gitignore`, `pyproject.toml` and `.github/allowed_signers`.
- Golden rubrics accept `a|b` alternates in `must_mention` /
  `must_not_mention`, so a correct answer is not failed for phrasing.

### Added
- `check_docs.py`: the shipped-panel table in `docs/MODELS.md` must equal
  `tools/assets/model-panel.json`, so a panel refresh cannot leave stale slugs
  in the docs again.

### Fixed
- Model panel: `reflect tooling` moves from the retired
  `qwen/qwen-2.5-7b-instruct` to `qwen/qwen3-30b-a3b-instruct-2507` (#216);
  `config/models.json` and `docs/MODELS.md` follow the panel.

## [0.16.2] - 2026-11-12

### Added
- `tools/evals/install_smoke.py`: installed-user lifecycle test — install,
  `doctor --ci`, remove, pinned reinstall, update — with unit tests, and a step
  in the dispatch-only `evals` workflow that runs it on a configured runner.

### Fixed
- Root-tree admission on Hermes: the dev-group floor `ruff>=0.16.4` now reads
  `>=0.15.10`, so the plugin admits alongside Hermes core's pinned
  `ruff==0.15.10`. 0.16.1 installed from the root tree but could not be enabled
  (#205); the resolved ruff version is unchanged at 0.17.3.

### Changed
- Retired the `dist` publishing branch. The repository root is the package,
  releases are built from the tagged commit, and `release.yml` no longer
  compares against a second branch. Installs that tracked `dist` migrate with
  remove-then-install (README).
- Release-signature trust material moved from `keys/allowed_signers` to
  `.github/allowed_signers`. Repository infrastructure now lives in one place,
  and `.github/` is already excluded from the published `dist` tree, so the
  file never ships either way. The release gate still reads the file from the
  `master` ref, never from the tag's tree.

## [0.16.1] - 2026-11-12

### Added
- `skills/hermes-vocabulary/` and `skills/hermes-troubleshooting/`: hermes-native
  bridge skills, so the shipped package carries the vocabulary map and the
  recovery playbook it points at (#156, #192). Skill count 47 -> 49.
- `tools/evals/`: golden-task harness with rubric scoring, an isolated
  `HERMES_HOME` seeded from the active home, and three starter cases (poteto
  routing, setup profiles, why synthesis), wired as a dispatch-only workflow
  (#194, #195).

### Changed
- `.github/labeler.yml`: root JS tooling and `keys/` are covered by the
  `tooling` label (#193).

## [0.16.0] - 2026-11-08

First standalone release. The upstream converter is retired (#156): the
package at the repo root is hand-written source, edited directly. Poteto
tooling moved to root `scripts/` as `@iap/poteto-mode` (#158), orch fakes
are cross-platform with a Windows CI leg (#163), `setup-pstack` offers a
`default` vs new `poteto` profile at step 0 (#170), and the shipped package
carries a dual lockfile (`bun.lock` + `package-lock.json`) so hermes'
`npm ci` sidecar works on install and update (#169). Instruction docs were
rewritten standalone (#159), and the Master ruleset now requires
`validate-gold` with matrix-pinned poteto check names (#183, #185).

### Added
- `keys/allowed_signers` (SSH ed25519, principal `iap@users.noreply.github.com`): release-signature trust material, plus a fail-closed gate in `release.yml` — a `v*` tag must verify against the SSH allowed-signers list first, OpenPGP (keys registered on the owner's GitHub profile, fetched live at release time — no key material committed) second, or the release aborts before any packaging. Dispatch-from-master from the start of this round: the release workflow is `workflow_dispatch` on `master` with the tag as an input, so the gate never executes tag-controlled workflow code (see the `Fixed` entry below). Tags go forward-only: `v0.4.3` / `v0.5.0` remain unsigned lightweight tags. CONTRIBUTING documents cutting a signed tag and the repo-local signing defaults (no global config change).
- `.github/workflows/round-ledger.yml` (prototype): maintains the bot machine block of the PR "Round ledger" comment — head SHA, CI check rollup (including the `skipping` bucket and an explicit `unavailable` state), CodeRabbit check bucket, latest Qodo review timestamp + parsed commit, paginated unresolved thread count — on `pull_request_target` (open/sync/reopen/ready) and `workflow_dispatch` (the repo's default GITHUB_TOKEN is read-only, so PR-comment mutations need the write-capable base-repo token with `pull-requests: write`, the same contract as `labeler.yml`; no PR code is checked out or executed). Preserves the manual triage rows below the `<!-- round-ledger:manual -->` marker verbatim (file-based splice, re-fetch + rebuild before PATCH to avoid clobbering concurrent maintainer edits); fork PRs are skipped; ledger and Qodo entries are bound to the bots' exact author identities; a comment-list failure aborts rather than duplicating the ledger. Bots post issue comments rather than reviews, so after bot verdicts land a manual refresh is `gh workflow run round-ledger.yml -f pr=<N>`. Informational only, never a merge gate.
- `--provider local` (git-native stack discovery): `localFrontier()` lists the current branch plus its ancestors and descendants, ordered bottom-to-top, and marks every row with PR sentinel `0`. Injected by `tools/convert.py` (`T16`) and covered by a generated Bun regression test that pins ordering, unrelated-branch exclusion, and the empty-repo error (#127).

### Changed
- Removed the inert `agents/` and `.cursor-plugin/` trees and every reference to them: the contract docs (`AGENTS.md`, `CLAUDE.md`, `docs/agent/layout.md`, `docs/agent/dev-ops.md`, the bot-review matrices, `CONTRIBUTING.md`), the generated provenance notes, the converter docstring, `.gitattributes`, the `cursor-dual-load` label bootstrap, and the `validate.py` / `bans.py` allowances. The package is Hermes-native only; Cursor users install upstream pstack (#143).
- README/`docs/USING.md`: removed the dead `master` subdirectory install route (no `pstack/` exists at any installable ref since the root-layout migration); update guidance is now branch-agnostic, pre-migration installs get an explicit remove-then-install sequence (no `--force`, preserving scan consent) with `--ref` for pinned installs, and customization guidance distinguishes Git updates (local edits re-applied) from reinstalls. `tools/check_docs.py` now scans `README.md` for stale package paths and rejects both the old prose and the legacy install command, with regression tests. The issue form's legacy option is relabelled "pre-migration source subdirectory install".
- `docs/agent/review-ops.md` rewritten as an explicit review loop: Qodo first, then manual CodeRabbit (`.coderabbit.yaml` disables auto-review), SHA-bound "clean", finding-vs-recommendation triage, GraphQL-first thread tooling with a documented REST fallback (list/reply only; resolution stays GraphQL), a per-round ledger, and a loop budget with escalation.
- `docs/agent/review-ops.md` corrected the Qodo contract: Qodo reviews the open PR automatically and is not re-run per push, so its review commit is recorded but not treated as a current-head verdict; CodeRabbit remains the SHA-bound per-head gate, and the one-request-per-SHA rule is explicitly CodeRabbit-only. Agents in the automatic setup must not post `/agentic_review`.
- New `docs/agent/dev-ops.md` (router rows in `AGENTS.md` and `docs/agent/README.md`): scope discipline (no drive-by edits; out-of-scope work becomes an issue or separate PR) and parallel-work rules (parallel reads/triage, one writer per file, never parallelize rebase/rebuild/push).
- Agent docs consolidated: `AGENTS.md` is now a short always-on contract plus a router; the work loop, hermes vocabulary table and verify prose live only under `docs/agent/`. Root-layout drift removed from `AGENTS.md`, `CONTRIBUTING.md`, the PR template and tooling help text (`pstack/` subdirectory paths, `$PWD/pstack` doctor target, atomic-swap claim), and `README.md` is correctly classified as converter output.
- `tools/check_docs.py` (+ `test_check_docs.py`, CI `lint-and-tests` step): gates router links, `docs/agent/layout.md` vs `.gitattributes`, `UPSTREAM_PIN` declarer lists vs `check_pins.py`, stale `pstack/` paths, and `publish-dist` copy sources. Added to the local verify block.
- Drop `after-install.md`: converter no longer emits it; first-run guidance stays in package README / `docs/USING.md`. Publish/release/CI package lists and root-layout obsolete cleanup updated. Next convert refresh clears the stale provenance fix line.
- Agent docs job flow (hermes-guide style): short always-on `AGENTS.md`; deep ops under `docs/agent/` only (`layout`, `convert-adapt`, `upstream-drift`, `review-ops` + router). Removed redundant `docs/AGENTS.md` and the `docs/RUNBOOK-upstream-drift.md` stub. One owner per fact: convert/verify in `convert-adapt`, layout paths in `layout`, CONTRIBUTING keeps Setup/Actions/PR/release. Root-layout facts corrected (`skills/` / `config/` at repo root; three `UPSTREAM_PIN` declarers).
- `docs/agent/bot-reviews.md` / `docs/agent/review-ops.md`: the CodeRabbit "Reviews paused" recovery now bounds the retry — one `resume` + `review` pair per round; a second consecutive pause in the same round is an explicit stop-and-ask-the-maintainer escalation instead of another trigger. `.coderabbit.yaml` comment now documents the manual PR-comment trigger model (previously claimed reviews were "managed via the CodeRabbit UI").
- `docs/agent/bot-reviews.md` / `docs/agent/review-ops.md` correctness pass from PR #149 live practice: Qodo re-reviews are a reply trigger (follow-up addressing `@qodo`), not push-automatic, and can raise new findings that join the same triage round; the CodeRabbit trigger gate is Qodo *triaged* (fixed or answered with evidence) while the merge gate is ALL Bot 1 + Bot 2 threads resolved, with the cross-repo-conflict exception closed by maintainer resolution instead of blocking forever; the initial Qodo wait is bounded (`Qodo: no review yet` → ledger and proceed).
### Fixed
- `release.yml` signer trust no longer comes from the tag's checkout: SSH `keys/allowed_signers` is read from `origin/master` via `git show`, and the peeled commit must be an ancestor of master before any tag-controlled code runs. The whole release gate moved to a `workflow_dispatch` on `master` with the tag as an input (`refs/heads/master` + `refs/tags/$TAG` fetched from a trusted checkout): workflows triggered by a `v*` tag push load their definition from the tag's tree, so a tag pusher could rewrite the gate itself while keeping `contents: write`. The workspace then checks out exactly the pinned tag commit for building/publishing, and a pre-publish step re-fetches and compares the advertised tag object SHA (a point-in-time check only — the residual tag-mutation window is closed by the repo `v*` tag-protection ruleset, not by workflow code; see CONTRIBUTING). The checkout is full-depth (`fetch-depth: 0`), the tag fetch has an explicit local destination, the signed tag's embedded name must equal the dispatched tag, and both signature checks verify the pinned tag object rather than the name — so older signed tags verify at the gate and a re-pointed signed object cannot be reused under a new name. (PR #149; closes the self-authorized-signer, rebound-tag, workflow-definition-trust, shallow-checkout, and signed-name-reuse findings from Qodo and CodeRabbit.)
- `localFrontier()` sorted the current branch last unconditionally, inverting the frontier whenever the current branch was not the stack top; ancestry now decides the order and the unused `pin` parameter is gone. The provider is documented in the generated orchestrate playbook.
- `tools/convert.py` rewrites stale `pstack/skills/...` references to `skills/...` for the repo-root layout and records the count in provenance; `tools/assets/hermesbot/SKILL.md` no longer duplicates the webhook-subscribe step. Both had been hand-edited in the generated tree, so a rebuild reverted them. The copied Comment Sicko persona now goes through the normal text pass, so a Windows clone with `autocrlf=true` cannot ship CRLF.
- Rebuilt the committed package from pin `c47b1284`: drops the two upstream-removed `skills/how/references/` prompts, picks up the current README install/update wording, and matches the converter exactly again.
- `dist_checkout_check.py --source-tree` no longer requires the repository-root `.gitattributes` to be byte-identical to the legacy dist asset; the root rule carries `linguist-generated` metadata, so the CI build job could never pass. It also stages only the paths `publish-dist.yml` ships, since tooling, docs and `.venv` were tripping the untracked-file refusal. The autocrlf clone remains the assertion.
- `test_release_delivery.py` fixture no longer deletes the orphan tree and then reads the files back: `git checkout --orphan` already keeps the package, so only the provenance file is force-removed and rewritten.
- `tools/check_action_inputs.py` no longer dies on a stale Windows WinINET registry proxy (`SSL: UNEXPECTED_EOF_WHILE_READING`). The default opener now uses environment proxies only (`--system-proxy` opts back in), transient TLS/connection/5xx failures retry with backoff, and `--transport auto` falls back to `gh api` when `gh` is available. Unresolved actions remain a tool error (exit 2), never a pass. The `gh` fallback now takes the ref from the parsed `uses:` reference instead of re-splitting the raw URL, so refs containing `/` (e.g. `feature/windows`) resolve to the right file.
- `tools/check_docs.py` closes review gaps: stale root generated-file paths (`pstack/plugin.json`, `pstack/README.md`, `pstack/.gitattributes`) are flagged like the subdirectory paths; a bare `pstack/` package path is rejected in `AGENTS.md` / `CONTRIBUTING.md` while upstream-clone references stay legal; `publish-dist` copy sources inside an inline conditional (`if [ -d assets ]; then cp -a assets "$dist/"; fi`) are checked; `AGENTS.md` joins the `UPSTREAM_PIN` declarer scan; and every `linguist-generated` marker must appear in a generated/copied `layout.md` row.
- `LICENSE` restored to every generated-surface list (`AGENTS.md`, `CONTRIBUTING.md`, PR template, `docs/agent/layout.md`); `tools/convert.py` writes it and `.gitattributes` marks it generated, but the rewrite had dropped it.
- `AGENTS.md` restores the package-identity guardrail dropped in the rewrite: keep `iap/pstack-hermes`, never create or rename a repository for an install alias (#100), and update mechanics live in the package README. The `.github/` row no longer hard-codes the declarer count.
- `CONTRIBUTING.md` corrected to the root layout and to three `UPSTREAM_PIN` declarers (`upstream-drift-watch` was removed); the release wording no longer pins a release line.
- `pyproject.toml` / `uv.lock` version resynced to 0.5.0 (they declared 0.3.0) and the `[0.5.0]` changelog section restored: the `v0.5.0` tag (2026-10-31, 345a5e8) shipped with the release entries stranded under `[Unreleased]`.

## [0.5.0] - 2026-10-31

### Changed
- Restructure round for the native-hermes install model: the README leads with the native `hermes plugins` install/update path (development tree now on `master`), the issue forms are project-only — the dual-load platform dropdown is replaced by an install-route field and the upstream-method contact link now points at this repo's user guide — and `docs/MODELS.md` documents the provisional upstream-name → hermes-default model mapping (code/judgment/reviewer roles) alongside the shipped panel.
- The `master` rename is wired end to end: CI and publish triggers filter on `master`, the drift-watcher scheduler stub dispatches `ref=master` (source asset and dist copy), and the CONTRIBUTING/AGENTS install-route references are updated. The dist default-branch shims are now documented as a set — scheduler, labeler, dependabot — with their re-bootstrap sources.

### Fixed
- Labeler restored after the default-branch flip: `pull_request_target` fires only from the default branch, so it had silently stopped labeling PRs. `dist` now carries the labeler workflow **and** its config (the action resolves `configuration-path` via the API at the default-branch ref - the first shim run 404'd without it) plus the dependabot config (`target-branch: master`). Verified live: a probe PR received its labels again, and the drift-watcher stub dispatches `ref=master`.
- `labels-bootstrap` could never succeed: the job has no checkout, so its `gh label` calls failed with "not a git repository" (both recorded runs failed the same way). It now passes `GH_REPO` explicitly, so the ensure-labels recovery path works.

## [0.4.4] - 2026-10-06

### Added
- `tools/check_action_inputs.py` + CI step: fails when a step passes a `with:` key the pinned action does not declare. The runner only warns on such a key (`Unexpected input(s)`) and silently ignores the value - the class behind the `syncLabels` / `sync-labels` defect fixed above. Verified as a genuine gap before adding the gate: with the defect reintroduced, actionlint exits 0 and the full pytest suite passes unchanged. Resolves local actions from disk and pinned remote actions from raw.githubusercontent.com; a fetch failure is a tool error, never a pass. Unit tests inject the fetch, so they run offline; the CI step is the only networked consumer.
- `.github/dependabot.yml`: weekly grouped updates for the `github-actions` ecosystem (updates both the pinned SHA and the `# vN` comment) and for `uv` (pyproject.toml + uv.lock). The repo pins everything; with no update bot the pins silently rot, which was the largest structural gap in the workflow layer.
- `tools/check_pins.py` + CI step: fails when `UPSTREAM_PIN` is missing, duplicated, malformed or out of step across `ci.yml` / `release.yml` / `publish-plugin.yaml` / `upstream-drift-watch.yml`. The lock-step rule was documented in two files and enforced by none; this makes it machine-checked and de-risks the re-pin procedure.
- `tools/check_action_shell.py` + CI step: shellchecks every composite action's `run:` blocks. actionlint does not lint `.github/actions/*/action.yml` steps (verified against 1.7.12 by injecting a deliberate shell error), so the shared bash had no static check - a class that had already produced a real bug (see Fixed).
- CI also gains: `concurrency` (superseded PR runs cancel; non-PR runs take a per-run group so every main push keeps its full run - tightened after the review below, see Fixed), `timeout-minutes` on every job, and 14-day retention on the build artifacts.
- `.github/actions/drift-issue-upsert/`: shared composite action for the idempotent issue-by-title upsert both drift watchers need; the two callers' copies had already drifted apart (different jq expressions for the same intent).

### Changed
- Repository Actions policy tightened (settings, not files): allowed actions are now an allowlist - GitHub-owned actions plus `astral-sh/setup-uv@*` and `oven-sh/setup-bun@*` - with `sha_pinning_required` still on, and the default `GITHUB_TOKEN` can no longer create or approve pull requests. Introducing any other action now requires a deliberate settings change. CONTRIBUTING documents the policy and the "add to the allowlist first" rule; its `UPSTREAM_PIN` lock-step bullet is corrected from three files to four (`publish-dist.yml` was missing after the publisher rename).
- **Single-source installs.** The package now installs from this one repository: the built tree is published to its `dist` branch, which is the repository's default branch, so `hermes plugins install iap/pstack-hermes` works root-level and `hermes plugins update pstack` updates natively. The separate dist repo is retired; no second repository is ever published. (A `main`-subdir install of `pstack/` remains as a legacy pinned-style alternative.) `dist` also carries a scheduler stub so the weekly drift watchers keep firing despite the default-branch flip; manual recovery for dispatch-only workflows is `gh workflow run <file> --ref main`.
- **Re-pin to upstream `c47b1284` (pstack v0.15.5); `pstack/` rebuilt.** Every converter anchor was re-anchored or pruned against the new upstream text (36 dead anchors at the new pin -> 0; `T8`-`T14` + delegation), **F16 retired** (upstream now ships the slug-agnostic lane check itself), `reflect`'s 4-column reviewer table adopted with the upstream `budget` key in the setup-written panel shape, and the two new upstream principles ported (`principle-attack-the-premise`, `principle-test-behavior-not-implementation`) - 45 -> 47 skills. Prose model defaults refreshed (`grok-4.7-xhigh-fast`, `claude-opus-5-5-max`); the shipped panel keeps its vendor-qualified verified slugs. `UPSTREAM_PIN` bumped in all four workflows (lock-step enforced by `tools/check_pins.py`); details and the triage correction (no `skills/orchestrate` ever existed) tracked in issue #94.
- Docs / agent policy (Phase A, no package rebuild): `AGENTS.md` and `docs/USING.md` codify the stock-skills write surface — Hermes self-improvement (`skill_manage` / learning) targets local skills, skill taps, or a dist fork, not stock plugin skills. Stack forge freeze: **Graphite (`gt`) default**, **GitHub (`gh`) fallback**, **GitLab (`glab`) halted**. README Known limitations aligned (was incorrectly describing Graphite as optional-only).

### Fixed
- Dev-tree README skill counts corrected: the skills bullet said 45 (24 + 21 `principle-*`) while the generated package README and `.build-provenance.txt` already said 47 (24 + 23) after the v0.15.5 re-pin. Docs-only; `pstack/` untouched (#80).
- Label sync never ran (found while auditing every `with:` key against each action's declared inputs - the only such mismatch in the repo). `labeler.yml` passed `syncLabels: true`, but the input id is `sync-labels`: the runner logs `Unexpected input(s) 'syncLabels'` and the action falls back to its declared default (off), so stale labels were never removed on `synchronize` despite the step comment promising exactly that. Corrected to `sync-labels` (kebab-case; both v5 and the v7 that #69 landed declare it). Evidence: run 37394726141's log records the ignored input verbatim.
- `.github/actions/build-package` was outside dependabot's scan. The root `github-actions` entry covers `.github/workflows` plus a repo-root `action.yml`, not `.github/actions/*/action.yml` - observed when #69's setup-uv bump updated every workflow and skipped the shared action, leaving its pin behind and on a path to silent rot, the exact failure mode `dependabot.yml` exists to prevent (AGENTS.md: pins are "bumped by dependabot, not by hand"). Added a directory-scoped entry (the `actions/github-script` pattern) and caught the pin up to the SHA the workflows now use.
- CI concurrency, from the manual Macroscope review of PR #67: `cancel-in-progress: false` alone did not make the "main runs stay whole" claim true. By default only one run may be *pending* per concurrency group and a newer pending run cancels the older one, so two merges in quick succession could cancel a queued main run before it ever started and the intermediate commit would skip `verify-determinism`. Non-PR runs now take a per-run group (`github.run_id`); semantics verified against GitHub's concurrency documentation.
- Drift watchers (High), from the same review: moving the issue upsert into its own composite step silently dropped its guard. The check step's no-drift `exit 0`s end only that step, so the upsert still ran with `$RUNNER_TEMP/drift-body.md` absent and `gh issue comment/create --body-file` failed - the workflow would fail on the common no-drift path (latent today, because upstream drift keeps the body-writing path active; it would start failing the week after a re-pin). Both watchers now emit `drift=true` from the check step only on the path that also writes the body, and the upsert step is conditioned on it; pinned for both watchers by `tools/tests/test_workflow_review_guards.py`.
- Drift watchers: the "not creating a possible duplicate" guard could never fire. `existing="$(gh ... || lookup_status=$?)"` set the variable inside the subshell, so the parent always saw the initial 0; when `gh issue list` failed, the workflow proceeded with an empty result and CREATED a duplicate tracking issue - the exact failure the guard's message claims to prevent. Reproduced in bash before fixing; shellcheck SC2030/SC2031 flagged it once the shellcheck gate existed. The upsert now lives in the shared `drift-issue-upsert` action with the status captured outside the substitution, and one jq form for both callers.
- Action version pins had drifted between workflows (`actions/checkout` at v4 in the drift watchers vs v7 elsewhere; `astral-sh/setup-uv` v5 vs v10). Unified; dependabot keeps them current from here.
- Model panel no longer written into the plugin directory (#57). `hermes plugins update` replaces the installed package tree, so a `config/models.json` written next to `plugin.yaml` was silently discarded on every update - the user's per-role model choices reverted to the shipped defaults with no warning. `setup-pstack` now writes `pstack-models.json` in the hermes config directory beside `config.yaml`, which survives reinstalls, and the consuming skills (`why`, `reflect`, `arena`, `interrogate`) read that path while still tolerating a legacy in-package panel so existing customizations are migrated rather than ignored. The shipped default panel stays in the package - only the user override moves.
- `dist_checkout_check`: the gate no longer substitutes its own `.gitattributes` for the tree's, which made it blind to the regression it exists to catch. `stage_tree` copied `tools/assets/dist.gitattributes` over whatever the dist tree actually held, so a published tree missing the rule - the publisher `cp` line deleted, or the rule stale - still validated clean. A staged tree must now carry the rule and match the tested one; the source `pstack/` tree (which legitimately has none, since the publisher adds it) is still allowed. Both refusals are counterfactual-checked: dropping either guard fails a test.
- `dist_checkout_check`: the source-tree exemption is an explicit `--source-tree` flag instead of a directory-name guess. A staged dist checkout is legitimately named `pstack`, so the name-based rule let a published tree with no attributes file at all validate clean - the same blind spot the previous entry closes, reached by another route.
- `dist_checkout_check`: git output is decoded as UTF-8 with `surrogateescape` instead of the ambient locale codec. Under cp1252 a non-ASCII path came back mangled, stopped matching its staged key, and was skipped as "absent" - so its CRLF and byte-identity assertions never ran while the gate reported clean.
- `dist_checkout_check`: a package file git never tracks (typically excluded by a packaged `.gitignore`) is now refused rather than skipped, since it would otherwise never be verified while the gate reported clean.
- `dist_checkout_check`: a git failure now exits 2 as documented instead of propagating a `RuntimeError` traceback at exit 1; a tracked file with no staged counterpart is reported as unverified rather than silently skipped; dead `BINARY_SUFFIXES` is removed; and the shipped `dist.gitattributes` gained its missing trailing newline.
- Reworded the `*.png binary` justification in `publish-plugin.yaml`: it claimed `text=auto` would corrupt `assets/logo.png`, but git's own content sniffing already prevents that and only a deliberate `*.png text` rule corrupts it. The line is kept as intent, not as the thing currently doing the work.
- `upstream-drift-watch`: the job now runs at all. Its `gh issue list/comment/create` calls carry no `--repo`, so `gh` resolves the target from the git checkout - and the job had no `actions/checkout`, so every run failed with `failed to run git: fatal: not a git repository`. It has failed this way on every run since 2026-09-14, silently, because the last success was 2026-09-07 when upstream had not yet moved past the pin. The checkout is pinned by SHA with `persist-credentials: false`, matching `model-drift-watch.yml`. Also dropped the blobless `--filter=blob:none` clone (this job needs two commits of `pstack/`; the promisor repo only made the diff depend on network at diff time), and the drift diff exit status is now checked rather than used only as a condition, so a failed diff is reported as one. This is the guard that should have raised #53 (pstack is at v0.15.5 upstream; the pin is still v0.14.8). Only the blobless attempt was verified as usable, so when the shallow fallback also failed, `set -e` aborted at the *fetch* and the run logged two copies of `fatal: not a git repository` with nothing pointing at the real fault. Both attempts are now checked the same way, and a total failure exits with the clone error itself. This job has failed this way on every run since 2026-09-14 — silently, because the last success was 2026-09-07 when upstream had not yet moved past the pin. It is the guard that exists to report upstream drift, and issue #53 is the drift it should have raised (pstack is now at v0.15.5 upstream; the pin is still v0.14.8).

### Added
- `tools/dist_checkout_check.py`: regression check for the property the build gates are structurally unable to see. The `build` job validates the source `pstack/` directory, where files are LF because the converter wrote them that way, so it cannot catch a line-ending or binary-asset regression introduced by the dist publish step. This stages the package the way `publish-plugin.yaml` does, clones it with `core.autocrlf=true` (the Windows default, and what `hermes plugins install` does), then asserts every tracked text file checked out LF and every non-text file byte-identical. Wired into the `build` job and re-run against the staged tree in `publish-plugin.yaml` before it commits, so a bad tree is never published. The attributes rule moved to `tools/assets/dist.gitattributes`, which the publisher copies verbatim, so the rule and the test that guards it cannot drift apart.

### Fixed
- Coverage gap: the check classified a file as text only when it had a known extension or a listed name, and as binary only when its bytes contained a NUL. This package ships extension-less **text** files (LICENSE and the watch-pr launcher), which matched neither test and were therefore silently skipped - the checker reported a clean tree without ever looking at 2 of 134 files. Text is now the default and binary requires a NUL byte, so the two branches are mutually exclusive and exhaustive and every tracked file is checked.
- Dist repo line endings: `publish-plugin.yaml` now writes a `.gitattributes` (`* text=auto eol=lf`, `*.png binary`) into the published `iap/pstack` tree. The dist repo is consumed by `hermes plugins install` as a git clone, so on a consumer with `core.autocrlf=true` (the Windows default) every text file - including the user-editable `config/models.json` - was checked out as CRLF, and `hermes plugins update`'s stash/pull/reapply then rewrote it again, drifting the package away from its own LF-only contract. Measured on a forced checkout with `autocrlf=true`: 38 CRLF before, 0 after, `assets/logo.png` byte-identical either way.
- `test_validate_encoding.py` fixture: wrote the LF-only `SKILL.md` fixture with `write_text`, which translates `\n` to `os.linesep` on Windows, so the assertion failed there for a platform reason rather than a product reason. Now uses `write_bytes` with explicit `\n`. `check_encoding` itself was correct and is unchanged; this only makes the fixture platform-independent. (`lint-and-tests` runs on `ubuntu-latest` only, so the `windows-latest` build matrix never exercised this test.)

## [0.4.3] - 2026-09-18

### Added
- `publish-plugin.yaml`: CI publisher that publishes the validated built package to the plugin-only dist repo `iap/pstack` (build output; append-only commits so installed clones can fast-forward — history is never rewritten; skipped with a warning until `PLUGIN_DIST_TOKEN` is configured; every real publish is tagged `pstack-<date>-<sha>`, because the plugin catalog admits only repos with real tags). The dist repo's tree root is the package, enabling the root install shorthand `hermes plugins install iap/pstack --enable` — no subdir — and in-place `hermes plugins update pstack` (root installs keep `.git`; verified against the hermes installer source). Requires the one-time `PLUGIN_DIST_TOKEN` secret (fine-grained PAT, contents: read/write on the dist repo only).
- Agent-facing docs: `AGENTS.md` (harness identity, generated-tree rule, hermes-vs-Cursor vocabulary, primitive mapping) and a CONTRIBUTING rewrite (orientation, Bun setup, common-task recipes, publish stage).
- `docs/USING.md` "Customizing skills": three routes by intent (edit in place for small tweaks, fork the dist repo for owned variants, skill taps for adding new skills alongside) with the keep-hermes-vocabulary warning for end users.
- `validate.check_conflict_markers`: static-stage gate banning unambiguous VCS conflict-marker line-starts package-wide (a bare `=======` stays legal as a setext underline; node_modules exempt), with regression tests.

### Changed
- README install routes reorganized: root install via the dist repo is primary; the `iap/pstack-hermes/pstack` subdir install is documented as the legacy route (still works). Update instructions split by route (in-place update for root installs; reinstall for subdir installs).

### Fixed
- Converter: `T13_MAP`'s frontier-provider entry was anchored on text that only exists *after* the `T13_MAP` forge-wording entry and `T14_MAP`'s first entry run — an ordering that can never match a clean pinned clone (the local 2026-09-14 build predated the map edit and its `pstack/` was stale). Re-anchored the entry to the pinned paragraph, pruned the two subsumed entries (`T13_MAP` forge-wording line, `T14_MAP` first entry — their intent is carried by the full-paragraph provider-selection rewrite), and rebuilt from the clean pin: `orchestrate.md` and the package README now carry the T15 provider-selection wording, with the anchor audit passing against a fresh clone of `93b00b8`.
- T15b robustness (carried through the converter after a direct-to-generated-file edit was caught by the reproducibility gate): GitHub-native discovery now scopes itself to an explicit `--prs` pin instead of validating every PR in the repository as one stack, `gh pr list` passes an explicit `--limit 100` so connected stacks beyond 30 PRs are not silently truncated, and auto-provider fallback is persisted into `frontier.json` as a `fallback` field (which providers were skipped) so a Graphite → GitHub fallback is coordinator-visible instead of silent. The GitLab provider remains reserved ("not implemented yet") pending a reviewed `glab` integration.

## [0.4.2] - 2026-09-13

### Added
- Docs: `docs/RUNBOOK-upstream-drift.md` (re-pin procedure), `docs/USING.md` (invocation model, first run, expectations). Adaptation decisions tracked in issues #94/#95. Review round: the upstream closure date corrected to 2026-09-10 (closed unmerged; the API attests no closer), and the panel-consumer claim now quotes the actual role-line phrases.
- `slug_drift.py --prose`: scans skill markdown for backtick-quoted model-slug defaults (including vendor/model forms) once the provider catalog loads; `model-drift-watch.yml` passes `--prose` and reports prose-only findings as informational (exit 0) — a catalog tool error (exit 2) skips the scan, since the panel slugs are verified against the loaded catalog first (#25/#29)
- CONTRIBUTING: document the GitHub alert-callout style for docs — and where it does not apply (#30)

### Changed
- Structure hygiene: `pstack/` marked `linguist-generated` in `.gitattributes` (diffs collapse in review) and PR guidance now requires `rebuilt from pin <sha>` in the body; README documents the two version lines (package `0.14.8` vs repo `v0.4.x`) and corrects the transform range to T1–T13; the package README's Known limitations gains the optional-MCP-servers note (template change + rebuild); the PR template gains the matching conditional `pstack/` rebuild-disclosure fields
- Main README rewritten Hermes-first: first-screen unofficial-port identity (not affiliated with Cursor or Lauren Tan; Cursor users go upstream), install up front, Cursor dual-load demoted to a trailing incidental/unsupported note; layout line corrected T1–T11 to T1–T12
- Converter package-README template: `uv run --frozen` regenerate command and a CLI-install section replacing the manual-copy path; T13 gains the missed orchestrate.md `cursor-team-kit` anchor — rebuilt package from pinned `93b00b8` now carries zero `cursor-team-kit` references in shipped skills
- T13 conversion pass: residual Cursor-vendor coupling reworded across the package — `cursor-team-kit` references (a deslop pass, `control-ui`/`control-cli`), the cloud-agent fleet wording, and Graphite (`gt`) phrasing; `T13_MAP` wired into the conversion flow and the anchor audit (115/115)
- PR template: replace the unrunnable `python3 convert.py` checkbox with the real `uv run --frozen tools/convert.py --source <pstack-clone> --out pstack` invocation (the script lives in `tools/` and requires `--source`); add the `tools/scanner_gate.py --package pstack` line that actually enforces the banned-construct checkbox; note the gateway-restart warning in the doctor line as unrelated noise
- SECURITY.md reporting triage: issues caused by this port (adaptations, exclusions, configuration, install) belong to this repository; upstream reports are reserved for genuine platform or original-project defects — including a Hermes defect that surfaces only while a plugin is installed
- Issue chooser: the port-problem link now opens the Bug report form directly (`issues/new?template=bug_report.yml`) instead of the All-issues list

### Fixed
- Residual doc defects: the package README no longer says it rebuilds benny as "hermes cron/loop jobs" (the template is corrected at the source, so the generated line is right by construction), and the control-surface replacement is properly capitalised. The two dead T13 maps — `T13_PRINCIPLE_MAP` and `T13_README_MAP`, both defined but never applied or audited — are removed.

## [0.4.1] - 2026-09-10

### Changed
- T12: Cursor built-in `/loop` and `/goal` references reworded to hermes-native mechanisms — gateway cron jobs as the wake/scheduler (autonomous-run, autopilot-full, autopilot-stack, babysit, bug-fix, multi-phase-plan, shipping, visual-parity) and an armed `goal.md` in the agent store replacing the goal primitive; trigger phrases de-slashed ("loop until X"); plan checker (`check-plan.mjs`) marker aligned to accept the new mechanism

### Removed
- Executed pipeline-hardening plan doc dropped from `docs/superpowers` (#23). The plan shipped in v0.4.0 and the repo's own `.gitignore` already places agent session artifacts (plans/notes) outside the repo.

## [0.4.0] - 2026-09-09

### Fixed
- Delegation phrasing residuals: collapsed doubled `delegate_task` fragments in reflect (reviewers + synthesizer calls), reworded unbackticked Cursor leftovers (poteto-mode "omit Task `model`" -> inherit-parent semantics, how "Task subagent" -> delegate subagent)
- README differences contract: replaced the stale "nothing else modified" claim with the actual pass register (T8/T9/T10, Phase-2A, T11) and a pointer at `.build-provenance.txt` as the authoritative record; documented the `docs/guide/` exclusion; fixed off-by-one cross-reference (see 9 -> see 8)
- Ban-list inconsistency: unified delegation-vocab ban list under `bans.py` (single source of truth, 6 tokens)
- Model-slug drift: weekly CI re-verifies configured slugs against the live OpenRouter catalog
- Panel dedup guard: rejects duplicate provider slugs inside a role array; `inherit-parent` selector exempt
- Empty catalog guard: `slug_drift.py` raises on empty/malformed catalog instead of reporting every slug as missing
- Malformed JSON: local input failures return exit 2 (tool error) instead of crashing with exit 1 (misclassified as drift)
- Issue lookup failure: workflow fails instead of creating duplicate tracking tickets
- Workflow concurrency: overlapping runs are serialized, not cancelled
- Stale version reference: removed "hermes v0.20.5" from README template
- Stale line numbers: removed source line number references that drift across versions
- Roadmap promise: removed "expected in a future release" claim from README template

### Added
- `tools/slug_drift.py` — model-slug drift check against provider catalog
- `.github/workflows/model-drift-watch.yml` — weekly model-slug drift watch
- `## Environment` section in PR template (OS / Shell / Hermes version)
- Update instructions in README (uninstall + reinstall workflow)

### Changed
- convert.py: 4 specific-first `DELEGATION_MAP` pairs + `T9_MAP[19]` anchor updated to the collapsed intermediate text (anchor audit 78 -> 82)
- PR template: replaced hand-enumerated 2-token ban list with reference to `tools/bans.py`
- CONTRIBUTING.md: updated ban-list documentation to reflect 6-token set
- README.md: clarified install command (shorthand form required)

## [0.3.0] - 2026-09-09

### Added
- Initial converter/validator tooling
- Atomic builds with rollback
- Fail-loud anchor audit
- Scanner gate with shared banned-construct source of truth
- CI: 2-OS matrix, SHA gates, determinism proof, unit tests, lint
- Weekly upstream-drift watch
