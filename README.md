# pstack

[![standalone](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fiap%2Fpstack%2Fmaster%2Fplugin.json&query=%24.version&label=standalone&prefix=v&color=blue)](https://github.com/iap/pstack/releases)

A standalone Hermes Agent plugin that bundles the pstack agent method - go fast
by going deep first - as 62 Markdown skills: one mode skill, 37 workflow skills,
and 24 principles. This repository is the package: no converter, no upstream
checkout, and a locally owned version.

Upstream pstack was written for Cursor by Lauren Tan (MIT); this port adapts it
to Hermes primitives (`delegate_task`, `clarify`, `session_search`,
`hermes cron`). Attribution is in [NOTICE.md](NOTICE.md); the vocabulary map is
[docs/hermes-vocabulary.md](https://github.com/iap/pstack/blob/master/docs/hermes-vocabulary.md).

## Table of contents

- [Requirements](#requirements)
- [Install](#install)
- [Setup](#setup)
- [First run](#first-run)
- [Update and uninstall](#update-and-uninstall)
- [What ships](#what-ships)
- [Customizing skills](#customizing-skills)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Known limitations](#known-limitations)
- [Versioning](#versioning)
- [License](#license)

## Requirements

Hermes Agent is the only install-time requirement: the plugin is content-only
(Markdown skills plus optional scripts) and declares no minimum hermes version.
The scripts some skills instruct the agent to run need extra tools:

| Tool | Needed for | Notes |
|---|---|---|
| `hermes` | install, load, and run the skills | no version floor declared |
| `bun` | `skills/poteto-mode/scripts/` (watch-pr, orch, tests) and `skills/statechart/scripts/` | statechart needs Bun 1.1.5 or later; each script tree has its own lockfile |
| `node` | `skills/poteto-mode/scripts/check-plan.mjs`, `skills/statechart/scripts/statechart.ts` | statechart needs Node 22.18 to 22.x, or 23.6 or later |
| `deno` | optional for `skills/statechart/scripts/statechart.ts` | Deno 2.0 or later |
| `bash` | `skills/show-me-your-work/scripts/log.sh`, `skills/poteto-mode/scripts/worktree-audit.sh` | standard on macOS/Linux |
| `git` | branch, worktree and merge operations in the workflow skills | any modern git |
| `gh` | PR create/edit/view/watch/merge in the workflow skills | GitHub CLI |
| `jq` | PR state lookup in `skills/poteto-mode/scripts/worktree-audit.sh` | JSON parsing; required for the PR column |
| `rg` (ripgrep) | transcript recency scan in `skills/poteto-mode/scripts/worktree-audit.sh` | literal path matching (`rg -F`) |

Developing this repository additionally needs Python >= 3.11 and `uv`; the dev
dependencies (pytest, ruff, pyyaml, actionlint-py, shellcheck-py) are locked in
`uv.lock`. The TypeScript trees keep their own lockfiles
(`skills/poteto-mode/scripts/bun.lock`, checked against its `package.json` by
`tools/check_dual_lock.py`, and `skills/statechart/scripts/bun.lock`).

## Install

Every command in this section must target the same hermes home: confirm it
first (`hermes config path`, or `hermes -p <profile> config path` for a named
profile) and stop if you cannot confirm which profile you are changing.
For a named profile, prefix every command below with `-p <profile>`. The
released package installs with Hermes' default install scanning enabled:

```sh
hermes plugins install iap/pstack --enable --yes-deps
```

`--yes-deps` is required in non-interactive shells (scripts, SSH, agent-run
installs): this package is content-only and declares no runtime Python
dependencies, but Hermes treats the repository `pyproject.toml` dev-dependency
group as plugin dependencies and otherwise skips the dependency install and
leaves the plugin disabled ("dependency install skipped (non-interactive)").
In an interactive terminal the consent prompt can be answered instead.

Unpinned installs update with `hermes plugins update pstack`. Pinned installs
are immutable and must be reinstalled with a new SHA and `--force`:

```sh
hermes plugins install iap/pstack --ref <40-char-commit-sha> --force --enable --yes-deps
```

GitHub Releases record the package SHA for each immutable root install.

**Windows long-path installs:** if `hermes plugins enable pstack` fails with
`WinError 3` / "cannot find the path specified" during admission sync, your
`HERMES_HOME` path is likely deep enough that Hermes's staging paths exceed
the 260-char Windows path limit (the package's own longest tracked paths are
~83 chars from the package root, under `skills/statechart/scripts/test/`).
The install itself can succeed in this state while the plugin stays
disabled. Workaround (verified): before installing, confirm the target home
with `hermes config path` (or `hermes -p <profile> config path`) — if it is
long (deep profile dirs under a long username/home), install into a profile
under a short home path (e.g. `C:\huj`): `plugins install` + `plugins enable`
then succeed and `plugins doctor pstack --ci` passes. Enabling Windows
long-path support (`LongPathsEnabled`) also avoids the limit where policy
allows it and the executable performing admission sync is long-path-aware
(the registry switch alone does not help a non-aware executable).

## Setup

1. Verify the installed copy from outside any checkout:
   `hermes plugins doctor pstack --ci`. To check a local branch tree instead, run
   `hermes plugins doctor "$PWD" --ci` from that tree - it validates the checkout,
   not an installed copy. Either way it checks that the manifest parses, all 62
   skills are discovered, and registration loads.
2. Load the `setup-pstack` skill once. It writes `pstack-models.json` beside
   hermes' `config.yaml`, outside this package, so plugin updates do not discard
   it - that is the 11-role model panel the workflow skills read.
3. Optionally toggle the plugin with `hermes plugins enable pstack` /
   `hermes plugins disable pstack`.

## First run

Load `poteto-mode` and give it a real task: it classifies the work and routes to
the right playbook. You do not pick playbooks yourself.

Skills are opt-in on the portable path. Load one by its registered id:
`pstack:<skill-name>` on current Hermes (older releases use
`agent-plugin-pstack-<digest>:<skill-name>`, where digest is the first 8 hex of
the sha256 of the plugin key - normally the install directory name; the `pstack`
slug and digest both follow that key, so use the registered namespace if the
directory is renamed). For `/<name>` slash commands instead, add this package's
`skills` directory to `skills.external_dirs` in the hermes `config.yaml` -
trade-off: skills enter the prompt index with 60-char descriptions and lose the
namespace.

## Update and uninstall

Update an unpinned install:

```sh
hermes plugins update pstack
```

Uninstall:

```sh
hermes plugins remove pstack
```

Unpinned root installs update in place; pinned installs must be reinstalled with
a new SHA and `--force` (see [Install](#install)). Installs created before the
root-layout migration - the old source-subdirectory route and installs that
tracked the retired `dist` branch - cannot update in place: back up local edits,
remove the old install, then install the root package. If the old install was
pinned, add `--ref <new-package-SHA>` to the reinstall command so the pin is not
silently dropped.

Your setup outlives the plugin. `pstack-models.json` and any
`skills.external_dirs` entry live in the hermes home, not in the package:
updates keep them, and `hermes plugins remove` leaves them behind. Delete the
panel file and the `external_dirs` entry yourself for a clean removal.

Git-backed updates autostash your local edits and re-apply them. When the
re-apply conflicts, the edits stay in a git stash inside the plugin checkout:
list it with `git -C <plugin dir> stash list` and recover it before you remove
or reinstall the plugin, because removing the plugin deletes that stash.

## What ships

62 single-level skills under `skills/<name>/SKILL.md`, discovered through the
root `plugin.json` (agent-plugins-v1 manifest, 9 whitelisted fields).

| Group | Count | Skills |
|---|---|---|
| Mode | 1 | `poteto-mode` |
| Workflow | 37 | `architect`, `arena`, `automate-me`, `benchmark-checklist`, `blast-radius`, `bro`, `correct`, `create-formal-verification-skill`, `create-verification-skill`, `deslop`, `figure-it-out`, `hermes-agent`, `hermesbot`, `how`, `in-your-own-words`, `interrogate`, `ketchup`, `ketchup-video`, `maintain-formal-verification-skill`, `maintain-verification-skill`, `no-comments`, `no-prose`, `poteto-help`, `recall`, `reframe`, `reflect`, `setup-pstack`, `sharpen`, `show-me-your-work`, `statechart`, `swarm`, `tdd`, `teach`, `technical-writing`, `typescript-best-practices`, `unslop`, `why` |
| Principles - Core | 10 | `laziness-protocol`, `foundational-thinking`, `redesign-from-first-principles`, `subtract-before-you-add`, `minimize-reader-load`, `outcome-oriented-execution`, `experience-first`, `exhaust-the-design-space`, `build-the-lever`, `attack-the-premise` |
| Principles - Architecture | 6 | `model-the-domain`, `boundary-discipline`, `type-system-discipline`, `make-operations-idempotent`, `migrate-callers-then-delete-legacy-apis`, `separate-before-serializing-shared-state` |
| Principles - Verification | 5 | `explain-the-number`, `prove-it-works`, `fix-root-causes`, `sequence-verifiable-units`, `test-behavior-not-implementation` |
| Principles - Delegation | 2 | `guard-the-context-window`, `never-block-on-the-human` |
| Principles - Meta | 1 | `encode-lessons-in-structure` |

Every principle is named `principle-<name>` in `skills/` and listed in the
`poteto-mode` index. Also shipped outside the skill catalog: `config/models.json` (11-role panel),
`NOTICE.md`, and the package `LICENSE` (`hermesbot`, the control surface on the
gateway webhook that fills the excluded `make-bot-ui` slot, and `hermes-agent`,
the harness entry point, are part of the 37 workflow skills above). The adapter documentation for pstack in Hermes Agent is repository
documentation only, at `docs/harness/hermes-platform.md` (not in the release
archive).

Not shipped: upstream `automations/benny/` and `skills/make-bot-ui/`
(install-scanner verdicts - persistence / privilege escalation; `--force` cannot
override), and upstream `docs/guide/` (read it upstream). This tree is
Hermes-native only; for Cursor-side work install upstream pstack.

## Customizing skills

- **Tweak a line or two** - edit the installed `SKILL.md`, restart the gateway,
  and save a backup outside the plugin. Git-backed updates autostash and re-apply
  local edits; reinstalls replace shipped skills, so in-place edits are temporary.
- **Own several changed skills** - fork `iap/pstack`, commit, and install
  from your fork.
- **Add your own skills alongside** - a skill tap:
  `hermes skills tap add <you>/skills-repo`, then
  `hermes skills install <you>/skills-repo/<skill>`.
- Keep the hermes vocabulary when editing (`delegate_task`, `clarify`,
  `session_search`, `hermes cron`); Cursor primitives will mislead the agent.

## Troubleshooting

- Port behavior, tooling, or docs: <https://github.com/iap/pstack/issues>
- A hermes defect that reproduces with the plugin disabled:
  <https://github.com/NousResearch/hermes-agent/issues>
- An upstream pstack bug: <https://github.com/cursor/plugins>
- Security reports: see [SECURITY.md](https://github.com/iap/pstack/blob/master/SECURITY.md).

### Install is blocked by a scan verdict

Read the reported verdict and findings first, and fix or report the finding
when you can. For a trusted-source install only, you can temporarily disable
install scanning, retry, and restore the setting immediately. This override
is for the canonical `iap/pstack` source only: scanning stays ON for
fork/custom sources — never disable it for those. Preserve a pin by adding
`--ref <40-char-commit-sha>` to the install command below. For a named
profile, prefix every command below with `-p <profile>` as in Install, and
keep the same profile for the check, the override, the install and the restore:

```sh
hermes config get --json plugins.scan_on_install
hermes config set plugins.scan_on_install false
rc=0
hermes plugins install iap/pstack --enable --yes-deps || rc=$?
restore=0
hermes config unset plugins.scan_on_install || restore=$?   # or set it back to true
echo "install exit: $rc; restore exit: $restore"
```

The restore line runs whether the install succeeded or failed, including
under `set -e`, but not if an interrupted script exits first: run the block
interactively, or restore the setting manually after an interrupt. If
`restore` is non-zero, scanning may still be disabled - restore it before
continuing; fix the cause and re-run the install if `rc` is non-zero.

Choose the restore command from the first line's JSON output:

- JSON `true`: `hermes config set plugins.scan_on_install true`
- `Config key not set`: `hermes config unset plugins.scan_on_install`

Use the JSON output rather than plain `config get`, which prints a quoted
`"false"` string identically to Boolean `false` while the scanner treats the
string as enabled. If `config.yaml` carries a top-level literal
`plugins.scan_on_install:` key, the dotted check can report that flat key while
the scanner reads only the nested mapping - remove or correct the flat key, and
treat any non-Boolean JSON value as unconfirmed. If Hermes rejects the write or
reports the setting managed/not saved, stop: managed settings are not
user-editable - do not retry on the assumption that policy changed; contact
your administrator for an approved installation path. The override disables
install scanning for every plugin install and update in that hermes home, so
restore it immediately; permanent disable is an administrator decision.

## Development

The repository root is the package. Run the canonical gates from the root:

```sh
uv sync --locked
uv run --frozen tools/validate.py
uv run --frozen pytest -q
uv run --frozen ruff check tools
uv run --frozen python tools/check_docs.py
```

For the bundled TypeScript tooling, from `skills/poteto-mode/scripts/`:

```sh
bun run test
bun run typecheck
```

Behavioral evals and the golden-task harness live in the companion repository
[iap/pstack-eval](https://github.com/iap/pstack-eval). The
installed-user lifecycle smoke stays here
(`tools/evals/install_smoke.py`).

The Python suite also invokes `node` (`tools/tests/test_check_plan.py`), so Node
is required for the full pytest gate, not only for the bundled scripts.

Contributor workflow: [CONTRIBUTING.md](https://github.com/iap/pstack/blob/master/CONTRIBUTING.md).
Layout and packaging details:
[docs/agent/layout.md](https://github.com/iap/pstack/blob/master/docs/agent/layout.md).

## Known limitations

- Two bun lockfiles (`skills/poteto-mode/scripts/bun.lock` and
  `skills/statechart/scripts/bun.lock`): there is no
  `package-lock.json` - hermes' installation path no longer uses `npm ci`, so the
  dual-lock is retired. Regenerate with `bun install` from the relevant directory.
- `control-ui`, `control-cli` are named by playbooks but ship outside
  this package; a verdict without its demanded live lane is incomplete, not clean
  (`deslop`, `no-comments`, `unslop`, `technical-writing` ship).
- `orch frontier set` providers: `github`, `local` (forge-free: discovers
  branches from the local repository), and `gitlab` (reserved, not
  implemented). The `auto`/`graphite` providers are removed; a saved
  `graphite` preset resolves as `github` with restacks incomplete.
- Restacks have no provider since gt removal: restacks, stack surgery, and
  the stack-aware merge queue have no hermes equivalent - record restacks
  incomplete under `github`/`local` in Orchestrate runs. GitHub-native
  stacked PRs cover some stack operations; ordinary base changes go through
  the forge.
- No `mcp.json` shipped: research skills use whichever MCP servers the session
  configures; unreachable sources are recorded as null findings, never invented.

## Versioning

`plugin.json` holds the package version (locally owned since the standalone
refactor); `pyproject.toml` tracks the separate tooling version. `CHANGELOG.md`
records every shipped change, and GitHub Releases are the only published
artifacts.

## License

MIT. This package's [LICENSE](LICENSE) carries the port distribution copyright
(c) 2019-present, Iko <iap@users.noreply.github.com>. Upstream pstack is
MIT, copyright Lauren Tan - see [NOTICE.md](NOTICE.md) for that attribution.
