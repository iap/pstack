---
name: swarm
description: "Fan out N parallel workers, drain them, and return one report. Use for /swarm, 'swarm this', or parallel coverage, races, gauntlets, and exploration."
disable-model-invocation: true
---

# Swarm

## Start

Open a todolist with one entry per phase before launching anything.

1. Frame
2. Fan out
3. Aggregate
4. Report

## Phase A: Frame

1. State the done predicate and the artifact or report the swarm must return.
2. Choose the shape. Partition into slices, race N workers on identical briefs, or mix both. For a race or mixed shape, declare `first pass`, `rank all`, or `best-of` before spawning.
3. Load this package's `hermes-agent` skill and follow its `Delegation decision` section before dispatch: `skill_view` id `pstack:hermes-agent` on current Hermes, `agent-plugin-pstack-<digest>:hermes-agent` on older releases, or the installed package's `skills/hermes-agent/SKILL.md` on a `skills.external_dirs`-only install (never a bare `hermes-agent` lookup, which can resolve to the host's bundled skill). Resolve the requested role `swarm workers` through that section and send only fields the current `delegate_task` schema lists. For a model race, name each arm's requested model up front and report the effective model from each result; if the effective models collapse or cannot be confirmed, flag the race diversity as incomplete.
4. Give each worker its own writable output when it writes. When workers verify or measure commits, each brief names the exact SHAs. A measurement brief also names the method (sample count, what one sample is, order). The worker records both in its result.

## Phase B: Fan out

Spawn all N workers in one message with `delegate_task`, using the route from step 3 only when the current schema exposes it. If the live schema's `max_concurrent_children` is below N, split the fan-out into sequential calls per the `Delegation decision` section; never drop a slice silently. Give each worker its own worktree when it writes, and require its report to name the worktree and the commit or artifact it produced.

Every brief stands alone. Include the goal, scope, exact slice or race arm, how to verify, and what to report. Reports use `PASS`, `ISSUES`, or `BLOCKED` with evidence. A worker that can prove a defect reports `ISSUES` and lists every issue it can prove, not only the first.

If a worker drops out, proceed with N-1 and note it.

## Phase C: Aggregate

Read the terminal results. Drop a result that does not record the SHAs and method its brief names, and respawn that worker once. After a second miss, record a gap. A gap does not count as a pass. For coverage, every required slice needs a result. For a race, apply the selection rule declared up front (first pass, rank all, or best-of) before integrating anything: losing candidates are not gaps. For writing briefs, inspect each selected or accepted output in its worktree, integrate it into the target checkout, and verify the integrated artifact. A PASS that was not landed is a gap, not completed work. Do not paste raw worker dumps.

## Phase D: Report

Return one consolidated in-chat report with a result table, issue one-liners, gaps or dropouts, and the race rule when used.
