import { describe, expect, it } from "bun:test";
import { main } from "./cli.ts";
import { fakeReader, passingCheck } from "./fakes.test-helper.ts";
import {
  GhGitHubReader,
  WatcherQueryError,
  orderStack,
  resolveChecks,
} from "./github.ts";
import { classifyPr, readSnapshot } from "./policy.ts";
import { parsePrNumber } from "./types.ts";

const context = { owner: "owner", repo: "repo", number: parsePrNumber(42) };
const pr = (number: number, head: string, base: string, owner = "owner", repo = "repo") => ({
  number: parsePrNumber(number),
  headRefName: head,
  baseRefName: base,
  headRepository: { owner, repo },
});
const thread = (id: string, resolved: boolean, runId?: string) => ({
  id,
  isResolved: resolved,
  comments: {
    nodes: runId === undefined ? [] : [{
      body: `RUN_ID: ${runId}`,
      createdAt: "now",
      path: null,
      line: null,
      author: { login: "bugbot" },
    }],
  },
});
const threadPage = (nodes: readonly unknown[], pageInfo: unknown) => ({
  data: { repository: { pullRequest: { reviewThreads: { nodes, pageInfo } } } },
});
const checkPage = (pageInfo: unknown) => ({
  data: { repository: { pullRequest: { commits: { nodes: [{ commit: {
    statusCheckRollup: { contexts: {
      nodes: [{ __typename: "CheckRun", name: "ci", status: "COMPLETED", conclusion: "SUCCESS" }],
      pageInfo,
    } },
  } }] } } } },
});

async function decision(reader: GhGitHubReader) {
  const snapshot = await readSnapshot({
    reader: {
      ...fakeReader({ facts: { mergeStateStatus: "BLOCKED" } }),
      reviewThreads: c => reader.reviewThreads(c),
    },
    context,
    allowDraft: false,
    pendingHistory: "include",
  });
  return classifyPr(snapshot);
}

describe("real review reader and readiness", () => {
  it("blocks on page two and counts Bugbot passes across resolved and open pages", async () => {
    const cursors: (string | null)[] = [];
    const reader = new GhGitHubReader(async argv => {
      expect(argv.slice(0, 3)).toEqual(["gh", "api", "graphql"]);
      const query = argv.find(arg => arg.startsWith("query=")) ?? "";
      expect(query).toContain("after: $after");
      expect(query).toContain("pageInfo");
      const after = argv.find(arg => arg.startsWith("after="))?.slice(6) ?? null;
      cursors.push(after);
      if (cursors.length > 2) throw new Error("unexpected third page request");
      if (after === null) {
        return threadPage(Array.from({ length: 100 }, (_, i) => thread(`resolved-${i}`, true, "pass-1")),
          { hasNextPage: true, endCursor: "page-2" });
      }
      expect(after).toBe("page-2");
      return threadPage([thread("unresolved-101", false, "pass-2")],
        { hasNextPage: false, endCursor: "last" });
    });
    const result = await decision(reader);
    expect(result).toMatchObject({ kind: "blocker", blocker: {
      kind: "review-threads",
      threads: [{ id: "unresolved-101", isBugbot: true, bugbotReviewPasses: 2 }],
    } });
    expect(cursors).toEqual([null, "page-2"]);
  });

  it("returns ready after reading two entirely resolved pages", async () => {
    const reader = new GhGitHubReader(async argv => {
      const last = argv.includes("after=page-2");
      return threadPage([thread(last ? "last" : "first", true)],
        { hasNextPage: !last, endCursor: last ? null : "page-2" });
    });
    expect(await decision(reader)).toMatchObject({ kind: "ready" });
  });

  for (const cursor of [null, "", "   "]) {
    it(`rejects a next page with unusable cursor ${JSON.stringify(cursor)}`, async () => {
      let calls = 0;
      const reader = new GhGitHubReader(async () => {
        if (++calls > 2) throw new Error("unusable cursor was followed");
        return threadPage([], { hasNextPage: true, endCursor: cursor });
      });
      await expect(decision(reader)).rejects.toBeInstanceOf(WatcherQueryError);
    });
  }

  it("rejects missing page metadata instead of returning an empty list", async () => {
    const reader = new GhGitHubReader(async () => threadPage([], undefined));
    await expect(decision(reader)).rejects.toBeInstanceOf(WatcherQueryError);
  });

  it("rejects a cursor cycle before requesting a page twice", async () => {
    let calls = 0;
    const reader = new GhGitHubReader(async () => {
      calls += 1;
      if (calls > 3) throw new Error("pagination did not stop on a cursor cycle");
      return threadPage([], { hasNextPage: true, endCursor: calls === 2 ? "b" : "a" });
    });
    await expect(decision(reader)).rejects.toBeInstanceOf(WatcherQueryError);
    expect(calls).toBe(3);
  });

  it("does not certify a partially read result when the second request fails", async () => {
    const failure = new WatcherQueryError({ kind: "command-exit", code: 1, retryable: true, detail: "API unavailable" });
    const reader = new GhGitHubReader(async argv => {
      if (argv.includes("after=next")) throw failure;
      return threadPage([], { hasNextPage: true, endCursor: "next" });
    });
    await expect(decision(reader)).rejects.toBe(failure);
  });
});

describe("check pagination uses the same fail-closed contract", () => {
  it("rejects an unfinished check page without a usable cursor", async () => {
    const reader = new GhGitHubReader(async () => checkPage({ hasNextPage: true, endCursor: null }));
    await expect(reader.checkRollupPage(context, null)).rejects.toBeInstanceOf(WatcherQueryError);
  });

  it("rejects repeated check cursors instead of looping", async () => {
    let calls = 0;
    const reader = {
      ...fakeReader({ fastPath: { kind: "unusable", exitCode: 1, stderr: "" } }),
      async checkRollupPage() {
        calls += 1;
        if (calls > 2) throw new Error("pagination did not stop on a repeated cursor");
        return { checks: [passingCheck()], endCursor: "same" };
      },
    };
    await expect(resolveChecks(reader, context)).rejects.toBeInstanceOf(WatcherQueryError);
    expect(calls).toBe(2);
  });
});

describe("repository-aware stack topology", () => {
  it("does not attach unrelated local children to a same-name fork head", () => {
    expect(orderStack(context, [
      pr(42, "master", "master", "contributor"),
      pr(43, "unrelated", "master"),
    ]).map(row => Number(row.number))).toEqual([42]);
  });

  it("selects the local parent instead of another fork's identically named branch", () => {
    expect(orderStack(context, [
      pr(41, "base", "master"),
      pr(42, "feature", "base"),
      pr(43, "base", "master", "contributor"),
      pr(44, "child", "feature"),
    ]).map(row => Number(row.number))).toEqual([41, 42, 44]);
  });

  it("matches repository identities case-insensitively, not branch names", () => {
    expect(orderStack(context, [
      pr(41, "base", "master", "OWNER", "REPO"),
      pr(42, "feature", "base"),
      pr(43, "child", "Feature"),
    ]).map(row => Number(row.number))).toEqual([41, 42]);
  });

  it("rejects a same-repository self-cycle", () => {
    expect(() => orderStack(context, [pr(42, "master", "master")])).toThrow(WatcherQueryError);
  });

  it("rejects a two-PR cycle rather than returning a partial order", () => {
    expect(() => orderStack(context, [pr(41, "a", "b"), pr(42, "b", "a")])).toThrow(WatcherQueryError);
  });

  it("rejects ambiguous parents in the same repository", () => {
    expect(() => orderStack(context, [pr(40, "base", "trunk"), pr(41, "base", "master"), pr(42, "feature", "base")])).toThrow(WatcherQueryError);
  });

  it("rejects ambiguous children in the same repository", () => {
    // A fork above the start PR: two open PRs based on one branch. Without
    // the guard they are returned as a linear stack in an arbitrary order.
    expect(() => orderStack(context, [pr(42, "base", "trunk"), pr(43, "a", "base"), pr(44, "b", "base")])).toThrow(WatcherQueryError);
  });

  it("reports topology errors as structured CLI blockers", async () => {
    const output: string[] = [];
    const code = await main(["--owner", "owner", "--repo", "repo", "--pr", "42", "--stack"], {
      reader: fakeReader({ openPullRequests: [pr(41, "a", "b"), pr(42, "b", "a")] }),
      clock: { now: () => 0, observedAt: () => "now", sleep: async () => {} },
      stdout: value => output.push(value),
      stderr: () => {},
    });
    expect(code).toBe(7);
    expect(JSON.parse(output.at(-1) ?? "null")).toMatchObject({ kind: "BLOCKER", exitCode: 7,
      blocker: { kind: "status-query", failure: { kind: "invalid-stack", retryable: false } } });
  });

  it("reads head repository identity from the GitHub response", async () => {
    const reader = new GhGitHubReader(async argv => {
      expect(argv[argv.indexOf("--json") + 1]).toContain("headRepository");
      return [{ number: 42, headRefName: "master", baseRefName: "master",
        headRepository: { name: "fork" }, headRepositoryOwner: { login: "contributor" } }];
    });
    expect(await reader.openPullRequests(context)).toEqual([pr(42, "master", "master", "contributor", "fork")]);
  });

  it("preserves missing repository identity instead of guessing the base repository", async () => {
    const reader = new GhGitHubReader(async () => [{ number: 42, headRefName: "master", baseRefName: "master", headRepository: null, headRepositoryOwner: null }]);
    const rows = await reader.openPullRequests(context);
    expect(rows[0].headRepository).toBeNull();
    expect(() => orderStack(context, rows)).toThrow(WatcherQueryError);
  });
  it("ignores an unrelated deleted fork", async () => {
    const reader = new GhGitHubReader(async () => [
      { number: 40, headRefName: "base", baseRefName: "master", headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" } },
      { number: 41, headRefName: "deleted", baseRefName: "other", headRepository: null, headRepositoryOwner: null },
      { number: 42, headRefName: "feature", baseRefName: "base", headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" } },
    ]);
    const rows = await reader.openPullRequests(context);
    expect(rows.find((row) => row.number === 41)?.headRepository).toBeNull();
    expect(orderStack(context, rows).map((row) => Number(row.number))).toEqual([40, 42]);
  });
  it("fails closed when a deleted fork could be a parent", async () => {
    const reader = new GhGitHubReader(async () => [
      { number: 41, headRefName: "base", baseRefName: "master", headRepository: null, headRepositoryOwner: null },
      { number: 42, headRefName: "feature", baseRefName: "base", headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" } },
    ]);
    const rows = await reader.openPullRequests(context);
    expect(() => orderStack(context, rows)).toThrow(WatcherQueryError);
  });

  it("rejects a possibly truncated PR list", async () => {
    const reader = new GhGitHubReader(async () => Array.from({ length: 300 }, (_, i) => ({
      number: i + 1, headRefName: `b${i}`, baseRefName: "master",
      headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" },
    })));
    await expect(reader.openPullRequests(context)).rejects.toBeInstanceOf(WatcherQueryError);
  });
});

describe("CodeRabbit round 1 regressions", () => {
  it("treats a blank owner object as absent", async () => {
    const reader = new GhGitHubReader(async () => [
      { number: 40, headRefName: "base", baseRefName: "master", headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" } },
      { number: 41, headRefName: "deleted", baseRefName: "other", headRepository: null, headRepositoryOwner: { login: "" } },
      { number: 42, headRefName: "feature", baseRefName: "base", headRepository: { name: "repo" }, headRepositoryOwner: { login: "owner" } },
    ]);
    const rows = await reader.openPullRequests(context);
    expect(rows.find((row) => row.number === 41)?.headRepository).toBeNull();
    expect(orderStack(context, rows).map((row) => Number(row.number))).toEqual([40, 42]);
  });

  it("keeps a non-blank owner with no repository fail-closed", async () => {
    const reader = new GhGitHubReader(async () => [{ number: 41, headRefName: "deleted", baseRefName: "other", headRepository: null, headRepositoryOwner: { login: "someone" } }]);
    await expect(reader.openPullRequests(context)).rejects.toBeInstanceOf(WatcherQueryError);
  });

  it("ignores a deleted fork colliding with an unrelated head branch", () => {
    const rows = [
      pr(42, "feature", "main"),
      pr(43, "topic", "other"),
      { number: parsePrNumber(44), headRefName: "deleted", baseRefName: "topic", headRepository: null },
    ];
    expect(orderStack(context, rows).map((row) => Number(row.number))).toEqual([42]);
  });

  it("still fails closed when a deleted fork could attach to the component", () => {
    const rows = [
      pr(42, "feature", "main"),
      { number: parsePrNumber(44), headRefName: "deleted", baseRefName: "feature", headRepository: null },
    ];
    expect(() => orderStack(context, rows)).toThrow(WatcherQueryError);
  });
});

describe("missing-head relevance preserves repository identity", () => {
  for (const [owner, repo] of [["contributor", "repo"], ["owner", "fork"]]) {
    it(`does not attach a base-repository PR to ${owner}/${repo}'s branch`, () => {
      const rows = [
        pr(42, "feature", "main", owner, repo),
        { number: parsePrNumber(44), headRefName: "deleted", baseRefName: "feature", headRepository: null },
      ];
      expect(orderStack(context, rows).map(row => Number(row.number))).toEqual([42]);
    });
  }

  it("still rejects a possible missing ancestor of a fork PR", () => {
    const rows = [
      pr(42, "feature", "base", "contributor"),
      { number: parsePrNumber(44), headRefName: "base", baseRefName: "main", headRepository: null },
    ];
    expect(() => orderStack(context, rows)).toThrow(WatcherQueryError);
  });

  it("still rejects a possible child of a local ancestor", () => {
    const rows = [
      pr(41, "base", "main"),
      pr(42, "feature", "base", "contributor"),
      { number: parsePrNumber(44), headRefName: "deleted", baseRefName: "base", headRepository: null },
    ];
    expect(() => orderStack(context, rows)).toThrow(WatcherQueryError);
  });
});
