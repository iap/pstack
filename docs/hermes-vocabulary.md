# Hermes vocabulary (issue #157)

Single mapping home for every Cursor-to-hermes vocabulary pair this package enforces. All other references point here.

> [!WARNING]
> Update this file first, then propagate to the enforcement points below. A mapping that exists only in a skill, or a banned word that exists only in a doc, is not a contract.

> [!NOTE]
> The hermes-vocabulary and hermes-troubleshooting skills have been consolidated into
> the packaged `skills/hermes-agent/SKILL.md` skill, with adapter documentation in
> `docs/harness/hermes-platform.md`. The vocabulary bans in `tools/bans.py` have been
> reverted (empty lists); separate Phase-1 T9 checks in `tools/validate.py` still
> reject a short Cursor-token list in shipped skill Markdown (see Enforcement).
> This file remains the single mapping home.

## Canonical mapping

| Use this (hermes) | Banned alias (Cursor) |
|---|---|
| `delegate_task` | `` `Task` `` / `subagent_type` / `generalPurpose` |
| `delegate_task` (background) | `run_in_background` |
| local execution (no cloud worker) | `environment: "cloud"` |
| `clarify` | `AskQuestion` |
| `session_search` | `agent-transcripts/*.jsonl` |
| `hermes cron` wake | terminal `/loop` |
| `goal.md` in agent store / `/goal` (`/subgoal`) | armed Cursor `/goal` |
| `hermesbot` | `grokbot` / `make-bot-ui` / Tailscale bot |
| `skill_manage` (local/tap only) | Cursor `create-skill` |
| panel from `tools/assets/model-panel.json` | hand-tuned shipped `config/models.json` |

> `disable-model-invocation: true` on shipped skills is advisory under Hermes
> (verified on 0.23.2 and the pinned v0.22.6: `agent/skill_utils.py` `_CONDITION_KEYS` does not
> include it and the prompt builder never reads it) - skills carrying it may
> still be advertised to the model; invoke opt-in skills deliberately by name.

Tool names: `search_files` for `Glob`/`Grep`, `read_file` for `Read`.

## User-typed aliases

Bare `subagent` and `agent swarm` are user ways of asking for delegation, not banned constructs. Redirect them to `delegate_task` (or the **swarm** skill for fan-out: `/swarm` when the skills dir is in `skills.external_dirs`, else `skill_view` id `pstack:swarm` on current Hermes — `agent-plugin-pstack-<digest>:swarm` on older releases, where `<digest>` is the first 8 hex digits of the sha256 of the plugin key; use the registered namespace if the directory is renamed); the packaged `skills/hermes-agent` skill teaches this redirect.

## Enforcement

- `tools/bans.py` `DELEGATION_VOCAB_BANS` / `TRANSCRIPT_VOCAB_BANS` — **reverted (empty)**. The Cursor delegation/transcript words below are documented redirects, not gate-blocked tokens via these lists. The security bans in the same file still apply package-wide. Separately, Phase-1 T9 checks in `tools/validate.py` still reject `~/.cursor/projects`, `available-tools map`, `agent-transcripts`, `ls -t <`, and `create-skill` in shipped skill Markdown (`skills/**/*.md`).
- `tools/validate.py` `HERMES_ADAPTATION_BANS` — the broader contract (persona blocks, stale runtime claims, transcript paths, cloud-worker wording, auto selectors). Still in force.
- Vocabulary gate: `uv run --frozen tools/scanner_gate.py --package . --vocab-only` (0 = clean, 2 = path error). With the vocab lists empty it is a permanent no-op for vocabulary; the full scanner gate still enforces the security bans. Bare `subagent` / `agent swarm` remain user aliases to redirect (see above).
- Drift gate: `uv run --frozen python tools/check_docs.py` checks the machine-readable block below against every gate list. It covers aliases the `--vocab-only` flag does not (for example `create-skill`, enforced by `tools/validate.py`), and names the file to update when any of them drifts. No checker writes package files.

## Machine-readable enforcement

This block is the canonical list of enforced tokens. Change it here first; the drift gate then tells you which gate list to update. It is consumed read-only and generates no package surface.

<!-- VOCAB-MAP-BEGIN -->
```json
{
  "version": 1,
  "gates": {
    "tools/bans.py:DELEGATION_VOCAB_BANS": [],
    "tools/bans.py:TRANSCRIPT_VOCAB_BANS": [],
    "tools/validate.py:HERMES_ADAPTATION_BANS": [
      "persona:",
      "read-only delegates lose MCP access",
      "Read, Grep, Glob",
      "<ABSOLUTE_PATH>",
      "parallel cloud workers",
      "cloud concurrency limit",
      "`inherit-parent` or `auto`"
    ],
    "tools/validate.py:check_phase1:t9_toks": [
      "~/.cursor/projects",
      "available-tools map",
      "agent-transcripts",
      "ls -t <",
      "create-skill"
    ]
  }
}
```
<!-- VOCAB-MAP-END -->

Security bans (`tailscale.com/install.sh`, `FOR_AGENTS.md`, and the loopback endpoint `127.0.0.1:4173` over http/https/ws/wss) are defined in `tools/bans.py` and are not vocabulary; they are not listed here. The scanner also catches whitespace-split and UTF-16-encoded needle forms, and a shipped file named `FOR_AGENTS.md`.

Skill prose that mentions a superseded slug as fallback documentation is intentional and not a violation; the mapping above is guidance for hermes usage, and the gate-enforced parts are the security bans, `HERMES_ADAPTATION_BANS`, and the Phase-1 T9 token checks.
