import { describe, expect, it } from "bun:test";
import {
  WatcherQueryError,
  mapRollupNode,
  parseFastCheck,
} from "./github.ts";
import {
  applyQueueSnapshot,
  assessGitHubMerge,
  classifyPr,
  createQueueState,
  evaluateQueue,
  planQueue,
  queryBackoffSeconds,
  readSnapshot,
  runQueued,
  selectTierMajorStackDecision,
} from "./policy.ts";
import { renderStatusTable } from "./render.ts";
import {
  fakeReader,
  failedCheck,
  passingCheck,
  pendingCheck,
  skippedCheck,
} from "./fakes.test-helper.ts";
import type {
  Check,
  GitHubReader,
  NonEmpty,
  PollingOptions,
  PrContext,
  ProgressVerdict,
  PrSnapshot,
  PullRequestFacts,
  RollupState,
} from "./types.ts";
import { parsePrNumber } from "./types.ts";

const context = (number: number): PrContext => ({
  owner: "owner",
  repo: "repo",
  number: parsePrNumber(number),
});
const options = {
  interval: 10,
  sweepInterval: 300,
  timeout: 0,
  maxQueryErrors: 5,
  allowDraft: false,
} satisfies PollingOptions;
// A snapshot built directly from checks, bypassing resolveChecks: the
// CLI-only path where provenance augmentation was never attempted.
function manualOpenSnapshot(
  checks: readonly Check[],
  number = 17
): PrSnapshot {
  const ctx = context(number);
  return {
    kind: "open",
    context: ctx,
    facts: {
      context: ctx,
      mergeable: "MERGEABLE",
      mergeStateStatus: "CLEAN",
      reviewDecision: "APPROVED",
      headRefOid: "head",
      headRefName: "feature",
      baseRefName: "main",
      state: "OPEN",
      mergedAt: null,
      isDraft: false,
    },
    threads: [],
    ci: {
      kind: "ci-clean",
      source: "gh-pr-checks",
      all: checks as NonEmpty<Check>,
      failed: [],
      pending: [],
      hadPreviousPassingCi: false,
      github: {
        kind: "allowed",
        basis: "merge-state",
        mergeStateStatus: "CLEAN",
        headRollupState: "SUCCESS",
      },
    },
    reviewAutomationRunning: false,
  };
}

describe("readiness truth table", () => {
  it("covers every specified row and every UNKNOWN rollup value", () => {
    const cases: readonly [
      PullRequestFacts["mergeStateStatus"],
      RollupState,
      "allowed" | "refused",
    ][] = [
      ["BLOCKED", "FAILURE", "refused"],
      ["BLOCKED", "ERROR", "refused"],
      ["BLOCKED", "PENDING", "allowed"],
      ["BLOCKED", null, "allowed"],
      ["UNSTABLE", "FAILURE", "allowed"],
      ["UNKNOWN", "ERROR", "allowed"],
      ["UNKNOWN", "EXPECTED", "allowed"],
      ["UNKNOWN", "FAILURE", "allowed"],
      ["UNKNOWN", "PENDING", "allowed"],
      ["UNKNOWN", "SUCCESS", "allowed"],
      ["UNKNOWN", null, "allowed"],
      ["CLEAN", "SUCCESS", "allowed"],
    ];
    for (const [mergeStateStatus, headRollupState, expected] of cases) {
      expect(
        assessGitHubMerge({ mergeStateStatus, headRollupState }).kind
      ).toBe(expected);
    }
  });

  it("waits for approval on a blocked PR with a null rollup and a passing check", async () => {
    const reader = fakeReader({
      facts: {
        mergeStateStatus: "BLOCKED",
        reviewDecision: "REVIEW_REQUIRED",
      },
      fastPath: { kind: "checks", checks: [passingCheck()] },
      commitRollups: [{ oid: "other", state: "SUCCESS" }],
    });
    const snapshot = await readSnapshot({
      reader,
      context: context(1),
      pendingHistory: "include",
      allowDraft: false,
    });
    expect(snapshot.kind).toBe("open");
    if (snapshot.kind !== "open") throw new Error("expected open snapshot");
    expect(snapshot.ci.kind).toBe("ci-clean");
    expect(classifyPr(snapshot)).toMatchObject({
      kind: "waiting",
      reason: { kind: "approval-required" },
    });
    expect(renderStatusTable([snapshot] as const)).toContain(
      "⏳ approval required"
    );
  });

  it("blocks with a distinct non-failing outcome when BLOCKED has no check or review data", async () => {
    const reader = fakeReader({
      facts: { mergeStateStatus: "BLOCKED" },
      fastPath: { kind: "checks", checks: [passingCheck()] },
      commitRollups: [{ oid: "other", state: "SUCCESS" }],
    });
    const snapshot = await readSnapshot({
      reader,
      context: context(1),
      pendingHistory: "include",
      allowDraft: false,
    });
    expect(snapshot.kind).toBe("open");
    if (snapshot.kind !== "open") throw new Error("expected open snapshot");
    expect(snapshot.ci.kind).toBe("ci-github-blocked");
    expect(classifyPr(snapshot)).toMatchObject({
      kind: "blocker",
      blocker: { kind: "blocked-unknown" },
    });
    expect(renderStatusTable([snapshot] as const)).toContain(
      "blocked (reason unknown)"
    );
  });

  it("turns a clean visible list plus GitHub refusal into an explicit CI blocker", async () => {
    const reader = fakeReader({
      facts: { mergeStateStatus: "BLOCKED" },
      fastPath: { kind: "checks", checks: [passingCheck()] },
      commitRollups: [{ oid: "head", state: "FAILURE" }],
    });
    const snapshot = await readSnapshot({
      reader,
      context: context(1),
      pendingHistory: "include",
      allowDraft: false,
    });
    expect(snapshot.kind).toBe("open");
    if (snapshot.kind !== "open") throw new Error("expected open snapshot");
    expect(snapshot.ci.kind).toBe("ci-github-rejected");
    expect(classifyPr(snapshot)).toMatchObject({
      kind: "blocker",
      blocker: { kind: "failing-checks" },
    });
  });

  it("reports a failed head rollup even when a visible check is pending", async () => {
    const reader = fakeReader({
      facts: { mergeStateStatus: "BLOCKED" },
      fastPath: { kind: "checks", checks: [pendingCheck()] },
      commitRollups: [{ oid: "head", state: "FAILURE" }],
    });
    const snapshot = await readSnapshot({
      reader,
      context: context(1),
      pendingHistory: "include",
      allowDraft: false,
    });
    expect(snapshot.kind).toBe("open");
    if (snapshot.kind !== "open") throw new Error("expected open snapshot");
    expect(snapshot.ci.kind).toBe("ci-github-rejected");
    expect(classifyPr(snapshot)).toMatchObject({
      kind: "blocker",
      blocker: { kind: "failing-checks" },
    });
  });
});

describe("snapshot query planning", () => {
  it("does not query commit rollups while queued checks are pending", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [pendingCheck()] },
    });
    const snapshot = await readSnapshot({
      reader,
      context: context(2),
      pendingHistory: "omit",
      allowDraft: false,
    });
    expect(snapshot.kind).toBe("open");
    if (snapshot.kind !== "open") throw new Error("expected open snapshot");
    expect(snapshot.ci.kind).toBe("ci-pending");
    expect(reader.calls).toEqual([
      "pullRequest",
      "reviewThreads",
      "checksFastPath",
      // The second fact read pins the oid-less fast path to the head the
      // snapshot's facts were read at (mixed-commit guard).
      "pullRequest",
    ]);
  });

  it("queries rollups for settled and failed lists", async () => {
    const settled = fakeReader();
    await readSnapshot({
      reader: settled,
      context: context(3),
      pendingHistory: "omit",
      allowDraft: false,
    });
    expect(settled.calls).toContain("commitRollups");

    const failed = fakeReader({
      fastPath: { kind: "checks", checks: [failedCheck()] },
    });
    await readSnapshot({
      reader: failed,
      context: context(4),
      pendingHistory: "omit",
      allowDraft: false,
    });
    expect(failed.calls).toContain("commitRollups");
  });

  it("short-circuits merged rows before threads and checks", async () => {
    const reader = fakeReader({
      facts: { state: "MERGED", mergedAt: "2026-07-26T00:00:00Z" },
    });
    expect(
      (
        await readSnapshot({
          reader,
          context: context(5),
          pendingHistory: "include",
          allowDraft: false,
        })
      ).kind
    ).toBe("merged");
    expect(reader.calls).toEqual(["pullRequest"]);
  });
});

it("scans stacks tier-major so an upstack conflict outranks frontier CI", async () => {
  const frontier = await readSnapshot({
    reader: fakeReader({
      fastPath: { kind: "checks", checks: [failedCheck()] },
      commitRollups: [{ oid: "head", state: "FAILURE" }],
    }),
    context: context(10),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const upstack = await readSnapshot({
    reader: fakeReader({ facts: { mergeable: "CONFLICTING" } }),
    context: context(11),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const decision = selectTierMajorStackDecision([frontier, upstack]);
  expect(decision).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-conflicts", pr: { number: 11 } },
  });
});

it("attributes a stack wait to the PR whose checks are pending, not the bottom", async () => {
  const readyBottom = await readSnapshot({
    reader: fakeReader(),
    context: context(20),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const pendingUpstack = await readSnapshot({
    reader: fakeReader({
      fastPath: { kind: "checks", checks: [pendingCheck("upstack-build")] },
    }),
    context: context(21),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const decision = selectTierMajorStackDecision([readyBottom, pendingUpstack]);
  expect(decision).toMatchObject({
    kind: "waiting",
    frontier: { number: 21 },
    reason: { kind: "pending-checks", pending: [{ name: "upstack-build" }] },
  });
});

it("blocks READY when a review-bot check is skipped", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), skippedCheck("CodeRabbit")],
      },
    }),
    context: context(13),
    pendingHistory: "include",
    allowDraft: false,
  });

  expect(classifyPr(snapshot)).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  });
});

it("clears a stack when CodeRabbit is optional and its check skipped", async () => {
  const readyBottom = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          passingCheck("ci"),
          skippedCheck("CodeRabbit", { appSlug: "coderabbitai" }),
        ],
      },
    }),
    context: context(22),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const readyUpstack = await readSnapshot({
    reader: fakeReader(),
    context: context(23),
    pendingHistory: "omit",
    allowDraft: false,
  });
  const blocked = selectTierMajorStackDecision([readyBottom, readyUpstack]);
  expect(blocked).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  });
  const decision = selectTierMajorStackDecision(
    [readyBottom, readyUpstack],
    false,
    true,
  );
  expect(decision).toMatchObject({ kind: "clear" });
});

it("reports READY when CodeRabbit is optional and its check skipped", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          passingCheck("ci"),
          skippedCheck("CodeRabbit", { appSlug: "coderabbitai" }),
        ],
      },
    }),
    context: context(14),
    pendingHistory: "include",
    allowDraft: false,
  });

  expect(classifyPr(snapshot, false, true)).toMatchObject({ kind: "ready" });
});

it("still blocks on a lookalike skipped check despite --coderabbit-optional", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), skippedCheck("FakeCodeRabbit")],
      },
    }),
    context: context(15),
    pendingHistory: "include",
    allowDraft: false,
  });

  expect(classifyPr(snapshot, false, true)).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  });
});

it("still reports READY when an unrelated check is skipped", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), skippedCheck("optional-deploy")],
      },
    }),
    context: context(14),
    pendingHistory: "include",
    allowDraft: false,
  });

  expect(classifyPr(snapshot).kind).toBe("ready");
});

it("ignores a superseded skipped review-bot run when another run passed", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          skippedCheck("CodeRabbit", { appSlug: "coderabbitai" }),
          passingCheck("CodeRabbit", { appSlug: "coderabbitai" }),
          passingCheck("ci"),
        ],
      },
    }),
    context: context(16),
    pendingHistory: "include",
    allowDraft: false,
  });

  expect(classifyPr(snapshot).kind).toBe("ready");
});

describe("CodeRabbit provenance, NOOP discount, and latest-run", () => {
  async function snapshotWith(checks: readonly Check[]) {
    return readSnapshot({
      reader: fakeReader({
        fastPath: { kind: "checks", checks: [...checks] },
      }),
      context: context(17),
      pendingHistory: "include",
      allowDraft: false,
    });
  }
  const skippedBlocker = {
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  } as const;

  it("blocks a forged exact CodeRabbit pass from another app", async () => {
    const forgedPass = await snapshotWith([
      passingCheck("ci"),
      { ...passingCheck("CodeRabbit"), appSlug: "github-actions" },
    ]);
    expect(classifyPr(forgedPass)).toMatchObject(skippedBlocker);
    // A forged pass must not clear an earlier real skipped run either.
    const forgedAfterSkipped = await snapshotWith([
      { ...skippedCheck("CodeRabbit"), appSlug: "coderabbitai" },
      { ...passingCheck("CodeRabbit"), appSlug: "github-actions" },
    ]);
    expect(classifyPr(forgedAfterSkipped)).toMatchObject(skippedBlocker);
  });

  it("blocks a forged skipped CodeRabbit despite --coderabbit-optional", async () => {
    const snapshot = await snapshotWith([
      passingCheck("ci"),
      { ...skippedCheck("CodeRabbit"), appSlug: "github-actions" },
    ]);
    expect(classifyPr(snapshot, false, true)).toMatchObject(skippedBlocker);
  });

  it("passes with the correct coderabbitai appSlug", async () => {
    const passed = await snapshotWith([
      passingCheck("ci"),
      { ...passingCheck("CodeRabbit"), appSlug: "coderabbitai" },
    ]);
    expect(classifyPr(passed).kind).toBe("ready");
    const skippedOptional = await snapshotWith([
      passingCheck("ci"),
      { ...skippedCheck("CodeRabbit"), appSlug: "coderabbitai" },
    ]);
    expect(classifyPr(skippedOptional, false, true)).toMatchObject({
      kind: "ready",
    });
  });

  it("exempts an exact CodeRabbit check with no appSlug when optional (back-compat)", async () => {
    // CLI-only back-compat: built directly, never through resolveChecks,
    // so provenance was never attempted and the absent slug is trusted.
    // (Through readSnapshot an empty rollup now marks the attempt.)
    const snapshot = manualOpenSnapshot([
      passingCheck("ci"),
      skippedCheck("CodeRabbit"),
    ]);
    expect(classifyPr(snapshot, false, true)).toMatchObject({ kind: "ready" });
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
  });

  it("treats a NOOP passed CodeRabbit check as skipped unless optional", async () => {
    for (const description of [
      "Review was skipped: no reviewable files changed",
      "CodeRabbit rate limited the review",
      "Publication error: summary could not be published",
    ]) {
      const snapshot = await snapshotWith([
        passingCheck("ci"),
        passingCheck("CodeRabbit", {
          description,
          appSlug: "coderabbitai",
        }),
      ]);
      expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
      expect(classifyPr(snapshot, false, true)).toMatchObject({
        kind: "ready",
      });
    }
  });

  it("blocks when a newer skipped run supersedes an older passed run", async () => {
    const snapshot = await snapshotWith([
      passingCheck("CodeRabbit"),
      skippedCheck("CodeRabbit"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
  });

  it("clears when a newer passed run supersedes an older skipped run", async () => {
    const snapshot = await snapshotWith([
      skippedCheck("CodeRabbit", { appSlug: "coderabbitai" }),
      passingCheck("CodeRabbit", { appSlug: "coderabbitai" }),
      passingCheck("ci"),
    ]);
    expect(classifyPr(snapshot).kind).toBe("ready");
  });
});

describe("CodeRabbit forgery scope, ordering, and other-bot regression", () => {
  async function snapshotWith(checks: readonly Check[]) {
    return readSnapshot({
      reader: fakeReader({
        fastPath: { kind: "checks", checks: [...checks] },
      }),
      context: context(17),
      pendingHistory: "include",
      allowDraft: false,
    });
  }
  const skippedBlocker = {
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  } as const;

  it("blocks lookalike names carrying a wrong app slug", async () => {
    for (const name of ["CodeRabbitAI", "coderabbit-fake"]) {
      const snapshot = await snapshotWith([
        passingCheck("ci"),
        passingCheck(name, { appSlug: "github-actions" }),
      ]);
      expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
      expect(classifyPr(snapshot, false, true)).toMatchObject(
        skippedBlocker
      );
    }
    // The same lookalike name from the real app is not a forgery.
    const genuine = await snapshotWith([
      passingCheck("ci"),
      passingCheck("CodeRabbitAI", { appSlug: "coderabbitai" }),
    ]);
    expect(classifyPr(genuine).kind).toBe("ready");
    // An empty-string slug is present-and-wrong, not absent.
    const emptySlug = await snapshotWith([
      passingCheck("ci"),
      passingCheck("CodeRabbit", { appSlug: "" }),
    ]);
    expect(classifyPr(emptySlug)).toMatchObject(skippedBlocker);
  });

  it("decides the coderabbit group by startedAt, not array order", async () => {
    // Array-last is the older pass, but the skipped run started later.
    const blocked = await snapshotWith([
      skippedCheck("CodeRabbit", {
        startedAt: "2026-01-01T00:02:00Z",
        appSlug: "coderabbitai",
      }),
      passingCheck("CodeRabbit", {
        startedAt: "2026-01-01T00:01:00Z",
        appSlug: "coderabbitai",
      }),
      passingCheck("ci"),
    ]);
    expect(classifyPr(blocked)).toMatchObject(skippedBlocker);
    // Array-last is the older skipped run; the pass started later.
    const cleared = await snapshotWith([
      passingCheck("CodeRabbit", {
        startedAt: "2026-01-01T00:02:00Z",
        appSlug: "coderabbitai",
      }),
      skippedCheck("CodeRabbit", {
        startedAt: "2026-01-01T00:01:00Z",
        appSlug: "coderabbitai",
      }),
      passingCheck("ci"),
    ]);
    expect(classifyPr(cleared).kind).toBe("ready");
  });

  it("keeps any-pass/any-pending semantics for other bots", async () => {
    // [pending, skipped] for Qodo must wait on pending CI, not
    // terminal-block as review-automation-skipped.
    const pendingFirst = await snapshotWith([
      pendingCheck("Qodo"),
      skippedCheck("Qodo"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(pendingFirst).kind).toBe("waiting");
    // A pass anywhere in the group suppresses the skip under the old
    // logic, even when the skipped run is listed last.
    const passSuppresses = await snapshotWith([
      passingCheck("Qodo"),
      skippedCheck("Qodo"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(passSuppresses).kind).toBe("ready");
    // ...but a group with only skipped runs still blocks.
    const onlySkipped = await snapshotWith([
      skippedCheck("Qodo"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(onlySkipped)).toMatchObject(skippedBlocker);
  });

  it("classifies Greptile as a review bot", async () => {
    const onlySkipped = await snapshotWith([
      skippedCheck("Greptile Review"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(onlySkipped)).toMatchObject(skippedBlocker);
    const pending = await snapshotWith([
      pendingCheck("Greptile Review"),
      passingCheck("ci"),
    ]);
    expect(pending).toMatchObject({ kind: "open", reviewAutomationRunning: true });
  });

  it("a Greptile pass clears a skip only with verified provenance", async () => {
    const forged = await snapshotWith([
      skippedCheck("Greptile Review", { appSlug: "greptile-apps" }),
      passingCheck("Greptile Review", { appSlug: "evil-workflow" }),
      passingCheck("ci"),
    ]);
    expect(classifyPr(forged)).toMatchObject(skippedBlocker);
    // The `gh pr checks` fast path carries no app slug: fail safe.
    const ambiguous = await snapshotWith([
      skippedCheck("Greptile Review", { appSlug: "greptile-apps" }),
      passingCheck("Greptile Review"),
      passingCheck("ci"),
    ]);
    expect(classifyPr(ambiguous)).toMatchObject(skippedBlocker);
    const real = await snapshotWith([
      skippedCheck("Greptile Review", { appSlug: "greptile-apps" }),
      passingCheck("Greptile Review", { appSlug: "greptile-apps" }),
      passingCheck("ci"),
    ]);
    expect(classifyPr(real).kind).toBe("ready");
  });
});

describe("CodeRabbit cross-identity, provenanceAttempted, and databaseId ordering", () => {
  async function snapshotWith(checks: readonly Check[]) {
    return readSnapshot({
      reader: fakeReader({
        fastPath: { kind: "checks", checks: [...checks] },
      }),
      context: context(17),
      pendingHistory: "include",
      allowDraft: false,
    });
  }
  const skippedBlocker = {
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  } as const;
  function manualSnapshot(checks: readonly Check[]) {
    const ctx = context(19);
    return {
      kind: "open",
      context: ctx,
      facts: {
        context: ctx,
        mergeable: "MERGEABLE",
        mergeStateStatus: "CLEAN",
        reviewDecision: "APPROVED",
        headRefOid: "head",
        headRefName: "feature",
        baseRefName: "main",
        state: "OPEN",
        mergedAt: null,
        isDraft: false,
      },
      threads: [],
      ci: {
        kind: "ci-clean",
        source: "gh-pr-checks",
        all: checks as NonEmpty<Check>,
        failed: [],
        pending: [],
        hadPreviousPassingCi: false,
        github: {
          kind: "allowed",
          basis: "merge-state",
          mergeStateStatus: "CLEAN",
          headRollupState: "SUCCESS",
        },
      },
      reviewAutomationRunning: false,
    } satisfies import("./types.ts").PrSnapshot;
  }

  it("blocks a skipped exact review masked by a newer passing different-identity check", async () => {
    // Different normalized name (pre-merge lookalike identity): its newer
    // pass must not mask the exact identity's latest skipped run.
    const byName = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      passingCheck("coderabbit-premerge", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:02:00Z",
        databaseId: 2,
      }),
    ]);
    expect(classifyPr(byName)).toMatchObject(skippedBlocker);
    // Different app bucket, same exact name: forged identity is evaluated
    // separately and the verified exact skip still blocks on its own.
    const byBucket = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      passingCheck("CodeRabbit", {
        appSlug: "github-actions",
        startedAt: "2026-01-01T00:02:00Z",
        databaseId: 2,
      }),
    ]);
    expect(classifyPr(byBucket)).toMatchObject(skippedBlocker);
  });

  it("blocks a skipped lookalike identity despite an optional exact-name exemption", async () => {
    const snapshot = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      skippedCheck("coderabbit-fake", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:02:00Z",
        databaseId: 2,
      }),
    ]);
    // Optional clears only the exact-name identity; the lookalike
    // identity's latest skip still blocks.
    expect(classifyPr(snapshot, false, true)).toMatchObject(skippedBlocker);
    const forgedLookalike = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      skippedCheck("coderabbit-fake", {
        appSlug: "github-actions",
        startedAt: "2026-01-01T00:02:00Z",
        databaseId: 2,
      }),
    ]);
    expect(classifyPr(forgedLookalike, false, true)).toMatchObject(
      skippedBlocker
    );
  });

  it("propagates a rollup outage as a retryable query error, not a terminal skipped gate", async () => {
    const base = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          passingCheck("ci"),
          passingCheck("CodeRabbit", { provenanceAttempted: true }),
        ],
      },
    });
    const reader = {
      ...base,
      async checkRollupPage() {
        throw new Error("graphql unavailable");
      },
    };
    let caught: unknown;
    try {
      await readSnapshot({
        reader,
        context: context(17),
        pendingHistory: "include",
        allowDraft: false,
      });
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(WatcherQueryError);
    if (!(caught instanceof WatcherQueryError)) throw caught;
    expect(caught.failure.retryable).toBe(true);
  });

  it("treats provenanceAttempted app-less checks as unverified but keeps CLI-only behaviour", () => {
    const unverified = manualSnapshot([
      passingCheck("ci"),
      passingCheck("CodeRabbit", { provenanceAttempted: true }),
    ]);
    expect(classifyPr(unverified)).toMatchObject(skippedBlocker);
    expect(classifyPr(unverified, false, true)).toMatchObject(skippedBlocker);
    const unverifiedSkipped = manualSnapshot([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", { provenanceAttempted: true }),
    ]);
    expect(classifyPr(unverifiedSkipped, false, true)).toMatchObject(
      skippedBlocker
    );
    // CLI-only (never attempted): absent slug keeps back-compat behaviour.
    const cliOnlyPass = manualSnapshot([
      passingCheck("ci"),
      passingCheck("CodeRabbit"),
    ]);
    expect(classifyPr(cliOnlyPass).kind).toBe("ready");
    expect(classifyPr(cliOnlyPass, false, true).kind).toBe("ready");
    const cliOnlySkipped = manualSnapshot([
      passingCheck("ci"),
      skippedCheck("CodeRabbit"),
    ]);
    expect(classifyPr(cliOnlySkipped)).toMatchObject(skippedBlocker);
    expect(classifyPr(cliOnlySkipped, false, true).kind).toBe("ready");
  });

  it("orders latest runs by databaseId when both runs have it, in both directions", async () => {
    // Unstarted queued rerun (no startedAt, high databaseId) outranks an
    // older timestamped pass: latest is the skipped rerun.
    const blocked = await snapshotWith([
      passingCheck("ci"),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        databaseId: 99,
      }),
    ]);
    expect(classifyPr(blocked)).toMatchObject(skippedBlocker);
    // Reverse: the unstarted high-id pass outranks the older timestamped skip.
    const cleared = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 1,
      }),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        databaseId: 99,
      }),
    ]);
    expect(classifyPr(cleared).kind).toBe("ready");
  });

  it("orders equal-timestamp runs by databaseId, not array order", async () => {
    const at = "2026-01-01T00:00:00Z";
    // Array-last is the lower-id pass; the higher-id skip still wins.
    const blocked = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: at,
        databaseId: 10,
      }),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: at,
        databaseId: 9,
      }),
    ]);
    expect(classifyPr(blocked)).toMatchObject(skippedBlocker);
    // Array-last is the lower-id skip; the higher-id pass still wins.
    const cleared = await snapshotWith([
      passingCheck("ci"),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: at,
        databaseId: 10,
      }),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: at,
        databaseId: 9,
      }),
    ]);
    expect(classifyPr(cleared).kind).toBe("ready");
  });

  it("sorts a missing databaseId below any real id, then by startedAt", async () => {
    // One total order (id, startedAt, rollup index): mixing an id compare
    // with a startedAt fallback was not transitive, so the surviving run
    // depended on input order.
    const noIdNeverOutranks = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 99,
      }),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:09:00Z",
      }),
    ]);
    expect(classifyPr(noIdNeverOutranks)).toMatchObject(skippedBlocker);
    const realIdWins = await snapshotWith([
      passingCheck("ci"),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 99,
      }),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:09:00Z",
      }),
    ]);
    expect(classifyPr(realIdWins).kind).toBe("ready");
    const laterStartedAtWinsOnEqualIds = await snapshotWith([
      passingCheck("ci"),
      skippedCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:01:00Z",
        databaseId: 99,
      }),
      passingCheck("CodeRabbit", {
        appSlug: "coderabbitai",
        startedAt: "2026-01-01T00:09:00Z",
        databaseId: 99,
      }),
    ]);
    expect(classifyPr(laterStartedAtWinsOnEqualIds).kind).toBe("ready");
  });
});

describe("CodeRabbit through the real parsers", () => {
  const skippedBlocker = {
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  } as const;
  const fastCi = {
    name: "ci",
    state: "SUCCESS",
    bucket: "pass",
    description: "",
    link: "",
    workflow: "",
  };
  async function snapshotFromRaw(
    fastRaw: readonly unknown[],
    rollupRaw: readonly unknown[]
  ) {
    const rollupChecks = rollupRaw
      .map(mapRollupNode)
      .filter((check): check is Check => check !== null);
    return readSnapshot({
      reader: fakeReader({
        fastPath: {
          kind: "checks",
          checks: fastRaw.map(parseFastCheck),
        },
        rollupPages: [{ checks: rollupChecks, endCursor: null }],
      }),
      context: context(18),
      pendingHistory: "include",
      allowDraft: false,
    });
  }
  const rollupCoderabbit = (extra: Record<string, unknown>) => ({
    __typename: "CheckRun",
    name: "CodeRabbit",
    status: "COMPLETED",
    conclusion: "SUCCESS",
    startedAt: "2026-01-01T00:00:00Z",
    databaseId: 7,
    ...extra,
  });

  it("blocks a GraphQL-forged pass the fast path alone would trust", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "CodeRabbit",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        rollupCoderabbit({
          checkSuite: { app: { slug: "github-actions" } },
        }),
      ]
    );
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
  });

  it("blocks a NOOP pass via the GraphQL title/summary", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "CodeRabbit",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        rollupCoderabbit({
          title: "Review was skipped",
          summary: "Result: skipped - no reviewable files changed",
          checkSuite: { app: { slug: "coderabbitai" } },
        }),
      ]
    );
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
    expect(classifyPr(snapshot, false, true)).toMatchObject({
      kind: "ready",
    });
  });

  it("blocks a NOOP pass via the synthetic GraphQL output summary", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "CodeRabbit",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        rollupCoderabbit({
          output: {
            title: "Review skipped",
            summary: "automatic reviews are disabled",
          },
          checkSuite: { app: { slug: "coderabbitai" } },
        }),
      ]
    );
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
  });

  it("blocks a lookalike name carrying the wrong GraphQL slug", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "coderabbit-fake",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        rollupCoderabbit({
          name: "coderabbit-fake",
          checkSuite: { app: { slug: "github-actions" } },
        }),
      ]
    );
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
  });

  it("blocks an app-less StatusContext NOOP pass despite optional when provenance was attempted", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "CodeRabbit",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        {
          __typename: "StatusContext",
          context: "CodeRabbit",
          state: "SUCCESS",
          description: "Review was skipped: no reviewable files changed",
          createdAt: "2026-01-01T00:00:00Z",
        },
      ]
    );
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
    expect(classifyPr(snapshot, false, true)).toMatchObject(skippedBlocker);
  });

  it("still exempts a fast-path-only exact CodeRabbit when optional", async () => {
    // CLI-only fast-path-only: built directly from fast-path parses,
    // never through resolveChecks, so augmentation was never attempted,
    // the entry keeps its back-compat absent appSlug, and the exact-name
    // optional exemption still applies. (Through readSnapshot an empty
    // rollup now marks the attempt and the exemption is denied.)
    const snapshot = manualOpenSnapshot([
      parseFastCheck(fastCi),
      parseFastCheck({
        name: "CodeRabbit",
        state: "SKIPPED",
        bucket: "skipping",
        description: "",
        link: "",
        workflow: "",
        startedAt: "2026-01-01T00:00:00Z",
      }),
    ]);
    expect(classifyPr(snapshot)).toMatchObject(skippedBlocker);
    expect(classifyPr(snapshot, false, true)).toMatchObject({
      kind: "ready",
    });
  });

  it("passes when GraphQL proves the real coderabbitai app", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "CodeRabbit",
          state: "SUCCESS",
          bucket: "pass",
          description: "",
          link: "",
          workflow: "",
          startedAt: "2026-01-01T00:00:00Z",
        },
      ],
      [
        rollupCoderabbit({
          title: "Review completed",
          summary: "2 files reviewed, no issues found",
          checkSuite: { app: { slug: "coderabbitai" } },
        }),
      ]
    );
    expect(classifyPr(snapshot).kind).toBe("ready");
  });

  it("does not terminal-block another bot with [pending, skipped]", async () => {
    const snapshot = await snapshotFromRaw(
      [
        fastCi,
        {
          name: "Qodo",
          state: "PENDING",
          bucket: "pending",
          description: "",
          link: "",
          workflow: "",
        },
        {
          name: "Qodo",
          state: "SKIPPED",
          bucket: "skipping",
          description: "",
          link: "",
          workflow: "",
        },
      ],
      []
    );
    expect(classifyPr(snapshot).kind).toBe("waiting");
  });
});

it("reports skipped review automation on a draft PR while CI is pending", async () => {
  const snapshot = await readSnapshot({
    reader: fakeReader({
      facts: { isDraft: true },
      fastPath: {
        kind: "checks",
        checks: [pendingCheck("ci"), skippedCheck("CodeRabbit")],
      },
    }),
    context: context(15),
    pendingHistory: "omit",
    allowDraft: false,
  });

  expect(classifyPr(snapshot)).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "review-automation-skipped" },
  });
});

it("waits on a draft while checks are pending, then reports the draft gate", async () => {
  const pending = await readSnapshot({
    reader: fakeReader({
      facts: { isDraft: true },
      fastPath: { kind: "checks", checks: [pendingCheck()] },
    }),
    context: context(12),
    pendingHistory: "omit",
    allowDraft: false,
  });
  expect(classifyPr(pending).kind).toBe("waiting");

  const settled = await readSnapshot({
    reader: fakeReader({ facts: { isDraft: true } }),
    context: context(12),
    pendingHistory: "omit",
    allowDraft: false,
  });
  expect(classifyPr(settled)).toMatchObject({
    kind: "blocker",
    blocker: { kind: "merge-gate", reason: "draft-pr" },
  });
});

describe("queued-stack cadence", () => {
  async function openSnapshot(pr: PrContext) {
    return readSnapshot({
      reader: fakeReader(),
      context: pr,
      pendingHistory: "omit",
      allowDraft: false,
    });
  }

  it("drops a sweep head only after its snapshot succeeds", async () => {
    const queue = [
      context(20),
      context(21),
      context(22),
    ] satisfies NonEmpty<PrContext>;
    let state = createQueueState(queue, 0);
    const first = await openSnapshot(queue[0]);
    state = applyQueueSnapshot(state, first, 0, options).state;
    expect(state.work).toMatchObject({
      kind: "whole-stack-sweep",
      remaining: [{ number: 21 }, { number: 22 }],
    });
    const second = await openSnapshot(queue[1]);
    state = applyQueueSnapshot(state, second, 60, options).state;
    expect(state.work).toMatchObject({
      kind: "whole-stack-sweep",
      remaining: [{ number: 22 }],
    });
  });

  it("resumes the sweep at the PR whose read failed", async () => {
    const middle = context(21);
    const base = fakeReader();
    let failNext = true;
    const timeline: string[] = [];
    const reader = {
      ...base,
      async pullRequest(pr: PrContext) {
        if (pr.number === middle.number && failNext) {
          failNext = false;
          timeline.push(`fail:${pr.number}`);
          throw new WatcherQueryError({
            kind: "command-exit",
            retryable: true,
            detail: "rate limited",
            code: 1,
          });
        }
        timeline.push(`read:${pr.number}`);
        return base.pullRequest(pr);
      },
    } satisfies GitHubReader;
    let now = 0;
    let sleeps = 0;
    const running = runQueued({
      dependencies: {
        reader,
        clock: {
          now: () => now,
          observedAt: () => "2026-07-26T00:00:00.000Z",
          async sleep(seconds) {
            timeline.push("sleep");
            now += seconds;
            sleeps += 1;
            if (sleeps === 2) throw new Error("stop after resume proof");
          },
        },
        emit(verdict) {
          timeline.push(`emit:${verdict.kind}`);
        },
      },
      contexts: [context(20), middle, context(22)],
      options,
    });
    await expect(running).rejects.toThrow("stop after resume proof");
    expect(timeline).toEqual([
      "emit:QUEUE",
      "read:20",
      "read:20",
      "fail:21",
      "emit:RETRY",
      "sleep",
      "read:21",
      "read:21",
      "read:22",
      "read:22",
      "emit:STATUS",
      "emit:WAITING",
      "sleep",
    ]);
  });

  it("emits a completed sweep only after its final successful snapshot", async () => {
    const queue = [context(30), context(31)] satisfies NonEmpty<PrContext>;
    let state = createQueueState(queue, 0);
    const first = applyQueueSnapshot(
      state,
      await openSnapshot(queue[0]),
      0,
      options
    );
    expect(first.completedSweepRows).toBeNull();
    state = first.state;
    const second = applyQueueSnapshot(
      state,
      await openSnapshot(queue[1]),
      5,
      options
    );
    expect(
      second.completedSweepRows?.map((row) => Number(row.context.number))
    ).toEqual([30, 31]);
    expect(second.state.nextSweepAt).toBe(305);
  });

  it("ADVANCE continues directly to the new frontier without sleeping", async () => {
    const one = context(40);
    const two = context(41);
    const base = fakeReader();
    const reads = new Map<number, number>();
    const timeline: string[] = [];
    const reader = {
      ...base,
      async pullRequest(pr: PrContext) {
        timeline.push(`read:${pr.number}`);
        const facts = await base.pullRequest(pr);
        const count = (reads.get(pr.number) ?? 0) + 1;
        reads.set(pr.number, count);
        return pr.number === one.number && count > 1
          ? {
              ...facts,
              state: "MERGED" as const,
              mergedAt: "2026-07-26T00:00:00Z",
            }
          : facts;
      },
    } satisfies GitHubReader;
    let now = 0;
    let sleeps = 0;
    const emitted: ProgressVerdict[] = [];
    const running = runQueued({
      dependencies: {
        reader,
        clock: {
          now: () => now,
          observedAt: () => "2026-07-26T00:00:00.000Z",
          async sleep(seconds) {
            timeline.push("sleep");
            now += seconds;
            sleeps += 1;
            if (sleeps === 2) throw new Error("stop after advance proof");
          },
        },
        emit(verdict) {
          emitted.push(verdict);
          timeline.push(`emit:${verdict.kind}`);
        },
      },
      contexts: [one, two],
      options,
    });
    await expect(running).rejects.toThrow("stop after advance proof");
    expect(emitted.some((event) => event.kind === "ADVANCE")).toBe(true);
    const firstSleep = timeline.indexOf("sleep");
    expect(timeline.slice(firstSleep, firstSleep + 6)).toEqual([
      "sleep",
      "read:40",
      "emit:ADVANCE",
      "read:41",
      // The fast-path head pin re-reads each PR once per snapshot.
      "read:41",
      "emit:WAITING",
    ]);
  });

  it("deduplicates identical waits and schedules the next due sweep", async () => {
    const queue = [context(50)] satisfies NonEmpty<PrContext>;
    let state = createQueueState(queue, 0);
    state = applyQueueSnapshot(
      state,
      await openSnapshot(queue[0]),
      0,
      options
    ).state;
    const first = evaluateQueue(state, 0, options);
    expect(first.kind).toBe("waiting");
    if (first.kind !== "waiting") throw new Error("expected waiting");
    expect(first.emit).toBe(true);
    const second = evaluateQueue(first.state, 10, options);
    expect(second.kind).toBe("waiting");
    if (second.kind !== "waiting") throw new Error("expected waiting");
    expect(second.emit).toBe(false);
    expect(planQueue(second.state, 300).work?.kind).toBe("whole-stack-sweep");
  });

  it("attributes approval waits to the affected PR without parking a ready queue frontier", async () => {
    const ready = await openSnapshot(context(20));
    const needsApproval = await readSnapshot({
      reader: fakeReader({ facts: { reviewDecision: "REVIEW_REQUIRED" } }),
      context: context(21), pendingHistory: "omit", allowDraft: false,
    });
    const wait = { kind: "waiting", frontier: context(21), reason: { kind: "approval-required" } };
    expect(selectTierMajorStackDecision([ready, needsApproval])).toMatchObject(wait);

    const queue = createQueueState([ready.context, needsApproval.context], 0);
    const first = applyQueueSnapshot(queue, ready, 0, options);
    const both = applyQueueSnapshot(first.state, needsApproval, 0, options);
    expect(evaluateQueue(both.state, 0, options)).toMatchObject({
      kind: "waiting", frontier: context(20), reason: { kind: "merge-queue" },
    });
    const alone = createQueueState([needsApproval.context], 0);
    const last = applyQueueSnapshot(alone, needsApproval, 0, options);
    expect(evaluateQueue(last.state, 0, options)).toMatchObject(wait);
  });

  it("times out with the approval-required reason when approval stays outstanding", async () => {
    const frontier = context(20);
    const row = await readSnapshot({
      reader: fakeReader({ facts: { reviewDecision: "REVIEW_REQUIRED" } }),
      context: frontier,
      pendingHistory: "omit",
      allowDraft: false,
    });
    const state = createQueueState([frontier], 0);
    const applied = applyQueueSnapshot(state, row, 0, options);
    const verdict = evaluateQueue(applied.state, 60, { ...options, timeout: 30 });
    expect(verdict.kind).toBe("timeout");
    if (verdict.kind !== "timeout") throw new Error("expected timeout");
    expect(verdict.reason.kind).toBe("approval-required");
  });

  it("retains the generic queued-stack timeout for other waits", async () => {
    const frontier = context(20);
    const row = await readSnapshot({
      reader: fakeReader({ facts: { reviewDecision: "APPROVED" } }),
      context: frontier,
      pendingHistory: "omit",
      allowDraft: false,
    });
    const state = createQueueState([frontier], 0);
    const applied = applyQueueSnapshot(state, row, 0, options);
    const verdict = evaluateQueue(applied.state, 60, { ...options, timeout: 30 });
    expect(verdict.kind).toBe("timeout");
    if (verdict.kind !== "timeout") throw new Error("expected timeout");
    expect(verdict.reason.kind).toBe("queued-stack");
  });

  it("reports an approval wait before the deadline passes", async () => {
    const frontier = context(20);
    const row = await readSnapshot({
      reader: fakeReader({ facts: { reviewDecision: "REVIEW_REQUIRED" } }),
      context: frontier,
      pendingHistory: "omit",
      allowDraft: false,
    });
    const state = createQueueState([frontier], 0);
    const applied = applyQueueSnapshot(state, row, 0, options);
    const verdict = evaluateQueue(applied.state, 10, options);
    expect(verdict.kind).toBe("waiting");
    if (verdict.kind !== "waiting") throw new Error("expected waiting");
    expect(verdict.reason.kind).toBe("approval-required");
  });
});

it("uses the specified retry floor and cap", () => {
  expect(queryBackoffSeconds(1, 1)).toBe(60);
  expect(queryBackoffSeconds(1, 2)).toBe(120);
  expect(queryBackoffSeconds(60, 4)).toBe(300);
});
