import { spawn } from "node:child_process";
import { hostEnv } from "../host-env.ts";
import { isLaterRun } from "./checks-order.ts";
import type * as T from "./types.ts";
import { nonEmpty, parsePrNumber } from "./types.ts";
export const REVIEW_THREADS_QUERY =
  "\nquery ReviewThreads($owner: String!, $repo: String!, $pr: Int!, $after: String) {\n  repository(owner: $owner, name: $repo) {\n    pullRequest(number: $pr) {\n      reviewThreads(first: 100, after: $after) {\n        nodes {\n          id\n          isResolved\n          comments(first: 10) {\n            nodes {\n              body\n              createdAt\n              path\n              line\n              author { login }\n            }\n          }\n        }\n        pageInfo {\n          hasNextPage\n          endCursor\n        }\n      }\n    }\n  }\n}\n";
export const PR_COMMIT_STATUS_QUERY =
  "\nquery PrCommitStatuses($owner: String!, $repo: String!, $pr: Int!) {\n  repository(owner: $owner, name: $repo) {\n    pullRequest(number: $pr) {\n      commits(last: 50) {\n        nodes {\n          commit {\n            oid\n            statusCheckRollup {\n              state\n            }\n          }\n        }\n      }\n    }\n  }\n}\n";
// Live-schema notes (verified against PR #407 introspection): CheckRun has
// no `output` object - title/summary are top-level scalars - and
// StatusContext has no `startedAt`, only `createdAt`. Requesting either
// invented field would fail the whole rollup query, so the fragments below
// use only fields the schema actually exposes. The parser additionally
// accepts the synthetic output{} / startedAt shapes defensively.
// Mixed-commit pinning: this query selects the parent commit's oid and
// RollupPage carries it as headOid; fetchRollupChecks enforces cross-page
// consistency and equality with the caller's expected headRefOid, so a
// push mid-pagination (or since the facts read) surfaces as a retryable
// error instead of mixed-commit evidence. The `gh pr checks` fast path
// carries no oid, so resolveChecks pins it separately by re-reading the
// PR head whenever an expectedHeadOid is given.
export const PR_CHECK_ROLLUP_QUERY =
  "\nquery PrCheckRollup($owner: String!, $repo: String!, $pr: Int!, $after: String) {\n  repository(owner: $owner, name: $repo) {\n    pullRequest(number: $pr) {\n      commits(last: 1) {\n        nodes {\n          commit {\n            oid\n            statusCheckRollup {\n              contexts(first: 100, after: $after) {\n                pageInfo {\n                  hasNextPage\n                  endCursor\n                }\n                nodes {\n                  __typename\n                  ... on CheckRun {\n                    name\n                    status\n                    conclusion\n                    detailsUrl\n                    startedAt\n                    databaseId\n                    title\n                    summary\n                    checkSuite { app { slug } }\n                  }\n                  ... on StatusContext {\n                    context\n                    state\n                    targetUrl\n                    description\n                    createdAt\n                  }\n                }\n              }\n            }\n          }\n        }\n      }\n    }\n  }\n}\n";

interface CommandResult {
  readonly code: number;
  readonly stdout: string;
  readonly stderr: string;
}
export class WatcherQueryError extends Error {
  readonly failure: T.QueryFailure;
  constructor(failure: T.QueryFailure) {
    super(failure.detail);
    this.name = "WatcherQueryError";
    this.failure = failure;
  }
}
export class ChecksUnavailable extends WatcherQueryError {
  constructor(detail: string) {
    super({ kind: "checks-unavailable", retryable: true, detail });
    this.name = "ChecksUnavailable";
  }
}
const firstLine = (value: string): string =>
  value.trim().split(/\r?\n/, 1)[0]?.slice(0, 240) ?? "";
const COMMAND_TIMEOUT_MS = 120_000;
// After a NORMAL child exit, `close` follows immediately once the pipes
// drain - unless a descendant inherited stdout/stderr (e.g. a credential
// helper), in which case `close` may never fire and the spawn timeout was
// already cleared on exit. This grace bounds that case: settle EXIT_GRACE_MS
// after exit with the child's exit code, dropping our read ends.
const EXIT_GRACE_MS = 250;
export function run(
  argv: readonly [string, ...string[]],
  timeoutMs: number = COMMAND_TIMEOUT_MS
): Promise<CommandResult> {
  return new Promise((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), {
      env: hostEnv(),
      stdio: ["ignore", "pipe", "pipe"],
      // A hung gh (dead TLS connection, credential prompt) must not wedge the
      // watcher: --timeout is only evaluated between poll steps, never while a
      // child runs, so the child itself is capped and killed.
      timeout: timeoutMs,
      killSignal: "SIGKILL",
    });
    let stdout = "";
    let stderr = "";
    let settled = false;
    let exitGrace: ReturnType<typeof setTimeout> | null = null;
    const settle = (code: number | null): void => {
      if (settled) return;
      settled = true;
      if (exitGrace !== null) clearTimeout(exitGrace);
      resolve({ code: code ?? -1, stdout, stderr });
    };
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => {
      stdout += chunk;
    });
    child.stderr.on("data", (chunk: string) => {
      stderr += chunk;
    });
    child.on("error", (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    });
    // A descendant can outlive the child holding its pipes (e.g. a git
    // credential helper), so `close` may never fire - after a kill AND
    // after a normal exit (where the spawn timeout no longer applies).
    // Killed/signalled children settle immediately on `exit`; a normal
    // exit gets the EXIT_GRACE_MS grace above before settling the same way.
    child.on("exit", (code, signal) => {
      if (signal !== null || child.killed) {
        child.stdout.destroy();
        child.stderr.destroy();
        settle(code);
        return;
      }
      exitGrace = setTimeout(() => {
        child.stdout.destroy();
        child.stderr.destroy();
        settle(code);
      }, EXIT_GRACE_MS);
      exitGrace.unref?.();
    });
    child.on("close", (code) => settle(code));
  });
}
function parseJson(text: string, label: string): unknown {
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new WatcherQueryError({
      kind: "json-parse",
      retryable: true,
      detail: `${label}: ${error instanceof Error ? error.message : String(error)}`,
    });
  }
}
async function runJson(argv: readonly [string, ...string[]]): Promise<unknown> {
  const result = await run(argv);
  if (result.code !== 0)
    throw new WatcherQueryError({
      kind: "command-exit",
      retryable: true,
      code: result.code,
      detail:
        firstLine(result.stderr) || `${argv.join(" ")} exited ${result.code}`,
    });
  return parseJson(result.stdout, argv.join(" "));
}
function raw(value: unknown): string {
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
function missing(path: string, value?: unknown): never {
  throw new WatcherQueryError({
    kind: "missing-key",
    retryable: true,
    detail:
      value === undefined
        ? `missing ${path}`
        : `invalid ${path}: ${raw(value)}`,
    ...(value === undefined ? {} : { rawValue: raw(value) }),
  });
}
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function record(value: unknown, path: string): Record<string, unknown> {
  if (!isRecord(value)) missing(path, value);
  return value;
}
function list(value: unknown, path: string): readonly unknown[] {
  if (!Array.isArray(value)) missing(path, value);
  return value;
}
function at(value: unknown, path: readonly string[]): unknown {
  let current = value;
  for (const key of path) {
    const object = record(current, path.join("."));
    if (!(key in object)) missing(path.join("."));
    current = object[key];
  }
  return current;
}
function string(value: unknown, path: string): string {
  if (typeof value !== "string") missing(path, value);
  return value;
}
const optionalString = (value: unknown, path: string): string | null =>
  value === null ? null : string(value, path);
function pageCursor(value: unknown, path: string): string | null {
  const page = record(value, path);
  if (typeof page.hasNextPage !== "boolean")
    missing(`${path}.hasNextPage`, page.hasNextPage);
  const cursor = optionalString(page.endCursor, `${path}.endCursor`);
  if (page.hasNextPage && (cursor === null || cursor.trim() === ""))
    missing(`${path}.endCursor`, page.endCursor);
  return page.hasNextPage ? cursor : null;
}
function trackCursor(cursor: string | null, seen: Set<string>, path: string): void {
  if (cursor === null) return;
  if (cursor.trim() === "" || seen.has(cursor)) missing(path, cursor);
  seen.add(cursor);
}
function enumValue<const V extends readonly string[]>(
  value: unknown,
  values: V,
  path: string
): V[number] {
  if (typeof value === "string")
    for (const candidate of values) if (candidate === value) return candidate;
  return missing(path, value);
}
const nullableEnum = <const V extends readonly string[]>(
  value: unknown,
  values: V,
  path: string
): V[number] | null => (value === null ? null : enumValue(value, values, path));
const MERGE_STATES = [
  "BEHIND",
  "BLOCKED",
  "CLEAN",
  "CONFLICTING",
  "DIRTY",
  "DRAFT",
  "HAS_HOOKS",
  "UNKNOWN",
  "UNSTABLE",
] as const satisfies readonly T.MergeStateStatus[];
const ROLLUP_STATES = [
  "ERROR",
  "EXPECTED",
  "FAILURE",
  "PENDING",
  "SUCCESS",
] as const;
const REVIEW_DECISIONS = [
  "APPROVED",
  "CHANGES_REQUESTED",
  "REVIEW_REQUIRED",
] as const;
// `gh pr view` reports no review decision as "", not null. Only this field does
// it, so the normalization stays here rather than in nullableEnum, where it
// would stop a genuinely unexpected rollup state from failing closed.
const reviewDecision = (value: unknown): T.ReviewDecision =>
  nullableEnum(
    value === "" ? null : value,
    REVIEW_DECISIONS,
    "pull request.reviewDecision"
  );
function parseRemote(value: string): T.Repository | null {
  let normalized = value.trim();
  if (normalized.startsWith("git@github.com:"))
    normalized = `https://github.com/${normalized.slice(15)}`;
  if (normalized.startsWith("ssh://git@github.com/"))
    normalized = `https://github.com/${normalized.slice(21)}`;
  try {
    const url = new URL(normalized);
    const parts = url.pathname
      .replace(/\.git$/, "")
      .split("/")
      .filter(Boolean);
    if (
      url.protocol !== "https:" ||
      url.hostname !== "github.com" ||
      url.port ||
      url.username ||
      url.password ||
      url.search ||
      url.hash ||
      parts.length !== 2
    )
      return null;
    return { owner: parts[0], repo: parts[1] };
  } catch {
    return null;
  }
}
function parsePrUrl(value: string): T.PrContext {
  try {
    const url = new URL(value);
    const parts = url.pathname.split("/").filter(Boolean);
    if (
      url.protocol !== "https:" ||
      url.hostname !== "github.com" ||
      url.port ||
      url.username ||
      url.password ||
      url.search ||
      url.hash ||
      parts.length !== 4 ||
      parts[2] !== "pull"
    )
      throw new Error("not a canonical GitHub pull URL");
    return {
      owner: parts[0],
      repo: parts[1],
      number: parsePrNumber(Number(parts[3])),
    };
  } catch (error) {
    throw new WatcherQueryError({
      kind: "invalid-context-url",
      retryable: false,
      rawValue: value,
      detail: `could not infer owner/repo from PR URL: ${value} (${error instanceof Error ? error.message : String(error)})`,
    });
  }
}
function checkDetails(value: Record<string, unknown>, nameKey: string) {
  return {
    name: string(value[nameKey], nameKey),
    description: typeof value.description === "string" ? value.description : "",
    link:
      typeof value.link === "string"
        ? value.link
        : typeof value.detailsUrl === "string"
          ? value.detailsUrl
          : "",
    workflow: typeof value.workflow === "string" ? value.workflow : "",
  };
}
export function parseFastCheck(value: unknown): T.Check {
  const object = record(value, "check");
  const details = checkDetails(object, "name");
  // `gh pr checks --json startedAt` is accepted (verified live), but stay
  // defensive: a missing/null/non-string stamp simply omits the field and
  // latest-run ordering falls back to array index.
  const startedAt =
    typeof object.startedAt === "string" && object.startedAt !== ""
      ? object.startedAt
      : undefined;
  const withStart = {
    ...details,
    ...(startedAt === undefined ? {} : { startedAt }),
  };
  const state = string(object.state, "check.state").toUpperCase();
  const bucket = string(object.bucket, "check.bucket");
  if (
    bucket === "fail" ||
    ["FAILURE", "ERROR", "ACTION_REQUIRED"].includes(state)
  )
    return { ...withStart, kind: "failed", reportedState: state };
  if (bucket === "pending") return pendingOrGate(withStart, state);
  if (bucket === "pass")
    return { ...withStart, kind: "passed", reportedState: state };
  if (bucket === "skipping")
    return { ...withStart, kind: "skipped", reportedState: state };
  return { ...withStart, kind: "failed", reportedState: state };
}
// The owner-approval gate is excluded from pending everywhere, so the rule has
// one home. Classifying it as pending on either read path makes the watcher
// wait on a human, which is the behaviour #172004 removed from the Python.
function pendingOrGate(
  details: {
    readonly name: string;
    readonly description: string;
    readonly link: string;
    readonly workflow: string;
    readonly appSlug?: string;
    readonly startedAt?: string;
    readonly databaseId?: number;
    readonly provenanceAttempted?: boolean;
  },
  reportedState: string
): T.Check {
  return details.name === "Code Review Gate"
    ? {
        ...details,
        kind: "code-review-gate",
        name: "Code Review Gate",
        reportedState,
      }
    : { ...details, kind: "pending", reportedState };
}
function rollupAppSlug(object: Record<string, unknown>): string | undefined {
  // Trust surface: GraphQL never sends a direct app.slug / appSlug on a
  // rollup node, so only checkSuite.app.slug counts as provenance. An
  // empty-string slug is still a string - it counts as present-and-wrong
  // (a forgery downstream). Null/absent/non-string shapes stay undefined
  // (back-compat) rather than inventing or crashing.
  const suite = isRecord(object.checkSuite) ? object.checkSuite : undefined;
  const suiteApp =
    suite !== undefined && isRecord(suite.app) ? suite.app : undefined;
  if (suiteApp !== undefined && typeof suiteApp.slug === "string")
    return suiteApp.slug;
  return undefined;
}
const nonEmptyString = (value: unknown): string | undefined =>
  typeof value === "string" && value !== "" ? value : undefined;
// The real GraphQL CheckRun exposes title/summary as top-level scalars;
// the synthetic/REST output{title,summary} shape is accepted defensively
// too so tests feeding that shape still exercise the NOOP discount.
function rollupDescription(
  object: Record<string, unknown>,
  fallback: string
): string {
  const output = isRecord(object.output) ? object.output : undefined;
  const parts = [
    nonEmptyString(object.title),
    nonEmptyString(object.summary),
    output === undefined ? undefined : nonEmptyString(output.title),
    output === undefined ? undefined : nonEmptyString(output.summary),
  ].filter((part): part is string => part !== undefined);
  const joined = [...new Set(parts)].join("\n");
  return joined !== "" ? joined : fallback;
}
function rollupStartedAt(
  object: Record<string, unknown>
): string | undefined {
  // CheckRun.startedAt is real; StatusContext has no startedAt in the
  // schema, only createdAt, so that is the fallback stamp there.
  return nonEmptyString(object.startedAt) ?? nonEmptyString(object.createdAt);
}
function rollupDatabaseId(
  object: Record<string, unknown>
): number | undefined {
  return typeof object.databaseId === "number" &&
    Number.isFinite(object.databaseId)
    ? object.databaseId
    : undefined;
}
export function mapRollupNode(value: unknown): T.Check | null {
  const object = record(value, "rollup node");
  const typename = object.__typename;
  if (typename !== "CheckRun" && typename !== "StatusContext") return null;
  const details = checkDetails(
    object,
    typename === "CheckRun" ? "name" : "context"
  );
  const link =
    typeof object.targetUrl === "string" ? object.targetUrl : details.link;
  const appSlug = rollupAppSlug(object);
  const startedAt = rollupStartedAt(object);
  const databaseId = rollupDatabaseId(object);
  const description =
    typename === "CheckRun"
      ? rollupDescription(object, details.description)
      : details.description;
  const withApp = {
    ...details,
    description,
    link,
    ...(appSlug === undefined ? {} : { appSlug }),
    ...(startedAt === undefined ? {} : { startedAt }),
    ...(databaseId === undefined ? {} : { databaseId }),
  };
  if (typename === "CheckRun") {
    const status =
      typeof object.status === "string" ? object.status.toUpperCase() : "";
    const conclusion =
      typeof object.conclusion === "string"
        ? object.conclusion.toUpperCase()
        : "";
    if (status !== "COMPLETED") return pendingOrGate(withApp, "PENDING");
    if (conclusion === "SUCCESS")
      return { ...withApp, kind: "passed", reportedState: "SUCCESS" };
    if (conclusion === "NEUTRAL" || conclusion === "SKIPPED")
      return { ...withApp, kind: "skipped", reportedState: conclusion };
    return {
      ...withApp,
      kind: "failed",
      reportedState: conclusion === "ACTION_REQUIRED" ? conclusion : "FAILURE",
    };
  }
  const state =
    typeof object.state === "string" ? object.state.toUpperCase() : "";
  if (state === "PENDING" || state === "EXPECTED")
    return pendingOrGate(withApp, "PENDING");
  return state === "SUCCESS"
    ? { ...withApp, kind: "passed", reportedState: state }
    : { ...withApp, kind: "failed", reportedState: state || "FAILURE" };
}
function parseComment(value: unknown): T.ReviewComment {
  const object = record(value, "review comment");
  const author =
    object.author === null
      ? null
      : record(object.author, "review comment.author");
  return {
    authorLogin:
      author === null
        ? null
        : optionalString(author.login, "review comment.author.login"),
    body: string(object.body, "review comment.body"),
    path: optionalString(object.path, "review comment.path"),
    line:
      object.line === null
        ? null
        : Number.isInteger(object.line)
          ? Number(object.line)
          : missing("review comment.line", object.line),
    createdAt: string(object.createdAt, "review comment.createdAt"),
  };
}
function isBugbot(comment: T.ReviewComment | null): boolean {
  if (comment === null) return false;
  const author = (comment.authorLogin ?? "").toLowerCase();
  const body = comment.body.toLowerCase();
  return (
    author.includes("bugbot") ||
    (author === "cursor" &&
      [
        "bugbot",
        "cursor_automation_id",
        "agentic security review",
        "description start",
        "severity",
      ].some((token) => body.includes(token)))
  );
}
function passKey(comment: T.ReviewComment | null): string | null {
  if (comment === null) return null;
  for (const pattern of [
    /RUN_ID:\s*([a-zA-Z0-9_.:-]+)/,
    /CURSOR_AUTOMATION_ID:\s*([a-zA-Z0-9_.:-]+)/,
  ]) {
    const match = pattern.exec(comment.body);
    if (match?.[1]) return match[1];
  }
  return null;
}
export function parseReviewThreads(value: unknown): readonly T.ReviewThread[] {
  const nodes = list(
    at(value, ["data", "repository", "pullRequest", "reviewThreads", "nodes"]),
    "reviewThreads.nodes"
  );
  const threads: {
    readonly id: string;
    readonly firstComment: T.ReviewComment | null;
    readonly resolved: boolean;
  }[] = [];
  for (const node of nodes) {
    const thread = record(node, "review thread");
    if (typeof thread.isResolved !== "boolean")
      missing("review thread.isResolved", thread.isResolved);
    const comments = list(
      at(thread, ["comments", "nodes"]),
      "review thread.comments.nodes"
    );
    threads.push({
      id: string(thread.id, "review thread.id"),
      firstComment: comments.length === 0 ? null : parseComment(comments[0]),
      resolved: thread.isResolved,
    });
  }
  const keys = new Set<string>();
  let keyless = false;
  for (const thread of threads) {
    if (!isBugbot(thread.firstComment)) continue;
    const key = passKey(thread.firstComment);
    if (key === null) keyless = true;
    else keys.add(key);
  }
  const passes = keys.size > 0 ? keys.size : keyless ? 1 : 0;
  return threads
    .filter((thread) => !thread.resolved)
    .map(({ id, firstComment }) => ({
      id,
      firstComment,
      isBugbot: isBugbot(firstComment),
      bugbotReviewPasses: passes,
    }));
}
export function parsePullRequest(
  value: unknown,
  context: T.PrContext
): T.PullRequestFacts {
  const object = record(value, "pull request");
  if (typeof object.isDraft !== "boolean")
    missing("pull request.isDraft", object.isDraft);
  return {
    context,
    mergeable: enumValue(
      object.mergeable,
      ["MERGEABLE", "CONFLICTING", "UNKNOWN"] as const,
      "pull request.mergeable"
    ),
    mergeStateStatus: enumValue(
      object.mergeStateStatus,
      MERGE_STATES,
      "pull request.mergeStateStatus"
    ),
    reviewDecision: reviewDecision(object.reviewDecision),
    headRefOid: optionalString(object.headRefOid, "pull request.headRefOid"),
    headRefName: string(object.headRefName, "pull request.headRefName"),
    baseRefName: string(object.baseRefName, "pull request.baseRefName"),
    state: enumValue(
      object.state,
      ["OPEN", "CLOSED", "MERGED"] as const,
      "pull request.state"
    ),
    mergedAt: optionalString(object.mergedAt, "pull request.mergedAt"),
    isDraft: object.isDraft,
  };
}
function graphqlArgs(
  query: string,
  context: T.PrContext
): [string, ...string[]] {
  return [
    "gh",
    "api",
    "graphql",
    "-f",
    `query=${query}`,
    "-f",
    `owner=${context.owner}`,
    "-f",
    `repo=${context.repo}`,
    "-F",
    `pr=${context.number}`,
  ];
}

export class GhGitHubReader implements T.GitHubReader {
  constructor(private readonly query: typeof runJson = runJson) {}

  async originRepo(): Promise<T.Repository | null> {
    const result = await run(["git", "remote", "get-url", "origin"]);
    return result.code === 0 ? parseRemote(result.stdout) : null;
  }
  async currentPr(pr: T.PrNumber | null): Promise<T.PrContext> {
    const argv: [string, ...string[]] = ["gh", "pr", "view"];
    if (pr !== null) argv.push(String(pr));
    argv.push("--json", "number,url");
    const object = record(await this.query(argv), "current PR");
    const parsed = parsePrUrl(string(object.url, "current PR.url"));
    return {
      ...parsed,
      number: pr ?? parsePrNumber(object.number, "current PR.number"),
    };
  }
  async pullRequest(context: T.PrContext): Promise<T.PullRequestFacts> {
    return parsePullRequest(
      await this.query([
        "gh",
        "pr",
        "view",
        String(context.number),
        "--repo",
        `${context.owner}/${context.repo}`,
        "--json",
        "mergeable,mergeStateStatus,reviewDecision,headRefOid,headRefName,baseRefName,state,mergedAt,isDraft",
      ]),
      context
    );
  }
  async openPullRequests(
    repository: T.Repository
  ): Promise<readonly T.OpenPullRequest[]> {
    const value = await this.query([
      "gh",
      "pr",
      "list",
      "--repo",
      `${repository.owner}/${repository.repo}`,
      "--state",
      "open",
      "--limit",
      "300",
      "--json",
      "number,headRefName,baseRefName,headRepository,headRepositoryOwner",
    ]);
    const rows = list(value, "open PRs");
    if (rows.length >= 300)
      invalidStack("Open PR list reached the 300-row limit; cannot certify a complete stack. Use an explicit --queued-stack --stack-prs list.");
    return rows.map((item, index) => {
      const object = record(item, `open PRs[${index}]`);
      const ownerValue = object.headRepositoryOwner;
      const repoValue = object.headRepository;
      const owner = ownerValue === null || ownerValue === undefined
        ? null
        : string(record(ownerValue, `open PRs[${index}].headRepositoryOwner`).login, `open PRs[${index}].headRepositoryOwner.login`).trim();
      const hasOwner = owner !== null && owner !== "";
      const hasRepo = repoValue !== null && repoValue !== undefined;
      if (hasOwner !== hasRepo) missing(`open PRs[${index}].headRepository`, object.headRepository);
      let headRepository: T.Repository | null = null;
      if (hasOwner && hasRepo) {
        const repo = string(record(repoValue, `open PRs[${index}].headRepository`).name, `open PRs[${index}].headRepository.name`);
        if (!repo.trim()) missing(`open PRs[${index}].headRepository`, object.headRepository);
        headRepository = { owner, repo };
      }
      return {
        number: parsePrNumber(object.number, `open PRs[${index}].number`),
        headRepository,
        headRefName: string(
          object.headRefName,
          `open PRs[${index}].headRefName`
        ),
        baseRefName: string(
          object.baseRefName,
          `open PRs[${index}].baseRefName`
        ),
      };
    });
  }
  async checksFastPath(context: T.PrContext): Promise<T.ChecksFastPath> {
    const result = await run([
      "gh",
      "pr",
      "checks",
      String(context.number),
      "--repo",
      `${context.owner}/${context.repo}`,
      "--json",
      "name,state,description,link,workflow,bucket,startedAt",
    ]);
    if ([0, 1, 8].includes(result.code) && result.stdout.trim()) {
      try {
        const value = parseJson(result.stdout, "gh pr checks");
        if (Array.isArray(value))
          return { kind: "checks", checks: value.map(parseFastCheck) };
      } catch (error) {
        if (!(error instanceof WatcherQueryError)) throw error;
      }
    }
    return { kind: "unusable", exitCode: result.code, stderr: result.stderr };
  }
  async checkRollupPage(
    context: T.PrContext,
    after: string | null
  ): Promise<T.RollupPage> {
    const argv = graphqlArgs(PR_CHECK_ROLLUP_QUERY, context);
    if (after !== null) argv.push("-f", `after=${after}`);
    const value = await this.query(argv);
    const commits = list(
      at(value, ["data", "repository", "pullRequest", "commits", "nodes"]),
      "commits.nodes"
    );
    if (commits.length === 0) return { checks: [], endCursor: null, headOid: null };
    const commit = record(
      at(commits[commits.length - 1], ["commit"]),
      "commit"
    );
    const headOid =
      typeof commit.oid === "string" && commit.oid !== "" ? commit.oid : null;
    if (commit.statusCheckRollup === null)
      return { checks: [], endCursor: null, headOid };
    const contexts = record(
      at(commit, ["statusCheckRollup", "contexts"]),
      "contexts"
    );
    const checks = list(contexts.nodes, "contexts.nodes")
      .map(mapRollupNode)
      .filter((check): check is T.Check => check !== null);
    return {
      checks,
      endCursor: pageCursor(contexts.pageInfo, "contexts.pageInfo"),
      headOid,
    };
  }
  async reviewThreads(
    context: T.PrContext
  ): Promise<readonly T.ReviewThread[]> {
    const nodes = await paginateReviewThreads(async (after) => {
      const argv = graphqlArgs(REVIEW_THREADS_QUERY, context);
      if (after !== null) argv.push("-f", `after=${after}`);
      const value = await this.query(argv);
      const pageNodes = list(
        at(value, [
          "data",
          "repository",
          "pullRequest",
          "reviewThreads",
          "nodes",
        ]),
        "reviewThreads.nodes"
      );
      const cursor = pageCursor(
        at(value, [
          "data",
          "repository",
          "pullRequest",
          "reviewThreads",
          "pageInfo",
        ]),
        "reviewThreads.pageInfo"
      );
      return {
        nodes: pageNodes,
        endCursor: cursor,
      };
    });
    return parseReviewThreads({
      data: {
        repository: {
          pullRequest: {
            reviewThreads: { nodes },
          },
        },
      },
    });
  }
  async commitRollups(
    context: T.PrContext
  ): Promise<readonly T.CommitRollup[]> {
    const value = await this.query(graphqlArgs(PR_COMMIT_STATUS_QUERY, context));
    const commits = list(
      at(value, ["data", "repository", "pullRequest", "commits", "nodes"]),
      "commits.nodes"
    );
    return commits.map((item, index) => {
      const commit = record(at(item, ["commit"]), `commits[${index}].commit`);
      const rollup = commit.statusCheckRollup;
      return {
        oid: string(commit.oid, `commits[${index}].oid`),
        state:
          rollup === null
            ? null
            : nullableEnum(
                at(rollup, ["state"]),
                ROLLUP_STATES,
                `commits[${index}].statusCheckRollup.state`
              ),
      };
    });
  }
}

export async function paginateReviewThreads(
  fetchPage: (after: string | null) => Promise<{
    nodes: readonly unknown[];
    endCursor: string | null;
  }>
): Promise<unknown[]> {
  const nodes: unknown[] = [];
  const seen = new Set<string>();
  let after: string | null = null;
  do {
    const page = await fetchPage(after);
    nodes.push(...page.nodes);
    after = page.endCursor;
    trackCursor(after, seen, "reviewThreads.pageInfo.endCursor");
  } while (after !== null);
  return nodes;
}

async function fetchRollupChecks(
  reader: T.GitHubReader,
  context: T.PrContext,
  expectedHeadOid?: string | null
): Promise<readonly T.Check[]> {
  const checks: T.Check[] = [];
  const seen = new Set<string>();
  let after: string | null = null;
  let pinnedOid: string | null = null;
  do {
    const page = await reader.checkRollupPage(context, after);
    // Head pinning: every page re-resolves commits(last: 1); a push
    // mid-pagination (or since the caller's facts read) must surface as a
    // retryable error, never mixed-commit evidence.
    if (page.headOid != null) {
      if (pinnedOid === null) pinnedOid = page.headOid;
      if (page.headOid !== pinnedOid)
        throw new WatcherQueryError({
          kind: "checks-unavailable",
          retryable: true,
          detail: `check rollup head changed during pagination (${pinnedOid} -> ${page.headOid})`,
        });
      if (
        expectedHeadOid !== undefined &&
        expectedHeadOid !== null &&
        page.headOid !== expectedHeadOid
      )
        throw new WatcherQueryError({
          kind: "checks-unavailable",
          retryable: true,
          detail: `check rollup head ${page.headOid} != expected ${expectedHeadOid}`,
        });
    }
    checks.push(...page.checks);
    after = page.endCursor;
    trackCursor(after, seen, "contexts.pageInfo.endCursor");
  } while (after !== null);
  return checks;
}
// Keep in sync with CODERABBIT_APP_SLUG in policy.ts.
const CODERABBIT_APP_SLUG = "coderabbitai";
// CodeRabbit identity: the name claims it, or the app provenance proves
// it. Mirrors policy.ts so a slug-only identity also triggers (and is
// replaced by) the authoritative GraphQL runs.
const isCoderabbitIdentity = (check: T.Check): boolean =>
  check.name.toLowerCase().includes("coderabbit") ||
  check.appSlug === CODERABBIT_APP_SLUG;
// Augmentation was attempted for these checks: provenanceAttempted marks
// that an absent/wrong appSlug is unverified, not the CLI-only
// back-compat case where the attempt never happened.
const markProvenanceAttempted = (check: T.Check): T.Check =>
  isCoderabbitIdentity(check)
    ? { ...check, provenanceAttempted: true }
    : check;
const markProvenanceAttemptedAll = (
  checks: readonly T.Check[]
): readonly T.Check[] => checks.map(markProvenanceAttempted);
const coderabbitNormName = (name: string): string =>
  name.trim().toLowerCase();
// App bucket mirrors policy.ts coderabbitAppBucket (verified / absent /
// present-other) so dedup identity matches policy's grouping exactly.
const coderabbitAppBucket = (check: T.Check): string =>
  check.appSlug === CODERABBIT_APP_SLUG
    ? "verified"
    : check.appSlug === undefined
      ? "absent"
      : "present-other";
// Latest GraphQL coderabbit run per identity (normalized name + app
// bucket): databaseId desc, then startedAt desc, then rollup order.
// Older superseded runs are dropped here so they never enter ci.all
// and cannot feed failed/pending classification forever. Winners are
// returned in rollup order.
function latestCoderabbitPerIdentity(
  graphql: readonly T.Check[]
): readonly T.Check[] {
  const byIdentity = new Map<
    string,
    { readonly check: T.Check; readonly index: number }
  >();
  graphql.forEach((check, index) => {
    const key = `${coderabbitNormName(check.name)}|${coderabbitAppBucket(check)}`;
    const current = byIdentity.get(key);
    if (current === undefined) {
      byIdentity.set(key, { check, index });
      return;
    }
    if (isLaterRun(check, current.check, index, current.index)) {
      byIdentity.set(key, { check, index });
    }
  });
  return [...byIdentity.values()]
    .sort((a, b) => a.index - b.index)
    .map((entry) => entry.check);
}
// The fast path (`gh pr checks`) carries no app field and an empty
// description for CheckRuns, so a CodeRabbit fast-path entry alone can
// prove neither provenance nor a NOOP summary. When a GraphQL rollup
// read succeeds (non-empty), its coderabbit-identity runs are
// authoritative: fast coderabbit-identity entries are dropped and the
// GraphQL runs are inserted as mapped (including GraphQL-only reruns
// the fast path never listed), while non-coderabbit fast entries are
// kept. No join is performed, so slug/description can never be borrowed
// across runs or products. An empty rollup keeps the fast entries,
// marked provenanceAttempted. A failed rollup never reaches here:
// resolveChecks propagates it as a retryable WatcherQueryError so
// polling retries instead of blocking terminally.
function augmentCoderabbitChecks(
  fast: T.NonEmpty<T.Check>,
  rollup: readonly T.Check[]
): T.NonEmpty<T.Check> {
  if (rollup.length === 0)
    return nonEmpty(markProvenanceAttemptedAll(fast)) ?? fast;
  const graphqlCoderabbit = latestCoderabbitPerIdentity(
    rollup.filter(isCoderabbitIdentity).map(markProvenanceAttempted)
  );
  // Fast coderabbit entries whose normalized name appears in the GraphQL
  // set are replaced by the authoritative runs (conclusion+slug+text all
  // from GraphQL - no cross-run borrowing, reruns included). Fast entries
  // with NO same-name GraphQL run are KEPT and marked
  // provenance-attempted (unverified -> skipped), never silently dropped:
  // a skip the CLI saw but the rollup missed must still block, fail-safe.
  const keptFast = fast.filter((check) => {
    if (!isCoderabbitIdentity(check)) return true;
    const candidates = graphqlCoderabbit.filter(
      (g) => coderabbitNormName(g.name) === coderabbitNormName(check.name)
    );
    return candidates.length === 0;
  });
  const merged = nonEmpty([
    ...keptFast.map((check) =>
      isCoderabbitIdentity(check) ? markProvenanceAttempted(check) : check
    ),
    ...graphqlCoderabbit,
  ]);
  if (merged !== null) return merged;
  // Rollup succeeded but neither side contributed a kept check (fast had
  // only coderabbit entries and GraphQL has none): the authoritative
  // rollup evidence itself is the NonEmpty result.
  return (
    nonEmpty(markProvenanceAttemptedAll(rollup)) ??
    (nonEmpty(markProvenanceAttemptedAll(fast)) ?? fast)
  );
}
// Keep in sync with GREPTILE_APP_SLUG in policy.ts.
const GREPTILE_APP_SLUG = "greptile-apps";
// Greptile identity: the name claims it, or the app provenance proves it.
const isGreptileIdentity = (check: T.Check): boolean =>
  check.name.toLowerCase().includes("greptile") ||
  check.appSlug === GREPTILE_APP_SLUG;
// App bucket mirrors policy.ts (verified / absent / present-other) so dedup
// identity matches the grouping there.
const greptileAppBucket = (check: T.Check): string =>
  check.appSlug === GREPTILE_APP_SLUG
    ? "verified"
    : check.appSlug === undefined
      ? "absent"
      : "present-other";
// Latest GraphQL Greptile run per identity (normalized name + app bucket).
function latestGreptilePerIdentity(
  graphql: readonly T.Check[]
): readonly T.Check[] {
  const byIdentity = new Map<
    string,
    { readonly check: T.Check; readonly index: number }
  >();
  graphql.forEach((check, index) => {
    const key = `${check.name.trim().toLowerCase()}|${greptileAppBucket(check)}`;
    const current = byIdentity.get(key);
    if (current === undefined) {
      byIdentity.set(key, { check, index });
      return;
    }
    if (isLaterRun(check, current.check, index, current.index)) {
      byIdentity.set(key, { check, index });
    }
  });
  return [...byIdentity.values()]
    .sort((a, b) => a.index - b.index)
    .map((entry) => entry.check);
}
// The fast path carries no app field for Greptile, so same-name GraphQL runs
// are authoritative when the rollup read succeeded: replace them (no join, no
// cross-run borrowing). Fast entries with no same-name rollup run are kept.
function augmentGreptileChecks(
  checks: T.NonEmpty<T.Check>,
  rollup: readonly T.Check[]
): T.NonEmpty<T.Check> {
  if (rollup.length === 0) return checks;
  const graphql = latestGreptilePerIdentity(rollup.filter(isGreptileIdentity));
  if (graphql.length === 0) return checks;
  const kept = checks.filter(
    (check) =>
      !isGreptileIdentity(check) ||
      !graphql.some(
        (g) => g.name.trim().toLowerCase() === check.name.trim().toLowerCase()
      )
  );
  return nonEmpty([...kept, ...graphql]) ?? checks;
}
// `gh pr checks` carries no commit oid, so a fast-path read can race a push
// between the caller's facts read and this read. When the caller knows the
// expected head, re-read the PR head and fail closed (retryable) on
// mismatch - the same invariant fetchRollupChecks enforces for rollup pages.
async function pinFastPathHead(
  reader: T.GitHubReader,
  context: T.PrContext,
  expectedHeadOid?: string | null
): Promise<void> {
  if (expectedHeadOid === undefined || expectedHeadOid === null) return;
  const facts = await reader.pullRequest(context);
  if (facts.headRefOid !== expectedHeadOid)
    throw new WatcherQueryError({
      kind: "checks-unavailable",
      retryable: true,
      detail: `fast-path head ${facts.headRefOid ?? "unknown"} != expected ${expectedHeadOid}`,
    });
}
export async function resolveChecks(
  reader: T.GitHubReader,
  context: T.PrContext,
  expectedHeadOid?: string | null
): Promise<T.CheckRead> {
  const fast = await reader.checksFastPath(context);
  const direct = fast.kind === "checks" ? nonEmpty(fast.checks) : null;
  if (direct !== null) {
    // Pin BEFORE branching on CodeRabbit identity: the augmentation branch
    // keeps non-CodeRabbit fast entries, so a rollup read that passes its own
    // pin could still return fast checks read at an intervening head.
    await pinFastPathHead(reader, context, expectedHeadOid);
    if (
      !direct.some(
        (check) => isCoderabbitIdentity(check) || isGreptileIdentity(check)
      )
    )
      return { source: "gh-pr-checks", checks: direct };
    try {
      const rollup = await fetchRollupChecks(reader, context, expectedHeadOid);
      return {
        source: "gh-pr-checks",
        checks: augmentGreptileChecks(
          augmentCoderabbitChecks(direct, rollup),
          rollup
        ),
      };
    } catch (error) {
      // A thrown rollup fetch is a lookup outage, not evidence: returning
      // provenanceAttempted-marked fast checks would turn it into the
      // terminal review-automation-skipped blocker. Propagate a retryable
      // WatcherQueryError instead (polling retries); log first. An
      // empty-but-successful rollup is not an error and keeps the
      // attempted-marking semantics in augmentCoderabbitChecks.
      const detail =
        error instanceof Error ? error.message : String(error);
      console.error(
        `watch-pr: coderabbit provenance rollup failed: ${firstLine(detail)}`
      );
      if (error instanceof WatcherQueryError) throw error;
      throw new WatcherQueryError({
        kind: "checks-unavailable",
        retryable: true,
        detail: `coderabbit provenance rollup failed: ${firstLine(detail) || detail}`,
      });
    }
  }
  const checks = await fetchRollupChecks(reader, context, expectedHeadOid);
  const fallback = nonEmpty(markProvenanceAttemptedAll(checks));
  if (fallback !== null) return { source: "graphql-rollup", checks: fallback };
  const suffix =
    fast.kind === "unusable"
      ? `fast path exit=${fast.exitCode}; GraphQL rollup was empty${firstLine(fast.stderr) ? `; ${firstLine(fast.stderr)}` : ""}`
      : "fast path and GraphQL rollup were empty";
  throw new ChecksUnavailable(`could not read PR checks: ${suffix}`);
}
export async function resolveContext(args: {
  readonly reader: T.GitHubReader;
  readonly owner: string | null;
  readonly repo: string | null;
  readonly pr: T.PrNumber | null;
}): Promise<T.PrContext> {
  if (args.pr !== null && args.owner !== null && args.repo !== null)
    return { owner: args.owner, repo: args.repo, number: args.pr };
  if (args.pr !== null) {
    const origin = await args.reader.originRepo();
    if (origin !== null)
      return {
        owner: args.owner ?? origin.owner,
        repo: args.repo ?? origin.repo,
        number: args.pr,
      };
  }
  const inferred = await args.reader.currentPr(args.pr);
  return {
    owner: args.owner ?? inferred.owner,
    repo: args.repo ?? inferred.repo,
    number: args.pr ?? inferred.number,
  };
}
function invalidStack(detail: string): never {
  throw new WatcherQueryError({ kind: "invalid-stack", retryable: false, detail });
}
function branchKey(repository: T.Repository, branch: string): string {
  return JSON.stringify([repository.owner.toLowerCase(), repository.repo.toLowerCase(), branch]);
}
export function orderStack(
  context: T.PrContext,
  open: readonly T.OpenPullRequest[]
): T.NonEmpty<T.PrContext> {
  const unusable = open.filter((pr) => pr.headRepository === null);
  const stackRows = open.filter((pr) => pr.headRepository !== null);
  if (unusable.some((pr) => pr.number === context.number))
    invalidStack(`PR #${context.number} has no head repository`);
  const byNumber = new Map(stackRows.map((pr) => [pr.number, pr]));
  if (byNumber.size !== stackRows.length) invalidStack("Duplicate PR numbers in stack discovery");
  const byHead = new Map<string, T.OpenPullRequest[]>();
  const children = new Map<string, T.OpenPullRequest[]>();
  for (const pr of stackRows) {
    if (pr.headRepository === null) invalidStack(`PR #${pr.number} has no head repository`);
    const head = branchKey(pr.headRepository, pr.headRefName);
    const base = branchKey(context, pr.baseRefName);
    byHead.set(head, [...(byHead.get(head) ?? []), pr]);
    children.set(base, [...(children.get(base) ?? []), pr]);
  }
  for (const values of children.values())
    values.sort((a, b) => a.number - b.number);
  const start = byNumber.get(context.number);
  if (start === undefined) return [context];
  const down: T.OpenPullRequest[] = [];
  const seen = new Set<T.PrNumber>([start.number]);
  let current = start;
  while (true) {
    const parents = byHead.get(branchKey(context, current.baseRefName)) ?? [];
    if (parents.length > 1) invalidStack(`Ambiguous parents for PR #${current.number}`);
    const parent = parents[0];
    if (parent === undefined) break;
    if (seen.has(parent.number)) invalidStack(`Cycle in stack at PR #${parent.number}`);
    seen.add(parent.number);
    down.push(parent);
    current = parent;
  }
  const up: T.OpenPullRequest[] = [];
  const visit = (parent: T.OpenPullRequest): void => {
    if (parent.headRepository === null)
      invalidStack(`PR #${parent.number} has no head repository`);
    const head = branchKey(parent.headRepository, parent.headRefName);
    if ((byHead.get(head)?.length ?? 0) > 1)
      invalidStack(`Ambiguous head branch for PR #${parent.number}`);
    const kids = children.get(head) ?? [];
    // Symmetric with the down-direction parents check: two PRs based on one
    // branch are a fork, not a linear stack, and their order would be a guess.
    if (kids.length > 1) invalidStack(`Ambiguous children for PR #${parent.number}`);
    for (const child of kids) {
      if (seen.has(child.number)) invalidStack(`Cycle in stack at PR #${child.number}`);
      seen.add(child.number);
      up.push(child);
      visit(child);
    }
  };
  visit(start);
  const component = [...down, start, ...up];
  const componentHeads = new Set(component.flatMap((pr) =>
    pr.headRepository === null ? [] : [branchKey(pr.headRepository, pr.headRefName)]
  ));
  const componentBaseNames = new Set(component.map((pr) => pr.baseRefName));
  for (const pr of unusable)
    if (componentBaseNames.has(pr.headRefName) || componentHeads.has(branchKey(context, pr.baseRefName)))
      invalidStack(`PR #${pr.number} has no head repository and could affect stack topology`);
  return (
    nonEmpty(
      [...down.reverse(), start, ...up].map((pr) => ({
        ...context,
        number: pr.number,
      }))
    ) ?? [context]
  );
}
export async function discoverStack(
  reader: T.GitHubReader,
  context: T.PrContext
): Promise<T.NonEmpty<T.PrContext>> {
  return orderStack(context, await reader.openPullRequests(context));
}
