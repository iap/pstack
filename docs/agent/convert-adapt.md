# Adapt and verify (standalone)

Single home for changing the package. Layout paths:
[layout.md](layout.md). Standalone decisions:
[standalone-decisions.md](../standalone-decisions.md). The upstream
converter (`tools/convert.py`) was retired in #156; there is no rebuild
or re-pin step. Full instruction audit: #159.

## Work loop

```sh
# 1. Edit the package surfaces directly (plugin.json, skills/, config/,
#    README.md, LICENSE), plus tools/, docs/, …
# 2. Must exit 0 (chained: a failed sync stops the gate):
uv sync --locked && \
uv run --frozen tools/validate.py && \
uv run --frozen pytest -q && \
uv run --frozen ruff check tools && \
uv run --frozen python tools/check_docs.py
```

Then:

1. Package-shaped → [Verify](#verify).
2. Scope changes → link the tracking issue (#156 sub-issues; docs audit
   #159, poteto extraction #158).

Poteto checkers: see [CONTRIBUTING Setup](../../CONTRIBUTING.md#setup)
(`bun run test` / `typecheck` from `skills/poteto-mode/scripts/`).

## Hermes vocabulary

Speak **hermes** in package output, docs, and tooling. The table below is
guidance, not a complete gate list: the live adaptation check is
`HERMES_ADAPTATION_BANS` in `validate.py`, the Phase-1 T9 checks cover
Cursor discovery tokens, and the delegation/transcript token lists in
`tools/bans.py` are empty (reverted), so `scanner_gate.py --vocab-only` is
a no-op. `scanner_gate.py` enforces the security bans, not adaptation.
Single mapping home: [hermes-vocabulary.md](../hermes-vocabulary.md).

| Use | Banned alias |
|---|---|
| `delegate_task` | `Task` / `subagent_type` / `run_in_background` / `environment: "cloud"` |
| `clarify` | `AskQuestion` |
| `session_search` | `agent-transcripts/*.jsonl` |
| `hermes cron` wake | terminal `/loop` as the mechanism |
| `goal.md` in agent store | armed Cursor `/goal` |
| `hermesbot` | `grokbot` / `make-bot-ui` / Tailscale bot |
| `skill_manage` (local/tap only) | Cursor `create-skill`; never stock plugin mutation |
| panel from `tools/assets/model-panel.json` | hand-tuned shipped `config/models.json` |

## Verify

Prove the **built package** on hermes — not Cursor IDE dual-load.

1. `validate.py` on the edited tree — always.
2. Doctor: branch `hermes plugins doctor "$PWD" --ci`; installed
   `hermes plugins doctor pstack --ci` **outside** this repo.
3. Optional: load `poteto-mode` per [USING.md](../USING.md). Clean doctor +
   stock package failure → hermes harness issue, not a silent skill rewrite.
4. Publish (CI): a signed `v*` tag plus the dispatched `release` workflow is
   the only publishing path; nothing is published from a branch.

Validate runs static → gold manifest → gold load → doctor → repo YAML.
The doctor stage is a read-only capture, not a package failure; the sequence
also covers the hermes adaptation contract and model-panel consistency.