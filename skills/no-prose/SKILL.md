---
name: no-prose
description: "Audit unstructured agent-facing prose, replace enforceable rules with code, types, lints, and tests, and prune remaining text by blinded ablation. Use for /no-prose."
disable-model-invocation: true
---

# No prose

Audit unstructured agent-facing text in scope, replace enforceable rules with executable code, types, lints, or tests, and keep only prose that proves its value under blinded ablation.

Scope defaults to the repository root, or to the directories and files the caller names. Establish authorization before any edit: an audit-only request produces the inventory, classification, and report with zero edits or deletions; encoding and pruning run only when the caller authorized cleanup. When unsure which was asked, ask - never let an audit drift into edits.

## 1. Inventory and classify

List every unstructured agent-facing file in scope, including `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/**`, `.cursor/skills/**`, and architecture or spec docs. For multi-file audits, record each file's byte size and total bytes before and after edits. Classify each individual claim, not just whole files, into restates code or types, mechanically enforceable, or irreducible judgment call.

## 2. Enforce first and delete dead prose

Apply the **principle-encode-lessons-in-structure** skill before ablating any prose.

1. Delete claims that restate code, types, package scripts, or rules an existing linter or compiler check already enforces.
2. Convert remaining mechanically enforceable claims in scope into types, typed APIs, lints whose error messages name the replacement, or tests. Verify each new check fails on a real violation, then delete the replaced prose completely. Never leave duplicate prose beside the check.
3. Never delete an operational, runtime, or security rule based on a speculative sketch for code you did not inspect or edit. Keep operational, risk, and policy guardrails until real enforcing code exists and passes verification.
4. Shrink always-on root files such as `AGENTS.md` and `CLAUDE.md` to concise survivors that checks cannot catch. Keep task-specific judgment calls in on-demand skills or path-scoped rules instead of moving them into always-on root files.

If zero prose survives Step 2, or if you are reviewing a single short file whose only survivors are concise unencodable operational or policy guardrails, stop here and reply concisely without adding an ablation section or byte-count ceremony. When the caller only asked for an audit and pruned files across multiple docs, close with a brief next-step pointer to Step 3 for the surviving prose instead of padding the reply with an unrun plan.

## 3. Run a blinded ablation eval on surviving prose

Follow the [Eval playbook](../poteto-mode/playbooks/eval.md) of the **poteto-mode** skill for blinding and grading hygiene whenever surviving prose remains to justify.

1. Pick 1 or 2 representative real tasks from the repository, each with an objective rubric and automated stress or probe tests.
2. Pre-register the prune rule before running any arm. For example, drop the larger text set unless its median beats the smaller set by at least 2 points with no probe regressions.
3. Run 3 fresh isolated replicates per condition on clean commits that differ only in the text under test:
   - Condition A has the full current instructions and skills.
   - Condition B has domain-only instructions.
   - Condition C has minimal root instructions only, with zero skills and zero extra docs. Isolate it in a fresh profile/home with pstack disabled or absent and no `skills.external_dirs`, launched as a fresh top-level session from that replicate's sanitized checkout (if delegating, launch the delegating parent from the same checkout - never fan out across conditions from a parent running in the full checkout, whose workspace instructions Hermes embeds in child prompts before assigning worktrees), and verify both the skill listing and the effective prompt contain only this condition's instructions before accepting a replicate; exclude any replicate whose prompt cannot be verified.
4. Audit every run's raw transcript for actual file opens and leaks. Distinguish files the agent actually opened from files merely sitting in the system prompt, and flag any cross-condition read of git history, sibling branches, or other runs. A replicate with a leak or cross-condition read is invalid: discard and rerun it before grading - contaminated scores never feed the prune rule. Audit by session record (parent and delegate child sessions by ID from the run harness), never by topic search, which excludes subagent sessions from discovery.
5. Grade blinded diffs and built artifacts only. Strip branch names, commit SHAs, and agent notes before grading. Score with automated probe tests plus a separate judge model from another vendor, counterbalancing order for pairwise comparisons. Record the judge's effective model and each condition's: if the judge shares an effective model with any condition it scores, an independent-review check has failed, so its scores never feed the prune rule - get an independent judge or report the run inconclusive for pruning.

## 4. Report, prune by the rule, and encode failures

1. Report the scorecard across Conditions A, B, and C with medians, replicate spreads, probe pass rates, and byte sizes before and after.
2. List every doc and skill that was never opened, every leak or blinding defect found in transcripts or artifacts, and every case where extra text helped or hurt.
3. Delete every doc, rule, or skill that fails the pre-registered prune rule. Never rationalize keeping prose that missed the bar. Two limits on that rule: operational, risk, and policy guardrails are never pruned on ablation score alone - they go only when verified enforcing code replaces them. And bundle scores justify bundle-level decisions only: before deleting an individual rule, doc, or skill that a losing bundle condemns, confirm it with a one-factor ablation (that item alone removed) or keep it - a bundle loss cannot tell which item in the bundle deserved to go. Before applying any batch of confirmed removals, run the same blinded evaluation on the exact final corpus and require it to pass the pre-registered prune rule while preserving every previously passing probe - a probe regression vetoes the batch regardless of score; if it fails, retain the affected guidance or test a smaller batch, since two removals that each pass alone can regress together when they covered for each other.
4. Convert every recurring failure mode seen across replicates into a test, type, or lint instead of adding new prose.
