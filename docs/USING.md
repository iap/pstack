<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:ecd31f90ae3b095a6fc30d12b7919a6ea7c76eaf1ddf65fb6fdf28ec15b3394a -->

<!-- coderabbit-ai-generated-section:v1:4589d1edd22a56a6c706b747698a9dd17a7da3b950efbcf2b21dcd395fe17f67 -->

# Using pstack on hermes

> [!NOTE]
> This page covers **how to invoke and configure** the package on hermes. It
> does not explain the method — that lives in the skills themselves (load
> `poteto-mode` first; it routes to the rest). For the original method
> documentation, see upstream:
> <https://github.com/cursor/plugins/tree/main/pstack>.

## What you installed

A **method package**: 61 instructions-for-the-agent skills (37 workflow/mode +
24 `principle-*`). It is not a service, a daemon, or an autopilot — it changes
how the agent works on a task you give it.

## Invocation model

Portable-plugin skills are **opt-in**: they do not enter the system-prompt skill
index by default. Two supported routes:

| Route | How | Trade-off |
|---|---|---|
| Namespaced `skill_view` | load a skill by its registered id (`pstack:<skill>` on current Hermes; `agent-plugin-pstack-<digest>:<skill>` on older releases) | keeps the plugin namespace; nothing appears in listings |
| `skills.external_dirs` | add this package's `skills/` dir to the hermes config | registers `/<name>` slash commands and lists the skills; loses the namespace and adds 60-char descriptions to the prompt index |

Pick one. The namespaced route is the default; `external_dirs` is the
convenience route when you want `/poteto-mode` style commands.

## First run

1. **Install** (see the README for the exact command), then run
   `hermes plugins doctor pstack --ci` — the manifest must parse and all skills
   must be discovered. Pick the target explicitly: `pstack` is ambiguous
   (repo root = local directory; elsewhere = installed package). Use the name
   as installed for the installed package, or a resolved local path for a branch
   tree.
2. **Configure the model panel** — run the `setup-pstack` skill once. It writes
   the model panel **outside** the package (typically `pstack-models.json`
   beside hermes `config.yaml`) so plugin updates do not discard your choices.
   Roles map code, prose, judgment, tooling, cross-judge, and panel roles to
   models available to you. `inherit-parent` leaves the model to Hermes'
   delegation route (an explicit `delegation.model`, a model the route
   supplies, or the parent chat model).
   The upstream-name → hermes-default mapping (for now) is in
   [MODELS.md](MODELS.md).
   Workflow skills treat those roles as requested models; the shipped
   `hermes-agent` skill's `Delegation decision` resolves them against the
   active `delegate_task` schema and reports requested versus effective
   models. A bad slug shows up later at delegation time — not as an upstream
   bug.
3. **Give it a real task** and load `poteto-mode`. It classifies the work and
   routes to the right playbook; you do not pick the playbook yourself.

## Stack forge (GitHub)

When playbooks talk about stacks and frontiers:

- **Default:** GitHub (`gh` chains and PR operations). An absent panel
  `stack` field means `github`; `setup-pstack` offers `github` first.
- **GitLab (`glab`):** not supported in this port (future / halted).

Graphite (`gt`) is removed: a saved `graphite` panel value resolves as
`github` with restacks incomplete. Missing `gt` is not a failure on either
stack; operations that needed Graphite (e.g. certain restacks) have no
provider - treat those verdicts as incomplete rather than inventing a
substitute.

## What to expect

- **The agent follows playbooks, not the docs.** Your leverage is in the task
  statement and in the gates the playbooks impose (verification, decision
  trails) — not in re-reading instructions.

## Hermes troubleshooting

If Hermes itself misbehaves (gateway down, TUI slow, MCP not loading, or a
diagnostic points at the host, not at this plugin), load the `hermes-agent`
skill by its registered ID (see Invocation model above; `pstack:hermes-agent`
on a standard current install, and a bare `hermes-agent` lookup can resolve to
the host's essential bundled skill of the same name). On
`skills.external_dirs`-only installs, load the checkout's
`skills/hermes-agent/SKILL.md` instead.
When `hermes-guide` is installed it routes — via `hermes-guide:start` and
`hermes guide` — to the matching `diagnosing-*` skill (`diagnosing-path`,
`diagnosing-gateway`, `diagnosing-runtime`, …). When `hermes-guide` is not
installed, ask the user to install it (`hermes plugins install iap/hermes-guide
--enable`, `requires_hermes >=0.21`), plus its tap (`hermes skills tap add
iap/hermes-guide` + `hermes skills install
iap/hermes-guide/skills/diagnosing-triage` and the selected
symptom-specific `diagnosing-*` skill). Check `hermes plugins list` for
`enabled` before promising a playbook — a disabled install is not ready. This avoids copying the
upstream diagnosing suite into `pstack`.
- **External prerequisites stay external.** Some playbooks name tooling this
  package does not ship (a deslop pass, live control-surface drivers) and some
  capabilities are approximated for hermes (see the package README's Known
  limitations). When a demanded live lane is unavailable, a verdict is
  *incomplete*, not clean.
- **MCP-dependent skills adapt.** Research skills draw on whichever MCP servers
  your session has configured; unreachable sources are recorded as null
  findings, not invented.

## Customizing skills

Stock pstack skills are a **versioned product**. Hermes self-improvement
(`skill_manage`, `/learn`, background learning) is for **your** procedural
memory — not for silently rewriting the installed plugin tree.

Pick by what you want to change — one of three durable routes:

| Intent | Route | Notes |
|---|---|---|
<!-- coderabbit-ai-generated:v1 -->
<!-- coderabbit-ai-generated-section:v1:f7796bf073b3cb892a03dc1f85eddabec8170321dfd83d08586e78647488dcb1 -->
| Tweak a line or two (temporary) | Edit installed `SKILL.md` in place, restart gateway | Back up edits outside the plugin first. Git updates re-apply local edits (conflicts stay in `git stash`); reinstalls replace shipped skills, so in-place edits are not durable. |
<!-- /coderabbit-ai-generated:v1 -->
| Own several changed skills, versioned | **Fork** this repo, install from your fork | `hermes plugins install <you>/pstack-hermes --enable --yes-deps`. Root layout: the package lives at the repository root (not a `pstack/` subdirectory). |
| New skills beside stock pstack | **Skill tap** or local `~/.hermes/skills/` | `hermes skills tap add <you>/skills-repo`, then install; or `skill_manage` / `/learn` into **local** skills / your tap. Stock pstack stays stock. |

Structural changes that must survive plugin updates (new adaptations,
model-panel defaults, exclusions) belong in a fork of the development repo
(`pstack-hermes`) — see its CONTRIBUTING.md. Broadly useful fixes are
welcome as PRs there.

> [!WARNING]
> **Anti-pattern:** using Hermes learning / `skill_manage` to "fix" or evolve
> **stock** pstack skills inside the plugin install (including namespaced
> `pstack:…` skills). Plugin updates collide with those edits. Put improvements on a tap, a fork, or local skills instead.

### External skills the playbooks name

Some playbooks ask for a skill this package does not ship. Install it from your own skill source if you want the full pass. When one is absent the playbook records that pass as incomplete instead of pretending it ran: an absent `deslop` leaves the slop-strip pass incomplete, and an absent control skill leaves the live verdict incomplete when one is required.

| Skill | What it adds |
|---|---|
| `deslop` | A slop-strip pass over prose before commit or review |
| `control-ui` | Driving a browser, Electron or web UI for live proof |
| `control-cli` | Driving a CLI or TUI for live proof |

> [!WARNING]
> Keep the hermes vocabulary when editing skills — `delegate_task`,
> `clarify`, `session_search`, `hermes cron`, `hermesbot`. The security
> scanner and the narrower `HERMES_ADAPTATION_BANS` check still run, but the
> delegation/transcript vocabulary lists are intentionally empty
> (`--vocab-only` is a no-op). The mapping is guidance, not gate-enforced:
> a skill that instructs Cursor-style `Task` subagents or `AskQuestion`
> will silently mislead the agent on hermes.

## Reporting problems

Read [SECURITY.md](../SECURITY.md) first — it defines what belongs to this port
versus upstream. In short: port behaviour (adaptations, exclusions, config,
install) → this repository's issues; a hermes defect that reproduces with the
plugin disabled → `NousResearch/hermes-agent`; an original Cursor-plugin bug
that reproduces without this port → `cursor/plugins`.

## See also

- [standalone-decisions.md](standalone-decisions.md) — standalone decisions
- [agent/README.md](agent/README.md) — agent deep ops
- [AGENTS.md](../AGENTS.md) — always-on repo contract for contributors


<!-- /coderabbit-ai-generated:v1 -->