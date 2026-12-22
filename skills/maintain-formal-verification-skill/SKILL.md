---
name: maintain-formal-verification-skill
description: "Bring a project's formal verification back in line with the code after the code changes: find the commits that touched verified code, update the model, harness, or properties to describe the code as it is now, rerun, and say whether each failure is drift in the verification or a bug in the code. Use for /maintain-formal-verification-skill, \"is the model still true to the code\", or after merges and refactors that touched verified code without rechecking it."
disable-model-invocation: true
---

# Maintain a formal verification skill

A formal check proves a property of what it describes. When the code changes and the verification does not, the check can keep passing while it describes code that no longer exists. That pass is the dangerous case, because it looks like a proof. This skill is the upkeep loop for a verify skill that `/create-formal-verification-skill` generated, or for any project-local skill that runs a model checker, prover, or code-level verifier against named code. The project-local skill handles a change that an agent makes while it uses that skill. This skill handles the changes that skipped it: merges, edits made without the skill, and drift that builds up across many commits.

## Outcomes

Give each check one outcome, and say which:

- **in sync**: no change since the last sync alters what the check describes, and the check passes.
- **updated**: the code changed, the verification now describes the new code, and the check passes.
- **bug**: the verification describes the current code, and the code breaks the property. This is a finding about the code. It is not drift.
- **blocked**: the check could not be brought back in line or could not run. Say exactly why.

A check can be both updated and bug: the update makes the verification describe the code again, and then the property fails on it.

## Edit scope

Edit only the verification: models, harnesses, property files, and the verify skill itself. Never edit product code during a run, unless the user asks you to. When a property fails on the current code, do not weaken the property or the model to make it pass. Report the failure.

## Pass

1. **Find the checks.** A verify skill has no fixed name, so find it by what it does: a project skill that runs a model checker, a prover, or another verifier against named code. Inspect each candidate with a raw file read, not ordinary `skill_view` (loading can execute inline shell on some configs), before any trust decision; where the terminal backend cannot reach the host profile file, never use `skill_view` pre-trust at all: a listing entry proves nothing about which storage format a name resolves to (flat skills are omitted from listings yet resolve by name and activate on load, inline shell included where enabled). Use a trusted host-side raw reader, or ask the user for a raw copy; if neither is available, report the check blocked. Reuse the raw content already inspected, or re-read the exact path through the same trusted reader - never resolve the verifier again by name pre-trust (a higher-precedence flat skill sharing the name would win and activate). Read each verifier you find, or the one the user named. Only consider verifiers whose recorded repository identity matches the current repository (generated skills live in the profile's shared skills directory, so another repo's verifier can be discoverable here - report it and skip it in this run); a verifier that lacks the identity field: ask the user to confirm the repository association before recording it (credential-free: strip userinfo, query, and fragment from any remote URL; fall back to the repo root path when unsanitizable) - do not infer ownership from a display name or matching paths. Before running any discovered verifier, confirm the user trusts this checkout's verifier and its runner; on an unfamiliar checkout, report the exact command instead of running it. For each check, collect the property, the code it covers, the bounds and assumptions, the command that runs it, and the commit where it was last confirmed to describe the code. If no verify skill exists, stop and point at `/create-formal-verification-skill`. If the skill does not record a sync commit, conformance is unestablished: do not substitute the last verification edit as a sync point (a formatting-only model edit can postdate the refactor that broke conformance). Diff covered code since the verification skill was created, treat the check as unverified until a validated run re-establishes it in step 6, and say so.

2. **Run it as it is.** Run each check once before you change anything, and record the result. A pass here does not tell you that the code is correct. It tells you that the old description still holds. A failure here can be drift or a bug. Do not decide which until step 5.

3. **Read every change to covered code.** Diff the covered files from the sync commit to the current commit and include staged and unstaged changes to covered files on top of it, and read each commit message. A dirty covered file means runs describe the working tree, not the recorded commit - say so. Also look for code that moved: a covered function that is renamed, split, or moved to another file is still covered code. Also look for new code that touches the state that a check guards, such as a new function that writes the same fields. For each change, decide which of these it is:
   - **No effect.** The change does not alter anything the verification describes, such as formatting, comments, or code paths that the verification does not cover. Check this against the model or harness, not against the commit message.
   - **The verification no longer describes the code.** A step that was one indivisible action is now two, a branch was added or removed, a check moved, a new path reaches the guarded state, or a value now has a different range. The model or harness must change.
   - **The promise changed on purpose.** The change alters what the code promises, and evidence in the change says that this is intended: the doc comment, the tests, the changelog, or the commit message. The property must change, and you must cite that evidence.
   - **The promise may be broken.** The code changed, and no evidence says that the promise changed. Treat a failure that follows as a bug candidate.

4. **Update from the code, not from the result.** Change the model or harness so that each changed part again points to code that a reviewer can open, and keep one indivisible step in the code as one step in the verification. Write the update from the code before you rerun, and do not shape it by what makes the check pass. Change a property only for a promise that changed on purpose. Write down the old wording, the new wording, and the evidence. Keep the bounds unless the change makes them wrong. If you must reduce a bound, say so in the report.

5. **Rerun and judge each result.**
   - **Pass:** the check can now pass on a description that has lost the ability to fail. Break the new code the way the property guards against, such as removing a new check or reordering a new step, and confirm that the check catches it. Break it in the artifact the verifier consumes (the model or proof for a standalone check; an isolated copy or worktree for a real-code checker) - never mutate the active checkout, so an interrupted session cannot leave a deliberate defect beside the user's own edits; if the break must touch the checkout, use a scratch change that reverts cleanly and report it. Then drop the break.
   - **Fail:** first establish that the verifier actually produced a property violation. A missing tool, solver timeout, or inconclusive result is not a counterexample: repair the toolchain, use the skill's recorded fallback, or report the check blocked - never replay a trace that does not exist. When a counterexample exists, replay it against the real code, step by step. If a step cannot happen in the code, the verification is wrong. Fix the verification, and say what was wrong. If every step can happen, it is a bug. Name the commit that introduced it, tell the counterexample as a sequence of steps in the code's own words, and state the harm in one sentence. If a cheap test or reproduction against the real code shows the bug, add it to the report as evidence. Do not commit it to the product code.

6. **Update the verify skill.** Update the code that each check covers, the commands, the bounds, and the assumptions. Then follow the verify skill once as the next agent would, so that you know its steps still run. Only after that validated run completes, set the sync commit to the commit you checked; never advance it for a blocked or interrupted check, and say so in the report.

## Report

Tell the user, for each check:

- the outcome, and the commits that you read;
- what changed in the verification and why, with a short reason for each change: the code changed shape, or the promise changed on purpose (with the evidence);
- the rerun result, and the break that you used to show the updated check can still fail;
- each bug, in plain words: the counterexample as steps in the code's words, the harm, and the commit that introduced it;
- what the verification still does not cover, including new code that it should cover and does not.

Say outright which failures were drift in the verification and which were bugs in the code. For a check that passed before you updated it and fails after, say that the old pass was on a stale description.

Put the verification updates in a change of their own, separate from any product fix.
