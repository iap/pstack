# Model mapping (for now)

pstack records a requested model per role in your panel. The running rule
for turning that request into a `delegate_task` route is the shipped
`hermes-agent` skill, section "Delegation decision"; it is the single runtime
source. This page documents the panel and its defaults.

1. **Your panel** — `pstack-models.json` beside the hermes `config.yaml`
   of the profile you configure (written by `setup-pstack`; survives
   plugin updates; carries the requested model `roles`, the reasoning
   `budget`, and the `stack` preset). `setup-pstack` (registered `pstack:setup-pstack` on plugin installs; `/setup-pstack` on filesystem installs) first asks which profile: `default`
   (the current profile, recommended — applies to the running session
   now) or `poteto` (creates a lean `poteto` profile with
   `hermes profile create poteto --no-skills`, installs only this package
   into it, writes the panel under the `Path` reported by
   `hermes profile show poteto`, and applies after restarting with
   `hermes -p poteto chat`; an existing `poteto` profile is only reused
   after the user confirms it, and declining the new profile falls back
   to `default`). Each profile keeps its own panel, and profiles are
   per-device: setup configures the local hermes install only.
2. **The shipped panel** — `config/models.json` inside the package. A documented
   reference of the defaults, re-verified against the provider catalog by
   `model-drift-watch`; skills do not read it at runtime.
3. **The effective route** — the `hermes-agent` skill's "Delegation decision"
   reads the live `delegate_task` schema. On stock Hermes there is no
   per-task `model` field, so a panel role does not change the route: the
   effective model is `delegation.model` when set, else the model the
   delegation route supplies if any, else the parent chat model. On
   `advanced-delegation`, a role maps to the live `option` (`model_map`) or
   `profile` (`profile_routes`) enum only when the session's schema exposes
   it; otherwise the backend default or parent route applies. Every result
   reports its effective `model` (and `route` when backend-routed), which is
   what you compare with the requested role.

The upstream Cursor-family names (`claude-opus-5-5-xhigh-fast`,
`gemini-4-neon-xhigh`) survive only as effort-tier examples in
`setup-pstack`; the mapping below is the shipped panel's provenance for all
upstream names.

## Upstream name → hermes-side default

| Upstream name in the method text | Roles it defaults | Hermes-side default, for now |
|---|---|---|
| `claude-opus-5-5-xhigh-fast` | `feature, refactoring`, `bug-fix`, `perf-issue`, `hillclimb`, `hardest tasks`, `judgment and prose`, `swarm workers`, `arena runners`, `arena cross-judge pool`, `interrogate reviewers` | `anthropic/claude-opus-5.5` |
| `claude-fable-5-2-high` | `arena runners`, `interrogate reviewers` | `anthropic/claude-fable-5.2` |
| `gemini-4-neon-xhigh` | `arena runners`, `arena cross-judge pool`, `interrogate reviewers` | `google/gemini-4-neon` |
| `auto` / `inherit-parent` | `how explorer`, any role set to `inherit-parent` | no per-task route requested; the **hermes-agent** skill's "Delegation decision" resolves the effective delegation model |

The `vendor/model` values are ids from the provider catalog the tooling checks
against (OpenRouter); the weekly `model-drift-watch` workflow re-verifies every
configured slug and opens a tracking issue when one leaves the catalog. The same
workflow watches the upstream side: `tools/slug_drift.py --upstream`
reads upstream pstack's setup skill (`cursor/plugins` `main`, or a pinned
`--upstream-ref`; `--upstream-file` for offline runs) and opens one tracking
issue for every model family this table does not map. Effort suffixes
(`-xhigh`, `-high`, `-fast`, ...) are normalized away, so an upstream budget
change is not drift. **This mapping is provisional ("for now")** - it moves when
upstream renames models or the panel is refreshed, and `setup-pstack` lets you
override every row.

## The shipped panel

`config/models.json` (shipped defaults at package root; 11 roles):

| Role | Default |
|---|---|
| feature, refactoring | `anthropic/claude-opus-5.5` |
| bug-fix | `anthropic/claude-opus-5.5` |
| perf-issue | `anthropic/claude-opus-5.5` |
| hillclimb | `anthropic/claude-opus-5.5` |
| judgment and prose | `anthropic/claude-opus-5.5` |
| hardest tasks | `anthropic/claude-opus-5.5` |
| how explorer | `inherit-parent` |
| arena runners | `anthropic/claude-fable-5.2`, `anthropic/claude-opus-5.5`, `google/gemini-4-neon` |
| arena cross-judge pool | `anthropic/claude-opus-5.5`, `google/gemini-4-neon` |
| swarm workers | `anthropic/claude-opus-5.5` |
| interrogate reviewers | `anthropic/claude-fable-5.2`, `anthropic/claude-opus-5.5`, `google/gemini-4-neon` |

## Stacks

`setup-pstack` asks for a stack after detection, before the model preset.
Only stacks whose tools were detected in the target profile are offered
(`command -v`); the choice is stored as the panel's `stack` field.

- **`github`** (default) — `gh` chains and PR operations only; `gt` is
  never invoked.
- **`local`** — git-native frontier (local branches), no forge PR
  operations. Gateway/tailnet access is manual user setup, never
  auto-installed.

Absent `stack` field means `github`. A saved `graphite` value is retired
and resolves as `github` with restacks incomplete.
The canonical policy text lives in `docs/agent/portable-defaults.md`;
playbooks carry the short form.

## Presets

`setup-pstack` (registered `pstack:setup-pstack` on plugin installs; `/setup-pstack` on filesystem installs) asks for a preset after detection, then a budget; per-role
edits at confirmation always win over the preset. Only slugs detected in the
target profile are ever written (`inherit-parent` is always valid).

- **`frontier`** — the shipped panel above, kept only where that slug is
  detected in the target profile; otherwise the same family's detected slug
  (highest effort at or below the budget tier).
- **`stealth/free`** — confirmed-free detected slugs only: slugs containing
  `:free` or `-free`, or a `stealth/*` slug whose provider pricing metadata
  shows zero input and zero output cost. Read that metadata from the target
  profile's Hermes model options (`model.options` RPC or authenticated
  `GET /api/model/options`): a provider row's `pricing[slug].input` and
  `.output` must both be `free`; a missing entry is unpriced, not free. If
  only the models.dev cache is available, require numeric zero for both
  `models[slug].cost.input` and `models[slug].cost.output` in
  `models_dev_cache.json`. The `stealth/*` namespace alone is not proof of
  free access; paid or unpriced stealth slugs (such as an unpriced
  `stealth/anthropic`) are excluded. Per role: a same-family free variant
  when detected, else the highest-effort free slug (ties: first detected);
  panel lists keep their shipped length, cycling distinct free slugs; a role
  with no confirmed-free candidate becomes `inherit-parent`.
- **`custom`** — no preset mapping; start from the current table (or
  all-`inherit-parent` on a fresh configuration) and choose per role.

Budgets are `large` (xhigh), `medium` (high), and `small` (medium), matching
upstream. The retired `unlimited` label reads as `large` and is rewritten on
save: no role runs above xhigh. An unsuffixed ID (no effort token) cannot be
lowered by rewriting - it is kept and shown as budget-unenforced. For
`stealth/free`, preset mapping, budget rewrites, and same-family fallbacks
stay inside the confirmed-free set; if no confirmed-free same-family form
fits the budget, the role is marked as needing a choice rather than given a
paid, unpriced, or unconfirmed slug. An explicit per-role choice at
confirmation wins. Per-task
routing verified on Hermes 0.23.2 (source audit + live probe) and at
v0.22.6 (source audit): the stock `delegate_task` schema has no
per-task `model` field, and the only bundled delegation backend (`default`)
routes every child from the `delegation` config section - a live probe
requesting `subq-savant-latest` per task still ran the child on the
configured `subq-savant-1.4`. When the delegation route supplies no model
(even behind a custom endpoint), the child inherits the parent model ID:
set `delegation.model` to an ID the endpoint serves when it differs.
Panel slugs are therefore recorded intent on stock Hermes. Named-route
selection exists via the official opt-in `advanced-delegation` plugin
(`model_map` selects a named route with the task's `option`;
`profile_routes` selects a profile with `profile`; needs Hermes >=0.22.5,
installed per profile) - not bundled or enabled by default, and never a
raw slug. Guarded live by the `delegate_routing`
smoke check in [iap/pstack-eval](https://github.com/iap/pstack-eval).

## Example `pstack-models.json`

`setup-pstack` writes one entry per role and overwrites the whole file on
re-runs, so it stays idempotent. A minimal user panel looks like:

```json
{
  "stack": "github",
  "budget": "large",
  "roles": {
    "feature, refactoring": "anthropic/claude-opus-5.5",
    "bug-fix": "anthropic/claude-opus-5.5",
    "judgment and prose": "anthropic/claude-opus-5.5",
    "swarm workers": "inherit-parent",
    "arena cross-judge pool": ["anthropic/claude-opus-5.5", "google/gemini-4-neon"]
  }
}
```

Run the `setup-pstack` skill to generate the full file (it detects the models
you actually have and applies the effort tiers); edit it directly for one-off
changes.

## Related

- `tools/slug_drift.py` — validates every configured slug against the live
  catalog; `--prose` also scans skill text for stale slug mentions.
- Panel storage: kept outside the package so `hermes plugins update` never
  discards it.
