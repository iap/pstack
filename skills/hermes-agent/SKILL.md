---
name: hermes-agent
description: >-
  Use when the user types `subagent` or `agent swarm`, a message uses Cursor
  terms (delegate via delegate_task, clarify, hermes cron, goal.md, /goal,
  skill_manage), or the Hermes host looks broken (gateway down, TUI slow, MCP
  not loading, commands not firing). Consolidated harness skill: vocabulary
  redirect plus troubleshooting hand-off to hermes-guide.
---

# Hermes agent harness

Consolidated runtime entry point, merged from the former `hermes-vocabulary`
and `hermes-troubleshooting` skills. This skill is self-contained for
installed use; repo-only long-form docs are not required at runtime.

## Vocabulary redirect

Answer in hermes terms; correct a Cursor term once and use the hermes term
for the rest of the turn:

- Delegation: `delegate_task` (background delegation stays `delegate_task`),
  never the Cursor task-tool, subagent selector, general-purpose subagent,
  background-run flag, or cloud environment selector.
- Questions to the user: `clarify`.
- History: `session_search`.
- Recurring wake: `hermes cron`.
- Goals: `goal.md` in the agent store, or the `/goal` command (with
  `/subgoal` for extra criteria) — never an armed Cursor goal.
- Bot control surface: `hermesbot`.
- Skill creation: `skill_manage` on local/tap skills only; never point it at
  stock plugin skills.
- Model panel: `setup-pstack` writes it; resolve its location from the `Path`
  reported by `hermes profile show` for the chosen profile (never by appending
  to `HERMES_HOME`). The package ships `config/models.json` as a reference
  panel; without a user panel, workflow skills leave `model` unset and use
  the effective delegation model.

Tool names: `search_files` for glob/grep-style searches, `read_file` for reads.

## Delegation backends

`delegate_task` children route through the profile's delegation backend. On the
stock backend (`delegation.backend` unset or `default`) that is
`delegation.model` / `delegation.provider` / `delegation.base_url` in
`config.yaml`. When the route supplies no model, the child inherits the parent
model, so set `delegation.model` to an ID the endpoint serves when it differs.
The stock schema accepts no per-task model field, so a panel slug is recorded
intent, not a guarantee. The official opt-in `advanced-delegation` plugin adds
named routes (`model_map` selects one with `option`, `profile_routes` with
`profile`) and needs Hermes 0.22.5 or later. Nesting is bounded by
`delegation.max_spawn_depth`. Check the active backend's own task schema before
passing route arguments.

To check `advanced-delegation` in a profile, do not infer it from a panel slug.
Run `hermes -p <profile> config get --json delegation`: `backend` names the
configured backend (`default` is stock), and for `model_map`,
`backends.model_map.options[].name` lists the accepted `option` values (a
`profile_routes` backend lists its profiles instead). A backend change applies
to the next session unless it was applied with `--now`, so check the current
session's task schema before passing `option` or `profile`. For the plugin
itself, `hermes -p <profile> plugins list --json --enabled` includes an entry
named `advanced-delegation` when it is installed and enabled - but installed is
not active: the delegation backend must also be selected.

If the user types `subagent` or `agent swarm` for delegating, redirect to `delegate_task` (or the **swarm** skill for fan-out: `/swarm` when the skills dir is in `skills.external_dirs`, else `skill_view` id `pstack:swarm` on current Hermes — `agent-plugin-pstack-<digest>:swarm` on older releases). `<digest>` is the first 8 hex digits of the sha256 of the plugin key; use the registered namespace if the directory is renamed.

Vocabulary bans are reverted: the delegation and transcript vocabulary ban
lists are empty, so the scanner gate no longer blocks Cursor words. The
redirect above is guidance for correct hermes usage, not a gate verdict.

## Troubleshooting routing

This skill does **not** diagnose Hermes itself. It routes to the
`hermes-guide` plugin's `diagnosing-*` skills when that plugin is installed —
and tells the user where to install it when it is not.

### 0. Preflight

Run `hermes doctor` once (bounded — 60s) and record its output. A passing
doctor is one data point, not a proof of health — if the reported runtime
symptom persists (gateway, TUI, MCP, cron, voice, or other scope), continue
to step 1. If `hermes doctor` fails or times out, ask the user to
confirm / re-run it, and route from the reported symptom alone — do not
keep re-running the same command through the local terminal without stdin.

### 1. If `hermes-guide` is installed (and enabled)

Check the plugin is enabled (`hermes plugins list` shows `enabled`). A catalog
install leaves it disabled until `hermes plugins enable hermes-guide`; in that
disabled state `hermes-guide:start` and `hermes guide` are unavailable, so ask
the user to enable the plugin before routing. The plugin registers exactly one
router skill — `hermes-guide:start` (in
`.hermes/plugins/hermes-guide/plugin-skills/start/SKILL.md`). Its
`diagnosing-*` playbooks live in the separate tap, not in that plugin file.
Load `hermes-guide:start` first (via `skill_view` id
`agent-plugin-hermes-guide-<digest>:start`, or `/hermes-guide:start` in a live
session). It routes to `hermes guide` and the correct `diagnosing-*` playbook
once the tap is present. To make a playbook loadable: after `hermes skills tap add
iap/hermes-guide`, also run `hermes skills install iap/hermes-guide/skills/diagnosing-triage`
(and the selected symptom-specific `diagnosing-*` skill). Adding the tap alone
does not install the playbooks.

Headless (`hermes -z` / one-shot): name the target skill explicitly, e.g.
`hermes -z "Use the diagnosing-path skill: …"` — skill auto-discovery does not
fire there.

### 2. If `hermes-guide` is not installed

Ask the user to install `iap/hermes-guide` (`hermes plugins install iap/hermes-guide --enable`,
`requires_hermes >=0.21`), plus its tap for the `diagnosing-*` playbooks
(`hermes skills tap add iap/hermes-guide`, then `hermes skills install
iap/hermes-guide/skills/diagnosing-triage` and the selected symptom-specific
skill — adding the tap alone does not install playbooks; see §1). `hermes guide`
is a Guide plugin command too, so do not suggest it until the plugin is
installed and enabled. Do not copy the 22 diagnosing skills into this package —
the plugin is the source of truth.

### 3. Stay in scope

- Only hand off after the report shows a host-level symptom that survives
  `hermes doctor`, or `hermes guide` reports `broken`/`unknown`. Returning to
  poteto-mode routing while the symptom still reproduces is a mis-triage.
- Ownership test: ask whether the defect reproduces with pstack disabled. If
  it still does (scanner, loader, manifest, scheduler, gateway, CLI handling
  of valid plugin input), it belongs upstream (`NousResearch/hermes-agent`)
  even though it surfaced only while this plugin was installed. If it does
  not, file it here (`iap/pstack-hermes`).
- If a diagnosis identifies a pstack-side defect (banned construct, missing
  skill, panel mismatch), file it here (`iap/pstack-hermes`) — not upstream.
  Hermes host defects that reproduce with pstack disabled belong to
  `NousResearch/hermes-agent`.
