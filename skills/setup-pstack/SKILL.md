---
name: setup-pstack
description: "Use for /setup-pstack: set pstack models and budget."
---

# Setup pstack

Write `pstack-models.json` in the chosen profile's hermes home (next to that profile's `config.yaml` — always resolve it as the `Path` reported by `hermes profile show` for that profile, never by appending to `HERMES_HOME`, which points at the profile itself in a named-profile session) - **outside** the plugin directory. pstack replaces the installed package on every `plugins update`, so a panel written inside the plugin tree is silently discarded, while a file beside `config.yaml` survives reinstalls. Profiles are per-device: this skill configures the local hermes install only.

## Steps

### 0. Choose the profile

Ask first, via `clarify` in the TUI (plain text question outside it). Offer these two options, in this order:

- `default — configure the current profile (recommended)`
- `poteto — create a new profile named poteto and configure it`

`default` is recommended: the panel applies to the running session immediately, with no new profile, gateway, or alias side effects. `poteto` is an isolated poteto-mode workspace (its own `SOUL.md`, skills, and budget), separate from default.

- **default:** ask the user (via `clarify` in the TUI, plain text when it is unavailable) to confirm which profile this session is running under (bare `hermes profile` reports the sticky profile, not necessarily a `hermes -p` session's profile, so never infer it from that output), then resolve the target home as the `Path` from `hermes profile show <confirmed-profile>`. Continue with the steps below unchanged, operating on that confirmed profile.
- **poteto, profile does not exist:** create a lean profile with `hermes profile create poteto --no-skills` - it gets no bundled skills and no cloned config; do not rely on credential mirroring without verifying it (Hermes mirrors the launch profile's `.env` keys best-effort by default, but a fresh profile was observed with an empty `.env` and a first-chat 401 on Hermes 2026.9.24, even though the model carried over): after creation, confirm presence only — check that the required provider key name exists in the target profile's `.env` (under the `Path` from `hermes profile show poteto`) with a name-only check such as `grep -c '^KEYNAME=' .env` or a non-empty test on the named variable, never reading or printing the file contents or values, and have the user add any missing key locally in that file (never paste keys into chat) before restarting. If creation fails, report the error and continue through the `default` branch with the user-confirmed current profile; the install and `hermes profile show poteto` steps here run only after creation succeeds. Before installing, follow the README install-scan section in full for the target profile (the `plugins.scan_on_install` override; check the actual nested `plugins` mapping, stop on conflicting or non-Boolean values or managed settings): scanning stays ON for fork/custom sources — never disable it for those. For the canonical `iap/pstack` source only, if Hermes blocks the install, explain the trusted-source workaround and get separate confirmation for the exact source and revision before setting the override (preserve any pin via `--ref <sha>`), restoring immediately win-or-lose per that section. Once created, install this package into it: `hermes -p poteto plugins install iap/pstack --enable --yes-deps` (the package repository; substitute your fork's identifier if you installed a fork), and confirm with `hermes -p poteto plugins list` that pstack is enabled (that listing is package-level; per-skill state is checked in the readiness step below). Resolve the target home with `hermes profile show poteto` and use its `Path`. The current session stays on the active profile, so say plainly that the panel applies once the user restarts under the new profile with `hermes -p poteto chat`. Do not offer `hermes profile use poteto` as an alternative: it only changes the default for future invocations and does not switch the running chat. Check skill discovery on the created profile before reporting skills missing: `hermes -p poteto skills list --enabled-only` shows which filesystem skills will load for that profile (plugin-registered skills such as `pstack:poteto-mode` are not in this listing; check them as described in the readiness step below). Only if `poteto-mode` is unavailable through all routes, tell the user to first repair what the readiness checks found (install, package enablement, or target-platform skill enablement) in the existing poteto profile, then re-run setup from a session where it loads - `/pstack:setup-pstack` on plugin installs, `/setup-pstack` only on filesystem/external installs - choosing the poteto profile (or create it with `hermes profile create poteto --no-skills` and install this package) before expecting poteto-mode playbooks.
- **poteto, profile already exists:** never delete or recreate it silently, and do not reuse it unasked. Ask (via `clarify` in the TUI, plain text when it is unavailable): `use existing poteto profile (recommended)` or `stop — I will delete it for a fresh one`. On use-existing, target home is its `Path` from `hermes profile show poteto`. If the user wants a fresh poteto profile, stop: tell them to close this session first (deleting the profile you are running under removes its home and locally installed skills), delete it from another session (`hermes profile delete poteto`), and re-run this skill from a profile that has `setup-pstack`.
- **Target profile readiness (either poteto case):** before writing any panel, verify by name that a panel consumer is discoverable in the target profile — primarily `poteto-mode` or `how`, via any supported route: filesystem skills (`hermes -p poteto skills list --enabled-only` lists filesystem skills only, not plugin-registered ones - run it with the target session's platform environment, clearing inherited `HERMES_PLATFORM` and `HERMES_SESSION_PLATFORM` when the target CLI will have none), plugin-registered skills (e.g. `pstack:poteto-mode` when pstack is installed as a plugin — `hermes -p poteto plugins list` proves pstack is enabled but reports package-level status only, so also require `hermes -p poteto plugins doctor pstack --ci` to exit 0 when run from outside any `pstack` checkout (otherwise it can validate the checkout instead of the installed package), confirm `hermes -p poteto config get skills` does not list the route's name - `pstack:poteto-mode` for the plugin route, `poteto-mode` for filesystem or external routes - under `disabled:`, and check `platform_disabled:` for every route (filesystem skills included), only for the platform the target session will actually run on — the documented restart is a CLI session (`hermes -p poteto chat`), which filters by `HERMES_PLATFORM`, then `HERMES_SESSION_PLATFORM`, only when set, so do not reuse the setup session's platform or a TUI source label, and ask which platform if the user intends a gateway instead — since an enabled plugin can still have that skill disabled by either), or `skills.external_dirs` pointing at a pstack skill tree. Do not require `setup-pstack` itself in the target — the current session writes the panel without it. If `poteto-mode` is missing but another panel consumer (e.g. `how`) is discoverable, allow setup and warn that `poteto-mode` is missing. If the listing shows the consumer only with a `project` source, tell the user it is project-scoped and will not follow them to other directories until a profile-wide copy is installed. A named skill is only provable from `skills_list` inside a session under that profile: if the consumer name for the route you accepted is absent after the restart (`poteto-mode` for the filesystem route, `pstack:poteto-mode` for the plugin route), treat the panel as orphaned; repair install/enablement in that profile first (per the readiness checks), then re-run setup from a session where it loads - `/pstack:setup-pstack` on plugin installs, `/setup-pstack` only on filesystem/external installs. If the consumer is disabled for the target platform, enable it there first, since re-running setup does not enable it. Stop only when no panel consumer is discoverable there at all, and tell the user to install/enable pstack in that profile first — do not write an orphan panel that no playbook will read.

Every later step in this skill (load current state, write the config, confirm) operates on the target profile chosen here, not necessarily the active session's profile.

### 1. Detect available models

Enumerate the model slugs available in the **target profile** (step 0), not just this session: when the target differs from the active session, detect under it (`hermes -p poteto ...` reads that profile's providers/credentials; its catalog is the dependable source). Catalog presence alone is not confirmed access: accept a real slug only when access under the target profile's credentials is established; otherwise ask the user via `clarify` to confirm access in that profile or choose `inherit-parent`. If you cannot detect any for the target, ask the user to paste the slugs they have access to in that profile. Never write a real slug you have not confirmed is available in the target profile — a slug valid in the active session may be unavailable after `hermes -p poteto chat` loads the target's configuration. `inherit-parent` is always valid even though it is not a detected slug (hermes has no Cursor-style `auto` selector; it leaves the per-task model unset, so the delegation route picks the model - `delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model).

Also detect the stack tools in the **target profile's** environment - `command -v gh`, `command -v git`. Eligible sets (used for the offer in step 3a and the save check in step 4): `github` requires gh+git, `local` requires git. Probes count only when this terminal backend matches the target profile's launch context; if the target differs from the active profile, run the lookups in a chat launched under the target (or resume setup there) - if target results cannot be verified, defer the stack write rather than saving from this session's PATH. If no stack is eligible, report the missing tools and stop before writing. Never assume a binary, path, or remote exists.

### 2. Load current state

The default role-to-model mapping is the shape shown in step 5 below. If `pstack-models.json` already exists in the target profile's home (step 0), read it and treat its `budget` entry, its `stack` entry (when present and not `graphite` - a stored `graphite` is retired: read it as `github`, with restacks incomplete, and rewrite it on save), and its role values as the current choices. Otherwise start from these defaults. A stored `budget` of `unlimited` is retired (upstream dropped the label - no role runs above xhigh); read it as `large` and rewrite it on save. Do NOT try to recover an older in-package `config/models.json`: a plugin update replaces that file with the shipped default before this skill runs, so anything found there is the default rather than the user's saved choices, and copying it forward would silently discard their configuration. If they expected a configuration to still be there, tell them plainly that an update overwrote it and ask them to re-run setup-pstack. A line whose role is not in step 5 is from a retired role. Drop it.

### 3. Stack, preset, budget, map, and confirm

**Routing disclaimer (non-technical users):** Before any preset or role choice, say this plainly: "On stock Hermes, panel choices record intent only — the actual model follows `delegation.model` or the parent chat model. Panel slugs do not force a per-role model unless you are running the `advanced-delegation` plugin with per-role routing. If you just want to pick models without changing anything else, choose `inherit-parent` everywhere." This prevents the false expectation that changing the panel changes the model immediately.

**(a) Ask for a stack.** Prefer clarify over free text. Offer only stacks whose eligible set (step 1) was fully detected, in this order (recommended first: `github` when `gh` is present, else `local`; a stored `graphite` is retired and reads as `github`, never offered again), and name the stored stack when the rule records one.

- `github — gh chains only, no gt required (default)`
- `local — git-native frontier, no forge PR ops`

Semantics: `github` is the default policy - `gh` chains and PR operations only; `gt` is never invoked, and an absent `stack` field means `github`. A stored `graphite` value is retired: read it as `github` with restacks incomplete. `local` uses the git-native frontier (local branches only, no forge operations); gateway/tailnet access for `local` is the user's manual setup - never auto-install tools for it. The choice is stored as the panel's `stack` field (step 5); absent field means `github`.

**(b) Ask for a preset.** Prefer clarify over free text. Offer these three options with these exact labels.

- `frontier — strongest detected slugs (shipped defaults where detected)`
- `stealth/free — confirmed-free detected models only`
- `custom — choose per role`

Map the preset onto the 11 roles using detected slugs only (`inherit-parent` is always valid; never write an unconfirmed slug). `frontier` starts from the shipped panel - resolve it from the installed package root (the directory containing this skill's `skills/` tree) at `config/models.json` - and keeps a default only when it is detected, falling back to the same family's detected slug. If the shipped panel cannot be read, say so plainly and offer `custom` without changing the saved panel. `stealth/free` considers only detected slugs confirmed free: containing `:free` or `-free`, or matching `stealth/*` with provider pricing metadata showing zero input and zero output cost. Read that metadata from the target profile's Hermes model options (`model.options` RPC or authenticated `GET /api/model/options`): a provider row's `pricing[slug].input` and `.output` must both be `free` (zero per-token cost); a missing entry is unpriced, not free. If only the models.dev cache is available, read `models_dev_cache.json` in the target profile's home and require numeric zero for both `models[slug].cost.input` and `models[slug].cost.output` under the slug's provider. The `stealth/*` namespace alone is not proof of free access; exclude paid or unpriced stealth slugs (for example an unpriced `stealth/anthropic`). Record the confirmed-free candidates before mapping. Per role prefer a same-family free variant, else the highest-effort free slug (ladder below; ties go to the first detected); panel lists keep their shipped length, cycling distinct free slugs; a role with no confirmed-free candidate becomes `inherit-parent`. `custom` skips preset mapping and starts from the current table (step 2), edited per role in (e). On a re-run, a preset replaces role values wholesale - say so before applying.

**Free-model verification (non-technical users):** After computing the confirmed-free candidates, list them grouped by family with their verification source (`model.options` RPC / `GET /api/model/options` pricing entry vs `models_dev_cache.json` numeric-zero) so the user can audit the selection before it is applied. If a stealth slug was excluded as unpriced/paid, name it and the reason (missing pricing entry, non-zero input/output cost) rather than silently dropping it. This makes the `stealth/free` preset transparent instead of a black box.

**(c) Ask for a budget.** Prefer clarify over free text. Offer these three options with these exact labels, and name the current budget when the rule records one.

- `large — xhigh reasoning`
- `medium — high reasoning`
- `small — medium reasoning`

**(d) Apply it.** Build the working table from the preset mapping above (or, for `custom`, the skill defaults) - on a re-run a preset replaces role values wholesale, while `custom` keeps any role you changed by family, list, or alias (`inherit-parent`). On a fresh `custom` configuration every role starts as `inherit-parent` (the delegation route's model), so setting concrete slugs is what lets the budget's effort tiers apply. `large`, `medium`, and `small` set the effort token of every real slug, panel entries included, to `xhigh`, `high`, or `medium`. The effort token is the last token, or the one before a trailing `fast`, on the ladder `max` > `xhigh` > `high` > `medium` > `low`. If the result is not a detected slug, use the same family's detected slug with the highest effort at or below the target, else mark the role as needing a choice. For `stealth/free`, every rewritten slug and same-family fallback must also be in the confirmed-free candidates; if no confirmed-free same-family form is at or below the target, mark the role as needing a choice rather than substituting a paid, unpriced, or unconfirmed slug. An unsuffixed ID (no effort token, e.g. `anthropic/claude-opus-5.5`) cannot be lowered by rewriting: keep the ID and mark the role budget-unenforced in (e). `inherit-parent` does not change. So `small` turns `claude-opus-5-5-xhigh-fast` into `claude-opus-5-5-medium-fast`, and `gemini-4-neon-xhigh` into `gemini-4-neon-medium`.

**(e) Show the roles and confirm.** Show the chosen stack and every role with its model, marking any real slug not in the detected set as needing a choice, any unsuffixed slug as budget-unenforced (setup cannot apply the picked tier by rewriting an unsuffixed ID; the effective model and effort follow the Hermes delegation route - delegation config or parent inheritance, and an opt-in delegation backend may add its own named routes, so check its task schema before passing route arguments), and a stored stack whose tool vanished as needing a choice. Also list each line step 2 dropped.

**Diff view (if a panel already exists):** Before asking for acceptance, compare the *entire* saved object — `stack`, `budget`, and every role (including dropped/retired entries) — and show one line per field that differs: `stack: github → local`, `budget: large → medium`, `feature, refactoring: anthropic/claude-opus-5.5 → inherit-parent`, `arena runners: [claude-fable-5.2, claude-opus-5.5] → [gemini-4-neon, inherit-parent]`. If a dropped entry differs, show it too (e.g. `how critics: claude-opus-5.5 → (dropped)`). Only if the whole saved object matches byte-for-byte may you say "no write needed"; with an all-`inherit-parent` panel, changing `stack` or `budget` alone still changes the saved object, so never declare "nothing changed" from the role list alone. This lets non-technical users see exactly what will change before anything is saved.

**Role-to-purpose (non-technical users):** Show one-line descriptions beside each role so the user understands what each role drives:

| Role | Purpose |
|---|---|
| `feature, refactoring` | Default model for building or refactoring code; applies to most user tasks. |
| `bug-fix` | Model used for diagnosing and fixing defects. |
| `perf-issue` | Model used for performance investigation and optimization. |
| `hillclimb` | Model used for iterative refinement of a draft until it scores better. |
| `judgment and prose` | Model used for writing, editing, and reviewing text or prose. |
| `hardest tasks` | Model reserved for the most complex reasoning tasks. |
| `how explorer` | Model used to answer "how does X work" code walkthroughs; `inherit-parent` uses the delegation route's model (chat model only as fallback). |
| `arena runners` | **Array** — one subagent runs per entry, each attempts the same task; list length = attempt count. |
| `arena cross-judge pool` | **Array** — Arena judges entries; selects one whose model family differs from the parent when possible. |
| `swarm workers` | Default model for every swarm worker unless a race assigns another model per arm. |
| `interrogate reviewers` | **Array** — one reviewer subagent runs per entry; list length = review count. |

Ask whether to accept as-is or change specific roles, offering the detected models plus `inherit-parent` (this role uses the delegation route's model) as the options. A preset is a starting point: per-role edits here always win. Prefer clarify over free text. Panel roles (`arena runners`, `interrogate reviewers`) are lists — one subagent runs per entry, so the list length sets the count. `arena cross-judge pool` is also a list, but Arena selects one value from it whose model family differs from the parent's when possible. `swarm workers` is the default model for every worker unless a race or comparison assigns another model per arm.

### 4. Validate

The chosen `stack`'s eligible set (step 1) must be fully detected (a stored stack whose tool has vanished is marked as needing a choice in (e), never silently kept).

Every real slug written must be in the eligible set: the detected slugs for the target profile, plus any slugs the user explicitly provided after detection (step 1) — add those user-provided slugs to the eligible set rather than rejecting them as undetected. For the `stealth/free` preset, every slug produced by preset mapping or budget rewriting must also be in the confirmed-free set; a slug the user explicitly chooses in (e) is the only exception and wins. `inherit-parent` always passes. If a chosen real slug is in neither set, stop and ask again.

### 5. Write the config

Write `pstack-models.json` in the target profile's home (step 0, next to that profile's `config.yaml`), never inside the plugin directory - a panel stored with the package is lost on the next `plugins update`. One entry per role, using the same labels poteto-mode uses. Overwrite the whole file so re-runs stay idempotent. Shape:

```json
{
  "stack": "github",
  "budget": "large",
  "roles": {
    "feature, refactoring": "inherit-parent",
    "bug-fix": "inherit-parent",
    "perf-issue": "inherit-parent",
    "hillclimb": "inherit-parent",
    "judgment and prose": "inherit-parent",
    "hardest tasks": "inherit-parent",
    "how explorer": "inherit-parent",
    "arena runners": ["inherit-parent"],
    "arena cross-judge pool": ["inherit-parent"],
    "swarm workers": "inherit-parent",
    "interrogate reviewers": ["inherit-parent"]
  }
}
```
Panel roles (arena runners, arena cross-judge pool, interrogate reviewers) take an ARRAY; one subagent runs per entry, so the list length sets the count. `swarm workers` is the default for every worker unless a race assigns another model per arm.

### 6. Confirm

**Profile context indicator (non-technical users):** Restate the *confirmed* target profile (the exact name from `hermes profile show`, not a hardcoded `default`) and what happens next, before saying "done". Choose restart guidance by comparing that name with the active session's profile:
- if the target equals the active session profile: "Configuring profile: `<name>` — your current session. Changes apply to new sessions immediately; no restart needed."
- if the target differs from the active session profile: "Configuring profile: `<name>` — separate from your current session. Restart with `hermes -p <name> chat` for the panel to take effect."

Tell the user the rule was written for the target profile (name it) and that it applies to new sessions under that profile. If the target is a `poteto` profile the current session is not running under, add the restart command (`hermes -p poteto chat`). Re-running this skill updates it.

### 7. Offer a verification skill (optional)

Check whether the project has a way to drive the real app for proof (a `verify-*` skill, or an existing harness). If not, offer once: "want a project-local verification skill, so agents can drive the app the way a user does and prove changes work? I can generate one with the create-verification-skill skill." On yes, load it via `skill_view` with the id this session registers it under (`pstack:create-verification-skill` on current Hermes, `agent-plugin-pstack-<digest>:create-verification-skill` on older releases, or the bare name on a filesystem or external install) and follow it. When the target profile differs from the active session, do not generate it here: the generator writes into the active profile's skills. Tell the user to restart under the target profile (`hermes -p poteto chat`) and run the offer there. On no, move on without pushing.

### 8. Offer a formal verification skill (optional)

Check whether the project already has a formal verification skill (a project skill that runs a model checker, a proof, or another verifier against the code). If not, offer once: "want a formal verification skill, so agents can prove a key property of your code holds in every case in scope, not only the cases tests reach? I can generate one with the create-formal-verification-skill skill." On yes, load it via `skill_view` with the id this session registers it under (`pstack:create-formal-verification-skill` on current Hermes, `agent-plugin-pstack-<digest>:create-formal-verification-skill` on older releases, or the bare name on a filesystem or external install) and follow it. When the target profile differs from the active session, defer it the same way as step 7. On no, move on without pushing.
