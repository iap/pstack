# pstack on the Hermes platform

Adapter documentation for running pstack on Hermes Agent: the tools,
delegation, models, and paths the ported skills assume, and where they differ
from the upstream (Cursor/Claude Code) harness. The packaged runtime entry
point is `skills/hermes-agent/SKILL.md` (loadable after install); this doc is
the long-form contributor reference. The canonical Cursor-to-Hermes
vocabulary mapping stays solely in
[`docs/hermes-vocabulary.md`](../hermes-vocabulary.md) - this doc links it
instead of copying the table. Model and preset rules live in
[`docs/MODELS.md`](../MODELS.md); panel mechanics in
`skills/setup-pstack/SKILL.md`. Verified against Hermes 0.23.2.

## Tools

Pstack skills speak these Hermes tools directly (names are the Hermes
primitives, never Cursor equivalents):

- `delegate_task` — spawn subagents (single `goal` or batched `tasks`);
  top-level delegations run in the background. `list`/`steer`/`stop` control
  a running child (`steer` changes its instructions); `continue` separately
  resumes a *finished* child by ID as its next turn (same session) - it is
  rejected for a still-running child.
- `clarify` — ask the user a question (TUI picker; plain text in an
  interactive session without the TUI). Headless one-shot runs
  (`hermes -z`, `chat -q`) return `undelivered` with no answer: supply the
  decision explicitly or restart interactively - never treat absence as
  confirmation.
- `session_search` — search prior session history.
- `search_files`, `read_file` — glob/grep-style search and file reads.
- `skill_view` — load a skill by its registered ID (`pstack:<skill>` on
  plugin installs; bare name for `skills.external_dirs` installs).
- `skill_manage` — create/edit skills, **local/tap skills only**: never
  point it at stock plugin skills (personal procedure belongs in local
  skills, a tap, or a fork).
- `hermes cron` — recurring wake-ups (CLI); playbooks arm watch jobs with it.

User-typed aliases: bare `subagent` and `agent swarm` are delegation
requests, not commands - redirect to `delegate_task` (or the **swarm** skill
for fan-out). The ID forms and the full mapping live in
[`docs/hermes-vocabulary.md`](../hermes-vocabulary.md#user-typed-aliases);
the packaged `hermes-agent` skill teaches this redirect - load it by its
registered ID (see `skill_view` above) before translating a request.

## Delegation

The packaged runtime rule for choosing a route, model or nesting level is
`skills/hermes-agent/SKILL.md`, section "Delegation decision". It is the
single shipped source; this section explains the platform mechanics and
evidence.

- The top-level `delegate_task` signature has **no `subagent_type` and no
  `model` parameter** (verified): a task carries `goal`/`context`, and the
  legacy `role` field is depth-derived, not a type selector. Batched task
  entries and opt-in backends may carry their own route selection - do not
  pass a raw panel slug as a route argument without verifying the selected
  backend's task schema.
- On the default backend (verified on Hermes 0.23.2 by source audit and a
  live probe, and at the pinned v0.22.6 by source audit), children route on
  the profile's `delegation.model` / `delegation.provider` (global, in
  `config.yaml`); when the route supplies no model - even behind a custom
  endpoint - the child inherits the parent model ID, so set
  `delegation.model` to an ID the endpoint serves when it differs. The
  stock schema accepts no per-task model field, so per-role panel slugs are
  recorded intent on stock Hermes - a probe requesting
  `subq-savant-latest` per task still ran the child on the configured
  `delegation.model`. Named-route selection is the official opt-in
  `advanced-delegation` plugin (`model_map` selects a named route with
  `option`; `profile_routes` selects a profile with `profile`; needs
  Hermes >=0.22.5, per-profile install) -
  not bundled or enabled by default. Guarded live by the `delegate_routing`
  smoke check in [iap/pstack-hermes-eval](https://github.com/iap/pstack-hermes-eval).
- Every child starts with **fresh context** - pass what it needs in
  `context`; do not assume shared memory. Nesting is depth-limited
  (`delegation.max_spawn_depth`).

## Models

- The role panel is `pstack-models.json` **beside the profile's
  `config.yaml`**, outside the plugin tree, so `plugins update` never
  discards it. Resolve the home from the `Path` in `hermes profile show`
  (never by appending to `HERMES_HOME`, which points at the profile itself
  in a named-profile session).
- `inherit-parent` is always valid: it leaves the per-task model unset, so
  the active delegation route selects the model. On the stock backend that
  route is the target profile's `delegation.model` when set; otherwise a model
  the resolved route supplies, if any; otherwise the parent chat model. Naming
  a provider does not guarantee a compatible model, so set `delegation.model`
  to an ID the provider or endpoint serves. Opt-in delegation backends may
  choose their own route.
  It never forces the parent model over a configured delegation model.
  Without a panel or role entry, skills request no per-task route the same way.
- The package ships `config/models.json` as the reference panel (11 roles).
  `setup-pstack` presets (`frontier`, `stealth/free`, `custom`) and budgets
  (`large`/`medium`/`small`; retired `unlimited` reads as `large`) are
  defined once in [`docs/MODELS.md`](../MODELS.md) - this doc does not copy
  those rules.

## Paths

- **Plugin install**: `hermes plugins install iap/pstack-hermes --enable --yes-deps`
  installs under `$HERMES_HOME/plugins/<name>` (default profile:
  `~/.hermes/plugins/pstack`). Updates replace the tree - never store user
  state inside it.
- **Profile home**: `hermes profile show <profile>` reports `Path` (default
  profile: `~/.hermes`). Named profiles live under the hermes root's
  `profiles/` tree; `-p <profile>` sets the home for that invocation.
- **Plugin data**: portable plugins keep state under
  `$HERMES_HOME/plugin-data/agent-plugin-<slug>-<digest8>/` (digest = first
  8 hex chars of the sha256 of the plugin key).
- **External skills**: `skills.external_dirs` in `config.yaml` adds skill
  trees without a plugin namespace.

## Hermes-only surfaces

- **Gateway** (`hermes gateway`, per-profile; `hermes profile show` reports
  its state) — messaging surfaces the babysit/autopilot playbooks drive.
- **`hermesbot`** — the packaged bot-control skill for gateway bots.
- **Kanban / peer** (`hermes kanban`, `hermes peer`) — board and
  peer-to-peer surfaces available to playbooks that opt in; not required by
  the core loop.

## setup-pstack adjustments

- **Stack preset**: `github` (default) / `local` (a saved `graphite` value
  resolves as `github`), offered only when the
  stack's tools are detected in the target profile and stored as the
  panel's `stack` field (canonical rules in
  [`docs/agent/portable-defaults.md`](../agent/portable-defaults.md)).
- **Profile targeting**: `default` configures the confirmed current profile
  (applies immediately); the sticky profile from bare `hermes profile` is
  never inferred to be the session's profile - confirm via `clarify`.
- **Lean poteto profile** ([#326](https://github.com/iap/pstack-hermes/issues/326), shipped in #347):
  `hermes profile create poteto --no-skills` skips nonessential bundled
  skills (essentials such as the host `hermes-agent` skill still seed) and
  leaves messaging channels behind. Credential mirroring is **on by
  default but best-effort**: the launch profile's `.env` keys and model are
  mirrored into the new profile (auth stays shared unless the profile gets
  its own) - pass `--no-credentials` for a no-copy profile, noting it also
  skips model seeding while shared default-profile logins may remain
  reachable. Do not rely on the mirror without verifying the target `.env`
  (a fresh profile was observed with an empty `.env` and a first-chat 401
  on Hermes 2026.9.24, even though the model carried over). Then
  install only this package into it and verify the `poteto-mode` consumer
  before writing a panel; restart with `hermes -p poteto chat`.
- **Readiness pits**: check `skills.disabled` and the target platform's
  `platform_disabled:` for the consumer's registered name; filesystem
  discovery (`skills list --enabled-only`) does not list plugin-registered
  skills. Details: `skills/setup-pstack/SKILL.md` steps 0-1.

## Troubleshooting (hand-off)

Hermes itself misbehaving (gateway down, TUI slow, MCP not loading,
commands not firing) is not this package's bug surface: load
`pstack:hermes-agent` first on plugin installs (named explicitly - a bare
`hermes-agent` lookup can resolve to the host's essential bundled skill of
the same name; on `skills.external_dirs`-only installs, follow the pstack
checkout's `skills/hermes-agent/SKILL.md` directly instead),
run `hermes doctor` preflight, and route to the
`hermes-guide` plugin's `diagnosing-*` skills when installed. Porting
behavior belongs to this repository's issues; a host defect that reproduces
with the plugin disabled belongs upstream (`NousResearch/hermes-agent`).

## Not in Hermes

- `subagent_type` selection and per-task model routing guarantees on the
  default delegation backend (see Delegation; tracking #359).
- Upstream `agents/` definitions: not loaded. The portable plugin format
  loads `plugin.json`, `skills/`, and `mcp.json` only. The mapping
  (maintainer-confirmed; do not "restore" an `agents/` directory Hermes
  cannot load):

  | Upstream `agents/` | Here |
  |---|---|
  | `poteto-agent.md` (delegate wrapper; Cursor-only `is_background` / `model:` fields dropped) | `skills/poteto-mode/references/poteto-wrapper.md`, pasted into every poteto-mode `delegate_task` prompt |
  | `comment-sicko.md` (comment reviewer: edits in-scope comments, never application code) | `skills/no-comments/references/comment-sicko.md`, spawned by the `no-comments` skill via `delegate_task` |

  Both behaviors exist as skill content; `delegate_task` has no per-task
  agent type to select them with.
- A model `auto` selector - the panel records requested intent; the live
  delegation schema in the `hermes-agent` skill's "Delegation decision"
  decides what runs.
- Cursor tool names and path conventions - the mapping home is
  [`docs/hermes-vocabulary.md`](../hermes-vocabulary.md).
