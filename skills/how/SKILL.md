---
name: how
description: "Use for \"how does X work\", code walkthroughs before changing something, and placement / ownership / layering questions (\"where should this live\", \"which package owns this\", \"is this the right layer\"). Explains subsystem architecture, runtime flow, onboarding mental models. Use why for motivation."
disable-model-invocation: true
---

# How

Explore the codebase to answer "how does X work?" questions.

If the scope is ambiguous, state your interpretation and explore. The user can redirect.

## 1. Explain

Spawn one read-only `delegate_task` subagent that explores and explains in one pass. Set `model` from the `how explorer` line in the pstack model panel (`pstack-models.json` in the hermes config dir next to `config.yaml`) when it exists and is not `inherit-parent`; otherwise omit `model` so the seat uses the effective delegation model (`delegation.model` when set, else the model the delegation route supplies if any, else the parent chat model). If delegate_task rejects a configured entry, omit `model` for the seat and say so. Give it the user's question and this brief:

> You are writing an architectural explanation for a senior engineer. Explore the codebase and write an explanation that a senior engineer unfamiliar with this area could read and walk away with a solid mental model. They should understand the architecture well enough to start working in it confidently. You have read-only access to the codebase: inspect and report only. Never create, edit, or delete files.

## 2. Present

Present the subagent's output. Light edits for clarity or context from the conversation are fine. Do not substantially rewrite it.
