# Verification

Use a separate environment per worktree. Run each command from the stated
directory and stop on failure. Record the failing command and its output.
Run each check bare, as its own command and the final one in its invocation.
Nothing may follow the check in the same invocation: no pipe, redirect,
fallback, quotes around the whole check, or trailing command after it.
Quotes around a single argument (for example `-m "not needs_bash"`) do not
mask its exit. `pipefail` does not rescue a pipeline. The recorded exit
must be the check's own.
Read-only advice needs no build or issue claim.

## Every change

From the repository root, run the first two commands before editing.
After integrating edits, run the full sequence once, even for docs alone.
`uv` uses the pinned Python version and locked development dependencies.
Put Node on `PATH` for the check-plan tests.

> [!IMPORTANT]
> On Windows, replace the pytest line with
> `uv run --frozen pytest -q -m "not needs_bash"`. The POSIX shell tests
> can hang under Git Bash. Linux CI covers them.

```sh
uv sync --locked
uv run --frozen tools/validate.py
uv run --frozen pytest -q
uv run --frozen ruff check tools
uv run --frozen python tools/check_docs.py
```

Review `git diff --check` and `git status --short` for unintended changes.
A successful static validation can include skipped Hermes checks. Report
the validator's actual verdict for each stage.

## Additional checks

| Change | Check |
|---|---|
| Package content, including README and NOTICE | Run `uv run --frozen tools/scanner_gate.py --package .` at the root or link the successful CI build for the PR head. |
| Manifest, skill discovery or package layout | Run [Hermes doctor](#hermes-doctor) on the changed tree. |
| Model panel | Follow [the panel procedure](../../CONTRIBUTING.md#change-the-model-panel). Validation checks the shipped copy against its source. |
| Poteto-mode scripts | Run the [Bun suite](#poteto-mode) in its own directory. |
| Statechart scripts | Run the [statechart tests](#statechart) on a POSIX host. |
| GitHub Actions | Follow [workflow policy](../../CONTRIBUTING.md#github-actions--workflow-policy) and the lint steps in [CI](../../.github/workflows/ci.yml). |

### Hermes doctor

From the repository root, run `hermes plugins doctor "$PWD" --ci`.
To check an installed copy, run `hermes plugins doctor pstack --ci` from
outside the checkout. Identify the target and verify exit code 0.
If the CLI is unavailable, report the skipped check. The validator only
records its doctor attempt.

For an install, update or removal test, follow the
[isolated lifecycle procedure](../../tools/evals/README.md).

### Poteto-mode

From `skills/poteto-mode/scripts/`, run both scripts. Each installs locked
dependencies. Bun discovers the tests and TypeScript checks both projects.

```sh
bun run test
bun run typecheck
```

### Statechart

From `skills/statechart/scripts/`, use Bun and a compatible Node version
(see [requirements](../../README.md#requirements)). Run the full suite
with the package script.

```sh
bun install --frozen-lockfile
bun run test
```

[Pull requests](../../.github/workflows/ci.yml) run a subset on Linux.
The [weekly run](../../.github/workflows/statechart-full-suite.yml) includes
the slow CLI suites. Record any toolchain-dependent skips. In containers,
use an init process that reaps orphaned children so the signal tests can
detect when a worker exits.

## Evidence

Report the commands run, target, results and skipped checks with reasons.
For a PR, put actual output under each applicable
[verification box](../../.github/PULL_REQUEST_TEMPLATE.md#verification).
The template mirrors the command list above; `tools/pr_checklist.py`
prints how many boxes it recognized, and flags compact command bullets
with no box checked and empty evidence fences instead of passing them
silently.
Before merging, follow the [review policy](bot-reviews.md#the-gate-merge-requires-all)
on the current head. A local pass alone cannot establish review coverage.
