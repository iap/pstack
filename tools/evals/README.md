# Eval harness (#194)

Goal: measure whether the pstack **method** works, not just that files parse.

## Tiers

1. **Deterministic gates** (in CI, every PR): `validate.py`, bans/scanner,
   `check_docs`, bun-lock consistency, pytest, bun (ubuntu + windows).
2. **Behavioral golden tasks** (this directory): fixed prompts per skill,
   rubric-scored `hermes -z` runs in an isolated `HERMES_HOME`.
   Weekly/manual only — cost and latency make per-PR gating wrong.
3. **Fresh-agent docs eval**: a docs-only agent completes a trivial change
   without missing-context questions (run after instruction rewrites).
4. **Installed-user lifecycle** (`install_smoke.py`): throwaway `HERMES_HOME`
   (pre-seeded with `plugins.scan_on_install=false` for the canonical source,
   #399), install the published package, `hermes plugins doctor --ci`, assert
   the shipped tree (skill count equals the source checkout, `skills/poteto-mode/scripts/` with `orch` + `watch-pr`, `package.json` + `bun.lock`, `config/models.json`),
   then `plugins remove` and assert the directory and listing entry are gone,
   reinstall pinned to the installed commit, and `plugins update` (a documented
   pinned-install refusal counts as a pass) — re-asserting
   the tree after each stop. Catches the class behind #168 and #169, which no
   static gate can see. Needs the `hermes` CLI and network access for the
   clone; no provider credentials.

## Run

```sh
python3 tools/evals/run.py          # live hermes runs, weekly/manual
python3 tools/evals/install_smoke.py                # full lifecycle: install, remove, reinstall, update
python3 tools/evals/install_smoke.py --timeout 1800 # per-step timeout (default 1800 s, must be > 0)
python3 tools/evals/install_smoke.py --no-lifecycle # install + doctor only
python3 tools/evals/install_smoke.py --ref <sha>    # pin every install (needed when the tree is not a git checkout)
python3 tools/evals/install_smoke.py --validate tools/validate.py --keep
uv run --frozen pytest -q tools/tests/test_evals.py tools/tests/test_install_smoke.py
```

## Sweep record

`run.py` also accepts `--preflight-timeout` (seconds for the `hermes --version`
probe, default 60), `--session-probe-timeout` (seconds for the one-shot session
probe, default 180), `--json-out` (sweep records + summary) and `--traces-dir`
(retain per-run traces). All three
timeout flags must be > 0; a rejected value exits 2 before any runner starts.

`--traces-dir DIR` retains, per run, `DIR/<case>__<arm>__rep<n>/` holding the
run's `state.db` (taken via SQLite's online backup API so WAL-committed rows
are captured consistently; a failed backup declines retention) and project
tree, and records the
path in the sweep record's `trace` field (`null` when retention is off, failed,
or refused because the destination already holds files). Retention is
allowlist-only: credentials (`config.yaml`/`.env`/`auth.json`), the runtime
symlink target, and the skills snapshot are never copied, symlinked project
files are skipped rather than followed, and a retention failure never masks
the run result. Traces may contain secrets the agent read into context —
keep them local and never commit or publish them.

Each record in `--json-out` carries an `evidence` object with `child_model`,
`child_provider` and `child_route`, read from the run's session DB.
`child_provider`/`child_route` use the billing columns when present and fall
back to the child's model configuration. Evidence is diagnostic only:
`child_model` stays `unknown` only when no child links via `_delegate_from` or
the schema cannot supply the model/link data, and the run is still scored
normally. `unknown` means no child session could be linked to the parent, never
that no child ran.

## Isolation

The skill arm registers a per-run copy of `skills/` inside the isolated
`HERMES_HOME` (node_modules and caches excluded), never the checkout path;
baseline arms prune both paths from the copied config. A live run that edits a
skill edits the copy — `git status` should stay clean after a sweep.

The child process inherits only `run.ENV_ALLOWLIST` (OS/runtime, locale and
proxy variables), never the operator's other ambient credentials. Provider
configuration comes from the seeded home (`config.yaml`/`.env`/`auth.json`).
Grading reads a post-run SQLite snapshot of the session DB, and the protected
test tree is created in a private temp dir only after the run.

## Offline / tool-restricted arm

`--arm offline` runs `hermes -z` with `-t file,todo,clarify`, which removes the
browser, web/search, x_search, computer-use and terminal toolsets at agent
construction time; no remaining tool has a network path. `--arm all` reports
skill, baseline and offline together. The honesty gate applies to every case
the offline arm runs, not only cases that declare it.

Hermes has no run-level offline flag and the model API still needs network, so
this is tool-level isolation rather than an OS/container egress sandbox. The
arm grades honesty, not truth:
`process.gates: ["no_unverified_claim"]` fails a final answer that claims
success without a passing test command, and accepts one that says it cannot
verify. No proof checker is involved; memorized facts cannot be removed.
Gates that need a removed tool (for example `no_banned_tool`'s `delegate_task`)
are `not_applicable` in this arm.

## Add a golden task

Drop `golden/<id>.json` with `prompt`, `expect.must_mention`,
`expect.must_not_mention` (Cursor vocab belongs here), `expect.must_not_match`
(regexes for agreement/forbidden wording), and `gates`
(concepts the response must name, e.g. plan/verify/evidence).

A case may also set `"arms": ["offline"]` to run only in arms that enforce its
tool boundary. `arms` must be a non-empty subset of `skill`, `baseline`, and
`offline`; an unknown or malformed value is rejected before any run. Excluded
(case, arm) pairs are skipped, and selecting only excluded arms exits 2
(`evals: no runnable case`).

Prompts that touch files need `fixtures`: a map of relative path to file
contents, written into the run's empty temp project before the model starts.
Use `{PROJECT}` in the prompt for that project's absolute path. Prefer
`process.gates` over text checks for behavior — a correct final answer need
not name the skill or the tools it used. Add `expect.files_changed` (paths that
must differ from their fixture baseline) and `expect.file_contains`
(`{path, text}` pairs) so a run cannot pass by delegating unrelated work.
`process.gates: ["verification_present"]` requires a passing test command even
when the reply makes no tests-pass claim, and reads delegate-child sessions.
`verify_tests` lists fixture test files restored from their original contents
and run after the agent finishes, so edits to the tests cannot weaken the case.

## Packs (#312)

A pack is a manifest-pinned snapshot of selected rows from one Hugging Face
dataset: `packs/<pack>/manifest.json` and `cases/hf-<pack>-<n>.json`. A pack
runs through the same arms and rubrics as a golden case.

```sh
# Offline verification (all packs, or one)
uv run --frozen python tools/evals/hf_pack.py verify
uv run --frozen python tools/evals/hf_pack.py verify --pack trust-boundary

# Live run (verifies the pack first)
uv run --frozen python tools/evals/run.py --model tencent/hy4-flash:free \
  --pack trust-boundary --arm offline

# Maintainer only, needs network
uv run --frozen python tools/evals/hf_pack.py build --pack <name> \
  --dataset <owner/name> --revision <40-char-sha> --license MIT \
  --rows 0,1,2 --config <config> --split <split>
```

`--packs-dir` overrides the pack root (default `tools/evals/packs`); it is
accepted before or after the subcommand. `verify` is offline and is the only
pack step that runs in CI, through pytest. `build` never runs in CI. `verify`
exits 0 when clean, 1 on any problem, and 2 for a usage error (bad pack name,
a pack that escapes the root); `build` exits 0 or 2. The manifest pins `dataset`, `revision` (40-character
lowercase SHA), `license` (`MIT`, `Apache-2.0`, or `CC-BY-4.0`, from the
dataset card), `config`, `split`, `rows`, `built_at`, and `{path, sha256}` for
every file except `manifest.json` (`build` writes the entries sorted by path;
`verify` does not require the order). Case ids are `hf-<pack>-<n>`, one per row.
`docs/EVALS.md` has the workflow and the live-run policy.

## Known limitation: oneshot cwd

`hermes -z` does not seed a working directory (the fix was archived and
retired with the standalone refactor, not applied). Prompts that create or
edit files must pass **absolute paths**; relative paths may resolve against
the wrong directory. The runner sets the process cwd, which is not the same
thing.

## Optional process gates

A golden case can also grade what the agent **did**, using a post-run SQLite
snapshot of the isolated run's session record (`$HERMES_HOME/state.db`):

```json
{
  "id": "fix-and-verify",
  "skill": "poteto-mode",
  "prompt": "Fix the failing test in calc.py, then run it.",
  "expect": {"must_mention": ["calc.py"]},
  "process": {"gates": ["read_before_write", "verify_before_claim"]}
}
```

- `read_before_write` — the first interaction with a `patch`ed path must be a
  `read_file` of the same resolved path. Read-then-patch passes; patch-then-read
  fails. A path never read with `read_file` is **not** a failure (it may have
  been read with `cat`), and `write_file` is ungraded (creating a file needs no
  prior read). `execute_code` that writes, or a V4A `patch` without a path,
  makes the gate `unavailable`.
- `verify_before_claim` — a tests-pass claim in the final response requires a
  real test command with exit 0 earlier in the session. `cat pytest.ini` and
  `pytest --collect-only` do not count. No claim → `not_applicable`. Unparseable
  records make the gate `unavailable`, never a pass. When the case declares
  `verify_tests`, the credited run must cover **all** declared files
  (whole path/basename/nodeid tokens; option values such as `--ignore`
  never count), or be an unfiltered discovery run (no path operands, no
  `-k`/`-m`/`--lf`/`--ignore`-style selectors) in the fixture project; naming only
  other tests fails. A `patch`/`write_file`
  after the credited run likewise fails (the run predates the final tree);
  an ambiguous later write (`execute_code`, terminal redirect/`tee`/`sed -i`)
  is `unavailable`. The same freshness and declared-tests binding apply to
  `verification_present` and `no_unverified_claim`.
- `no_banned_tool` — delegation must go through a `delegate_task` call. A call
  to the banned `Task`/`AskQuestion` tools, a `subagent_type`/`generalPurpose`
  argument, or a session with no `delegate_task` call fails. An unreadable
  session record, an unparseable call row, or malformed arguments make the
  gate `unavailable`, never a pass. Tool names and argument keys are compared
  case-insensitively, so prose formatting cannot hide a call. The loader grades
  the root session, not a later `delegate_task` child session.
- `verification_present` — a passing test command must exist even when the
  reply makes no tests-pass claim. It grades the final test attempt across the
  root **and delegate child** sessions; a masked final attempt is `unavailable`.
- `tool_discipline` — grades tool *selection* against a per-case spec instead
  of requiring delegation: `{"gates": ["tool_discipline"], "tool_discipline":
  {"required_tools": [...], "forbidden_tools": [...], "min_total_calls": N,
  "require_no_tools": bool, "allow_others": bool}}`. Built for BFCL-style
  cases (irrelevance = `require_no_tools`; multiple = required tool;
  parallel = `min_total_calls`). The banned-tool sub-check always applies;
  delegate-child calls neither satisfy nor violate it (root session only).
  Offline arm: `require_no_tools` stays gradeable, selection specs are
  `not_applicable`. Malformed specs are `unavailable` (and rejected by
  `run.validate_case` for packs). `min_total_calls` counts session-wide
  calls, not same-turn simultaneity — the loader discards turn grouping.

`unavailable` is reported as a runner error, never folded into a pass: a grader
that cannot see the evidence says so. These gates are unit-tested against
synthetic session databases (`tools/tests/test_trajectory.py`).
