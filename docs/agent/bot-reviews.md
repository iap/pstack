# Bot reviews (SSOT)

Single source of truth for the Qodo + CodeRabbit review gate on `iap/pstack-hermes`:
flow, gate, policy, and the operational commands that drive them. This file absorbed
the former `review-ops.md` (2026-12 consolidation) so policy and commands cannot drift
apart. `CONTRIBUTING.md` § "Bot review gate (pre-merge mandate)" is the
contributor-facing short form and must stay consistent with this file.

## Non-negotiables

1. **Verify before changing.** A finding is a claim, not a fact. Reproduce it
   against the current head. Bots are sometimes stale, wrong about the symptom,
   or right about the symptom and wrong about the fix.
2. **Fix the defect, not the gate.** Never silence a check to go green: no new
   `# noqa`, no broadened regex, no deleted/skipped test, no loosened assertion.
3. **Never resolve threads manually.** Reply in-thread with evidence; the
   maintainer (or the bot's own trigger) resolves.
4. **CodeRabbit clean is SHA-bound.** A CodeRabbit verdict on an older commit is
   not clean; compare its commit with the current `headRefOid` before believing
   it. Qodo's open-PR review is recorded at its own commit and is not treated as
   a current-head verdict.
5. **One writer per file** ([dev-ops.md](dev-ops.md)): delegated workers may
   read, triage, and verify in parallel; only the branch owner edits, rebases,
   and pushes.

## Bot order

1. **Qodo [bot]** reviews the open PR automatically (on open / reopen /
   ready-for-review). Do **not** trigger Qodo manually for its initial review;
   an explicit re-review request after fixes is the bounded exception below.
   Triage its findings first. A new head can also draw an automatic re-review -
   observed on PR #230 at 18:16 UTC on `ffb8a85` after a push with no `@qodo` reply - so check every
   head for new findings. If such an automatic re-review is still unpublished on
   the new head, wait for it with the same bounded backoff as the initial review
   (cap ~15–20 min). Use the [Qodo polling procedure](#qodo-polling) to match
   its PR conversation comment's recorded SHA to `headRefOid`;
   on expiry without one, ledger `Qodo: no review on <head>`
   and proceed (fork PRs have no ledger: after the same wait, the maintainer
   passes `--allow-no-qodo-review` to `pr_merge_gate.py`), triaging any later
   finding before merge. The initial no-review timeout never waives findings
   that arrive later.
   Any Qodo re-review on the new head, automatic or explicitly requested (e.g.
   `@qodo fixed:` with a re-review request), opens the bounded wait for it as
   for the initial review (ledger it and proceed if it never arrives); dismissal
   replies (`@qodo false positive:` / `intentional:` / `rejected:`) never start
   a wait.
   At most two re-review cycles per head SHA; a further re-review request on that
   head escalates to the maintainer. Triage whatever Qodo raises the same way
   (same resolve-all gate) **before** any CodeRabbit review (step 2). Bot-1
   states are exact: a busy placeholder, billing/trial notice, or a comment
   without a certifying same-repo SHA for the current head is WAIT, never
   clean; findings posted only in the summary comment count even with zero
   review threads; a review recorded at any other commit is stale for this
   head. Bot 1 is clean for step 2 only when a substantive current-head
   review has no open findings (each fixed or answered with evidence and
   re-read in full) or the bounded wait expired into the ledger waiver.
   Qodo's head coverage is a machine-gate leg.
2. **CodeRabbit** (Bot 2) gets exactly one review trigger per PR, and only
   after Bot 1 is clean on the current head (step 1). `.coderabbit.yaml` keeps
   `auto_review.enabled: false` and `auto_approvals.enabled: true`, so a push
   never starts Bot 2 by itself; the trigger is the standing owner-authorized
   rule in [Standing trigger](#standing-trigger-one-review-after-bot-1).
   Probe `@coderabbitai rate limit` first (free, not a review trigger), then
   post exactly one whole-comment command: `@coderabbitai review` normally,
   or `@coderabbitai full review` on a release PR instead (definition there)
   - never both, and never a second trigger after fixes or on new heads. A
   rate-limited attempt consumes no review slot, so the one recovery retry
   after its ETA is still the single trigger; a second skip on the same head
   escalates. When the review runs, its findings drain in the closure round
   (step 4 of the Round loop) like Bot 1's. A clean review approves itself
   automatically once threads are resolved and pre-merge checks pass; an
   approval never replaces the merge gate. The machine gate cannot
   distinguish full from incremental runs, so the ledger row must attest the
   type and run id. Trigger rights are not configurable in
   `.coderabbit.yaml` (no such V2 key exists; verified against the schema) -
   do not add invented keys. Standing trigger:
   [below](#standing-trigger-one-review-after-bot-1).

## Bot-authored PRs (dependabot)

Bot-authored PRs are exempt from the standing Bot-2 trigger (no seat
reserved), so Bot 1 (Qodo) + CI + the unresolved-threads check carry it,
exactly like a human PR before its trigger fires. Do not spend review cycles
on unseated bot authors; assign a seat only if the CODEOWNER wants a
CodeRabbit review on bot PRs.

Observed on #210/#211 (Nov 2026), superseded by #235.

## Gate (merge requires ALL)

- Every finding from either bot fixed or answered (with evidence). The
  single standing Bot-2 review's findings drain like Qodo's (its ledger row
  attests incremental vs full and the run id; the gate cannot distinguish
  them); automatic approval is recorded separately and never substitutes
  for this.
- The single standing Bot-2 run is completed and ledger-attested (type,
  run id, conclusion), or a documented exemption (bot-authored no-seat) /
  maintainer disposition after recovery escalation. A green machine gate
  alone does not satisfy this: it passes with no Bot-2 run at all.
- Every review thread resolved.
- CI green + local gates pass. No check pending or failed.

Green CI alone is insufficient. A `skipping` CodeRabbit check is never a
clean verdict: before the standing trigger fires it is simply not yet
triggered; after triggering, a skipped result follows the recovery path in
["No verdict" states](#no-verdict-states-coderabbit); `pending` and `failed`
checks always block.

Stale changes-requested verdicts: the machine gate does not read review
decisions, so a superseded `CHANGES_REQUESTED` from an earlier round does not
block `pr_merge_gate.py` — but GitHub branch rules and watch-pr still see it.
When findings are fixed and threads resolved, ask the CODEOWNER to dismiss
*that specific review* (an approval from someone else does not supersede
another reviewer's blocking verdict) rather than re-requesting a routine
review; record the dismissal in the ledger. Bot 2's one trigger is spent,
so fixes are not re-reviewed by Bot 2.

One merge gate: ALL findings from both bots resolved - Bot 1 threads closed
via their own triggers, Bot 2 threads (from the single standing review)
closed via theirs, Qodo coverage of the current head (reviewed, or ledgered
timeout / fork override), CI green, local gates pass. A Qodo
cross-repo-conflict dismissal is *answered* but stays open by Qodo's design;
GitHub resolution (the maintainer's button / `resolveReviewThread`) closes
that thread, satisfying the gate - until the maintainer resolves it, it stays
an explicit open ledger item. If GitHub-side resolution is unavailable,
escalate as an issue; do not merge around it.

## Merge state and ruleset blockers

`mergeStateStatus` (`gh pr view --json mergeStateStatus`) decides whether the merge button works:

- `CLEAN` - mergeable; required checks and reviews are satisfied.
- `BLOCKED` - a required rule is unmet (required check missing or pending, unresolved thread,
  missing signature, approval rule). Read the ruleset instead of guessing.
- `UNSTABLE` - a non-required check failed or is pending; the merge may still be allowed.
- `DIRTY` - conflicts with the base branch; rebase and re-verify.
- `BEHIND` - the base moved under strict required checks; update the branch, then re-run the
  SHA-bound checks and the gate.

The `Master` ruleset (22198659) requires signed commits, resolved review threads, seven required
checks with a strict up-to-date policy, and an extra approval for unattributed changes; the admin
role may bypass for PRs - do not use that bypass. Auto-merge is a repository capability
(`allow_auto_merge`): when it is disabled, `--auto` fails - do not retry it, keep watching instead.
Merge with squash: the stack patch-id model assumes one commit per PR. The squash body is the
concatenation of the PR's commit messages (`COMMIT_MESSAGES`); the title is the single commit's
title for a one-commit PR, otherwise the PR title (`COMMIT_OR_PR_TITLE`). Commit messages must stand alone.

If a merge fails or the head moves (the API returns 405/409, or the PR flips to `BEHIND`): re-fetch
the head, update the branch when `BEHIND`, re-verify the patch (the patch-id rule in
`skills/poteto-mode/playbooks/shipping.md` step 3 - a changed patch voids the verdict), re-run the
local gates and the [SHA check](#sha-check) for both bots, re-run `tools/pr_merge_gate.py <n>`, and
retry once, pinning the head where the forge supports it (`gh pr merge --match-head-commit <sha>`).
A second failure is diagnosed, not retried.

## SHA-bound verdicts

A CodeRabbit verdict on an older commit is not clean. Compare `commit.oid` with
`headRefOid` before believing it. Qodo's open-PR review is recorded at its own
commit and is never treated as a current-head verdict.

## "No verdict" states (CodeRabbit)

- `skipping` - **no verdict, never clean.** Causes include: not yet triggered, no
  reviewable files, a paused review, a missing bot seat, too many files, or an
  incremental review skipped. A trigger followed by `skipping` does not by
  itself prove rate limiting; read the request response and the check-run
  lifecycle. Recovery is PR-wide (one retry total, never per head SHA):
  confirm the attempt consumed no review (rate-limit/skip response and no
  review comment or thread from it), correct the cause, recheck Bot-1 clean
  and release classification on the current head, then retry the same
  command once - rate limiting: check capacity and wait for the reported
  ETA first; seat/installation: retry only after the cause is fixed; no
  reviewable files: do not retry (see the tree guard below). If release
  classification changed since the attempt (ordinary vs release), stop and
  escalate without posting another command. A confirmed
  no-reviewable-files result takes no retry: record the maintainer
  disposition (Gate exemption) and proceed only with it. Ambiguous
  consumption or a second skip escalates to the maintainer.
- `neutral` - rate-limited or reviewed nothing. Run `@coderabbitai rate limit`
  (free, does not consume a review) and use the ETA it reports; there is no
  fixed cooldown to assume. Branch on the confirmed cause first: a response confirming no reviewable
  files (not rate limiting) skips the ETA path entirely and goes straight
  to the maintainer disposition above, with no retry. For confirmed rate
  limiting, record the ETA, wait, then use the single PR-wide recovery
  retry (only after confirming the rate-limited attempt consumed no
  review). Do not re-trigger without that confirmation, on any
  head. A second `NEUTRAL` escalates to the maintainer. The `gh` check bucket may still
  read `skipping`/`pending` while CodeRabbit is rate-limited; trust the request
  response over the bucket.
- `in_progress` that never moves — **paused**, not slow. After a run of new commits
  CodeRabbit posts a "Reviews paused" note and stops. For an owner-requested
  review, send `@coderabbitai resume` once; a paused review never times out.
  Prefer fewer, larger fix pushes over one commit per finding. A second
  consecutive pause on that same head escalates to the maintainer.
  The threshold is CodeRabbit's `auto_pause_after_reviewed_commits`; this repo
  does not set it, so the vendor default applies. Its own pause notice and its
  published schema disagree on the key's nesting
  (`reviews.auto_pause_after_reviewed_commits` vs
  `reviews.auto_review.auto_pause_after_reviewed_commits`) - check the current
  schema before setting it. Hitting the threshold is a signal that the round is
  churning: prefer fewer, larger fix pushes over one commit per finding.
- **The "applicable only when automatic reviews are paused" note is boilerplate.**
  Every manual-command reply carries it, rate-limited replies included. A pause is
  real only when the check stays `in_progress` and the pause note is posted.
- **Automatic reviews are disabled in this repo** (`.coderabbit.yaml`
  `auto_review.enabled: false`), so a push never starts a review. A stuck
  `in_progress` check can still be a pause; follow the pause recovery above.
  Do not send `resume` unless the stuck `in_progress` state is actually observed.

Quota for owner-requested reviews: they still consume the included-review
limit. Probe capacity with `@coderabbitai rate limit` (free) before asking;
if none is available, record the ETA in the round ledger and wait - a
rate-limited request consumes no slot, so retry the same command once after
the reported ETA. A second rate-limit on the same head escalates. Never
re-send because a verdict is slow - that is noise, not pressure. Automatic
approvals are enabled (`.coderabbit.yaml`): a clean review approves itself
once threads are resolved and pre-merge checks pass.

## Standing trigger: one review after Bot-1

This section is the CODEOWNER's standing request: exactly one Bot-2 review
trigger per PR, posted only after Bot 1 is clean (no open findings, each fixed
or answered with evidence - see step 1 - or ledger-waived)
on the current head. A **release PR** is defined mechanically by its diff:
a `plugin.json` version bump plus a matching new `## [X.Y.Z]` section in
`CHANGELOG.md`. On a release PR the single trigger is
`@coderabbitai full review`; no incremental trigger is also posted. On every
other PR the single trigger is `@coderabbitai review`. Bot-authored PRs keep
the no-seat rule above unless the CODEOWNER assigns one. Only the PR's
owner (or the branch-owning agent on their behalf) posts the trigger, and
at most one requested review is in flight repo-wide across devices.

1. Batch fixes first; drain Bot 1 on the current head (or ledger the
   timeout). Never trigger Bot 2 while Bot 1 is in WAIT or has open
   findings.
2. Probe `@coderabbitai rate limit` (free; not a review trigger); wait out
   any ETA. Recovery allowance is PR-wide, not per head SHA: at most one
   retry, only after confirming the failed attempt consumed no review
   (rate-limit/skip response and no review comment or thread from it) and
   rechecking Bot-1 clean and release classification on the current head.
   If release classification changed since the attempt, stop and escalate
   without posting another command (neither repeating incremental nor
   switching to full). Ambiguous consumption or a second skip escalates; a
   push never earns a fresh retry.
3. Post exactly one whole-comment command: `@coderabbitai review`, or
   `@coderabbitai full review` instead iff this is a release PR. Never post
   both, and never re-trigger after fixes, on new heads, or in closure -
   later Bot-1 re-reviews drain without restarting the sequence, and Bot-2
   findings from the single run drain by fix or evidence reply plus the
   bot's resolve trigger.
4. Wait for the verdict; never re-send while pending/in_progress. `resume`
   once only on an observed pause (stuck `in_progress` + pause note). Verify
   the result per [SHA check](#sha-check), including check-only results.
5. Drain findings in-thread, resolve via the bot triggers, and let automatic
   approval land when clean. Record the review type (`review` vs
   `full review`), run id, and conclusion in the ledger row - the machine
   gate cannot distinguish them. An approval never replaces the merge gate.

Head changes during Bot 2: record the reviewed head and mode at trigger
time in the ledger. If a push lands while the review is pending, evaluate
the completed verdict against the head it actually reviewed (SHA check):
drain its findings on the new head by reply/fix (the already-fixed class),
never call it clean on the new head, and get Bot-1 clean or ledger-waived
on the new head; the ledger records `Bot-2 verdict stale for current head
(reviewed <sha>), findings drained, no re-trigger`. If the run cannot be
tied to a reviewed head, or the push changes release classification
(e.g. adds a version bump after an incremental trigger), escalate to the
maintainer rather than triggering again. Batch fixes before triggering
(step 3) so this stays rare.

Known limits of the machine check (the rest stays human):

- "Qodo resolved" beyond "Qodo reviewed the head" is a human judgement: Qodo
  edits one comment in place, so its resolution state is not machine-readable.
- Edited or deleted comments change the audit trail; the gate reads current
  bodies only.
- Full vs incremental Bot-2 runs are indistinguishable to the machine gate
  (conclusion and provenance only); the ledger row's attested type + run id
  is the evidence, checked by a human.

## Round loop

1. Open PR; wait for Qodo's initial automatic review. Bounded wait only (poll with
   backoff, a few minutes to ~15–20 min): if it never arrives, ledger
   `Qodo: no review on <head-SHA>` (the gate's waiver form) and proceed. Absent
   coverage otherwise blocks at the gate. Never wait indefinitely, and never
   trigger Qodo to force a review.
2. Triage every Qodo finding (matrix below). Fix valid ones; reply on the rest.
   A busy placeholder, billing/trial notice, or no-SHA comment is WAIT,
   never clean; summary-only findings count even with zero threads; re-read
   the full edited comment body each poll, never `updated_at` alone. Any
   re-review on the new head - automatic or explicitly requested - opens
   the same bounded wait; dismissal replies never do. Triage whatever it raises
   before step 3. At most two re-review
   cycles per head SHA; a further re-review request on that head escalates.
3. Bot 2 (single standing trigger): only after step 2 is clean (or
   ledger-waived) on this head, trigger exactly one review per
   [Standing trigger](#standing-trigger-one-review-after-bot-1) -
   incremental normally, `full review` instead on a release PR. Confirm its
   verdict is current for the head ([SHA check](#sha-check)). Fixes after
   Bot 2 never re-trigger it; a verdict recorded against an older head is
   stale for a new head (drain per the Standing trigger head-change rule),
   never current-head clean.
4. Closure: drain both bots' remaining findings on the current head. Qodo
   can re-review a new head automatically, so a late Qodo review usually
   lands after CodeRabbit is already resolved - triage it here, in the same
   closure round, instead of restarting the sequence. Fixes are not
   re-reviewed by Bot 2 (its one trigger is spent), so drain them by fix or
   evidence reply plus resolve triggers; Bot 1 can re-review a new head
   automatically, so check every head for a published review before treating it
   as clean (step 1's bounded wait covers the rest). A
   new head starts the bounded Qodo wait again (step 2) but never a second
   Bot-2 trigger; a late finding on the same head never re-opens step 3.
5. Merge only when all gate conditions hold.

Use the same [Qodo polling procedure](#qodo-polling) for initial reviews and
re-reviews. A missing PR review object does not mean Qodo has not posted;
its findings normally appear in PR conversation comments. Finish the bounded
wait when a current-head comment appears or the wait expires, recording the
outcome in the ledger. Any finding that arrives later still gates merge.

Wait for Qodo's initial review - poll with backoff. Do not assume clean because
no comment arrived within an arbitrary minute, and do not treat a pre-push
"clean" comment as current. The Qodo wait is bounded: after several backoff
polls (~15–20 min) with no verdict, ledger `Qodo: no review on <head-SHA>` and
proceed. CodeRabbit's single triggered verdict is waited for (step 2); its
currency follows the SHA check below.

## Triage matrix (adjudication)

| Situation | Action | Evidence in the reply |
|---|---|---|
| Valid, in scope | Minimal fix + test that fails before / passes after | commit SHA, `file:line`, test name, gate output |
| Valid, out of scope | Do not widen the PR; open an issue and link it | issue link + why out of scope |
| False positive | No code change; correct the bot | counter-evidence: code path, test, or contract quote |
| Already fixed | No code change | commit SHA + current diff hunk |
| Outdated hunk | Re-check against head; reply on current code | head SHA + current `file:line` |
| Duplicate | Point at the canonical thread | thread / comment link |
| Blocked / product decision | Stop and ask the maintainer | the conflict, the options, the contract clause |

A finding names a symptom; the "Recommended Fix" is advisory. Reproduce the symptom
first, then choose the smallest correct fix. Reject a recommendation that conflicts
with the contract (hand-editing generated output, reintroducing Cursor vocabulary,
adding a lint ignore) even when the symptom is real. If the symptom is real but the
recommendation is wrong, fix it differently and say so in the reply.

## Reply format

Reply in the bot's thread, not as a standalone post. Summary-only findings
(Qodo summary comments with no review thread) are the exception: record the
evidence and disposition in a ledger row linked to the summary comment
instead - there is no thread to resolve. Start with the head SHA you
verified against, then:

- **What** - `file:line` + a short quote of the finding.
- **Why** - the reason tied to the contract, diff, or outdated hunk.
- **Evidence** - commit SHA, test name, gate output, or counterexample.
- **Verification** - commands run; state honest `not run` + cause if blocked.

Open with `<sha>: <verdict>` - `accepted` / `rejected` / `already fixed` /
`out of scope` - then the mechanism and the evidence. SHA first is not a
courtesy to the reviewer; it keeps a verdict SHA-bound per the round loop. No
preamble before either. Avoid generic phrases such as "already discussed" with
nothing behind them. If a reply cannot be posted, report that limitation
instead of claiming it landed.

Tone is part of the format, not decoration:

- **No thanks.** Never "thank you", "thanks", "great catch", "good find", or a
  thank-you mention of the bot. A finding is a claim to adjudicate, not a gift.
- **No emoji, no encouragement, no hedging.** Terse, technical, declarative.
  The reader is deciding whether to merge.
- **Address the claim, not the author.** "The classifier counted
  `import-failed` as available" beats "you are right that this is subtle".

```
Wrong   <sha> - thank you, this was a real contract mismatch.
Right   <sha>: accepted. main counted import-failed as available, so a loader
        that never ran was reported as exit 2. Fixed by a three-way
        loader_state; 14 tests cover the matrix.
```

## Thread resolution mechanics (why a reply alone is not enough)

Bots do **not** auto-resolve on a plain evidence reply. Each bot has its own
trigger; missing it leaves the thread open, which blocks the merge gate.

| Bot | To dismiss a finding | Trigger | Auto-resolves thread? |
|---|---|---|---|
| Qodo | Address it explicitly in plain language: `@qodo <reason>` (e.g. `@qodo false positive: ...`, `@qodo this is intentional: ...`) | Plain language at the start of the reply | Yes — Qodo classifies the dismissal (chat labels observed 2026-11-05 from Qodo's chat doc: False positive / Rejected / Deferred / Intentional; portal may show Fix later / Not specified), strikethroughs the finding, and, for ordinary findings, resolves + collapses the thread. Exception: when a cross-repo conflict is dismissed because its relationship is wrong or outdated, Qodo keeps the thread open so the relationship link remains visible. If no label is accepted, rephrase in plain language; escalate as open issue if still unresolved |
| CodeRabbit | Reply with evidence, then post `@coderabbitai resolve` as a **whole comment** (no other text) — as a reply in the thread it resolves only that thread; as a top-level PR comment it resolves **all** CodeRabbit threads on the PR | `@coderabbitai resolve` (whole comment) | Yes — per-thread when posted as a reply; all threads at once when posted top-level. `@coderabbitai approve` resolves all + submits approval (automatic approvals are enabled; a clean review also approves itself). Both must be whole comments. Caution: with automatic approvals enabled, top-level `resolve`/`approve` can also submit an approval once its conditions hold - verify the current-head verdict and pre-merge checks first, prefer in-thread `resolve` for routine cleanup, and never treat an approval as a substitute for the merge gate |
| GitHub (outdated) | When a push moves the lines, GitHub marks the thread `outdated` | "Resolve conversation" button / `resolvePullRequestReviewThread` GraphQL | Manual (maintainer or bot) |

Rules:
- An untagged reply (no `@qodo` / no `@coderabbitai resolve`) is treated as
  reviewer discussion: the bot does **not** act and the thread stays open. This is
  the #1 reason "replying in the bot chat didn't work".
- For CodeRabbit, `@coderabbitai resolve` must be the **entire comment** (no other
  text). Posted as a reply in a CodeRabbit review thread it resolves **only that
  thread**; posted as a top-level PR comment it resolves **all** CodeRabbit
  threads on the PR at once. The "whole comment" rule is the trigger — mixing it
  with evidence text makes CodeRabbit treat the whole thing as chat and skip the
  resolve. Use it only after every CodeRabbit finding is fixed or answered.
- For Qodo, address it in **every** follow-up message in the thread, including
  re-reviews (`@qodo I pushed fixes, can you review again?`). A re-review can
  raise new findings — triage them the same way, in the same resolve-all gate.
- Outdated threads (lines changed by a later commit) no longer describe current
  code. A commit mismatch identifies staleness but is not a prerequisite for
  confirming whether the finding applies — compare the finding against the code
  at `headRefOid`. Resolve them only after confirming on the thread that the
  finding does **not** apply to the current head; then ask the maintainer to use
  the "Resolve conversation" button / `resolveReviewThread`. Do not resolve a
  substantive finding this way, and do not resolve merely because the lines moved.

## Cross-check before merge (anti-double-reply)

Before merging, verify each finding has **exactly one** in-thread reply with
evidence. Common failure modes:

1. **Double reply** - evidence posted both in-thread and as a standalone PR
   comment. Keep evidence in the thread only; delete/retract the standalone one.
2. **Untagged reply** - reply posted without `@qodo`/`@coderabbitai resolve`;
   bot never acted; thread still open. Fix by re-posting the trigger correctly.
3. **Stale verdict** - bot's reviewed commit != `headRefOid`; a stale
   verdict cannot certify the new head, but its findings still need triage
   and resolution. A stale CodeRabbit verdict is drained by reply, never
   re-requested; a proven coverage gap escalates to the CODEOWNER for a
   documented disposition, never a second trigger.
4. **Outdated but unresolved** - thread marked outdated; resolve via the button
   (above) so it stops blocking the gate.

If a bot still does not mark a thread resolved after the correct trigger is used
(verified against the docs above), treat it as an open research item: capture the
PR/thread URL, the exact trigger used, and the bot's response (or silence), and
file an issue for deep research rather than merging around it.

## Loop budget and escalation

- Three rounds per bot with no new information → stop and ask the maintainer.
- Contradictory demands (bot A wants X, bot B wants not-X) → the contract
  decides; escalate rather than oscillate.
- A bot re-raising a resolved root cause on a new SHA → reply with the prior SHA
  and fix; do not re-fix.
- Never merge to escape the loop.

## Common false pressures

| Bot nudge | Contract response |
|---|---|
| Hand-edit `skills/` / `config/` / package README outside the task scope | Land the edit as its own scoped change (surfaces are hand-written source since #156) |
| Reintroduce Cursor tool names | Banned — use Hermes vocabulary |
| Clean up / modernize attribution or re-add excluded `benny` / `make-bot-ui` | Leave as-is (scanner / publisher contract) |
| Implement GitLab stack provider because docs mention `glab` | Halted |
| Treat missing Graphite as a hard CI/product failure | `github` is the default stack; `gt` was removed in 1.0.0 |
| Mutate installed stock skills via learning / `skill_manage` | Forbidden as durable source of truth |
| Broaden a check or add `# noqa` | Fix the input, not the gate |
| Bump an action/dependency or reformat "while here" | Separate PR — keep the diff scoped |

## Tooling

Prefer **GraphQL**: it is the only source for thread IDs, resolution state,
outdated hunks, and the reviewed SHA. Use **REST** only as a fallback.

Examples are POSIX shell. On PowerShell, `--paginate` cannot be combined with
`--input`; run these in Git Bash, or drop `--paginate` and pass the cursor
explicitly. Non-paginated calls can use `--input <file>` (UTF-8, no BOM).

Set the PR under review once; every command below uses these:

```sh
OWNER=$(gh repo view --json owner -q .owner.login)
REPO=$(gh repo view --json name -q .name)
PR=$(gh pr view --json number -q .number)   # run on the PR branch
```

List every review thread, paginated (`gh api` follows `$endCursor`):

```sh
gh api graphql --paginate --slurp -f query='
query($owner:String!,$repo:String!,$pr:Int!,$endCursor:String){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      headRefOid
      reviewThreads(first:100,after:$endCursor){
        pageInfo{hasNextPage endCursor}
        nodes{
          id isResolved isOutdated path line subjectType
          comments(first:1){nodes{
            databaseId author{login} commit{oid} originalCommit{oid} body
          }}
        }
      }
    }
  }
}' -F owner="$OWNER" -F repo="$REPO" -F pr="$PR"
```

`--slurp` returns one object per page; inspect all of them. Without
`--paginate`, pass the previous page's `endCursor` as `-F endCursor=...` and
stop when `hasNextPage` is false.

Bot verdicts carry their reviewed commit too:

```sh
gh api graphql -f query='
query($owner:String!,$repo:String!,$pr:Int!){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      headRefOid
      latestReviews(first:100){nodes{author{login} state commit{oid} submittedAt}}
    }
  }
}' -F owner="$OWNER" -F repo="$REPO" -F pr="$PR"
```

`latestReviews` returns the latest review per author, so a current bot verdict
cannot be pushed out of the window by later reviews from someone else. When an
owner-requested review published no new review object (clean incremental
pass), `latestReviews` may be empty or point at an ancestor: fall back to the
check-runs query below and require the newest `coderabbit` run from the
`coderabbitai` app on this PR and head to be a non-no-op `success` (its
summary must not match the gate's `CODERABBIT_NOOP_RE` patterns in
`tools/pr_merge_gate.py` — the single source of truth for the no-op list)
with zero unresolved
threads - and require evidence tying that run to this PR (its details/output
links this PR, or CodeRabbit's completion comment on this PR): a
commit-scoped query alone cannot distinguish two PRs sharing a head SHA. If
the association is empty or ambiguous, leave the requested verdict
unverified. An old review object never proves current-head coverage by
itself. The gate binds CodeRabbit runs to the PR through their
`pull_requests` metadata and drops a run tied only to another PR. When GitHub
reports no association at all (fork branches), it keeps the run but never
treats its success as a verdict, so a failed or pending run still blocks.

### SHA check

A CodeRabbit review thread is current only when its
`commit.oid` equals `headRefOid`; any other `commit.oid` (or an
`originalCommit.oid` behind the head) is stale. The single standing review
is not re-requested on a new head: when it ran, confirm its verdict is
current for the head before trusting it; threads from its run on an older
commit are stale (drain by reply, not by re-triggering).
Qodo's open-PR review is recorded at its own commit and is not a
current-head verdict. Never post a Qodo trigger for the initial review (the
automatic setup); a post-fix re-review follows the bounded rules in
[Bot order](#bot-order).
To verify the standing review that posted only a check run (no new
review object): confirm the `coderabbit` check from the `coderabbitai` app
concluded `success` on the SHA it actually reviewed, is not a no-op or
rate-limit response (Tooling check-runs query below, with `filter=all`),
and is tied to this PR under the association rule in Tooling (explicit
`pull_requests` mismatch rejects; absent metadata needs a run-specific
link or a genuine completion comment binding that exact run), and that no
review threads remain unresolved. Compare the reviewed SHA to the live
head separately: equal is current, older is stale (drain, never clean -
see Standing trigger head-change rule). Neither an old review object nor a standalone pre-merge
check proves current coverage.

Reply in the same thread:

```sh
gh api graphql -f query='
mutation($tid:ID!,$body:String!){
  addPullRequestReviewThreadReply(
    input:{pullRequestReviewThreadId:$tid,body:$body}
  ){comment{id url}}
}' -f tid=PRRT_... -f body='...'
```

REST fallback (list and reply; **no resolution state**):

```sh
gh api "repos/$OWNER/$REPO/pulls/$PR/comments" --paginate \
  --jq '.[] | {id,path,line,in_reply_to_id,commit_id,user:.user.login}'

gh api --method POST "repos/$OWNER/$REPO/pulls/$PR/comments" \
  -f body='...' -F in_reply_to=<numeric comment id>
```

The numeric id is `comments.nodes[].databaseId` from GraphQL (or `id` in REST).
Resolution is GraphQL-only. If GraphQL is unavailable, report "cannot certify
clean" instead of merging.

Checks and merge state:

```sh
gh pr view "$PR" --json headRefOid,mergeStateStatus,statusCheckRollup
gh pr checks "$PR"
```

CodeRabbit check state (paginated `filter=all`, so superseded runs stay
visible — the API default `filter=latest` hides an earlier failed attempt
behind a newer skipped retry; query the trigger-time SHA when the live
head has moved):

```sh
SHA=$(gh pr view "$PR" --json headRefOid -q .headRefOid)  # or the trigger-time/reviewed SHA from the ledger
gh api --paginate "repos/$OWNER/$REPO/commits/$SHA/check-runs?per_page=100&filter=all" \
  --jq '.check_runs[] | select((.name|test("CodeRabbit";"i")) or .app.slug == "coderabbitai") | {id, name, head_sha, html_url, details_url, pull_requests: [.pull_requests[]? | {number, url, html_url}], started_at, app: .app.slug, status, conclusion, title: .output.title, summary: .output.summary}'
```

Association rule (manual attestation; the gate parses only
`pull_requests` plus the `details_url` PR number, so link/comment evidence
attests for a human checker but does not change what the gate counts):
reject a run when nonempty `pull_requests` metadata names only other PRs -
a link elsewhere never overrides an explicit mismatch. When metadata is
absent, accept only a run-specific link (`html_url`/`details_url`/output
naming this PR) or a genuine CodeRabbit completion comment binding that
exact run to this PR; a bare mention is not proof. Match `head_sha` to the
reviewed SHA returned by the query, then compare that SHA to the live head
separately (current vs stale). If no field ties the run to this PR, leave
the verdict unverified (see SHA check).

A retry can leave several runs on one head: the newest run per app is the one
that counts (the merge gate orders by run id, then start time). A check merely
*named* CodeRabbit is not the bot's verdict - only the `coderabbitai` app slug is.

## Round ledger

Keep **one** PR comment updated per round: head SHA, bot verdict(s), open
findings, action (fix / reply / dismiss), status. It prevents re-triaging the
same root cause across rounds and gives the maintainer a merge checklist.
Write the triage rows (one per finding,
`<os>/<agent> <bot> <file:line> — <verdict>: <evidence>` - the tag is the
post-attribution footer os label shortened, e.g. `macOS/opencode`) in the
same round you triage the threads; the seeded template row is a starting
point, not a state to leave in place.

`.github/workflows/round-ledger.yml` maintains the **machine block** of this
comment automatically: head SHA, CI check rollup, CodeRabbit check bucket,
latest Qodo review source + parsed commit, unresolved thread count. It runs
on `workflow_run` when the `ci` workflow completes on a pull request, plus
`workflow_dispatch` - `pull_request_target` is not used because every run of
that event in this repo failed at startup with zero jobs (issue #271). The
`workflow_run` job executes the base branch's copy of the file with the
write-capable base-repo token (no PR code is checked out or executed, same
contract as `labeler.yml`) and rewrites only the section between
`<!-- round-ledger:auto:start -->` and `<!-- round-ledger:auto:end -->`; the
triage rows below `<!-- round-ledger:manual -->` are preserved verbatim.
Pushes are skipped by the job guard, and a fork PR is skipped (a dispatch on
one exits with a notice).
The recorded head is the head of the CI run that triggered a `workflow_run`
refresh, not the live PR head: after a new push, wait for that head's CI before
merging. A manual dispatch records the live PR head, so dispatch only after
that head's checks have completed; the gate rejects a head with no check runs.
Qodo posts issue comments rather than reviews (CodeRabbit posts review
objects), so after Bot-1 verdicts land a
manual refresh is `gh workflow run round-ledger.yml -f pr=<N>`. The triage
verdicts (fix / reply / dismiss) stay agent/maintainer-written - the workflow
never adjudicates findings. Its output is informational for humans, but
`tools/pr_merge_gate.py` reads two fields: the ledger must name the current
head, and a standalone top-level `Qodo: no review on <head>` line (outside
code blocks) in the manual section waives Qodo coverage. Refresh it before
merging.

## Qodo polling

For initial reviews and re-reviews, read all PR conversation comments, not only
`latestReviews`. With `OWNER`, `REPO`, and `PR` set as in [Tooling](#tooling):

```sh
gh pr view "$PR" --json headRefOid -q .headRefOid
gh api --paginate "repos/$OWNER/$REPO/issues/$PR/comments?per_page=100" \
  --jq '.[] | select(.user.login == "qodo-code-review[bot]") | {id,created_at,updated_at,body}'
```

Read the full bodies, including any edited-in-place findings. The gate reads
the reviewed head from a `Review updated until commit` line naming this
repository when present (a header phrase without a this-repo commit link is
prose and is ignored, never a fallback), and otherwise from the last
same-repo commit link
(`github.com/<owner>/<repo>/commit/<40-hex-SHA>`, case-insensitive). A
comment whose link names another repository is non-certifying, never a reason
to fall back to an earlier mention. The gate then selects the newest such
comment by `created_at` and numeric comment ID. Compare that
SHA to the PR's current `headRefOid`; `updated_at` alone is not proof that a
review covers the current head. Comments without a SHA do not certify coverage,
but any substantive findings in them still need triage. Re-read head identity
before requesting CodeRabbit if it changed during the wait.

Explicit re-reviews: before posting `@qodo fixed:` or another explicit request,
record each existing Qodo comment's `id`, `updated_at`, and `body` text.
End the wait only when Qodo publishes a new comment or changes an existing
comment's body — `updated_at` alone is not a substantive change. Treat an
unchanged existing comment plus any Qodo billing/trial notice as still pending.

Keep `latestReviews` for CodeRabbit's review records. A Qodo billing notice or
an empty review list is neither a clean verdict nor evidence that no findings
exist. Apply the bounded wait and escalation rules in [Bot order](#bot-order).

## Qodo configuration

Qodo is app-configured (automatic on open/reopen/ready-for-review). Optional
repo-level Qodo config may live at `.pr_agent.toml` or `.qodo/pr-agent.toml`; this
repo does not ship one. If added, keep it to a one-line pointer in `CONTRIBUTING.md`
/ `AGENTS.md` and do not duplicate the flow here.

## Verification before merge (local)

`uv run --frozen ruff check tools` · `uv run --frozen pytest -q` ·
`uv run --frozen tools/validate.py` · `python tools/check_docs.py` ·
`python tools/bans.py` (via validate). See `CONTRIBUTING.md` and `AGENTS.md`.

## Related

- [dev-ops.md](dev-ops.md) - scope, parallel work, and one-writer discipline.
- `CONTRIBUTING.md` - contributor-facing short form.
- `AGENTS.md` - agent contract (attribution, commit hygiene).
