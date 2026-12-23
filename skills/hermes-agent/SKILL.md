---
name: hermes-agent
description: >-
  Use when the user types `subagent` or `agent swarm`, a message uses Cursor
  terms (delegate via delegate_task, clarify, hermes cron, goal.md, /goal,
  skill_manage), a workflow needs the active delegation schema or route rules,
  or the Hermes host looks broken (gateway down, TUI slow, MCP not loading,
  commands not firing). Consolidated runtime entry point: delegation decision,
  vocabulary redirect and troubleshooting hand-off to hermes-guide.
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
  panel. Follow "Delegation decision" below for route selection and the
  requested-versus-effective model rule.

Tool names: `search_files` for glob/grep-style searches, `read_file` for reads.

## Delegation decision (single source)

This section is the only shipped source for choosing a delegation route,
model or nesting level. Every pstack skill that spawns a subagent follows it.
If another skill sends you here and you have not read this section in this
session, load it with `skill_view` first. Use the registered id
`pstack:hermes-agent` on current Hermes, `agent-plugin-pstack-<digest>:hermes-agent`
on older releases, or this checkout's `skills/hermes-agent/SKILL.md` on a
`skills.external_dirs`-only install (a bare `hermes-agent` lookup can resolve
to the host's bundled skill of the same name).

**1. Read the live session, not only `config.yaml`.** The `delegate_task`
schema in this conversation is authoritative for what this session accepts.
Read its `tasks` item properties before each workflow that chooses a route:

- Stock Hermes (`delegation.backend` unset or `default`): `goal`, `context`,
  `output_schema`, `images` (and `group` only when
  `delegation.independent_completions` is enabled). There is no per-task
  `model`, `option`, `profile` or `subagent_type`, and the legacy `role`
  argument is ignored because depth decides the role.
- `advanced-delegation` with `model_map`: adds `option`, an enum of the
  configured route names. Its description lists each name and meaning.
- `advanced-delegation` with `profile_routes`: adds `profile`, an enum of the
  configured profile names.

The schema is built with the session's tools and pinned with that session. A
saved backend change applies only to a new session unless it was applied with
`--now` (`/delegation <backend> --now`). Re-read the schema after `/new`, a
profile switch, a `/delegation` change or a reconnect; never carry an earlier
session's `option` or `profile` forward.

Check saved state with `hermes -p <profile> config get --json delegation`
(omit `-p <profile>` for the active profile): `backend` names the saved backend
(`default` is stock), `model`/`provider` are the stock route, and
`max_spawn_depth`/`max_concurrent_children` are the limits. For `model_map`,
`backends.model_map.options[].name` lists the saved `option` values; for
`profile_routes`, `backends.profile_routes.profiles[].name` lists the profiles.
`hermes -p <profile> plugins list --json --enabled` names
`advanced-delegation` when it is installed and enabled, but installed is not
active: the delegation backend must also be selected and built into this
session.

**2. Resolve the requested role.** Read the role line from `pstack-models.json`
beside the profile's `config.yaml` (locate it from the `Path` field of
`hermes profile show <profile>`; never append to `HERMES_HOME`). The shipped
`config/models.json` is a reference only and skills never read it at runtime. A
missing panel, a missing role line, or a value of `inherit-parent` means no
per-task route was requested. A panel slug is requested intent, never a raw
per-task argument.

**3. Map the request onto the live schema.**

- Stock backend: send only `goal`, `context` and any supported optional fields.
  Omit `model`, `option`, `profile`, `subagent_type` and legacy `role`. The
  effective model is `delegation.model` when set, else the model the active
  delegation route supplies, else the parent chat model. A panel slug does not
  change it.
- `model_map`: pass `option: "<name>"` only when the schema's `option` enum
  offers a route whose name or description clearly matches the requested role
  or model family. Never pass a raw slug as `option`. If no route clearly
  matches, omit `option` (the backend's configured `default` applies, else the
  parent route) and report the mismatch.
- `profile_routes`: pass `profile: "<name>"` only when the schema's `profile`
  enum offers the intended profile. Otherwise omit it (the backend default or
  parent route applies) and report the mismatch.
- Never pass both `option` and `profile`. A per-task parameter the session's
  backend does not declare refuses that task; it never falls back silently.
  If the backend changed mid-session, use the schema this session actually
  exposes, or ask the user to apply it with `/delegation <backend> --now` or
  start a new session.

**4. Read the effective route back.** A completed task result carries `model`,
the effective model. A backend-routed result also carries `route` with
`backend`, `label` (the option or profile name), `provider`, `model`,
`reasoning_effort`, `service_tier`, and `fallback_activated: true` when a
fallback provider took over. Compare the requested role/model with the
effective model and say which one actually ran. If a requested slug or family
is unavailable, report it rather than claiming it ran.

When a workflow requests distinct model families (arena runners, interrogate
reviewers, panel seats), confirm the effective `model` values belong to
different model families, not merely that the strings differ. Different
versions, dates or effort variants of one family are not independent; when the
family cannot be established, flag diversity as incomplete and do not treat
agreement between those seats as independent. Never claim independent
multi-model agreement from panel entries alone.

**5. Respect depth and capacity.**

- `delegation.max_spawn_depth` is stated in the tool description (default 1 =
  flat: a child cannot delegate). At the limit, do the work in the current
  agent, flatten the plan, or hand the fan-out back to the parent; do not
  retry a refused spawn or report that a nested agent ran.
- `delegation.max_concurrent_children` caps one call's `tasks` array and the
  background delegation pool (default 10). Over the cap, the whole batch is
  refused: split it into smaller calls and run them as capacity frees; never
  silently drop slices. A background call at pool capacity is not queued: it
  runs synchronously with an explanatory `note` (or is refused for a
  detached-only call); do not duplicate it while waiting.
- A refused task entry reports `status: "error"`, the reason and
  `route.refused: true`, while its siblings still run. Fix or omit the refused
  field and dispatch only that task again.

**Scenario outcomes.**

| Scenario | Sent in the task | Expected outcome |
|---|---|---|
| Stock Hermes | `goal`, `context`, optional `output_schema`/`images`; no `model`, `option`, `profile` or `role` | Runs on `delegation.model` if set, else the route model, else the parent chat model; result `model` reports which. |
| Missing panel or `inherit-parent` | Same as stock; no per-task route | No route requested; effective model still reported from the result. |
| `model_map` | `goal`, `context`, `option: "<name from the live enum>"` | That named route runs; result `route` reports backend, label, provider, model, reasoning effort, service tier. |
| `profile_routes` | `goal`, `context`, `profile: "<name from the live enum>"` | Child runs as that Hermes profile; result `route` reports backend, label and effective model. |
| Stale session | Re-read the current `delegate_task` schema; omit any field it does not list | Use `/delegation <backend> --now` or `/new` to refresh; otherwise no unsupported field is sent and the mismatch is reported. |
| Shallow depth | A child at `max_spawn_depth` (default 1) tries to delegate | Refused; child does the work, flattens, or hands fan-out to the parent; never reports nested agents ran. |
| Identical effective models | Requested distinct families, but results carry one `model` or only versions of one family | Diversity is flagged incomplete; agreement is not treated as independent. |
| Directly invoked skill | Caller loads this package's `hermes-agent` by registered id and applies this section | Panel role maps to the live schema; no unsupported field is sent. |
| Nested workflow | Playbook or sub-coordinator checks `max_spawn_depth` and `max_concurrent_children` before dispatch | Work is flattened or handed back at depth; over-capacity batches are split; no slice is silently dropped. |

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
