import { describe, expect, it } from "bun:test";
import { mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { HOST_ENV_SCRUB_KEYS } from "../host-env.ts";
import {
  ChecksUnavailable,
  GhGitHubReader,
  PR_CHECK_ROLLUP_QUERY,
  WatcherQueryError,
  mapRollupNode,
  orderStack,
  paginateReviewThreads,
  parseFastCheck,
  parsePullRequest,
  parseReviewThreads,
  resolveChecks,
  resolveContext,
  run,
} from "./github.ts";
import {
  fakeReader,
  failedCheck,
  passingCheck,
  pendingCheck,
  skippedCheck,
} from "./fakes.test-helper.ts";
import { latestRun } from "./checks-order.ts";
import { parsePrNumber } from "./types.ts";

const context = {
  owner: "owner",
  repo: "repo",
  number: parsePrNumber(42),
};

describe("checks fallback chain", () => {
  it("uses a non-empty fast-path result without a rollup query", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [passingCheck("fast")] },
    });
    const read = await resolveChecks(reader, context);
    expect(read.source).toBe("gh-pr-checks");
    expect(read.checks.map((check) => check.name)).toEqual(["fast"]);
    expect(reader.calls).toEqual(["checksFastPath"]);
  });

  it("reads Greptile app provenance from the rollup", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          skippedCheck("Greptile Review"),
          passingCheck("Greptile Review"),
          passingCheck("ci"),
        ],
      },
      rollupPages: [
        {
          checks: [
            skippedCheck("Greptile Review", {
              appSlug: "greptile-apps",
              databaseId: 1,
            }),
            passingCheck("Greptile Review", {
              appSlug: "greptile-apps",
              databaseId: 2,
            }),
            passingCheck("ci", { appSlug: "github-actions" }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    const greptile = read.checks.filter(
      (check) => check.name === "Greptile Review"
    );
    // Latest per identity wins; the fast entries carry no app field.
    expect(greptile.map((check) => [check.kind, check.appSlug])).toEqual([
      ["passed", "greptile-apps"],
    ]);
  });

  it("paginates GraphQL when the fast path is unusable", async () => {
    const reader = fakeReader({
      fastPath: { kind: "unusable", exitCode: 8, stderr: "" },
      rollupPages: [
        { checks: [passingCheck("first")], endCursor: "next" },
        { checks: [failedCheck("second")], endCursor: null },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.source).toBe("graphql-rollup");
    expect(read.checks.map((check) => check.name)).toEqual(["first", "second"]);
    expect(reader.calls).toEqual([
      "checksFastPath",
      "checkRollupPage:null",
      "checkRollupPage:next",
    ]);
  });

  it("falls back when valid fast-path JSON represented an empty list", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [] },
      rollupPages: [{ checks: [pendingCheck("fallback")], endCursor: null }],
    });
    expect((await resolveChecks(reader, context)).checks[0].name).toBe(
      "fallback"
    );
    expect(reader.calls).toEqual(["checksFastPath", "checkRollupPage:null"]);
  });

  it("fails closed when both paths are empty", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "unusable",
        exitCode: 8,
        stderr: "credential cannot read checks",
      },
    });
    await expect(resolveChecks(reader, context)).rejects.toBeInstanceOf(
      ChecksUnavailable
    );
    expect(reader.calls).toEqual(["checksFastPath", "checkRollupPage:null"]);
  });
});

describe("fast-path CodeRabbit augmentation from the GraphQL rollup", () => {
  const rollupNode = (extra: Record<string, unknown>) => {
    const node = mapRollupNode({
      __typename: "CheckRun",
      name: "CodeRabbit",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: "2026-01-01T00:00:00Z",
      databaseId: 7,
      ...extra,
    });
    if (node === null) throw new Error("expected a rollup check");
    return node;
  };
  const fastCoderabbit = () =>
    parseFastCheck({
      name: "CodeRabbit",
      state: "SUCCESS",
      bucket: "pass",
      description: "",
      link: "https://example.invalid/cr",
      workflow: "",
      startedAt: "2026-01-01T00:00:00Z",
    });

  it("takes appSlug, description, startedAt, and databaseId from the authoritative GraphQL run", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            rollupNode({
              title: "Review was skipped",
              summary: "no reviewable files changed",
              checkSuite: { app: { slug: "github-actions" } },
            }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.source).toBe("gh-pr-checks");
    expect(reader.calls).toEqual(["checksFastPath", "checkRollupPage:null"]);
    const coderabbit = read.checks.find(
      (check) => check.name === "CodeRabbit"
    );
    expect(coderabbit).toMatchObject({
      appSlug: "github-actions",
      startedAt: "2026-01-01T00:00:00Z",
      databaseId: 7,
    });
    expect(coderabbit?.description).toContain("Review was skipped");
    expect(coderabbit?.description).toContain(
      "no reviewable files changed"
    );
    // Non-CodeRabbit fast entries are untouched.
    expect(
      read.checks.find((check) => check.name === "ci")?.appSlug
    ).toBeUndefined();
  });

  it("replaces a fast coderabbit entry with the GraphQL run when the fast path has no startedAt", async () => {
    const fast = parseFastCheck({
      name: "coderabbit-fake",
      state: "SUCCESS",
      bucket: "pass",
      description: "",
      link: "",
      workflow: "",
    });
    const node = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit-fake",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      checkSuite: { app: { slug: "github-actions" } },
    });
    if (node === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [fast] },
      rollupPages: [{ checks: [node], endCursor: null }],
    });
    const read = await resolveChecks(reader, context);
    expect(read.checks[0]).toMatchObject({ appSlug: "github-actions" });
  });

  it("propagates a retryable WatcherQueryError when augmentation fails", async () => {
    const base = fakeReader({
      fastPath: { kind: "checks", checks: [fastCoderabbit()] },
    });
    const reader = {
      ...base,
      async checkRollupPage() {
        throw new Error("graphql unavailable");
      },
    };
    // A thrown rollup fetch is retryable, not provenanceAttempted-marked
    // fast checks (which policy would turn into a terminal blocker).
    let caught: unknown;
    try {
      await resolveChecks(reader, context);
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(WatcherQueryError);
    if (!(caught instanceof WatcherQueryError)) throw caught;
    expect(caught.failure).toMatchObject({
      kind: "checks-unavailable",
      retryable: true,
    });
    expect(caught.failure.detail).toContain("graphql unavailable");
  });

  it("keeps fast-path entries unchanged when the rollup is empty", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [fastCoderabbit()] },
      rollupPages: [{ checks: [], endCursor: null }],
    });
    const read = await resolveChecks(reader, context);
    expect(read.checks[0].appSlug).toBeUndefined();
    expect(read.checks[0].startedAt).toBe("2026-01-01T00:00:00Z");
    // Empty rollup is still an attempted augmentation: marked, fields
    // otherwise unchanged.
    expect(read.checks[0].provenanceAttempted).toBe(true);
  });

  it("uses GraphQL coderabbit runs as authoritative, including GraphQL-only reruns", async () => {
    const fakeNode = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit-fake",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: "2026-01-01T00:06:00Z",
      databaseId: 100,
      title: "fake run",
      checkSuite: { app: { slug: "github-actions" } },
    });
    if (fakeNode === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            rollupNode({
              conclusion: "SKIPPED",
              startedAt: "2026-01-01T00:05:00Z",
              databaseId: 99,
              title: "Rerun skipped",
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
            fakeNode,
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.checks.map((check) => check.name)).toEqual([
      "ci",
      "CodeRabbit",
      "coderabbit-fake",
    ]);
    const exact = read.checks.find((check) => check.name === "CodeRabbit");
    expect(exact).toMatchObject({
      kind: "skipped",
      appSlug: "coderabbitai",
      databaseId: 99,
      provenanceAttempted: true,
    });
    expect(exact?.description).toContain("Rerun skipped");
    // The fast-path pass for the exact name is gone: GraphQL replaced it.
    expect(read.checks.filter((check) => check.name === "CodeRabbit")).toHaveLength(1);
    expect(read.checks.find((check) => check.name === "coderabbit-fake")).toMatchObject({
      appSlug: "github-actions",
      databaseId: 100,
      provenanceAttempted: true,
    });
    expect(
      read.checks.find((check) => check.name === "ci")?.provenanceAttempted
    ).toBeUndefined();
  });

  it("keeps unmatched fast coderabbit checks as unverified when the rollup succeeds", async () => {
    const fakeNode = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit-fake",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: "2026-01-01T00:02:00Z",
      databaseId: 8,
      checkSuite: { app: { slug: "github-actions" } },
    });
    if (fakeNode === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [{ checks: [fakeNode], endCursor: null }],
    });
    const read = await resolveChecks(reader, context);
    // The fast exact-name pass has no GraphQL counterpart: kept, but marked
    // provenance-attempted (unverified -> skipped in policy), never dropped.
    expect(read.checks.map((check) => check.name)).toEqual([
      "ci",
      "CodeRabbit",
      "coderabbit-fake",
    ]);
    const kept = read.checks.find((c) => c.name === "CodeRabbit");
    expect(kept?.provenanceAttempted).toBe(true);
  });

  it("replaces a fast pass when GraphQL returns reruns (no unverified duplicate)", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            rollupNode({
              conclusion: "SKIPPED",
              startedAt: "2026-01-01T00:05:00Z",
              databaseId: 99,
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
            rollupNode({
              conclusion: "SUCCESS",
              startedAt: "2026-01-01T00:06:00Z",
              databaseId: 100,
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    const exact = read.checks.filter((c) => c.name === "CodeRabbit");
    expect(exact).toHaveLength(1);
    expect(exact[0]).toMatchObject({ kind: "passed", appSlug: "coderabbitai" });
  });

  it("does not borrow slug or description across coderabbit runs with different apps, names, or timestamps", async () => {
    const fastFake = parseFastCheck({
      name: "coderabbit-fake",
      state: "SUCCESS",
      bucket: "pass",
      description: "",
      link: "",
      workflow: "",
      startedAt: "2026-01-01T00:00:00Z",
    });
    const githubNode = rollupNode({
      startedAt: "2026-01-01T00:02:00Z",
      databaseId: 20,
      title: "github run",
      checkSuite: { app: { slug: "github-actions" } },
    });
    const genuineFakeNode = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit-fake",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: "2026-01-01T00:03:00Z",
      databaseId: 21,
      title: "genuine run",
      checkSuite: { app: { slug: "coderabbitai" } },
    });
    if (genuineFakeNode === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [fastCoderabbit(), fastFake],
      },
      rollupPages: [
        { checks: [githubNode, genuineFakeNode], endCursor: null },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.checks).toHaveLength(2);
    expect(read.checks.find((check) => check.databaseId === 20)).toMatchObject({
      name: "CodeRabbit",
      appSlug: "github-actions",
      provenanceAttempted: true,
    });
    expect(
      read.checks.find((check) => check.databaseId === 20)?.description
    ).toContain("github run");
    expect(read.checks.find((check) => check.databaseId === 21)).toMatchObject({
      name: "coderabbit-fake",
      appSlug: "coderabbitai",
      provenanceAttempted: true,
    });
    expect(
      read.checks.find((check) => check.databaseId === 21)?.description
    ).toContain("genuine run");
  });

  it("does not borrow across runs sharing a timestamp", async () => {
    const shared = "2026-01-01T00:00:00Z";
    const fakeNode = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit-fake",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: shared,
      databaseId: 31,
      title: "fake shared",
      checkSuite: { app: { slug: "github-actions" } },
    });
    if (fakeNode === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            fakeNode,
            rollupNode({
              startedAt: shared,
              databaseId: 30,
              title: "exact shared",
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.checks.find((check) => check.databaseId === 30)).toMatchObject({
      name: "CodeRabbit",
      appSlug: "coderabbitai",
    });
    expect(
      read.checks.find((check) => check.databaseId === 30)?.description
    ).toContain("exact shared");
    expect(read.checks.find((check) => check.databaseId === 31)).toMatchObject({
      name: "coderabbit-fake",
      appSlug: "github-actions",
    });
    expect(
      read.checks.find((check) => check.databaseId === 31)?.description
    ).toContain("fake shared");
  });

  it("preserves an existing retryable WatcherQueryError when the rollup fails", async () => {
    const failure = new WatcherQueryError({
      kind: "command-exit",
      code: 1,
      retryable: true,
      detail: "graphql unavailable",
    });
    const base = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
    });
    const reader = {
      ...base,
      async checkRollupPage() {
        throw failure;
      },
    };
    await expect(resolveChecks(reader, context)).rejects.toBe(failure);
  });

  it("marks provenanceAttempted on fast coderabbit checks when the rollup is empty", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [{ checks: [], endCursor: null }],
    });
    const read = await resolveChecks(reader, context);
    expect(
      read.checks.find((check) => check.name === "CodeRabbit")
    ).toMatchObject({ provenanceAttempted: true });
  });

  it("does not mark provenanceAttempted when no augmentation is attempted", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [passingCheck("fast")] },
    });
    const read = await resolveChecks(reader, context);
    expect(reader.calls).toEqual(["checksFastPath"]);
    expect(read.checks[0].provenanceAttempted).toBeUndefined();
  });

  it("marks provenanceAttempted on coderabbit-identity checks from the GraphQL fallback", async () => {
    const reader = fakeReader({
      fastPath: { kind: "unusable", exitCode: 8, stderr: "" },
      rollupPages: [
        {
          checks: [
            rollupNode({
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
            passingCheck("ci"),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    expect(read.source).toBe("graphql-rollup");
    expect(
      read.checks.find((check) => check.name === "CodeRabbit")
    ).toMatchObject({ provenanceAttempted: true });
    expect(
      read.checks.find((check) => check.name === "ci")?.provenanceAttempted
    ).toBeUndefined();
  });

  it("inserts only the latest GraphQL coderabbit run per identity", async () => {
    const oldFailed = mapRollupNode({
      __typename: "CheckRun",
      name: "coderabbit",
      status: "COMPLETED",
      conclusion: "FAILURE",
      startedAt: "2026-01-01T00:01:00Z",
      databaseId: 1,
      title: "old failed run",
      checkSuite: { app: { slug: "coderabbitai" } },
    });
    if (oldFailed === null) throw new Error("expected a rollup check");
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            oldFailed,
            rollupNode({
              conclusion: "SUCCESS",
              startedAt: "2026-01-01T00:05:00Z",
              databaseId: 9,
              title: "latest pass",
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    // Normalized name + verified bucket: the older failed run (name
    // "coderabbit") is superseded by the latest "CodeRabbit" run and
    // must not enter the result (it would feed failed classification).
    expect(read.checks.map((check) => check.name)).toEqual([
      "ci",
      "CodeRabbit",
    ]);
    expect(read.checks.some((check) => check.kind === "failed")).toBe(false);
    expect(
      read.checks.find((check) => check.name === "CodeRabbit")
    ).toMatchObject({ kind: "passed", databaseId: 9 });
    expect(
      read.checks.find((check) => check.name === "CodeRabbit")?.description
    ).toContain("latest pass");
  });

  it("selects the latest GraphQL coderabbit run by databaseId desc, then startedAt desc, then rollup order", async () => {
    const node = (extra: Record<string, unknown>) => {
      const mapped = mapRollupNode({
        __typename: "CheckRun",
        name: "CodeRabbit",
        status: "COMPLETED",
        conclusion: "SUCCESS",
        title: "run",
        checkSuite: { app: { slug: "coderabbitai" } },
        ...extra,
      });
      if (mapped === null) throw new Error("expected a rollup check");
      return mapped;
    };
    const winnerDescription = async (
      rollupChecks: readonly ReturnType<typeof node>[]
    ) => {
      const reader = fakeReader({
        fastPath: {
          kind: "checks",
          checks: [passingCheck("ci"), fastCoderabbit()],
        },
        rollupPages: [{ checks: rollupChecks, endCursor: null }],
      });
      const read = await resolveChecks(reader, context);
      const coderabbit = read.checks.filter(
        (check) => check.name === "CodeRabbit"
      );
      expect(coderabbit).toHaveLength(1);
      return coderabbit[0].description;
    };
    // databaseId desc wins over startedAt and rollup position.
    expect(
      await winnerDescription([
        node({
          databaseId: 99,
          startedAt: "2026-01-01T00:01:00Z",
          title: "high-id",
        }),
        node({
          databaseId: 2,
          startedAt: "2026-01-01T00:09:00Z",
          title: "late-start-low-id",
          conclusion: "FAILURE",
        }),
      ])
    ).toContain("high-id");
    // No databaseIds: startedAt desc wins over rollup position.
    expect(
      await winnerDescription([
        node({
          databaseId: undefined,
          startedAt: "2026-01-01T00:09:00Z",
          title: "late-start",
        }),
        node({
          databaseId: undefined,
          startedAt: "2026-01-01T00:01:00Z",
          title: "early-start",
        }),
      ])
    ).toContain("late-start");
    // Neither: later rollup order wins.
    expect(
      await winnerDescription([
        node({
          databaseId: undefined,
          startedAt: "2026-01-01T00:01:00Z",
          title: "first",
        }),
        node({
          databaseId: undefined,
          startedAt: "2026-01-01T00:01:00Z",
          title: "second",
        }),
      ])
    ).toContain("second");
  });

  it("orders runs by id, then startedAt, then rollup order", () => {
    const node = (extra: Record<string, unknown>) => {
      const mapped = mapRollupNode({
        __typename: "CheckRun",
        name: "CodeRabbit",
        status: "COMPLETED",
        conclusion: "SUCCESS",
        title: "run",
        checkSuite: { app: { slug: "coderabbitai" } },
        ...extra,
      });
      if (mapped === null) throw new Error("expected a rollup check");
      return mapped;
    };
    // One total order: a missing databaseId sorts below every real id, so
    // startedAt only decides between runs that already tie on the id.
    const order = [
      node({ databaseId: 99, startedAt: "2026-01-01T00:01:00Z", title: "older-with-id" }),
      node({ startedAt: "2026-01-01T00:09:00Z", title: "newer-without-id" }),
      node({ databaseId: 99, startedAt: "2026-01-01T00:05:00Z", title: "same-id-middle" }),
      node({ databaseId: 99, startedAt: "2026-01-01T00:09:00Z", title: "same-id-latest" }),
    ];
    const permutations = [
      [0, 1, 2, 3],
      [3, 2, 1, 0],
      [1, 3, 0, 2],
      [2, 0, 3, 1],
    ];
    for (const permutation of permutations) {
      expect(latestRun(permutation.map((index) => order[index]!))?.check).toBe(
        order[3]!
      );
    }
    expect(latestRun([order[1]!, order[0]!])?.check).toBe(order[0]!);
  });

  it("keeps distinct app-bucket coderabbit identities while dropping superseded same-bucket runs", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), fastCoderabbit()],
      },
      rollupPages: [
        {
          checks: [
            rollupNode({
              conclusion: "FAILURE",
              databaseId: 1,
              title: "old verified failed",
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
            rollupNode({
              conclusion: "SUCCESS",
              databaseId: 10,
              title: "new verified pass",
              checkSuite: { app: { slug: "coderabbitai" } },
            }),
            rollupNode({
              conclusion: "FAILURE",
              databaseId: 11,
              title: "forged failed",
              checkSuite: { app: { slug: "github-actions" } },
            }),
          ],
          endCursor: null,
        },
      ],
    });
    const read = await resolveChecks(reader, context);
    const databaseIds = read.checks.flatMap((check) =>
      check.databaseId === undefined ? [] : [check.databaseId]
    );
    // Verified bucket keeps only db 10; the present-other bucket is a
    // distinct identity and keeps db 11. Superseded db 1 is gone.
    expect(databaseIds.sort((a, b) => a - b)).toEqual([10, 11]);
    expect(
      read.checks.find((check) => check.databaseId === 10)?.name
    ).toBe("CodeRabbit");
    expect(
      read.checks.find((check) => check.databaseId === 11)?.appSlug
    ).toBe("github-actions");
  });

  it("requests only schema-real fields in the rollup query", () => {
    // Live schema: CheckRun has no output{} object and StatusContext has
    // no startedAt; both would fail the whole query. title/summary and
    // createdAt are the real equivalents.
    expect(PR_CHECK_ROLLUP_QUERY).toContain("startedAt");
    expect(PR_CHECK_ROLLUP_QUERY).toContain("databaseId");
    expect(PR_CHECK_ROLLUP_QUERY).toContain("title");
    expect(PR_CHECK_ROLLUP_QUERY).toContain("summary");
    expect(PR_CHECK_ROLLUP_QUERY).toContain("createdAt");
    expect(PR_CHECK_ROLLUP_QUERY).not.toContain("output");
  });
});

// Mixed-commit pinning: RollupPage carries the parent commit oid as
// headOid (selected by PR_CHECK_ROLLUP_QUERY), fetchRollupChecks enforces
// cross-page consistency + expectedHeadOid equality, and resolveChecks
// pins the oid-less fast path by re-reading the PR head.
describe("rollup commit identity pinning (mixed-commit)", () => {
  it("returns a page whose headOid comes from the payload commit oid", async () => {
    expect(PR_CHECK_ROLLUP_QUERY).toMatch(/\boid\b/);
    const reader = new GhGitHubReader(async (argv) => {
      const query = argv.find((arg) => arg.startsWith("query=")) ?? "";
      expect(query).toMatch(/\boid\b/);
      return {
        data: {
          repository: {
            pullRequest: {
              commits: {
                nodes: [
                  {
                    commit: {
                      oid: "other-head",
                      statusCheckRollup: {
                        contexts: {
                          nodes: [
                            {
                              __typename: "CheckRun",
                              name: "ci",
                              status: "COMPLETED",
                              conclusion: "SUCCESS",
                            },
                          ],
                          pageInfo: { hasNextPage: false, endCursor: null },
                        },
                      },
                    },
                  },
                ],
              },
            },
          },
        },
      };
    });
    const page = await reader.checkRollupPage(context, null);
    expect(Object.keys(page).sort()).toEqual(["checks", "endCursor", "headOid"]);
    expect(page.headOid).toBe("other-head");
    expect(page.checks.map((check) => check.name)).toEqual(["ci"]);
  });

  it("resolveChecks rejects a rollup pinned to a different head than expected", async () => {
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [
          parseFastCheck({
            name: "CodeRabbit",
            state: "SUCCESS",
            bucket: "pass",
            description: "",
            link: "https://example.invalid/cr",
            workflow: "",
            startedAt: "2026-01-01T00:00:00Z",
          }),
        ],
      },
      rollupPages: [
        { checks: [passingCheck("CodeRabbit")], endCursor: null, headOid: "new-head" },
      ],
    });
    await expect(
      resolveChecks(reader, context, "expected-head")
    ).rejects.toBeInstanceOf(WatcherQueryError);
  });

  it("resolveChecks rejects a fallback rollup pinned to a different head than expected", async () => {
    const reader = fakeReader({
      fastPath: { kind: "unusable", exitCode: 8, stderr: "" },
      rollupPages: [
        { checks: [passingCheck("ci")], endCursor: null, headOid: "new-head" },
      ],
    });
    await expect(
      resolveChecks(reader, context, "expected-head")
    ).rejects.toBeInstanceOf(WatcherQueryError);
  });

  it("resolveChecks rejects when rollup pages disagree on head oid", async () => {
    const reader = fakeReader({
      fastPath: { kind: "unusable", exitCode: 8, stderr: "" },
      rollupPages: [
        { checks: [], endCursor: "c1", headOid: "head-a" },
        { checks: [], endCursor: null, headOid: "head-b" },
      ],
    });
    await expect(resolveChecks(reader, context)).rejects.toBeInstanceOf(
      WatcherQueryError
    );
  });
});

describe("rollup node mapping", () => {
  it("maps terminal and non-terminal CheckRun states fail closed", () => {
    const cases = [
      ["IN_PROGRESS", null, "pending", "PENDING"],
      ["COMPLETED", "SUCCESS", "passed", "SUCCESS"],
      ["COMPLETED", "NEUTRAL", "skipped", "NEUTRAL"],
      ["COMPLETED", "SKIPPED", "skipped", "SKIPPED"],
      ["COMPLETED", "ACTION_REQUIRED", "failed", "ACTION_REQUIRED"],
      ["COMPLETED", "TIMED_OUT", "failed", "FAILURE"],
      ["COMPLETED", "FUTURE_VALUE", "failed", "FAILURE"],
    ] as const;
    for (const [status, conclusion, kind, reportedState] of cases) {
      expect(
        mapRollupNode({
          __typename: "CheckRun",
          name: "ci",
          status,
          conclusion,
        })
      ).toMatchObject({ kind, reportedState });
    }
  });

  it("classifies an in-progress Code Review Gate from the rollup as the gate", () => {
    expect(
      mapRollupNode({
        __typename: "CheckRun",
        name: "Code Review Gate",
        status: "IN_PROGRESS",
        conclusion: null,
      })
    ).toMatchObject({ kind: "code-review-gate" });
    expect(
      mapRollupNode({
        __typename: "StatusContext",
        context: "Code Review Gate",
        state: "PENDING",
      })
    ).toMatchObject({ kind: "code-review-gate" });
  });

  it("populates appSlug from the GraphQL checkSuite app slug", () => {
    expect(PR_CHECK_ROLLUP_QUERY).toContain("checkSuite");
    expect(PR_CHECK_ROLLUP_QUERY).toContain("slug");
    expect(
      mapRollupNode({
        __typename: "CheckRun",
        name: "CodeRabbit",
        status: "COMPLETED",
        conclusion: "SUCCESS",
        checkSuite: { app: { slug: "coderabbitai" } },
      })
    ).toMatchObject({ kind: "passed", appSlug: "coderabbitai" });
    expect(
      mapRollupNode({
        __typename: "CheckRun",
        name: "CodeRabbit",
        status: "COMPLETED",
        conclusion: "SKIPPED",
        checkSuite: { app: { slug: "github-actions" } },
      })
    ).toMatchObject({ kind: "skipped", appSlug: "github-actions" });
    // No suite/app in the payload: appSlug stays absent, not invented.
    expect(
      mapRollupNode({
        __typename: "CheckRun",
        name: "ci",
        status: "COMPLETED",
        conclusion: "SUCCESS",
      })?.appSlug
    ).toBeUndefined();
  });

  it("trusts only checkSuite.app.slug, never invented REST shapes", () => {
    const base = {
      __typename: "CheckRun",
      name: "CodeRabbit",
      status: "COMPLETED",
      conclusion: "SUCCESS",
    };
    // Malformed/absent provenance stays undefined (back-compat).
    for (const node of [
      { ...base, checkSuite: null },
      { ...base, checkSuite: { app: null } },
      { ...base, checkSuite: { app: { slug: 123 } } },
      { ...base, checkSuite: { app: {} } },
      { ...base, checkSuite: "coderabbitai" },
      // REST-shaped fallbacks GraphQL never sends must be ignored.
      { ...base, app: { slug: "coderabbitai" } },
      { ...base, appSlug: "coderabbitai" },
    ]) {
      expect(mapRollupNode(node)?.appSlug).toBeUndefined();
    }
    // An empty-string slug is present-and-wrong, not absent: downstream
    // forgery detection must see it.
    expect(
      mapRollupNode({ ...base, checkSuite: { app: { slug: "" } } })?.appSlug
    ).toBe("");
    // Direct shapes must not override or resurrect a missing suite slug.
    expect(
      mapRollupNode({
        ...base,
        appSlug: "coderabbitai",
        checkSuite: { app: { slug: "github-actions" } },
      })?.appSlug
    ).toBe("github-actions");
  });

  it("populates startedAt, databaseId, and title+summary description", () => {
    const node = mapRollupNode({
      __typename: "CheckRun",
      name: "CodeRabbit",
      status: "COMPLETED",
      conclusion: "SUCCESS",
      startedAt: "2026-01-01T00:00:00Z",
      databaseId: 42,
      title: "Review skipped",
      summary: "no reviewable files changed",
      checkSuite: { app: { slug: "coderabbitai" } },
    });
    expect(node).toMatchObject({
      kind: "passed",
      startedAt: "2026-01-01T00:00:00Z",
      databaseId: 42,
      appSlug: "coderabbitai",
    });
    expect(node?.description).toContain("Review skipped");
    expect(node?.description).toContain("no reviewable files changed");
    // Defensive synthetic output{} shape (not the live GraphQL schema).
    const outputNode = mapRollupNode({
      ...{
        __typename: "CheckRun",
        name: "CodeRabbit",
        status: "COMPLETED",
        conclusion: "SUCCESS",
      },
      output: { title: "Publication error", summary: "could not publish" },
    });
    expect(outputNode?.description).toContain("Publication error");
    expect(outputNode?.description).toContain("could not publish");
    // StatusContext carries no startedAt in the schema; createdAt is its
    // start stamp, and a synthetic startedAt wins when present.
    expect(
      mapRollupNode({
        __typename: "StatusContext",
        context: "ci",
        state: "SUCCESS",
        createdAt: "2026-01-02T00:00:00Z",
      })
    ).toMatchObject({ startedAt: "2026-01-02T00:00:00Z" });
    expect(
      mapRollupNode({
        __typename: "StatusContext",
        context: "ci",
        state: "SUCCESS",
        startedAt: "2026-01-03T00:00:00Z",
        createdAt: "2026-01-02T00:00:00Z",
      })
    ).toMatchObject({ startedAt: "2026-01-03T00:00:00Z" });
    // Absent stamps/ids stay absent; descriptions are not invented.
    const bare = mapRollupNode({
      __typename: "CheckRun",
      name: "ci",
      status: "COMPLETED",
      conclusion: "SUCCESS",
    });
    expect(bare?.startedAt).toBeUndefined();
    expect(bare?.databaseId).toBeUndefined();
    expect(bare?.description).toBe("");
  });

  it("reads a defensive startedAt on the fast path only", () => {
    const fast = {
      name: "CodeRabbit",
      state: "SUCCESS",
      bucket: "pass",
      description: "",
      link: "",
      workflow: "",
    };
    expect(
      parseFastCheck({ ...fast, startedAt: "2026-01-01T00:00:00Z" })
    ).toMatchObject({ startedAt: "2026-01-01T00:00:00Z" });
    expect(parseFastCheck(fast).startedAt).toBeUndefined();
    expect(
      parseFastCheck({ ...fast, startedAt: null }).startedAt
    ).toBeUndefined();
    expect(
      parseFastCheck({ ...fast, startedAt: 42 }).startedAt
    ).toBeUndefined();
    expect(
      parseFastCheck({ ...fast, startedAt: "" }).startedAt
    ).toBeUndefined();
  });

  it("leaves appSlug undefined on the fast path, which carries no app field", () => {
    expect(
      parseFastCheck({
        name: "CodeRabbit",
        state: "SUCCESS",
        bucket: "pass",
        description: "",
        link: "",
        workflow: "",
      })
    ).toMatchObject({ kind: "passed", name: "CodeRabbit" });
    expect(
      parseFastCheck({
        name: "CodeRabbit",
        state: "SUCCESS",
        bucket: "pass",
        description: "",
        link: "",
        workflow: "",
      }).appSlug
    ).toBeUndefined();
  });

  it("maps StatusContext states and drops unknown typenames", () => {
    expect(
      mapRollupNode({
        __typename: "StatusContext",
        context: "ci",
        state: "EXPECTED",
      })
    ).toMatchObject({ kind: "pending", reportedState: "PENDING" });
    expect(
      mapRollupNode({
        __typename: "StatusContext",
        context: "ci",
        state: "FUTURE_VALUE",
      })
    ).toMatchObject({ kind: "failed", reportedState: "FUTURE_VALUE" });
    expect(mapRollupNode({ __typename: "FutureNode" })).toBeNull();
  });
});

describe("closed enum parsing", () => {
  const rawPullRequest = {
    mergeable: "MERGEABLE",
    mergeStateStatus: "CLEAN",
    reviewDecision: "APPROVED",
    headRefOid: "head",
    headRefName: "feature",
    baseRefName: "main",
    state: "OPEN",
    mergedAt: null,
    isDraft: false,
  };

  it("accepts mergeStateStatus CONFLICTING", () => {
    expect(
      parsePullRequest(
        { ...rawPullRequest, mergeStateStatus: "CONFLICTING" },
        context
      ).mergeStateStatus
    ).toBe("CONFLICTING");
  });

  it("reads gh's empty reviewDecision as no decision rather than a parse failure", () => {
    expect(
      parsePullRequest({ ...rawPullRequest, reviewDecision: "" }, context)
        .reviewDecision
    ).toBeNull();
  });

  it("still rejects an unknown reviewDecision", () => {
    expect(() =>
      parsePullRequest({ ...rawPullRequest, reviewDecision: "MAYBE" }, context)
    ).toThrow(WatcherQueryError);
  });

  it("rejects unknown enum values as retryable errors carrying the raw value", () => {
    try {
      parsePullRequest(
        { ...rawPullRequest, mergeStateStatus: "FUTURE_STATE" },
        context
      );
      throw new Error("expected parser to throw");
    } catch (error) {
      expect(error).toBeInstanceOf(WatcherQueryError);
      if (!(error instanceof WatcherQueryError)) throw error;
      expect(error.failure).toMatchObject({
        kind: "missing-key",
        retryable: true,
        rawValue: '"FUTURE_STATE"',
      });
    }
  });
});

it("annotates Bugbot threads with distinct review-pass counts", () => {
  const response = {
    data: {
      repository: {
        pullRequest: {
          reviewThreads: {
            nodes: [
              {
                id: "one",
                isResolved: false,
                comments: {
                  nodes: [
                    {
                      body: "RUN_ID: run-1",
                      createdAt: "now",
                      path: "a.ts",
                      line: 1,
                      author: { login: "bugbot" },
                    },
                  ],
                },
              },
              {
                id: "two",
                isResolved: false,
                comments: {
                  nodes: [
                    {
                      body: "CURSOR_AUTOMATION_ID: run-2 severity high",
                      createdAt: "now",
                      path: null,
                      line: null,
                      author: { login: "cursor" },
                    },
                  ],
                },
              },
              {
                id: "resolved",
                isResolved: true,
                comments: {
                  nodes: [
                    {
                      body: "RUN_ID: run-3",
                      createdAt: "now",
                      path: null,
                      line: null,
                      author: { login: "bugbot" },
                    },
                  ],
                },
              },
            ],
          },
        },
      },
    },
  };
  const threads = parseReviewThreads(response);
  expect(threads).toHaveLength(2);
  expect(threads.map((thread) => thread.isBugbot)).toEqual([true, true]);
  expect(threads.map((thread) => thread.bugbotReviewPasses)).toEqual([3, 3]);
});

describe("context and stack discovery", () => {
  it("returns a fully explicit context without any reader call", async () => {
    const reader = fakeReader();
    expect(
      await resolveContext({
        reader,
        owner: "explicit",
        repo: "repo",
        pr: context.number,
      })
    ).toEqual({ owner: "explicit", repo: "repo", number: context.number });
    expect(reader.calls).toEqual([]);
  });

  it("uses the local origin before currentPr for an explicit number", async () => {
    const reader = fakeReader({ origin: { owner: "local", repo: "checkout" } });
    expect(
      await resolveContext({
        reader,
        owner: null,
        repo: null,
        pr: context.number,
      })
    ).toEqual({ owner: "local", repo: "checkout", number: context.number });
    expect(reader.calls).toEqual(["originRepo"]);
  });

  it("orders the connected stack bottom-to-top", () => {
    const ordered = orderStack(context, [
      {
        number: parsePrNumber(41),
        headRefName: "base-feature",
        baseRefName: "main",
        headRepository: context,
      },
      {
        number: context.number,
        headRefName: "feature",
        baseRefName: "base-feature",
        headRepository: context,
      },
      {
        number: parsePrNumber(43),
        headRefName: "upstack",
        baseRefName: "feature",
        headRepository: context,
      },
    ]);
    expect(ordered.map((item) => Number(item.number))).toEqual([41, 42, 43]);
  });
});

describe("stack ordering is cycle-safe", () => {
  it("does not loop when fork and base branches have the same name", () => {
    const ordered = orderStack(context, [
      { number: context.number, headRefName: "master", baseRefName: "master",
        headRepository: { owner: "contributor", repo: "repo" } },
    ]);
    expect(ordered.map((item) => Number(item.number))).toEqual([42]);
  });

  it("rejects a two-PR head/base cycle", () => {
    expect(() => orderStack(context, [
      { number: parsePrNumber(41), headRefName: "a", baseRefName: "b", headRepository: context },
      { number: context.number, headRefName: "b", baseRefName: "a", headRepository: context },
    ])).toThrow(WatcherQueryError);
  });
});

describe("review thread pagination", () => {
  it("fetches pages to exhaustion and merges nodes", async () => {
    const resolved = { id: "r", isResolved: true, comments: { nodes: [] } };
    const unresolved = { id: "u", isResolved: false, comments: { nodes: [] } };
    const page1 = {
      nodes: Array.from({ length: 100 }, () => resolved),
      endCursor: "cursor1",
    };
    const page2 = { nodes: [unresolved], endCursor: null };
    let calls = 0;
    const nodes = await paginateReviewThreads(async (after) => {
      calls += 1;
      expect(after).toEqual(calls === 1 ? null : "cursor1");
      return calls === 1 ? page1 : page2;
    });
    expect(calls).toBe(2);
    expect(nodes).toHaveLength(101);
  });

  it("stops after a single page when there is no next cursor", async () => {
    const nodes = await paginateReviewThreads(async () => ({
      nodes: [{ id: "one", isResolved: true, comments: { nodes: [] } }],
      endCursor: null,
    }));
    expect(nodes).toHaveLength(1);
  });
});

describe("command execution", () => {
  it.skipIf(process.platform === "win32")(
    "kills a hung child at the timeout",
    async () => {
      // --timeout is only checked between poll steps, so the child itself
      // must be capped: a gh that never returns would wedge the watcher.
      const bin = join(tmpdir(), `fake-gh-${process.pid}-${Date.now()}`);
      await mkdir(bin, { recursive: true });
      // A background child keeps the stdio pipes open after the shell is
      // killed, which is exactly the credential-helper shape: settle must not
      // wait for `close`.
      await writeFile(join(bin, "gh"), "#!/bin/sh\nsleep 5 &\nwait\n", { mode: 0o755 });
      const originalPath = process.env.PATH;
      process.env.PATH = `${bin}${delimiter}${originalPath ?? ""}`;
      try {
        const started = Date.now();
        const result = await run(["gh", "pr", "list"], 200);
        expect(result.code).not.toBe(0);
        expect(Date.now() - started).toBeLessThan(2000);
      } finally {
        process.env.PATH = originalPath;
        await rm(bin, { recursive: true, force: true });
      }
    },
    10_000
  );

  it("does not disturb a fast child", async () => {
    const result = await run(["git", "--version"], 60_000);
    expect(result.code).toBe(0);
    expect(result.stdout).toContain("git version");
  });

  it("scrubs inherited Git and GH environment overrides from spawned children", async () => {
    const original = new Map<string, string | undefined>(
      HOST_ENV_SCRUB_KEYS.map((key) => [key, process.env[key]])
    );
    try {
      for (const key of HOST_ENV_SCRUB_KEYS) {
        process.env[key] = `/poison/${key}`;
      }
      const result = await run([
        process.execPath,
        "-e",
        "process.stdout.write(JSON.stringify(process.env))",
      ]);
      expect(result.code).toBe(0);
      const env = JSON.parse(result.stdout) as Record<string, string>;
      for (const key of HOST_ENV_SCRUB_KEYS) {
        expect(env[key]).toBeUndefined();
      }
    } finally {
      for (const [key, value] of original) {
        if (value === undefined) {
          delete process.env[key];
        } else {
          process.env[key] = value;
        }
      }
    }
  });

  it.skipIf(process.platform === "win32")(
    "settles a normal exit even when a descendant holds the pipes",
    async () => {
      // Regression: after a NORMAL exit (signal null, child not killed) the
      // spawn timeout is already cleared, so a lingering grandchild holding
      // stdout/stderr kept `close` from ever firing and wedged the watcher.
      const started = Date.now();
      const result = await run(["sh", "-c", "(sleep 5) & exit 0"], 60_000);
      expect(result.code).toBe(0);
      expect(Date.now() - started).toBeLessThan(3000);
    },
    10_000
  );
});

describe("fast-path head pinning", () => {
  it("rejects fast-path checks when the PR head moved past the expected head", async () => {
    // `gh pr checks` has no commit oid: without this pin a push between the
    // facts read and the checks read paired old facts with new-head checks.
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [passingCheck("ci")] },
      facts: { headRefOid: "new-head" },
    });
    await expect(
      resolveChecks(reader, context, "expected-head")
    ).rejects.toBeInstanceOf(WatcherQueryError);
    expect(reader.calls).toEqual(["checksFastPath", "pullRequest"]);
  });

  it("returns fast-path checks when the head still matches", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [passingCheck("ci")] },
      facts: { headRefOid: "expected-head" },
    });
    const read = await resolveChecks(reader, context, "expected-head");
    expect(read.source).toBe("gh-pr-checks");
    expect(reader.calls).toEqual(["checksFastPath", "pullRequest"]);
  });

  it("does not re-read the head when no expected head is known", async () => {
    const reader = fakeReader({
      fastPath: { kind: "checks", checks: [passingCheck("ci")] },
    });
    await resolveChecks(reader, context, null);
    expect(reader.calls).toEqual(["checksFastPath"]);
  });

  it("pins before the CodeRabbit augmentation branch too", async () => {
    // The augmentation branch keeps non-CodeRabbit fast entries, so a rollup
    // that passes its own pin could still pair them with an intervening head.
    const reader = fakeReader({
      fastPath: {
        kind: "checks",
        checks: [passingCheck("ci"), passingCheck("CodeRabbit")],
      },
      facts: { headRefOid: "new-head" },
      rollupPages: [
        { checks: [passingCheck("CodeRabbit")], endCursor: null, headOid: "expected-head" },
      ],
    });
    await expect(
      resolveChecks(reader, context, "expected-head")
    ).rejects.toBeInstanceOf(WatcherQueryError);
    expect(reader.calls).toEqual(["checksFastPath", "pullRequest"]);
  });
});
