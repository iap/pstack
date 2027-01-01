# Bot reviews (SSOT)

Single source of truth for the bot-review gate on `iap/pstack`: policy,
lifecycle, and the commands that drive it. Providers are assigned to roles in
one place. Swapping a provider touches the assignment table, that provider's
profile, the provider constants in `tools/pr_merge_gate.py`, the parsers in
`.github/workflows/round-ledger.yml`, and the attestation labels (the PR
template plus `REQUIRED_BOXES`); the policy rules stay the same.
`CONTRIBUTING.md` § "Bot review gate (pre-merge mandate)" is the
contributor-facing short form and must stay consistent with this file;
`tools/pr_merge_gate.py` is the machine gate.

## Non-negotiables

1. **Verify before changing.** A finding is a claim, not a fact. Reproduce it
   against the current head. Bots are sometimes stale, wrong about the symptom,
   or right about the symptom and wrong about the fix.
2. **Fix the defect, not the gate.** Never silence a check to go green: no new
   `# noqa`, no broadened regex, no deleted/skipped test, no loosened assertion.
3. **Never resolve threads manually — with one exception.** Reply in-thread
   with evidence; the bot's own trigger or the maintainer resolves. Sole
   exception: the branch owner (an agent acting for the owner included) may
   resolve a thread only when all hold: (a) the finding is fixed in a named
   commit, (b) an in-thread reply cites that commit, (c) the provider's check
   passes on the current head, and (d) the thread is outdated or its finding
   is confirmed absent on the current head. Record the disposition in the
   ledger. Anything failing one condition is maintainer-only, as is every
   cross-repo-conflict thread. The maintainer may always use the
   "Resolve conversation" button / `resolveReviewThread`.
4. **A verdict is SHA-bound.** A verdict on an older commit is not clean.
   Compare the commit it reviewed with the live `headRefOid` before believing
   it, using the provider's declared SHA source (profile). An approval is not a
   verdict: it can be posted on a head the review never saw.
5. **One writer per file** ([dev-ops.md](dev-ops.md)): delegated workers may
   read, triage, and verify in parallel; only the branch owner edits, updates
   the branch, and pushes.

## Roles and provider assignments

There are two roles.

- **Bot A** - the automatic reviewers: they review an open PR without a
  trigger, and may re-review a new head automatically. A role can hold more
  than one provider; it is clean only when EVERY provider is clean or waived
  (AND, never OR).
- **Bot B** - the single owner-triggered review: exactly one per PR, posted
  only after Bot A is clean on the current head.

| Role | Providers today | Identity |
|---|---|---|
| Bot A | Qodo, Greptile | `qodo-code-review[bot]`; `greptile-apps[bot]` (app slug `greptile-apps`) |
| Bot B | CodeRabbit | `coderabbitai` app |

`Bot 1`/`Bot 2` in existing artifacts (the PR template's boxes, ledger rows)
mean Bot A/Bot B; the policy uses the role names.

### Capability profile

Every provider declares every capability below as `yes`, `no`, `unknown`, or a
value (a command/field name). An omitted capability is `unknown`.
`unknown` never counts as `yes`: when the current step depends on it, the state
is `UNVERIFIED` (never clean); capabilities the step does not depend on do not
block by themselves.

| Capability | Meaning |
|---|---|
| `auto_review` | Reviews an open PR without a trigger |
| `re_reviews_new_heads` | Reviews a pushed head without a trigger |
| `reports_head_sha` | The field that names the reviewed head (never a field that mutates to the live head) |
| `inline_threads` | Posts inline review threads |
| `summary_only_findings` | Posts findings in a summary comment with no thread |
| `review_trigger` | The exact command that requests a review, and its full-review variant |
| `resolve_trigger` | The exact command/mechanism that resolves a thread |
| `pause_resume` | Whether reviews can pause, and the resume command |
| `seat` | Whether a review seat/installation is required |
| `auto_approve` | May submit an approval on its own |
| `rate_limit_probe` | The exact probe command, or none |

Trust rules that apply to every provider:

- Only the registered app identity counts (`app_slug` and login list), never a
  check *name* match.
- A head SHA taken from a field that reflects the live head by construction is
  not evidence; use the provider's declared source.
- A missing seat, a rate-limit response, a skipped check, or an `unknown`
  capability is never clean: missing seat is `WAIT`; rate-limit/skip is
  `NO_VERDICT`; `unknown` is `UNVERIFIED`.
- Waiver literals are provider-specific: the gate reads one per Bot-A provider,
  each as its own standalone ledger line (`Qodo: no review on <head>`,
  `Greptile: no review on <head>`), and each waives only that provider's
  coverage leg. A Bot-B waiver is a ledger record for humans, not a gate input.

## Status vocabulary

Every provider state maps to one of these. Only `CLEAN` and `WAIVED` let the
gate progress.

| State | Meaning |
|---|---|
| `CLEAN` | A substantive current-head verdict with no open findings (each fixed, or answered with evidence and the full comment re-read). |
| `OPEN` | Current-head findings not yet drained. |
| `WAIT` | No certifying current-head output yet: busy placeholder, billing/trial notice, comment without a certifying same-repo SHA, review pending, or seat/installation missing. |
| `STALE` | A verdict exists but is bound to another head. |
| `NO_VERDICT` | Skipped, neutral, no reviewable files, rate-limited, cancelled, or paused with no resume. |
| `UNVERIFIED` | The run/comment cannot be tied to this PR or head, or a needed capability is `unknown`. |
| `WAIVED` | The bounded wait expired and the ledger records `<Provider>: no review on <head>` (or, on fork PRs, the maintainer's `--allow-no-<provider>-review`). |

Not clean, ever: an empty review list with no certified check-only result, an
approval, `mergeStateStatus: CLEAN`, a green check bucket, a summary-only
comment that was not read, or any state above other than `CLEAN`/`WAIVED`.

## The gate (merge requires ALL)

- **Every finding fixed or answered - and accepted.** For Bot A, acceptance is
  the bot's own classification or finding state. For Bot B, a resolved thread
  only proves that a resolve command was run - the bot does not judge the
  answer - so acceptance must come from the review body and be recorded as a
  disposition in the ledger. When a Bot B finding is fixed on a later head the
  bot cannot re-review it (its trigger is spent): the maintainer's recorded
  disposition in the ledger is the acceptance, naming the fixing commit and
  the test. An agent's self-assigned verdict is a claim, not an acceptance.
  Summary-only findings count and have no thread: they are covered by their
  ledger row.
- **Bot B's single run is completed and ledger-attested** (review type, run
  id, conclusion) **on the current head**, or there is a documented exemption
  (bot-authored no-seat) or a maintainer disposition for a stale run after
  recovery escalation. The machine gate enforces this: it requires a clean,
  non-no-op CodeRabbit run on the current head and does not accept a ledger
  "no review on <head>" waiver for Bot B. The exceptions are the documented
  stale-verdict disposition - same-repo: the ledger line plus
  `--allow-stale-cr-review`; fork (no ledger): the flag plus evidence that a
  CodeRabbit review occurred - or a bot-authored exemption. Full-vs-incremental type, run id, and conclusion
  remain a human ledger record: a green gate proves a clean run exists on the
  head, not that every finding was triaged.
- **Every review thread resolved.**
- **The PR-body attestation gate** (machine-checked): a `## Bot review (gate)`
  section containing the five template boxes, all checked:
  `Qodo [bot] findings triaged`, `Greptile findings triaged`,
  `CodeRabbit feedback triaged`,
  `All Bot A + Bot B review threads resolved`, `Round ledger comment updated`.
  The gate matches the fragment each `REQUIRED_BOXES` entry names in
  `tools/pr_merge_gate.py` (case-folded), and the seat names are not part of
  the matched fragment (`review threads resolved`); keep the template wording
  anyway so the human gate reads the same box. Deleting a box fails even when
  the rest are ticked; an extra unchecked box also blocks; a checked box
  containing `not`/`never` reads as a denial and does not satisfy its
  attestation; boxes inside HTML comments or fenced code are invisible;
  `-`/`*` bullets only; the section runs to the next `##` heading; when
  several matching headings exist, the last one carrying boxes wins.
- **The round ledger names the current head** (same-repo PRs).
- **CI green and local gates pass.** No check pending or failed; for each
  check identity the newest run (by creation: run id, then start time)
  decides, and Bot B's app additionally gets a cross-name failure/pending
  check. An older failed or pending run superseded by a newer run of the same
  identity does not block; Bot B keeps a hidden earlier failure alive.

Green CI alone is insufficient. A `skipping` CodeRabbit check is never a clean
verdict: before the standing trigger it is simply not yet triggered; after
triggering, a skipped result follows the recovery path in
[No-verdict states](#no-verdict-states); `pending` and `failed` checks always
block. The machine gate enforces that rule on a known head: for a
human-authored PR it exits 1 (`no successful CodeRabbit review on this
head`) when the newest review run is skipped, neutral, no-op, or missing -
the skipped conclusion itself adds no check problem; the missing verdict
is what blocks. Exit 0 with the stderr advisory is reachable only when
the Bot-B coverage leg is exempt or accepted (a bot-authored PR, the
same-repo stale disposition plus `--allow-stale-cr-review`, or a fork with
the flag plus prior-review evidence); a ledger
`CodeRabbit: no review on <head>` line is never accepted for Bot B.
Offline `--json/--body-file` runs do not evaluate the leg (head unknown)
and, without `--allow-incomplete`, block on the offline note instead.

`mergeStateStatus` is a merge-eligibility fact the gate now reads - `BLOCKED`,
`DIRTY` and `BEHIND` fail it - but it never means the gate is satisfied:
`CLEAN` says nothing about Bot-A triage, summary-only findings, the ledger, or
Bot-B's findings;
`BLOCKED` means a required rule is unmet - read the ruleset, do not guess;
`UNSTABLE` never satisfies the gate - a failed non-required check is still a
failed check, diagnose it; `DIRTY` needs the conflicts resolved by merging the
base into the branch (never a rebase - see Branch updates) and re-verification;
`BEHIND`
needs an update, then re-run the SHA-bound checks and the gate.

The `Master` ruleset requires signed commits, resolved review threads, seven
required checks with a strict up-to-date policy, and an extra approval for
unattributed changes; the admin bypass exists but is never used. The ruleset
id and check count drift - read the live ruleset rather than trusting this
paragraph. Auto-merge is a repository capability: when enabled it acts on
GitHub checks only and cannot see the bot gate - never enable it before the
gate is satisfied; when disabled, `--auto` fails - do not retry it, keep
watching instead. Merge with squash: one commit per PR (the patch-id model
assumes it), title from the single commit or the PR title, message the
concatenation of the PR's commit messages, and each message must stand alone.

If a merge fails or the head moves (405/409, or the PR flips to `BEHIND`):
re-fetch the head, update when `BEHIND`, re-verify the patch (the patch-id rule
in `skills/poteto-mode/playbooks/shipping.md` step 3 - a changed patch voids
the verdict), re-run the local gates and the [SHA check](#sha-check) for the
Bot-B review object plus the Bot-A polling SHA check, re-run
`tools/pr_merge_gate.py <n>`, and retry once, pinning the head
(`gh pr merge --match-head-commit <sha>`). A second failure is diagnosed, not
retried.

**Stale blocking reviews.** The machine gate reads `reviewDecision` and the
merge state, so a superseded `CHANGES_REQUESTED` from an earlier round blocks
it (`BLOCKED`) just as GitHub branch rules and watch-pr do. A later `COMMENTED` review
does not clear a change request (only an approval, a dismissal, or a new
request-changes), and `dismiss_stale_reviews_on_push` dismisses stale
*approvals*, not change requests. Check `gh pr view <n> --json
reviewDecision,mergeStateStatus`: `BLOCKED` with `CHANGES_REQUESTED` is this
case, and the ruleset's approval count does not matter. When findings are
fixed and threads resolved, clear that specific review:

- the CODEOWNER dismisses it - UI, or
  `gh api --method PUT repos/$OWNER/$REPO/pulls/$PR/reviews/<review-id>/dismissals -f message='...' -f event=DISMISS`;
- or the bot's own approval supersedes it (a whole-comment approve, or a
  top-level resolve that submits one - observed on #461) - never treat that
  approval as evidence of a clean review.

Record `- stale CHANGES_REQUESTED <review id> on <sha>: <dismissed|superseded>
at <ts>` in the ledger. Dismiss only a review whose findings are each recorded
fixed with a SHA; a bot's `CHANGES_REQUESTED` goes through that bot's own
trigger, never a dismissal. Bot B's one trigger is spent, so fixes are not
re-reviewed by Bot B.

### The machine gate's contract

`python tools/pr_merge_gate.py <n>` prints the blocking problems; exit codes:
`0` clean, `1` blocked (including a draft, closed, or merged PR), `2` the gate
could not run (bad arguments, unreadable PR or read failure - threads, check
runs, statuses, comments, the 100-page thread cap - or the head moved during
evaluation; rerun it, never treat 2 as a verdict).

It checks check runs and legacy commit statuses, the CodeRabbit
provenance/association rules, the Bot-A reviewed-head leg, the Bot-B
current-head coverage leg (with its stale-disposition and fork
exceptions), the PR-body attestation boxes, the unresolved thread count
(all pages, all authors), and the ledger head. Details worth knowing:

- **Runs.** The newest run per `(check name, app)` by creation order decides.
  A `stale` conclusion blocks like a failure, and a check *named* CodeRabbit
  from another app is a blocking problem, not a discount.
- **Legacy statuses.** Every paginated status page is merged; `state` is read
  as the conclusion, `pending` is the only unfinished marker, and when a
  page-level non-success state is explained by no individual context the gate
  adds a synthetic `combined status` entry.
- **Bot B runs.** Only runs from the `coderabbitai` app count. A run is
  dropped when its `pull_requests` metadata names only other PRs (or its
  `details_url` names another PR); with no association metadata it is kept
  but can never be a clean verdict. A no-op `success` (summary matches the
  gate's `CODERABBIT_NOOP_RE`) is not a verdict and never clears an earlier
  failure. The coverage leg additionally requires the newest review run
  (pre-merge-named runs excluded) to be a clean, non-no-op success on the
  current head, unless an accepted exception applies.
- **Association scope.** The PR-association rule applies to CodeRabbit runs
  only; other checks are not PR-filtered by the gate.
- **Buckets.** The gate reads buckets nowhere - they are the `gh pr checks`
  view; it reasons over raw `status`/`conclusion`.
- **Trigger counting.** Attempts and spent count whole-comment CodeRabbit
  requests over current bodies plus, for an edited CodeRabbit reply, its
  earliest `userContentEdits` body - CodeRabbit overwrites its rate-limit /
  skip reply with the successful summary on the same comment, so the refusal
  survives only there (#612). The gates are unchanged (attempts <= 2,
  spent <= 1); unreadable edit history for an edited reply inside a
  trigger's attribution window is a read failure (exit 2) only when the
  window ends without a verified notice - a verified notice before the
  human boundary still discounts the attempt - and never a guessed discount.
- **Offline mode.** `--json <runs> --body-file <body>` (both required
  together) expects a flat JSON array of check-run objects - not the paginated
  `[{total_count, check_runs}]` pages that `gh api --paginate --slurp`
  produces - and checks only the check-run/body subset, appending a blocking
  note unless `--allow-incomplete`. It cannot see PR state, draft state,
  threads, the ledger, or either bot's coverage; its "clean (incomplete)" is
  never a merge verdict.

## Lifecycle

### 1. Bot A - automatic review

Bot A reviews on open/reopen/ready-for-review. Never trigger its initial
review. Wait bounded PER PROVIDER: poll at 2, 5, 10, then 20 minutes (cap 20),
re-reading the full output each poll - `updated_at` alone is not a
change - and matching the provider's recorded reviewed SHA to `headRefOid`
with the provider's polling procedure ([Bot A polling](#bot-a-polling)).

- A busy placeholder, billing/trial notice, or output without a certifying
  same-repo SHA for the current head is `WAIT`, never clean.
- Findings posted only in the summary comment count, even with zero threads.
- A review recorded at any other commit is `STALE` for this head.
- On expiry with no review: the ledger records `<Provider>: no review on
  <head>` and you proceed, triaging any later finding before merge. The initial
  no-review timeout never waives findings that arrive later. Fork PRs have no
  ledger: after the same wait the maintainer passes
  `--allow-no-<provider>-review` (fork PRs only, after re-reading every Bot-A
  output on the head; never on a same-repo PR - use the ledger waiver there).

A new head can draw an automatic re-review; so can an explicit request after
fixes (a re-review ask, or the provider's re-review reason). Any re-review
opens the same bounded wait; dismissal replies never start one. At most two
re-review cycles per head SHA; a further request on that head escalates.
Re-read head identity before requesting Bot B if it changed during the wait.
Bot A is clean for step 2 only when EVERY provider has a substantive
current-head verdict with no open findings (each fixed or answered with
evidence and re-read in full), or its bounded wait expired into that
provider's ledger waiver.

### 2. Triage every automatic reviewer

Triage every finding from EVERY Bot-A provider with the
[triage matrix](#triage-matrix-adjudication): fix valid ones, reply on the
rest, and get each finding into an accepted state through that provider's own
mechanism before step 3. No Bot-A finding may stay open across the trigger;
summary-only findings go to the ledger row.

### 3. Bot B - the single standing trigger

Exactly one trigger per PR, only after EVERY Bot-A provider is `CLEAN` or
`WAIVED` on the current head. The trigger is the CODEOWNER's standing
pre-authorization for
one manual comment, posted by the PR owner or the branch-owning agent acting
for them - it is not automatic, and no fix, new head, or second device grants
another. At most one requested review is in flight repo-wide across devices.
Owner-requested reviews still consume the included-review quota.

1. Batch fixes first; drain Bot A on the head (or ledger the timeout).
2. Probe capacity with the Bot-B rate-limit probe (free, not a review
   trigger) and wait out any ETA. Recovery is the [No-verdict
   states](#no-verdict-states) allowance: one PR-wide retry at most, only
   after confirming the failed attempt consumed no review and rechecking Bot A
   clean and the release classification on the current head. Do not restate
   that rule here - apply it.
3. Post exactly one whole-comment Bot-B review command: the provider's
   `review` trigger, or its `full review` variant iff this is a release PR
   (exact commands in the profile). Never both, never a second trigger after
   fixes or on a new head.
4. Wait for the verdict; never re-send while pending/in_progress. Send the
   provider's resume command once when a stuck `in_progress` is pause-suspect.
   Verify the result per the [SHA check](#sha-check), including check-only
   results.
5. Drain its findings in-thread, get them resolved via the bot's mechanism,
   and let the automatic approval land when clean. Record the review type, run
   id, and conclusion in the ledger.

**Preview before you trigger.** `uv run --frozen python tools/pr_merge_gate.py
<n> --preview` is read-only: it reports the required mode (full only when
the diff bumps `plugin.json` and adds the matching changelog heading),
prior attempts and spent count, whether a verdict is present on this
head, ledger state, and the next safe action. Reconcile its facts with
the live comments before posting: a spent trigger with no verdict is
ambiguous consumption and escalates; a rate-limited attempt that
consumed nothing keeps the one documented retry, after a capacity probe
and any reported ETA. The preview never posts, retries, waives,
resolves or merges.

**Release PR** (mechanical definition): the diff bumps the `plugin.json`
version and adds a matching `## [X.Y.Z]` section to `CHANGELOG.md`. Record the
classification evidence (old -> new version, the exact heading) in the ledger
before spending the trigger; when ambiguous, ask the maintainer.

**Head changes during Bot B**: record the reviewed head and mode at trigger
time. If a push lands while the review is pending, evaluate the completed
verdict against the head it actually reviewed: drain its findings on the new
head by reply/fix, never call it clean on the new head, get Bot A clean or
ledger-waived on the new head, and ledger `Bot B verdict stale for current
head <full-sha> (reviewed <reviewed-sha>), findings drained, no re-trigger`
(a strict affirmative line that binds the current head - full 40-hex SHA -
and rejects negated outcomes). If the run cannot be
tied to a reviewed head, or the push changes the release classification,
escalate instead of triggering again.

A **cancelled** run ("pull request base or head changed") yields no verdict.
Whether the slot was consumed is not observable - probe the rate limit, keep
any posted findings on the triage list, and escalate; do not re-trigger.

### 4. Closure

Drain both bots' remaining findings on the current head. Bot A may re-review a
new head automatically - a late review usually lands after Bot B is resolved;
triage it in this same closure round instead of restarting the sequence. Bot B
never re-reviews after fixes (its trigger is spent): drain by fix or evidence
reply plus its resolve mechanism. A new head restarts the bounded Bot-A wait
but never a second Bot-B trigger; a late finding on the same head never
re-opens step 3.

### 5. Merge

Only when every gate condition holds. Re-poll Bot A immediately before merge:
a waiver is void the moment any Bot-A review or finding appears on the head,
and a summary-only finding can appear in a comment nobody re-read.

### Rounds

A **round** is one pass through this lifecycle for one head SHA; the
**closure round** is step 4 of the same pass. "Three rounds per bot with no
new information" (Loop budget) counts passes; "two re-review cycles per head
SHA" counts Bot-A re-reviews inside one pass. The round ledger is the single
ledger comment, updated in place, never a new comment per round.

### Branch updates

A strict up-to-date policy makes every open PR `BEHIND` as soon as anything
merges. Update only when you are ready to proceed: the update moves the head
and invalidates every SHA-bound verdict at once.

- Merge the base into the branch (`gh pr update-branch <n>`), never rebase:
  the ruleset requires signed commits, and a rebase rewrites the signed
  commits while the update's merge commit is signed by GitHub.
- After the update: wait for CI, refresh the ledger, re-run the patch-id check
  (a changed patch voids the verdict), and re-run the gate.
- Bot A re-reviews the new head automatically (bounded wait).
- Bot B: re-read the ledger's trigger row before deciding. With a completed
  Bot B review on an older SHA, record the stale-verdict disposition
  (`Bot B verdict stale for current head <full-sha> (reviewed <reviewed-sha>),
  findings drained, no re-trigger` - strict affirmative, binds the current
  head, rejects negated outcomes; older disposition lines for previous
  heads stay in the ledger as history and do not block a fresh line for
  the new head). Forks have no ledger: there the flag plus evidence is
  the attestation - a prior CodeRabbit review on an earlier head
  (`COMMENTED`/`CHANGES_REQUESTED`, or `DISMISSED` with retained content;
  approvals never count), or `--cr-reviewed-sha <earlier-head>` verifying
  a clean review check run on that commit when the review left no review
  object. With `NOT SPENT`, finish the new-head Bot A review or waiver
  and then follow the standing Bot B trigger procedure. With a pending run that
  was cancelled, keep posted findings on the triage list, probe capacity, and
  follow the cancellation/escalation procedure - never re-trigger.
- Recheck the release classification after the update. If it changed since the
  trigger (ordinary vs release), escalate to the maintainer instead of
  recording the ordinary disposition: the review mode was chosen for the
  earlier classification.
- Never update a parked PR: it restarts the review cycle for nothing.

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

A finding names a symptom; the "Recommended Fix" is advisory. Reproduce the
symptom first, then choose the smallest correct fix. Reject a recommendation
that conflicts with the contract (hand-editing generated output, reintroducing
Cursor vocabulary, adding a lint ignore) even when the symptom is real. If the
symptom is real but the recommendation is wrong, fix it differently and say so.

## Reply format

Reply in the bot's thread, never as a standalone post. Summary-only findings
are the exception: post a top-level `@qodo` reply that links the summary
comment (the only channel that lets Bot A classify it), then record the reply,
the observed classification and the disposition in a ledger row linked to that
summary comment - there is no thread to resolve.

- **What** - `file:line` + a short quote of the finding.
- **Why** - the reason tied to the contract, diff, or outdated hunk.
- **Evidence** - commit SHA, test name, gate output, or counterexample.
- **Verification** - commands run; honest `not run` + cause when blocked.

Open with the head SHA you verified against, then the verdict - `accepted` /
`rejected` / `already fixed` / `out of scope` - then the mechanism and
evidence. When the provider requires a tag to act (profile), the tag goes
first and the SHA immediately after it: for Bot A,
`@qodo <sha>: <verdict> - ...`; for Bot B, `<sha>: <verdict> - ...` before the
whole-comment resolve. No preamble. Avoid "already discussed" with nothing
behind it. If a reply cannot be posted, report that limitation instead of
claiming it landed.

```text
Wrong   <sha> - thank you, this was a real contract mismatch.
Right   <sha>: accepted. main counted import-failed as available, so a
        loader that never ran was reported as exit 2. Fixed by a three-way
        loader_state; 14 tests cover the matrix.
```

Tone is part of the format: no thanks ("thank you", "great catch", "good
find"), no emoji, no encouragement, no hedging - terse, technical,
declarative. Address the claim, not the author.

## Thread resolution mechanics

A plain evidence reply resolves nothing. Each provider has its own mechanism;
missing it leaves the thread open and blocks the gate. Qodo's findings live in
its single issue comment (it posts no review threads), so a dismissal strikes
the finding there; CodeRabbit posts threads.

| Mechanism | How | Trigger |
|---|---|---|
| Plain-language dismissal (Bot A) | Address it explicitly: `@qodo <reason>` (e.g. `@qodo false positive: ...`, `@qodo this is intentional: ...`) | Must lead the reply. The bot classifies (False positive / Rejected / Deferred / Intentional / Not specified; the portal may show Fix later) and strikes through the finding. Exception: a cross-repo conflict dismissed because the relationship is wrong/outdated stays open so the link remains visible. Labels and resolution are vendor behavior - observed only after fixes, not for dismissal replies - so record the observed label and never assume acceptance. "Deferred" and "Not specified" are not acceptances. If no label is accepted, rephrase; escalate if still unresolved. |
| Whole-comment command (Bot B) | Reply with evidence, then post `@coderabbitai resolve` as a whole comment (no other text): as a thread reply it resolves that thread; top-level it resolves all Bot-B threads on the PR | Observed: top-level resolve resolved every thread and then either submitted an approval (#461) or only dismissed the prior `CHANGES_REQUESTED` review (#460); its "changes approved" acknowledgement is not an approval object. `@coderabbitai approve` (resolve all + approval) and in-thread resolve are unverified here. Both must be whole comments. With automatic approvals enabled, top-level resolve/approve can also submit an approval - verify the current-head verdict and pre-merge checks first, prefer in-thread resolve, and never treat an approval as a substitute for the gate. Use top-level resolve only after every Bot-B finding is fixed or answered. |
| Outdated thread (GitHub) | A push moved the lines; compare the finding against the code at `headRefOid` first | Resolution via the button / `resolveReviewThread` only after the finding is confirmed absent on the current head — by the maintainer, or by the branch owner under non-negotiable 3's exception with a ledger disposition. Never resolve a substantive finding this way, and never merely because lines moved. |

Rules:

- An untagged reply is reviewer discussion: the bot does not act and the
  thread stays open. This is the #1 reason "replying in the bot chat didn't
  work".
- Address Bot A in every follow-up message in its thread, including
  re-review requests. A re-review can raise new findings; triage them in the
  same resolve-all gate.
- Bot A resolves findings on its own re-review after a fix push (no reply
  needed) - "resolved" can mean fixed, not dismissed.

## Cross-check before merge (anti-double-reply)

For each **threaded** finding, verify exactly one in-thread reply with
evidence (summary-only findings are covered by their ledger row). Common
failure modes:

1. **Double reply** - evidence both in-thread and as a standalone PR comment.
   Keep evidence in the thread; retract the standalone one.
2. **Untagged reply** - no dismissal tag / resolve command; the bot never
   acted; the thread is still open. Re-post with the correct trigger.
3. **Stale verdict** - the bot's reviewed commit != `headRefOid`; it cannot
   certify the new head, but its findings still need triage and resolution. A
   stale Bot-B verdict is drained by reply, never re-requested; a proven
   coverage gap escalates to the CODEOWNER for a documented disposition,
   never a second trigger.
4. **Outdated but unresolved** - ask the maintainer to resolve via the button
   after confirming on the thread that it no longer applies.

If a bot still does not resolve a thread after the correct trigger, treat it
as an open research item: capture the PR/thread URL, the exact trigger used,
and the bot's response (or silence), and file an issue rather than merging
around it.

## No-verdict states

A check bucket is never a verdict. A skipped or neutral check is `NO_VERDICT`,
never clean - read the run's output title instead of inferring a cause from the
bucket (the routine skip in this repo reads "Review skipped: automatic reviews
are disabled"; rate limiting is one possible cause among several). Causes also
include not yet triggered, no reviewable files, a paused review, a missing
seat, too many files, an incremental review skipped, or the head changing under
a run. The `gh` bucket may still read `skipping`/`pending` while the bot is
rate-limited; trust the request response over the bucket.

If the standing review already ran on an older commit, a skipped check on the
head is `STALE`, not a rate-limit case: the single retry does not apply - drain
the old review's findings and get Bot A clean on the new head.

Recovery is PR-wide - one retry total, never per head SHA: confirm the attempt
consumed no review (rate-limit/skip response and no review comment or thread
from it), correct the cause, recheck Bot A clean and release classification on
the current head, then retry the same command once. Rate limiting: check
capacity and wait for the reported ETA first. Seat/installation: retry only
after the cause is fixed. No reviewable files: no retry - the human workflow
records a maintainer disposition, but note the machine gate no longer has a
general Bot B "gate exemption": on a known head it requires a current-head
clean verdict, the documented stale disposition (ledger line plus
`--allow-stale-cr-review`, or on a fork the flag plus evidence of a prior
CodeRabbit review), or a bot-authored exemption. A PR that genuinely cannot
get a Bot B review will therefore show as MERGE BLOCKED from
`pr_merge_gate.py`; the maintainer resolves it by making the PR reviewable or
by recording a human disposition and merging knowingly (the gate is an advisory
pre-merge tool, not a required status check).
Ambiguous consumption, a second skip/neutral anywhere on the PR, or a changed
release classification escalates to the maintainer. After two posted triggers
with no review, escalate - never post a third, whatever the consumption
reasoning.

**Paused review**: an `in_progress` check that never moves is pause-suspect,
not slow. Send the provider's resume command once when it is pause-suspect; a
paused review never times out. Past the bounded wait, escalate whether or not
a pause note appears (the note text is vendor-dependent and was not observed in
this repo's replies). Prefer fewer, larger fix pushes over one commit per
finding. The threshold is the vendor's `auto_pause_after_reviewed_commits`
default (this repo does not set it; the current schema nests it under
`reviews.auto_review` - re-verify per CodeRabbit version). A second
consecutive pause on that head escalates.

## Loop budget and escalation

- Three rounds per bot with no new information -> stop and ask.
- Contradictory demands (bot A wants X, bot B wants not-X) -> the contract
  decides; escalate rather than oscillate.
- A bot re-raising a resolved root cause on a new SHA -> reply with the prior
  SHA and fix; do not re-fix.
- Never merge to escape the loop.

## Common false pressures

This table resolves pressure to change the contract, never a finding. First
check the bot's premise: when the banned thing is actually present, fix it;
only then reply that the change is out of scope.

| Bot nudge | Contract response |
|---|---|
| Hand-edit `skills/` / `config/` / package README outside the task scope | Land the edit as its own scoped change (surfaces are hand-written source since #156) |
| Reintroduce Cursor tool names | Banned - use Hermes vocabulary |
| Clean up / modernize attribution or re-add excluded `benny` / `make-bot-ui` | Leave as-is (scanner / publisher contract) |
| Implement GitLab stack provider because docs mention `glab` | Halted |
| Treat missing Graphite as a hard CI/product failure | `github` is the default stack; `gt` was removed in 1.0.0 |
| Mutate installed stock skills via learning / `skill_manage` | Forbidden as durable source of truth |
| Broaden a check or add `# noqa` | Fix the input, not the gate |
| Bump an action/dependency or reformat "while here" | Separate PR - keep the diff scoped |

## Tooling

Prefer **GraphQL** for thread IDs, resolution state, outdated hunks, review
commits, and prior issue-comment bodies (`userContentEdits`, for trigger
accounting); REST is the source for current issue-comment bodies, check
runs, and a review comment's `commit_id`. Examples are POSIX shell. On PowerShell, `--paginate`
cannot be combined with `--input`; run in Git Bash or pass the cursor
explicitly. Non-paginated calls can use `--input <file>` (UTF-8, no BOM).

Set the PR once (take the PR number as an argument in a shared checkout; do
not assume the checkout is on the PR branch):

```sh
PR=${1:?usage: <script> <pr-number>}
OWNER=$(gh repo view --json owner -q .owner.login)
REPO=$(gh repo view --json name -q .name)
```

List every review thread, paginated:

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
`--paginate`, pass the previous page's `endCursor` and stop at
`hasNextPage == false`.

Bot verdicts carry their reviewed commit:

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
cannot be pushed out by later reviews from someone else. When an
owner-requested review published no new review object (clean incremental
pass), it may be empty or point at an ancestor: fall back to the check-runs
query and require the newest run from the bot's app on this PR and head to be
a non-no-op `success` with zero unresolved threads. A run must be tied to this
PR: a commit-scoped query alone cannot distinguish two PRs sharing a head
SHA. If the association is empty or ambiguous, leave the verdict unverified.
An old review object never proves current-head coverage by itself.

Checks and merge state:

```sh
gh pr view "$PR" --json headRefOid,mergeStateStatus,statusCheckRollup
gh pr checks "$PR"
```

Check runs (paginated `filter=all`, so superseded runs stay visible - the
default `filter=latest` hides an earlier failed attempt behind a newer skipped
retry; query the trigger-time SHA when the live head has moved):

```sh
SHA=$(gh pr view "$PR" --json headRefOid -q .headRefOid)  # or the ledger's SHA
gh api --paginate "repos/$OWNER/$REPO/commits/$SHA/check-runs?per_page=100&filter=all" \
  --jq '.check_runs[] | select((.name|test("CodeRabbit";"i")) or .app.slug == "coderabbitai") | {id, name, head_sha, html_url, details_url, pull_requests: [.pull_requests[]? | {number, url, html_url}], started_at, app: .app.slug, status, conclusion, title: .output.title, summary: .output.summary}'
```

Association rule (manual attestation; the gate parses only `pull_requests`
plus the `details_url` PR number, and applies it to Bot-B runs only): reject a
run when nonempty `pull_requests` metadata names only other PRs - a link
elsewhere never overrides an explicit mismatch. With empty metadata, accept
only a run-specific link (`html_url`/`details_url`/output naming this PR) or a
genuine completion comment binding that exact run; a bare mention is not
proof. Match `head_sha` to the reviewed SHA, then compare that SHA to the
live head separately. If no field ties the run to this PR, leave the verdict
unverified - an ambiguous run can never be clean.

A retry can leave several runs on one head: the newest run per app by
creation order counts. A check merely *named* CodeRabbit is not the verdict -
only the app slug is.

### SHA check

For Bot B, use the review's own commit and the thread's `originalCommit.oid`
(the commit the review actually saw). `commit.oid` is mutable: GitHub advances
it to the live head on later pushes, so `commit.oid == headRefOid` proves
nothing. A thread whose `originalCommit.oid` is behind the head is stale. The
single standing review is not re-requested on a new head: confirm its verdict
is current before trusting it; threads from a run on an older commit are
drained by reply. For a check-only result, require the newest bot-app run on
this SHA to be `success`, non-no-op, and tied to this PR per the association
rule, with zero unresolved threads - then compare its SHA to the live head
separately. Never accept a standalone pre-merge check as coverage.

Reply in the same thread:

```sh
gh api graphql -f query='
mutation($tid:ID!,$body:String!){
  addPullRequestReviewThreadReply(
    input:{pullRequestReviewThreadId:$tid,body:$body}
  ){comment{id url}}
}' -f tid=PRRT_... -f body='...'
```

REST fallback (list and reply; no resolution state):

```sh
gh api "repos/$OWNER/$REPO/pulls/$PR/comments" --paginate \
  --jq '.[] | {id,path,line,in_reply_to_id,commit_id,user:.user.login}'

gh api --method POST "repos/$OWNER/$REPO/pulls/$PR/comments" \
  -f body='...' -F in_reply_to=<numeric comment id>
```

The numeric id is `comments.nodes[].databaseId` (or REST `id`). Resolution is
GraphQL-only: derive each thread's id and `isResolved` from the threads query.
If GraphQL is unavailable, report "cannot certify clean" instead of merging.

## Round ledger

Keep **one** PR comment updated per round: head SHA, bot verdict(s), open
findings, action (fix/reply/dismiss), status. It prevents re-triaging the same
root cause and is the maintainer's merge checklist. Only the workflow-owned
comment (author `github-actions[bot]`, marker `<!-- round-ledger -->`) is read
by the gate, and the first marked comment that yields a valid head wins -
delete duplicates.

`.github/workflows/round-ledger.yml` maintains the machine block: head, CI
rollup, Bot-B check bucket, latest Bot-A review source + parsed commit,
unresolved thread count, and an update link. It runs on `workflow_run` when
`ci` completes on a PR, plus `workflow_dispatch` (`pull_request_target` is not
used: every run of it failed at startup with zero jobs, issue #271). The
`workflow_run` job executes the base branch's copy with the write-capable
base-repo token, never checks out PR code, and rewrites only the section
between the auto markers; triage rows below the manual marker are preserved
verbatim. Fork PRs are skipped (a dispatch on one exits with a notice).

The recorded head is the live head at refresh time: a `workflow_run` refresh
for an older head is skipped with a notice when the live head has moved, and
self-heals when the new head's CI completes. The gate rejects a head with no
check runs, so dispatch only after that head's checks completed. Bot verdicts
do not start another `ci` run: after Bot-A verdicts land, refresh manually
with `gh workflow run round-ledger.yml -f pr=<N>`.

The manual section is the durable resume log - the machine block keeps only
the latest head, so prior-head state exists nowhere else. Write these fields,
updating them in place, before and after every bot action (write-ahead: record
the trigger intent *before* posting it, so a lost session cannot re-spend it):

```text
- round: N; manual updated: <ts> for head `<sha>`
- triaged head: `<sha>` (Bot A reviewed `<sha>`)
- Bot A: <clean|open N|wait until HH:MM>; re-review cycles on this head: N/2
- Bot B trigger: NOT SPENT | PENDING `<review|full review>` at <ts> on `<sha>` | SPENT `<review|full review>` comment <id> at <ts> on `<sha>`; recovery retry: unused|used
- Bot B run: <run id> reviewed `<sha>` conclusion <x>; approval: <none|auto>
- rate-limit ETA: <none|ts>
- <os>/<agent> <bot> <file:line> - <verdict>: <evidence>
```

Write `PENDING` immediately before posting the trigger. On resume, list the PR
comments on that head: if the command is there, replace the row with `SPENT`
and its comment id; if it is absent or the record is ambiguous, escalate -
never repost, because the single slot may already be spent.

When Bot A's bounded wait expires, add one standalone line
`Qodo: no review on <sha>` - nothing after the SHA on that line - because that
exact literal is what the gate reads. Every other line is for humans.

The triage row tag is the post-attribution footer os label shortened, e.g.
`macOS/opencode`. The workflow seeds the last row's shape; the seeded row is a
starting point, not a state to leave in place. The workflow never adjudicates
findings, and it does not record trigger state - the manual section does.

The gate reads three things from the ledger, all from the first
marked workflow comment that yields a valid head: the head line (inside the
auto markers), one standalone `<Provider>: no review on <head>` line per
waived provider in the **manual section**, outside code blocks (the provider
starts at column 0; an optional `-`/`*` bullet and backticks around the SHA are
allowed), and - for the Bot-B stale path - a strict disposition line
(`Bot B verdict stale for current head <full-sha> (reviewed <sha>), findings
drained, no re-trigger`) in the manual section naming the current head it
accepts; any strict line naming the evaluated head counts, and older
lines for previous heads are preserved history. A waiver or disposition
written anywhere else, or in a ledger naming a
different head, is ignored. Refresh the ledger before merging. The machine
block's Bot-B check line is informational - it is a `gh pr checks` bucket and
can read `pass` for a no-op run - and is never a verdict; certify Bot B only
from the `filter=all` run query above.

## Provider profiles

### Qodo (Bot A today)

- Identity: `qodo-code-review[bot]`; posts issue comments, not review objects.
- `auto_review`: yes, on open/reopen/ready-for-review; `re_reviews_new_heads`:
  yes (observed: its comment is edited in place up to a later head with no
  trigger); never trigger the initial review.
- `reports_head_sha`: from its review comment - the `Review updated until
  commit` header line when it names this repo, otherwise the last commit link
  (`github.com/<owner>/<repo>/commit/<40-hex>`, case-insensitive), which must
  be same-repo; a foreign link is non-certifying and there is no fallback to
  an earlier one. Only a comment carrying the `Code Review by Qodo` marker
  counts; acknowledgments, billing notices, and replies never certify, even
  with a commit link. The fallback is unsafe by construction (a resolving
  commit link can name the head): a head certified only by the fallback needs
  manual confirmation that the review itself covered it.
- `resolve_trigger`: plain-language `@qodo <reason>` at the start of the
  reply. Cross-repo conflicts may stay open by design (maintainer resolves on
  GitHub). `inline_threads`: no. `summary_only_findings`: yes.
- `auto_approve`: no. `rate_limit_probe`: none documented. `pause_resume`: n/a.
- Config: app-configured. Optional repo config at `.pr_agent.toml` or
  `.qodo/pr-agent.toml`; this repo ships none. If added, keep it to a one-line
  pointer in `CONTRIBUTING.md`/`AGENTS.md`, never a duplicate of the flow.

### Bot A polling

Read all PR conversation comments, not only `latestReviews`:

```sh
gh pr view "$PR" --json headRefOid -q .headRefOid
gh api --paginate "repos/$OWNER/$REPO/issues/$PR/comments?per_page=100" \
  --jq '.[] | select(.user.login == "qodo-code-review[bot]") | {id,created_at,updated_at,body}'
```

Read full bodies, including edited-in-place findings. The gate takes the
reviewed head from the marker comment's header line, else its last commit link
if same-repo (no fallback to an earlier link), and selects the newest such
comment by `created_at` then numeric id; compare that SHA to `headRefOid`. A
comment without a SHA does not certify coverage, but its findings still need
triage. Explicit re-reviews: record each existing comment's id, `updated_at`,
and body first, and end the wait only when a new comment appears or an
existing body changes - `updated_at` alone is not a change, and an unchanged
comment plus a billing notice is still pending.

### CodeRabbit (Bot B today)

- Identity: `coderabbitai` app; posts review objects.
- `auto_review`: no in this repo (`reviews.auto_review.enabled: false`); a push
  never starts it. `reviews.auto_approvals.enabled: true`.
- `re_reviews_new_heads`: no (auto-review disabled). `reports_head_sha`: the
  finding-bearing review's `commit.oid`; check-run `head_sha`. An approval
  review's commit is the live head at approval time and certifies nothing.
- `review_trigger`: `@coderabbitai review`; full variant `@coderabbitai full
  review`. `resolve_trigger`: whole-comment `@coderabbitai resolve` (in-thread
  resolves one; top-level resolves all).
- `pause_resume`: yes - `@coderabbitai resume` on a confirmed pause.
  `seat`: yes (one Bot-B seat per PR; bot-authored PRs reserve none).
- `auto_approve`: yes (`reviews.auto_approvals.enabled`), but an approval is
  never a verdict. `rate_limit_probe`: `@coderabbitai rate limit` (free). No
  fixed cooldown - use the reported ETA.
- `allow_author_approval` (default true) governs author approve/resolve
  commands; the review trigger itself has no config key - do not add invented
  keys. The no-op list is the gate's `CODERABBIT_NOOP_RE`; this document does
  not duplicate it.

### Greptile (Bot A)

- Identity: `greptile-apps[bot]`; check name `Greptile Review`; app slug
  `greptile-apps`.
- `auto_review`: yes (reviewed #462 ~4 min after open, no trigger);
  `re_reviews_new_heads`: yes (a check run on every pushed head). The check run
  on the head is the coverage proof; no review object is required - it often
  posts findings without one (13 of 20 heads observed).
- `reports_head_sha`: inline-comment `commit_id` is mutable after a
  force-push; bind threads by `originalCommit.oid` and the check run by
  `head_sha`.
- `inline_threads`: yes (P1/P2 badges, empty review body);
  `summary_only_findings`: none observed. Its summary is injected into the PR
  body (`<!-- greptile_comment -->`): an app-injected block, not an owner edit.
- `resolve_trigger`: none documented - do not invent one; the app resolved its
  own threads after fixes on #462, but the resolver is not exposed. A
  superseded thread (fixed commit + in-thread evidence + passing re-review)
  may be resolved by the branch owner under non-negotiable 3's exception,
  with a ledger disposition; everything else is maintainer-resolved.
  `auto_approve`: no approval observed (state COMMENTED).
- `rate_limit_probe`: none documented; `seat`: app installed. It does not
  review bot-authored PRs (no run on dependabot PRs #464/#456).

### Bot-authored PRs (dependabot)

Bot-authored PRs are exempt from the Bot-B standing trigger (no seat
reserved), so Bot A + CI + the unresolved-threads check carry them.
Greptile does not review bot-authored
PRs (no run on dependabot PRs #464/#456), so its coverage leg is exempt there
while Qodo still covers them; the gate reads the author and skips both the
Greptile leg and the Bot-B coverage leg for bot authors. A human PR before
its trigger fires is the opposite: with no current-head verdict it blocks
until the trigger runs or an accepted exception applies. Do not spend review cycles on unseated bot authors; assign a seat
only if the CODEOWNER wants a Bot-B review on bot PRs.

## Known limits of the machine check

- "Bot A resolved" beyond "Bot A reviewed the head" is a human judgement for
  Qodo: it edits one comment in place, so its resolution state is not
  machine-readable. Greptile thread resolution is machine-readable
  (`reviewThreads.isResolved`), but the gate only counts unresolved threads.
- The gate counts CodeRabbit request comments but cannot prove ORDERING: that
  every automatic finding was triaged before the trigger stays attested.
- Edited comments change the audit trail. For CodeRabbit trigger accounting
  the gate also reads each edited CodeRabbit comment's earliest body from
  GraphQL `userContentEdits`, so a rate-limit/skip reply CodeRabbit later
  overwrites with its review summary still discounts that attempt (#612);
  unreadable edit history fails closed (exit 2) when the attribution window
  ends without a verified notice, instead of guessing.
  Wholly deleted comments leave no history to read, and every other check
  still reads current bodies only.
- Full vs incremental Bot-B runs are indistinguishable to the machine gate
  (conclusion and provenance only); the ledger row's attested type + run id
  is the evidence, checked by a human.
- The gate attests a clean Bot B run on the current head (or the documented
  stale disposition plus `--allow-stale-cr-review`), but it cannot tell full
  from incremental runs or prove findings were triaged; that stays a human
  ledger record.

## Verification before merge (local)

Run the [local checks](verification.md) against the current head and record
the results. The machine gate cannot attest local verification.

## Related

- [dev-ops.md](dev-ops.md) - scope, parallel work, and one-writer discipline.
- `CONTRIBUTING.md` - contributor-facing short form.
- `AGENTS.md` - agent contract (attribution, commit hygiene).
