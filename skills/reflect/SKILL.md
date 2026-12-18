---
name: reflect
description: Spawn three parallel review subagents over the active transcript, surface learnings, and route each to a concrete edit on an existing skill. Use when the user says reflect.
disable-model-invocation: true
---

# Reflect

Mine the current conversation for durable learnings, then route them into skill edits.

## When to invoke

Invoke when the user says "reflect" or "/reflect". Skip when the conversation is trivial, off-topic, or already covered by an existing skill the parent followed correctly. One-offs are not learnings.

## Process

### 1. Locate the active transcript

The parent locates the current session via `session_search` (hermes stores sessions in its SQLite store; there are no JSONL transcript files). Query for the active conversation and take the most recent matching session id. If the exact session cannot be resolved, write a tight digest of the conversation and pass that instead.

### 2. Spawn three reviewers in parallel

One message, three `delegate_task` calls (role: `leaf`), with `model` set as below, `readonly: true`. Reviewers need MCP access for context lookups (tickets, chat threads, observability traces referenced in the transcript). Readonly on hermes restricts file writes only, so MCP access is unaffected; findings return through `delegate_task`.

Each reviewer and the synthesizer name a role line in the pstack model panel (`pstack-models.json` in the hermes config dir next to `config.yaml`). Set `model` to that line's value when the rule and the line exist. Leave `model` unset when the rule or the line is missing, or when the value is `inherit-parent`, so the delegate runs on the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model). If delegate_task rejects a configured slug, leave `model` unset for that spawn and say so.

| Lens | Role line | Default `model` | Prompt template |
|---|---|---|---|
| Judgment | `reflect judgment, divergent, synthesizer` | the line's value, else the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model) | `references/judgment-reviewer.md` |
| Tooling | `reflect tooling` | the line's value, else the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model) | `references/tooling-reviewer.md` |
| Divergent | `reflect judgment, divergent, synthesizer` | the line's value, else the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model) | `references/divergent-reviewer.md` |

Pass each template verbatim, substituting the Hermes session id or digest where marked. Reviewers return findings in the `delegate_task` response body.

### 3. Synthesize

One `delegate_task` call (role: `leaf`), using the `reflect judgment, divergent, synthesizer` line from the model panel (`pstack-models.json` in the hermes config dir next to `config.yaml`) (fallback: the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model)), `readonly: true`. The synthesizer's quality check includes spot-verifying citations, which can require MCP access. Readonly on hermes restricts file writes only, so MCP access is unaffected; findings return through `delegate_task`. Use `references/synthesizer.md` verbatim, with each reviewer's full output inlined where marked. The synthesizer returns a structured Accepted / Rejected / Backlog list.

### 4. Structural enforcement check

Sanity-check the synthesizer's Accepted list. For any item that would be enforced more reliably by a lint rule, script, metadata flag, or runtime check, move it from Accepted to Backlog. See the **encode-lessons-in-structure** principle skill.

### 5. Apply

Before applying any Accepted edit, present the synthesizer's full Accepted/Rejected/Backlog output to the user and wait for explicit approval. The user picks which subset to apply and may redirect routings. Skill changes affect every future agent in the org. Do not auto-apply.

Backlog items file to whatever devex / backlog tracker your team uses automatically. Only the Accepted list waits for approval.

For each approved Accepted item, follow the Routing field exactly:

- Trivial existing-skill edit (a one-line bullet, a tightened sentence, a stale fact corrected): parent does directly.
- Substantive existing-skill edit (a new section, a new pattern table, more than ~10 lines): follow the poteto-mode skill's `playbooks/authoring-a-skill.md` (and the **automate-me** skill) and run its draft / test / iterate loop. `skill_manage` is for local, tap, or forked skills only - never a stock plugin skill.
- `tune description: <skill path>` (the skill exists but didn't trigger when it should have): run the description pass in the poteto-mode skill's `playbooks/authoring-a-skill.md` (local, tap, or forked skills only).
- `new skill: <kebab-name>`: create it per the poteto-mode skill's `playbooks/authoring-a-skill.md` (a local skill, a tap, or a fork - never into a stock plugin). Do not invent the shape ad hoc.

If your environment ships a SKILL.md validator, run it on every touched skill before declaring done. Skip this step if it doesn't.

### 6. Summarize for the user

Short list, no preamble:

- Edits applied: `<skill path>`. What changed, one line each.
- New skills created: `<skill path>`. One line each (rare).
- Backlog filed to the devex tracker: `<issue title>` (`<tags>`). One line each.
- Dropped: one line per rejected finding + reason from the synthesizer.
