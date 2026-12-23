---
name: arena
description: "Spawn N parallel candidates at the same task, pick a base, graft the strongest parts of the losers into it. Use for /arena, 'arena this', 'throw it in the arena', or when one attempt at a non-trivial artifact would lock in the wrong shape."
disable-model-invocation: true
---

# Arena

Open a todolist with one entry per phase (Frame, Fan out, Cross-judge, Pick, Graft, Verify) before launching anything.

## Phase A: Frame

Every candidate gets the same prompt, so the prompt is the contract.

1. State the artifact each candidate is producing.
2. Derive the rubric, 3-6 concrete gradeable criteria for what success looks like on *this* task. It is the picker's tool in Phase D. Candidates only see the task.
3. Load this package's `hermes-agent` skill and follow its `Delegation decision` section before dispatch: `skill_view` id `pstack:hermes-agent` on current Hermes, `agent-plugin-pstack-<digest>:hermes-agent` on older releases, or the installed package's `skills/hermes-agent/SKILL.md` on a `skills.external_dirs`-only install (never a bare `hermes-agent` lookup, which can resolve to the host's bundled skill). Resolve the requested roles `arena runners` and `arena cross-judge pool` through that section and send only fields the current `delegate_task` schema lists. Keep the configured `arena runners` list length authoritative when the line exists: one runner per entry, and a configured `inherit-parent` entry requests no per-task route. If the panel or that line is missing, spawn three runners with no per-task route. Spawn more for multiple design directions, and repeat one model when the work is generation-bound, not judgment-sensitive. When a distinct model family was requested but effective models collapse, cannot be confirmed, or are only different versions of one family, mark diversity incomplete; do not treat those seats as independent.
4. Give each candidate its own output location (a git worktree where possible, otherwise a scratch directory under the system temp (`arena-<slug>/candidate-<n>/`)), per the **separate-before-serializing-shared-state** principle skill.

## Phase B: Fan out

Spawn all N subagents in one message with background execution, each with the task, the path to the shared grounding, its own output path, and instructions to produce the artifact and a short rationale naming the alternatives it considered and what it rejected.

If a candidate produces no output, proceed with N-1 and note the dropout.

## Phase C: Cross-judge

After all Phase B candidates complete, resolve the requested judge role `arena cross-judge pool` through the same `Delegation decision` section. Prefer a different effective model family from the parent's when the route can be confirmed. Spawn one judge subagent instructed to work read-only. It sees the rubric and the candidates by path label, scores each criterion, and recommends a base with rationale. It runs in parallel with the parent's reading in Phase D, not with the candidates themselves. Don't spawn the judge while candidates are still writing.

## Phase D: Pick a base

Read every candidate end to end before picking.

Score each candidate against the rubric criterion by criterion, not on holistic feel. Compare against the cross-judge. This agreement is between your pick and the judge's, so record your effective model and the judge's effective model. Runner models are not part of this comparison. Agreement on the base confirms the pick only when those two effective models are confirmed to belong to different model families; if they share one model, are different versions or effort variants of one family, or the family cannot be established, agreement is not an independent check and carries no extra weight. Disagreement means one of you is biased or the rubric was ambiguous. Read both rationales before deciding.

Pick the base on which candidate a future maintainer can extend most easily without breaking invariants. Prefer the cleaner boundary or smaller API when two feel tied, per the Laziness Protocol.

Record the pick and the reason in a short synthesis note alongside the base artifact, including the cross-judge's verdict.

## Phase E: Graft

Walk each losing candidate once more and identify what is worth porting into the base. The signal is usually one or two things per candidate, not most of it.

Fold each graft in by hand, per the **redesign-from-first-principles** principle skill. Don't paste mechanically. The result has to remain coherent under one mental model.

Record what was grafted, from which candidate, and what was rejected and why.

When N candidates converge on the same shape, that is a strong agreement signal. Note the convergence in the record and ship the consensus shape. No graft is needed. When N candidates wildly diverge, Phase A was under-specified. Reframe and re-run rather than averaging the divergence.

## Phase F: Verify

The synthesized artifact has to hold up under the same scrutiny as any other output, per the **prove-it-works** principle skill.

If verification surfaces a problem the arena did not catch, either Phase A was wrong (re-frame and re-run) or one candidate caught it and you missed the graft (go back to Phase E). Don't paper over.

## Outputs

One synthesized artifact. One short synthesis note alongside, naming the base, the grafts (with source candidate), the rejections, the dropouts if any, and the verification result.
