import { afterEach, describe, expect, it } from "bun:test";
import {
  chmod,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  rename,
  rm,
  stat,
  symlink,
  utimes,
  writeFile,
} from "node:fs/promises";
import {
  existsSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { hostEnv } from "../host-env.ts";
import {
  NotFoundError,
  UserError,
  localFrontier,
  openStore,
  parseVerdict,
  type OpenStoreOptions,
  type Store,
} from "./store.ts";

const SCRIPT = join(import.meta.dir, "orch.ts");
const directories: string[] = [];
const handles: Store[] = [];

interface RunResult {
  readonly code: number;
  readonly stdout: string;
  readonly stderr: string;
}

async function makeDirectory(): Promise<string> {
  const directory = await mkdtemp(join(tmpdir(), "orch-test-"));
  directories.push(directory);
  return directory;
}

function useStore(
  directory: string,
  options?: OpenStoreOptions
): Store {
  const store = openStore(directory, options);
  handles.push(store);
  return store;
}

async function initializedStore(): Promise<{
  readonly directory: string;
  readonly store: Store;
}> {
  const directory = await makeDirectory();
  const store = useStore(directory);
  await store.init();
  return { directory, store };
}

async function waitForPath(path: string): Promise<void> {
  const deadline = Date.now() + 5_000;
  while (!existsSync(path)) {
    if (Date.now() > deadline) {
      throw new Error(`timed out waiting for ${path}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

async function withFakeGit<T>(
  directory: string,
  hook: string,
  operation: () => T
): Promise<T> {
  const realGit = Bun.which("git");
  if (realGit === undefined) {
    throw new Error("git is required for this test");
  }
  const bin = await mkdtemp(join(directory, "bin-git-"));
  const fake = join(bin, "git");
  await writeFile(
    fake,
    `#!/bin/sh\n${hook}\nexec ${JSON.stringify(realGit)} "$@"\n`
  );
  await chmod(fake, 0o755);
  const originalPath = process.env.PATH;
  process.env.PATH = `${bin}${delimiter}${originalPath ?? ""}`;
  try {
    return operation();
  } finally {
    if (originalPath === undefined) {
      delete process.env.PATH;
    } else {
      process.env.PATH = originalPath;
    }
  }
}

function git({
  args,
  repo,
}: {
  args: readonly string[];
  repo: string;
}): string {
  // Fixture setup must not inherit GIT_DIR/GIT_* overrides from the parent
  // (hooks, CI): with an inherited GIT_DIR, `init` would not create .git under
  // the fixture and later config writes would land in the other repository.
  // Tests that deliberately set an override do it on the command under test.
  const result = Bun.spawnSync(["git", "-C", repo, ...args], {
    env: hostEnv() as Record<string, string>,
  });
  if (result.exitCode !== 0) {
    throw new Error(
      `git ${args.join(" ")} failed: ${result.stderr.toString()}`
    );
  }
  return result.stdout.toString().trim();
}

async function makeGitStack(directory: string): Promise<{
  readonly repo: string;
  readonly mergedSha: string;
  readonly closedSha: string;
  readonly openSha: string;
}> {
  const repo = join(directory, "repo");
  await mkdir(repo);
  git({ repo, args: ["init", "--initial-branch=main"] });
  git({ repo, args: ["config", "user.name", "Orch Test"] });
  git({ repo, args: ["config", "user.email", "orch@example.com"] });
  git({ repo, args: ["config", "commit.gpgsign", "false"] });
  git({ repo, args: ["config", "tag.gpgSign", "false"] });
  await writeFile(join(repo, "main.txt"), "main\n");
  git({ repo, args: ["add", "."] });
  git({ repo, args: ["commit", "-m", "main"] });

  const branches = ["stack/merged", "stack/closed", "stack/open"];
  for (const [index, branch] of branches.entries()) {
    git({ repo, args: ["checkout", "-b", branch] });
    await writeFile(join(repo, `stack-${index}.txt`), `${branch}\n`);
    git({ repo, args: ["add", "."] });
    git({ repo, args: ["commit", "-m", branch] });
  }

  return {
    repo,
    mergedSha: git({ repo, args: ["rev-parse", "stack/merged"] }),
    closedSha: git({ repo, args: ["rev-parse", "stack/closed"] }),
    openSha: git({ repo, args: ["rev-parse", "stack/open"] }),
  };
}

async function withFakeGh<T>({
  directory,
  operation,
  pullRequests,
}: {
  directory: string;
  operation: () => Promise<T>;
  pullRequests: readonly {
    readonly number: number;
    readonly headRefName: string;
    readonly headRefOid: string;
    readonly baseRefName: string;
    readonly state: string;
    readonly isCrossRepository?: boolean;
    readonly headRepositoryOwner?: { readonly login: string } | null;
    readonly headRepository?: { readonly name: string } | null;
  }[];
}): Promise<T> {
  const bin = join(directory, "bin-gh");
  const outputPath = join(directory, "gh-prs.json");
  await mkdir(bin);
  await writeFile(
    outputPath,
    JSON.stringify(
      pullRequests.map((row) => ({
        isCrossRepository: false,
        headRepositoryOwner: { login: "iap" },
        headRepository: { name: "pstack-hermes" },
        ...row,
      }))
    )
  );
  const fake = join(bin, "fake.mjs");
  await writeFile(
    fake,
    `import { readFileSync } from "node:fs";
const args = process.argv.slice(2).join(" ");
if (args.startsWith("pr list --state all")) {
  process.stdout.write(readFileSync(${JSON.stringify(outputPath)}, "utf8"));
} else if (args.startsWith("pr view ")) {
  const n = Number(args.split(" ")[2]);
  const row = JSON.parse(readFileSync(${JSON.stringify(outputPath)}, "utf8")).find((r) => r.number === n);
  if (!row) process.exit(1);
  process.stdout.write(JSON.stringify(row));
} else {
  console.error(\`unexpected gh arguments: \${args}\`);
  process.exit(2);
}
`  );
  const runtime = JSON.stringify(process.execPath);
  const runtimeCmd = runtime.replace(/%/g, "%%");
  await writeFile(join(bin, "gh"), `#!/bin/sh\nexec ${runtime} "$(dirname "$0")/fake.mjs" "$@"\n`);
  await writeFile(join(bin, "gh.cmd"), `@echo off\n${runtimeCmd} "%~dp0\\fake.mjs" %*\n`);
  await chmod(join(bin, "gh"), 0o755);
  await chmod(join(bin, "gh.cmd"), 0o755);

  const originalPath = process.env.PATH;
  process.env.PATH = `${bin}${delimiter}${originalPath ?? ""}`;
  try {
    return await operation();
  } finally {
    if (originalPath === undefined) {
      delete process.env.PATH;
    } else {
      process.env.PATH = originalPath;
    }
  }
}

function runCli(
  args: readonly string[],
  env: Readonly<Record<string, string | undefined>> = process.env
): RunResult {
  const result = Bun.spawnSync([process.execPath, SCRIPT, ...args], { env });
  return {
    // bun-types 1.5 types exitCode as number | null; null = killed by signal.
    code: result.exitCode ?? -1,
    stdout: result.stdout.toString(),
    stderr: result.stderr.toString(),
  };
}

afterEach(async () => {
  for (const store of handles.splice(0).reverse()) {
    await store.close();
  }
  for (const directory of directories.splice(0)) {
    await rm(directory, { recursive: true, force: true });
  }
});

describe("Store", () => {
  it("initializes an idempotent plain-file store and releases its lock", async () => {
    const directory = await makeDirectory();
    const store = useStore(directory);

    expect(await store.init()).toEqual({ store: directory });
    const firstUnits = await readFile(join(directory, "units.tsv"), "utf8");
    const firstLedger = await readFile(
      join(directory, "ledger.tsv"),
      "utf8"
    );

    expect(await store.init()).toEqual({ store: directory });
    expect(await readFile(join(directory, "units.tsv"), "utf8")).toBe(
      firstUnits
    );
    expect(await readFile(join(directory, "ledger.tsv"), "utf8")).toBe(
      firstLedger
    );
    expect((await readdir(directory)).sort()).toEqual([
      ".orch.lock",
      "frontier.json",
      "gates.md",
      "inbox",
      "ledger.tsv",
      "preferences.md",
      "units.tsv",
    ]);

    await store.close();
    expect(await readdir(directory)).not.toContain(".orch.lock");
  });

  it("composes unit add, set, get, list, and counts", async () => {
    const { store } = await initializedStore();

    expect(
      await store.units.add({
        id: "u1",
        track: "build",
        brief: "briefs/u1.md",
      })
    ).toMatchObject({ id: "u1", state: "pending" });
    expect(
      await store.units.add({ id: "=SUM(A1)", track: "+build" })
    ).toMatchObject({ id: "'=SUM(A1)", track: "'+build" });

    const updated = await store.units.set({
      id: "u1",
      state: "done",
      branch: "poteto/u1",
      pr: 184530,
      sha: "abc123",
      owner: "worker-a",
    });
    expect(updated).toEqual({
      id: "u1",
      track: "build",
      state: "done",
      branch: "poteto/u1",
      pr: "184530",
      sha: "abc123",
      brief: "briefs/u1.md",
      owner: "worker-a",
    });
    expect(await store.units.get("u1")).toEqual(updated);
    expect(
      await store.units.list({ state: "done", track: "build" })
    ).toEqual([updated]);
    expect(await store.units.counts()).toEqual({ done: 1, pending: 1 });
    await expect(
      store.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow("unit u1 already exists");
    await expect(
      store.units.set({ id: "missing", state: "done" })
    ).rejects.toBeInstanceOf(NotFoundError);
  });

  it("parses a BOM-prefixed units.tsv", async () => {
    const { directory, store } = await initializedStore();
    await store.units.add({ id: "u1", track: "build", brief: "briefs/u1.md" });

    const headerAndRow =
      "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\towner\n" +
      "u2\tbuild\tdone\tpoteto/u2\t42\tabc123\tbriefs/u2.md\tworker-b\n";
    await writeFile(
      join(directory, "units.tsv"),
      Buffer.concat([
        Buffer.from([0xef, 0xbb, 0xbf]),
        Buffer.from(headerAndRow, "utf8"),
      ])
    );

    expect(await store.units.list()).toEqual([
      {
        id: "u2",
        track: "build",
        state: "done",
        branch: "poteto/u2",
        pr: "42",
        sha: "abc123",
        brief: "briefs/u2.md",
        owner: "worker-b",
      },
    ]);
    expect(await store.units.get("u2")).toMatchObject({ id: "u2" });
  });

  it("reads a legacy store without an owner column and upgrades on write", async () => {
    const { directory, store } = await initializedStore();
    await writeFile(
      join(directory, "units.tsv"),
      "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\n" +
        "u1\tbuild\tdone\tpoteto/u1\t42\tabc123\tbriefs/u1.md\n"
    );

    expect(await store.units.get("u1")).toMatchObject({ id: "u1", owner: "" });

    const updated = await store.units.set({
      id: "u1",
      state: "done",
      owner: "worker-c",
    });
    expect(updated.owner).toBe("worker-c");
    const persisted = await readFile(join(directory, "units.tsv"), "utf8");
    expect(persisted.split("\n")[0]).toBe(
      "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\towner"
    );
    expect(persisted).toContain("worker-c");
  });

  it("counts prototype-named states as numbers", async () => {
    const { store } = await initializedStore();
    for (const id of ["p1", "p2", "p3", "p4", "p5"]) {
      await store.units.add({ id, track: "build" });
    }
    await store.units.set({ id: "p1", state: "__proto__" });
    await store.units.set({ id: "p2", state: "__proto__" });
    await store.units.set({ id: "p3", state: "constructor" });
    await store.units.set({ id: "p4", state: "toString" });
    // p5 stays "pending".

    const counts = await store.units.counts();
    expect(counts["__proto__"]).toBe(2);
    expect(typeof counts["__proto__"]).toBe("number");
    expect(counts["constructor"]).toBe(1);
    expect(typeof counts["constructor"]).toBe("number");
    expect(counts["toString"]).toBe(1);
    expect(typeof counts["toString"]).toBe("number");
    expect(counts["pending"]).toBe(1);
    expect(Object.hasOwn(counts, "__proto__")).toBe(true);
    expect(Object.hasOwn(counts, "constructor")).toBe(true);
    expect(Object.hasOwn(counts, "toString")).toBe(true);
    // No prototype pollution: a fresh object still has the stock prototype.
    const probe: Record<string, unknown> = {};
    expect(probe["polluted"]).toBeUndefined();
    expect(Object.getPrototypeOf(probe)).toBe(Object.prototype);
    expect(Object.getPrototypeOf(counts)).toBe(Object.prototype);
  });

  it("reports no derived changes on re-render for prototype-named states and zeroes removed states", async () => {
    const { store } = await initializedStore();
    for (const id of ["p1", "p2", "p3", "p4", "p5"]) {
      await store.units.add({ id, track: "build" });
    }
    await store.units.set({ id: "p1", state: "__proto__" });
    await store.units.set({ id: "p2", state: "__proto__" });
    await store.units.set({ id: "p3", state: "constructor" });
    await store.units.set({ id: "p4", state: "toString" });
    // p5 stays "pending".

    const first = await store.status.render();
    expect(first.changed).toBe("first render");
    expect(first.summary.unitStates["__proto__"]).toBe(2);
    expect(typeof first.summary.unitStates["__proto__"]).toBe("number");
    expect(first.summary.unitStates["constructor"]).toBe(1);
    expect(typeof first.summary.unitStates["constructor"]).toBe("number");
    expect(first.summary.unitStates["toString"]).toBe(1);
    expect(typeof first.summary.unitStates["toString"]).toBe("number");
    expect(first.summary.unitStates["pending"]).toBe(1);
    expect(Object.hasOwn(first.summary.unitStates, "__proto__")).toBe(true);
    expect(Object.hasOwn(first.summary.unitStates, "constructor")).toBe(true);
    expect(Object.hasOwn(first.summary.unitStates, "toString")).toBe(true);

    // Re-rendering the unchanged state must parse the previous summary
    // back (countRecord) and diff it (changed) without inventing deltas
    // from Object.prototype members such as "toString"/"constructor".
    const second = await store.status.render();
    expect(second.changed).toBe("no derived changes");

    for (const id of ["p1", "p2", "p3", "p4"]) {
      await store.units.set({ id, state: "pending" });
    }

    const third = await store.status.render();
    expect(third.changed).toContain("units __proto__ 2->0");
    expect(third.changed).toContain("units constructor 1->0");
    expect(third.changed).toContain("units toString 1->0");
    expect(third.changed).toContain("units pending 1->5");
    expect(third.changed).not.toContain("function");
    expect(third.changed).not.toContain("[object");
    expect(Object.hasOwn(third.summary.unitStates, "__proto__")).toBe(false);
    expect(Object.hasOwn(third.summary.unitStates, "constructor")).toBe(false);
    expect(Object.hasOwn(third.summary.unitStates, "toString")).toBe(false);
    expect(third.summary.unitStates["pending"]).toBe(5);
    expect(typeof third.summary.unitStates["pending"]).toBe("number");

    const counts = await store.units.counts();
    expect(counts["pending"]).toBe(5);
    expect(Object.hasOwn(counts, "__proto__")).toBe(false);
    expect(Object.hasOwn(counts, "constructor")).toBe(false);
    expect(Object.hasOwn(counts, "toString")).toBe(false);
  });

  it("records, replaces, checks, and summarizes typed ledger verdicts", async () => {
    const { store } = await initializedStore();

    try {
      await store.ledger.check({ pr: 184530, sha: "abc123" });
      throw new Error("expected ledger check to fail");
    } catch (error) {
      expect(error).toBeInstanceOf(NotFoundError);
      if (error instanceof NotFoundError) {
        expect(error.output).toEqual({
          compact: "NOT-VERIFIED",
          json: {
            pr: "184530",
            sha: "abc123",
            verdict: "NOT-VERIFIED",
          },
        });
      }
    }
    expect(() => parseVerdict("looks-good")).toThrow("verdict must be");

    const recorded = await store.ledger.record({
      pr: 184530,
      sha: "abc123",
      verdict: "unit-test-verified",
      evidence: "reports/verify.md",
      verifier: "sol",
    });
    expect(await store.ledger.check({ pr: 184530, sha: "abc123" })).toEqual(
      recorded
    );
    expect(await store.ledger.summary()).toEqual({
      "unit-test-verified": 1,
    });

    await store.ledger.record({
      pr: 184530,
      sha: "abc123",
      verdict: "live-ui-verified",
      evidence: "reports/live.md",
    });
    expect(await store.ledger.summary()).toEqual({
      "live-ui-verified": 1,
    });
  });

  it("serializes concurrent unit adds on one handle", async () => {
    const { store } = await initializedStore();
    await Promise.all([
      store.units.add({ id: "a", track: "t" }),
      store.units.add({ id: "b", track: "t" }),
    ]);
    expect((await store.units.list()).map((unit) => unit.id)).toEqual([
      "a",
      "b",
    ]);
  });

  it("lets accepted calls finish before close", async () => {
    const { store } = await initializedStore();
    const accepted = Array.from({ length: 20 }, (_, index) =>
      store.units.add({ id: `u${index}`, track: "t" })
    );
    const closing = store.close();
    await Promise.all(accepted);
    await closing;
    await expect(store.units.counts()).rejects.toThrow("store is closed");
  });

  it("pushes, peeks, and atomically drains inbox pointers", async () => {
    const { directory, store } = await initializedStore();

    const first = await store.inbox.push({
      agent: "worker-1",
      unit: "u1",
      status: "done",
      report: "reports/u1.md",
    });
    expect(first.pointer).toMatchObject({ unit: "u1", status: "done" });
    expect(first.filename).toEndWith(".tsv");
    await store.inbox.push({
      agent: "worker-2",
      unit: "u2",
      status: "failed",
    });

    expect(await store.inbox.count()).toBe(2);
    expect(await store.inbox.peek()).toHaveLength(2);
    expect(await store.inbox.count()).toBe(2);
    expect(await store.inbox.drain()).toHaveLength(2);
    expect(await store.inbox.count()).toBe(0);
    expect(await readdir(join(directory, "inbox"))).toEqual([]);
    expect(
      (await readdir(directory)).filter((name) =>
        name.startsWith(".inbox-drain-")
      )
    ).toEqual([]);
  });

  it("strips a UTF-8 BOM from an inbox pointer on peek and drain", async () => {
    const { directory, store } = await initializedStore();

    const first = await store.inbox.push({
      agent: "worker-1",
      unit: "u1",
      status: "done",
      report: "reports/u1.md",
    });
    expect(first.pointer).toMatchObject({ unit: "u1", status: "done" });
    expect(first.filename).toEndWith(".tsv");
    await store.inbox.push({
      agent: "worker-2",
      unit: "u2",
      status: "failed",
    });

    const pointerPath = join(directory, "inbox", first.filename);
    const original = await readFile(pointerPath);
    await writeFile(
      pointerPath,
      Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), original])
    );

    expect(await store.inbox.count()).toBe(2);
    const peeked = await store.inbox.peek();
    expect(peeked).toHaveLength(2);
    expect(await store.inbox.count()).toBe(2);
    const peekedFirst = peeked.find((row) => row.unit === "u1");
    expect(peekedFirst?.ts).toBe(first.pointer.ts);
    expect(peekedFirst?.ts.startsWith("\uFEFF")).toBe(false);
    expect(peekedFirst).toEqual(first.pointer);

    const drained = await store.inbox.drain();
    expect(drained).toHaveLength(2);
    const drainedFirst = drained.find((row) => row.unit === "u1");
    expect(drainedFirst?.ts).toBe(first.pointer.ts);
    expect(drainedFirst?.ts.startsWith("\uFEFF")).toBe(false);
    expect(drainedFirst).toEqual(first.pointer);
    expect(await store.inbox.count()).toBe(0);
    expect(await readdir(join(directory, "inbox"))).toEqual([]);
  });

  it("recovers an inbox left in the drain crash window", async () => {
    const { directory, store } = await initializedStore();
    await store.inbox.push({
      agent: "worker-1",
      unit: "u1",
      status: "done",
    });
    await rename(join(directory, "inbox"), join(directory, ".inbox-drain-crash"));

    expect(await store.inbox.peek()).toEqual([]);
    expect(await store.inbox.count()).toBe(0);
    await store.inbox.push({
      agent: "worker-2",
      unit: "u2",
      status: "failed",
    });
    expect(await store.inbox.peek()).toHaveLength(2);
    const drained = await store.inbox.drain();
    expect(drained.map((row) => row.unit).sort()).toEqual(["u1", "u2"]);
    expect(await store.inbox.count()).toBe(0);
  });

  it("merges a parked drain even when inbox exists again", async () => {
    // Crash after drain recreated inbox/ but before it removed the parked
    // directory: both exist, and the parked pointers must not be skipped.
    const { directory, store } = await initializedStore();
    await store.inbox.push({
      agent: "worker-1",
      unit: "u1",
      status: "done",
    });
    await rename(join(directory, "inbox"), join(directory, ".inbox-drain-parked"));
    await mkdir(join(directory, "inbox"));
    await store.inbox.push({
      agent: "worker-2",
      unit: "u2",
      status: "failed",
    });

    const peeked = await store.inbox.peek();
    expect(peeked.map((row) => row.unit).sort()).toEqual(["u1", "u2"]);
    expect(existsSync(join(directory, ".inbox-drain-parked"))).toBe(false);
    expect(await store.inbox.count()).toBe(2);
  });

  it("drains an inbox left in the drain crash window", async () => {
    const { directory, store } = await initializedStore();
    await store.inbox.push({
      agent: "worker-1",
      unit: "u1",
      status: "done",
    });
    await rename(join(directory, "inbox"), join(directory, ".inbox-drain-left"));

    const drained = await store.inbox.drain();
    expect(drained).toHaveLength(1);
    expect(drained[0]?.unit).toBe("u1");
    expect(await store.inbox.count()).toBe(0);
  });

  it("requires an initialized store and recreates a missing inbox", async () => {
    const directory = await makeDirectory();
    const uninitialized = useStore(directory);
    await expect(
      uninitialized.inbox.push({ agent: "worker", unit: "u1", status: "done" })
    ).rejects.toThrow("store is not initialized");
    await expect(uninitialized.inbox.drain()).rejects.toThrow(
      "store is not initialized"
    );

    const initialized = await initializedStore();
    await rm(join(initialized.directory, "inbox"), {
      recursive: true,
      force: true,
    });
    expect(await initialized.store.inbox.peek()).toEqual([]);
    expect(await initialized.store.inbox.count()).toBe(0);
    await initialized.store.inbox.drain();
    expect(
      await readdir(join(initialized.directory, "inbox"))
    ).toEqual([]);
  });

  it("replaces a stale lock whose holder pid is dead", async () => {
    const { directory } = await initializedStore();
    const exited = Bun.spawn([process.execPath, "-e", "process.exit(0)"]);
    await exited.exited;
    await writeFile(join(directory, ".orch.lock"), `${exited.pid}\n`);

    const stale: string[] = [];
    const recovered = useStore(directory, {
      onStaleLock: (holder) => stale.push(holder),
    });
    expect(
      await recovered.units.add({ id: "u1", track: "build" })
    ).toMatchObject({ id: "u1" });
    expect(stale).toEqual([String(exited.pid)]);
    await recovered.close();
    expect(await readdir(directory)).not.toContain(".orch.lock");
  });

  it("blocks a writer and steals the pid lock only with force", async () => {
    const { directory, store } = await initializedStore();
    await store.close();
    await writeFile(join(directory, ".orch.lock"), `${process.pid}\n`);

    const blocked = useStore(directory);
    await expect(
      blocked.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow(`store lock held by pid ${process.pid}`);

    const stolen: string[] = [];
    const forced = useStore(directory, {
      force: true,
      onLockStolen: (holder) => stolen.push(holder),
    });
    expect(
      await forced.units.add({ id: "u1", track: "build" })
    ).toMatchObject({ id: "u1" });
    expect(stolen).toEqual([String(process.pid)]);
    await forced.close();
    expect(await readdir(directory)).not.toContain(".orch.lock");
  });

  it("surfaces an unreadable lock instead of reporting an unknown holder", async () => {
    const { directory, store } = await initializedStore();
    await store.close();
    const lock = join(directory, ".orch.lock");
    await mkdir(lock);

    const contender = useStore(directory);
    await expect(
      contender.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow(/store lock at .* could not be read/);
  });

  it("retries a vanished lock and reports it as vanished", async () => {
    const { directory, store } = await initializedStore();
    await store.close();
    const lock = join(directory, ".orch.lock");
    await symlink(join(directory, "missing-lock-target"), lock);

    const contender = useStore(directory);
    await expect(
      contender.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow("vanished during acquisition after 5 retries");
  });

  it.skipIf(process.platform === "win32")(
    "verifies a lock through one fd when the path is replaced mid-read",
    async () => {
      const { directory, store: init } = await initializedStore();
      await init.close();
      const lock = join(directory, ".orch.lock");
      const backup = join(directory, ".orch.lock.fifo");
      const marker = join(directory, "writer-opened");
      const release = join(directory, "writer-release");
      const fifo = Bun.spawnSync(["mkfifo", lock]);
      if (fifo.exitCode !== 0) {
        throw new Error(fifo.stderr.toString());
      }
      const writer = Bun.spawn([
        "sh",
        "-c",
        `exec 3>"$1"
printf '%s\\n' "$2" >&3
: > "$3"
while [ ! -e "$4" ]; do sleep 0.01; done
exec 3>&-`,
        "sh",
        lock,
        String(process.pid),
        marker,
        release,
      ]);
      const contender = useStore(directory, { force: true });
      const outcome = contender.units
        .add({ id: "u1", track: "build" })
        .then(
          () => ({ kind: "resolved" as const }),
          (error: unknown) => ({ kind: "rejected" as const, error })
        );
      try {
        await waitForPath(marker);
        await rename(lock, backup);
        await writeFile(lock, `${process.pid}\n`);
        const replacement = await stat(lock);
        await writeFile(release, "go\n");
        await writer.exited;
        const settled = await outcome;
        expect(settled.kind).toBe("rejected");
        if (settled.kind === "rejected") {
          expect(settled.error).toBeInstanceOf(UserError);
          expect((settled.error as Error).message).toContain(
            `store lock held by pid ${process.pid}`
          );
        }
        expect((await readFile(lock, "utf8")).trim()).toBe(
          String(process.pid)
        );
        expect((await stat(lock)).ino).toBe(replacement.ino);
      } finally {
        await writeFile(release, "go\n").catch(() => {});
        const killTimer = setTimeout(() => writer.kill(), 1_000);
        await writer.exited;
        clearTimeout(killTimer);
      }
    }
  );

  it("preserves a replacement lock when releasing a displaced lock", async () => {
    const { directory, store } = await initializedStore();
    const lock = join(directory, ".orch.lock");
    const backup = join(directory, ".orch.lock.displaced");
    await rename(lock, backup);
    await writeFile(lock, `${process.pid}\n`);
    const replacement = await stat(lock);

    await store.close();
    expect((await readFile(lock, "utf8")).trim()).toBe(String(process.pid));
    expect((await stat(lock)).ino).toBe(replacement.ino);
    await rm(backup, { force: true });
  });

  it("never steals a fresh lock recreated during stale takeover", async () => {
    // Interleaving hook: onStaleLock runs after the stale holder was read
    // and before the takeover mutates the path. A concurrent contender's
    // fresh lock appearing here must survive: blind unlink-then-create
    // would steal it and let two holders proceed.
    const { directory } = await initializedStore();
    const exited = Bun.spawn([process.execPath, "-e", "process.exit(0)"]);
    await exited.exited;
    const lock = join(directory, ".orch.lock");
    await writeFile(lock, `${exited.pid}\n`);

    const contender = useStore(directory, {
      onStaleLock: () => {
        // Synchronous recreation, exactly between read and takeover.
        writeFileSync(lock, `${process.pid}\n`);
      },
    });
    await expect(
      contender.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow(`store lock held by pid ${process.pid}`);
    expect((await readFile(lock, "utf8")).trim()).toBe(String(process.pid));
  });

  it("restores a fresh empty lock recreated during stale takeover", async () => {
    // Two empty locks read as holder "unknown": the takeover must verify it
    // parked the same lock *instance* it judged stale, not just matching text.
    const { directory } = await initializedStore();
    const lock = join(directory, ".orch.lock");
    await writeFile(lock, "");
    const old = new Date(Date.now() - 60_000);
    await utimes(lock, old, old);

    const contender = useStore(directory, {
      onStaleLock: () => {
        rmSync(lock); // a *replacement* instance, not an in-place rewrite
        writeFileSync(lock, "");
      },
    });
    await expect(
      contender.units.add({ id: "u1", track: "build" })
    ).rejects.toThrow("store lock held by pid unknown");
    expect(await readFile(lock, "utf8")).toBe("");
  });

  it("leaves no lock temp files behind a failed acquire", async () => {
    const { directory, store } = await initializedStore();
    await store.close();
    await writeFile(join(directory, ".orch.lock"), `${process.pid}\n`);

    await expect(
      useStore(directory).units.add({ id: "u1", track: "build" })
    ).rejects.toThrow("store lock held");

    const leftovers = (await readdir(directory)).filter((name) =>
      name.startsWith(".orch.lock")
    );
    expect(leftovers).toEqual([".orch.lock"]);
  });

  it("leaves no lock temp files after a successful acquire", async () => {
    const { directory, store: init } = await initializedStore();
    await init.close();

    const store = useStore(directory);
    await store.units.add({ id: "u1", track: "build" });
    const during = (await readdir(directory)).filter((name) =>
      name.startsWith(".orch.lock")
    );
    expect(during).toEqual([".orch.lock"]);
    await store.close();
    expect(
      (await readdir(directory)).filter((name) => name.startsWith(".orch.lock"))
    ).toEqual([]);
  });

  it("runs exactly one holder when two writers race a stale lock", async () => {
    const { directory } = await initializedStore();
    const exited = Bun.spawn([process.execPath, "-e", "process.exit(0)"]);
    await exited.exited;
    await writeFile(join(directory, ".orch.lock"), `${exited.pid}\n`);

    const results = await Promise.allSettled([
      useStore(directory).units.add({ id: "a", track: "build" }),
      useStore(directory).units.add({ id: "b", track: "build" }),
    ]);
    const fulfilled = results.filter((r) => r.status === "fulfilled");
    expect(fulfilled).toHaveLength(1);
  });

  it("recovers an orphaned empty lock after the grace window", async () => {
    // Crash window: a holder that died between creating the lock file and
    // writing its pid leaves an empty holder that is never dead. After a
    // grace window (a live creator writes within microseconds) it is
    // recoverable instead of wedging every writer.
    const { directory } = await initializedStore();
    const lock = join(directory, ".orch.lock");
    await writeFile(lock, "");
    const old = new Date(Date.now() - 60_000);
    await utimes(lock, old, old);

    const stale: string[] = [];
    const recovered = useStore(directory, {
      onStaleLock: (holder) => stale.push(holder),
    });
    expect(
      await recovered.units.add({ id: "u1", track: "build" })
    ).toMatchObject({ id: "u1" });
    expect(stale).toEqual(["unknown"]);
    await recovered.close();
  });

  it("keeps a fresh empty lock held (live creator mid-write)", async () => {
    const { directory, store } = await initializedStore();
    await store.close();
    await writeFile(join(directory, ".orch.lock"), "");

    await expect(
      useStore(directory).units.add({ id: "u1", track: "build" })
    ).rejects.toThrow("store lock held by pid unknown");
  });

  it("parks gates, stores standing orders, and renders status", async () => {
    const { directory, store } = await initializedStore();
    await store.units.add({ id: "u1", track: "build" });
    expect(
      await store.gates.park({
        id: "release",
        question: "Ship now?",
        options: "ship,wait",
        defaultAnswer: "wait",
      })
    ).toMatchObject({ kind: "open", id: "release" });
    expect(
      await store.standing.add({ line: "Never force push." })
    ).toEqual({ number: 1, line: "Never force push." });

    const first = await store.status.render();
    expect(first.changed).toBe("first render");
    expect(first.summary.openGateIds).toEqual(["release"]);
    const statusMd = await readFile(join(directory, "status.md"), "utf8");
    expect(statusMd).toContain(
      "| ID | Track | State | Branch | PR | SHA | Brief | Owner |"
    );
    expect(statusMd).toContain("| u1 | build | pending |  |  |  |  |  |");
    expect(statusMd).toContain("| release | open | Ship now? |");
    expect((await store.status.render()).changed).toBe("no derived changes");

    expect(
      await store.gates.resolve({ id: "release", answer: "ship" })
    ).toMatchObject({ kind: "resolved", answer: "ship" });
    expect((await store.status.render()).changed).toBe("open gates 1->0");
    expect(await store.gates.list()).toEqual([]);
    expect(await store.standing.show()).toEqual([
      { number: 1, line: "Never force push." },
    ]);
  });

  it("rejects removed auto/graphite providers", async () => {
    const { directory } = await initializedStore();
    const stack = await makeGitStack(directory);
    for (const provider of ["auto", "graphite"]) {
      const shown = runCli(["--store", directory, "frontier", "set", "--repo", stack.repo, "--provider", provider]);
      expect(shown.code).not.toBe(0);
      expect(shown.stderr + shown.stdout).toContain("must be github, gitlab, or local");
    }
  }, 120000);

  it("defaults to the github provider when none is passed", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 10, headRefName: "stack/merged", headRefOid: stack.mergedSha, baseRefName: "main", state: "MERGED" },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({ repo: stack.repo });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10]);
        expect(frontier.prs[0]?.sha).toBe(stack.mergedSha);
      },
    });
  }, 120000);

  it("does not chain a fork head to a same-named upstream base", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 30, headRefName: "feature", headRefOid: stack.openSha, baseRefName: "main", state: "OPEN", isCrossRepository: true, headRepositoryOwner: { login: "forker" }, headRepository: { name: "pstack-hermes" } },
        { number: 31, headRefName: "stack/open", headRefOid: stack.openSha, baseRefName: "feature", state: "OPEN" },
      ],
      operation: async () => {
        await expect(
          store.frontier.set({ repo: stack.repo, provider: "github" })
        ).rejects.toThrow("multiple root PRs");
      },
    });
  }, 120000);

  it("chains a fork child onto its upstream parent branch", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 10, headRefName: "stack/merged", headRefOid: stack.mergedSha, baseRefName: "main", state: "MERGED" },
        { number: 32, headRefName: "topic", headRefOid: stack.openSha, baseRefName: "stack/merged", state: "OPEN", isCrossRepository: true, headRepositoryOwner: { login: "forker" }, headRepository: { name: "pstack-hermes" } },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({ repo: stack.repo, provider: "github" });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10, 32]);
      },
    });
  }, 120000);

  it("ignores unrelated merged history when resolving the open stack", async () => {
    // Regression: merged PRs targeting trunk used to count as roots, so
    // discovery failed with "multiple root PRs" on any repo with history.
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 1, headRefName: "old/one", headRefOid: stack.mergedSha, baseRefName: "main", state: "MERGED" },
        { number: 2, headRefName: "old/two", headRefOid: stack.closedSha, baseRefName: "main", state: "MERGED" },
        { number: 10, headRefName: "stack/open", headRefOid: stack.openSha, baseRefName: "main", state: "OPEN" },
        { number: 11, headRefName: "stack/child", headRefOid: stack.closedSha, baseRefName: "stack/open", state: "OPEN" },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({ repo: stack.repo, provider: "github" });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10, 11]);
        expect(frontier.lowestUnmerged).toBe(10);
      },
    });
  }, 120000);

  it("refuses a truncated pull request listing", async () => {
    // gh truncates silently at --limit; a full page may have dropped the
    // open stack, so the frontier must not be resolved from it.
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    const rows = Array.from({ length: 300 }, (_, index) => ({
      number: index + 1,
      headRefName: `bulk/${index + 1}`,
      headRefOid: stack.openSha,
      baseRefName: "main",
      state: index === 0 ? "OPEN" : "MERGED",
    }));
    await withFakeGh({
      directory,
      pullRequests: rows,
      operation: async () => {
        await expect(
          store.frontier.set({ repo: stack.repo, provider: "github" })
        ).rejects.toThrow("300-row cap");
      },
    });
  }, 120000);

  it("connects an open stack through a merged middle PR", async () => {
    // A merged connector must not split the open rows into two roots.
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 10, headRefName: "stack/base", headRefOid: stack.openSha, baseRefName: "main", state: "OPEN" },
        { number: 11, headRefName: "stack/middle", headRefOid: stack.mergedSha, baseRefName: "stack/base", state: "MERGED" },
        { number: 12, headRefName: "stack/tip", headRefOid: stack.closedSha, baseRefName: "stack/middle", state: "OPEN" },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({ repo: stack.repo, provider: "github" });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10, 11, 12]);
        expect(frontier.lowestUnmerged).toBe(10);
      },
    });
  }, 120000);

  it("keeps a pinned closed tip", async () => {
    // An explicit pin names the stack; state must not filter it.
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 10, headRefName: "stack/base", headRefOid: stack.openSha, baseRefName: "main", state: "OPEN" },
        { number: 11, headRefName: "stack/tip", headRefOid: stack.closedSha, baseRefName: "stack/base", state: "CLOSED" },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({ repo: stack.repo, provider: "github", prs: [10, 11] });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10, 11]);
      },
    });
  }, 120000);

  it("rejects a disconnected cycle in merged stack history", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        {
          number: 10,
          headRefName: "stack/base",
          headRefOid: stack.mergedSha,
          baseRefName: "main",
          state: "MERGED",
        },
        {
          number: 20,
          headRefName: "stack/cycle-a",
          headRefOid: stack.mergedSha,
          baseRefName: "stack/cycle-b",
          state: "MERGED",
        },
        {
          number: 21,
          headRefName: "stack/cycle-b",
          headRefOid: stack.closedSha,
          baseRefName: "stack/cycle-a",
          state: "MERGED",
        },
      ],
      operation: async () => {
        await expect(
          store.frontier.set({ repo: stack.repo, provider: "github" })
        ).rejects.toThrow("cycle or disconnected PR component");
      },
    });
  }, 120000);

  it("clears a seeded frontier to no active PRs", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        { number: 10, headRefName: "stack/merged", headRefOid: stack.mergedSha, baseRefName: "main", state: "OPEN" },
      ],
      operation: async () => {
        const seeded = await store.frontier.set({ repo: stack.repo, provider: "github" });
        expect(seeded.generation).toBe(1);
        expect(seeded.lowestUnmerged).toBe(10);
        const cleared = await store.frontier.clear();
        expect(cleared).toEqual({ generation: 2, prs: [], lowestUnmerged: null });
        expect(await store.frontier.show()).toEqual(cleared);
        const shown = runCli(["--store", directory, "frontier", "show"]);
        expect(shown.stdout).toContain("prs=none");
        expect(shown.stdout).toContain("lowest-unmerged=none");
      },
    });
  }, 120000);

  it("resolves a GitHub-native branch-target stack without Graphite", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);

    await withFakeGh({
      directory,
      pullRequests: [
        {
          number: 11,
          headRefName: "stack/open",
          headRefOid: stack.openSha,
          baseRefName: "stack/closed",
          state: "OPEN",
        },
        {
          number: 10,
          headRefName: "stack/merged",
          headRefOid: stack.mergedSha,
          baseRefName: "main",
          state: "MERGED",
        },
        {
          number: 13,
          headRefName: "stack/closed",
          headRefOid: stack.closedSha,
          baseRefName: "stack/merged",
          state: "CLOSED",
        },
      ],
      operation: async () => {
        expect(
          await store.frontier.set({ repo: stack.repo, provider: "github" })
        ).toEqual({
          generation: 1,
          prs: [
            {
              pr: 10,
              branches: "stack/merged",
              sha: stack.mergedSha,
              state: "MERGED",
            },
            {
              pr: 13,
              branches: "stack/closed",
              sha: stack.closedSha,
              state: "CLOSED",
            },
            {
              pr: 11,
              branches: "stack/open",
              sha: stack.openSha,
              state: "OPEN",
            },
          ],
          lowestUnmerged: 11,
        });
      },
    });
  }, 120000);

  it("uses GitHub head SHAs when local branches are missing or stale", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    const rootSha = "a".repeat(40);
    const childSha = "b".repeat(40);
    await withFakeGh({
      directory,
      pullRequests: [
        {
          number: 21,
          headRefName: "ghost/child",
          headRefOid: childSha,
          baseRefName: "ghost/root",
          state: "OPEN",
        },
        {
          number: 20,
          headRefName: "ghost/root",
          headRefOid: rootSha,
          baseRefName: "main",
          state: "OPEN",
        },
      ],
      operation: async () => {
        expect(
          await store.frontier.set({ repo: stack.repo, provider: "github" })
        ).toEqual({
          generation: 1,
          prs: [
            { pr: 20, branches: "ghost/root", sha: rootSha, state: "OPEN" },
            { pr: 21, branches: "ghost/child", sha: childSha, state: "OPEN" },
          ],
          lowestUnmerged: 20,
        });
      },
    });
  }, 120000);

  it("fetches pinned PRs by number, ignoring unrelated list rows", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [
        {
          number: 10,
          headRefName: "stack/merged",
          headRefOid: stack.mergedSha,
          baseRefName: "main",
          state: "MERGED",
        },
        {
          number: 11,
          headRefName: "stack/open",
          headRefOid: stack.openSha,
          baseRefName: "stack/merged",
          state: "OPEN",
        },
        {
          number: 99,
          headRefName: "stack/open",
          headRefOid: stack.openSha,
          baseRefName: "main",
          state: "OPEN",
        },
        {
          number: 98,
          headRefName: "other-work",
          headRefOid: stack.mergedSha,
          baseRefName: "main",
          state: "OPEN",
        },
      ],
      operation: async () => {
        const frontier = await store.frontier.set({
          repo: stack.repo,
          provider: "github",
          prs: [10, 11],
        });
        expect(frontier.prs.map((row) => row.pr)).toEqual([10, 11]);
        await expect(
          store.frontier.set({
            repo: stack.repo,
            provider: "github",
            prs: [10, 77],
          })
        ).rejects.toThrow("gh pr view 77 failed");
      },
    });
  }, 120000);

  it("rejects an empty GitHub PR list instead of seeding an ambiguous frontier", async () => {
    const { directory, store } = await initializedStore();
    const stack = await makeGitStack(directory);
    await withFakeGh({
      directory,
      pullRequests: [],
      operation: async () => {
        await expect(
          store.frontier.set({ repo: stack.repo, provider: "github" })
        ).rejects.toThrow("gh pr list did not return any pull requests");
        expect(await store.frontier.show()).toEqual({
          generation: 0,
          prs: [],
          lowestUnmerged: null,
        });
      },
    });
  }, 120000);

  it("rejects malformed TSV, verdict, frontier, and inbox data", async () => {
    const { directory, store } = await initializedStore();

    await writeFile(join(directory, "units.tsv"), "wrong\n");
    await expect(store.units.list()).rejects.toThrow(
      "units.tsv has an invalid header"
    );
    await writeFile(
      join(directory, "units.tsv"),
      "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\towner\nshort\trow\n"
    );
    await expect(store.units.list()).rejects.toThrow(
      "units.tsv has a malformed row"
    );

    await writeFile(
      join(directory, "ledger.tsv"),
      "pr\tsha\tverdict\tevidence\tverifier\tts\n1\tsha\tinvalid\treport\tme\tnow\n"
    );
    await expect(store.ledger.summary()).rejects.toThrow(
      "ledger.tsv has invalid verdict invalid"
    );

    await writeFile(join(directory, "frontier.json"), '{"generation":"1"}\n');
    await expect(store.frontier.show()).rejects.toThrow(
      "frontier.json has an invalid shape"
    );

    await writeFile(join(directory, "inbox", "bad.tsv"), "too\tshort\n");
    await expect(store.inbox.peek()).rejects.toThrow(
      "inbox pointer bad.tsv is malformed"
    );
  });

  it("rejects operations after close", async () => {
    const { store } = await initializedStore();
    await store.close();
    await expect(store.units.list()).rejects.toThrow("store is closed");
    await expect(store.status.render()).rejects.toBeInstanceOf(UserError);
  });
});

describe("local frontier and environment isolation", () => {
  it("resolves local branches despite an inherited GIT_DIR", async () => {
    const directory = await makeDirectory();
    const stack = await makeGitStack(directory);
    const original = process.env.GIT_DIR;
    process.env.GIT_DIR = join(directory, "not-a-repo");
    try {
      expect(localFrontier(stack.repo).map((row) => row.branches)).toEqual([
        "main",
        "stack/merged",
        "stack/closed",
        "stack/open",
      ]);
    } finally {
      if (original === undefined) {
        delete process.env.GIT_DIR;
      } else {
        process.env.GIT_DIR = original;
      }
    }
    // Stack setup plus ~15 git spawns exceeds Bun's 5s default on slow hosts.
  }, 20_000);

  it.skipIf(process.platform === "win32")(
    "rejects non-1 merge-base exits in localFrontier",
    async () => {
      const directory = await makeDirectory();
      const stack = await makeGitStack(directory);
      await withFakeGit(
        directory,
        `if [ "$1" = "merge-base" ]; then echo "fatal: bad merge base" >&2; exit 7; fi`,
        () => {
          expect(() => localFrontier(stack.repo)).toThrow(
            /git merge-base --is-ancestor .* failed: exit 7/
          );
        }
      );
    },
    30_000
  );

  it.skipIf(process.platform === "win32")(
    "rejects signal-killed merge-base probes in localFrontier",
    async () => {
      const directory = await makeDirectory();
      const stack = await makeGitStack(directory);
      await withFakeGit(
        directory,
        `if [ "$1" = "merge-base" ]; then kill -9 $$; fi`,
        () => {
          expect(() => localFrontier(stack.repo)).toThrow(
            /git merge-base --is-ancestor .* failed: signal SIGKILL/
          );
        }
      );
    },
    30_000
  );

  it.skipIf(process.platform === "win32")(
    "rejects a failed ref rev-parse in localFrontier",
    async () => {
      const directory = await makeDirectory();
      const stack = await makeGitStack(directory);
      await withFakeGit(
        directory,
        `if [ "$1" = "rev-parse" ] && [ "$2" = "refs/heads/stack/merged" ]; then echo "fatal: bad ref" >&2; exit 128; fi`,
        () => {
          expect(() => localFrontier(stack.repo)).toThrow(
            /git rev-parse refs\/heads\/stack\/merged failed: exit 128/
          );
        }
      );
    },
    30_000
  );

  it.skipIf(process.platform === "win32")(
    "clears inherited Git overrides in worktree-audit.sh",
    async () => {
      const directory = await makeDirectory();
      const repo = join(directory, "repo");
      await mkdir(repo);
      git({ repo, args: ["init", "--initial-branch=main"] });
      git({ repo, args: ["config", "user.name", "Orch Test"] });
      git({ repo, args: ["config", "user.email", "orch@example.com"] });
      git({ repo, args: ["config", "commit.gpgsign", "false"] });
      await writeFile(join(repo, "main.txt"), "main\n");
      git({ repo, args: ["add", "."] });
      git({ repo, args: ["commit", "-m", "main"] });
      const linked = join(directory, "linked");
      git({ repo, args: ["worktree", "add", "-b", "feature", linked] });

      const bin = join(directory, "bin");
      await mkdir(bin);
      await writeFile(join(bin, "gh"), "#!/bin/sh\nprintf '[]\\n'\n");
      await chmod(join(bin, "gh"), 0o755);
      const script = join(import.meta.dir, "..", "worktree-audit.sh");
      const result = Bun.spawnSync(["bash", script, repo], {
        env: {
          ...process.env,
          HOME: directory,
          PATH: `${bin}${delimiter}${process.env.PATH ?? ""}`,
          GIT_DIR: join(directory, "not-a-repo"),
        },
      });
      expect(result.exitCode).toBe(0);
      expect(result.stdout.toString()).toContain("linked");
    },
    30_000
  );
});

describe("orch CLI", () => {
  it("prints commander help and rejects invalid parsing with exit 1", async () => {
    const help = runCli(["--help"]);
    expect(help.code).toBe(0);
    expect(help.stdout).toContain("Commands:");
    expect(help.stdout).toContain("unit");
    expect(help.stdout).toContain("ledger");

    const frontierHelp = runCli(["frontier", "set", "--help"]);
    expect(frontierHelp.code).toBe(0);
    expect(frontierHelp.stdout).toContain("--repo <dir>");
    expect(frontierHelp.stdout).toContain("--provider <provider>");
    expect(frontierHelp.stdout).toContain("--prs <n,...>");

    const directory = await makeDirectory();
    const invalid = runCli(["--store", directory, "unit", "add", "u1"]);
    expect(invalid.code).toBe(1);
    expect(invalid.stderr).toContain("required option '--track <track>'");
  }, 30000);

  it("accepts ORCH_STORE and emits complete JSON", async () => {
    const directory = await makeDirectory();
    const env = { ...process.env, ORCH_STORE: directory };
    expect(runCli(["init"], env).code).toBe(0);

    const added = runCli(
      ["unit", "add", "u1", "--track", "build", "--json"],
      env
    );
    expect(added.code).toBe(0);
    expect(JSON.parse(added.stdout)).toEqual({
      id: "u1",
      track: "build",
      state: "pending",
      branch: "",
      pr: "",
      sha: "",
      brief: "",
      owner: "",
    });
  });

  it("maps user and not-found outcomes to the preserved exit codes", async () => {
    const directory = await makeDirectory();
    expect(runCli(["--store", directory, "init"]).code).toBe(0);

    const missingRepo = runCli([
      "--store",
      directory,
      "frontier",
      "set",
    ]);
    expect(missingRepo.code).toBe(1);
    expect(missingRepo.stderr).toContain(
      "set --repo <dir> or ORCH_REPO"
    );

    const userError = runCli([
      "--store",
      directory,
      "unit",
      "add",
      "",
      "--track",
      "build",
    ]);
    expect(userError.code).toBe(1);
    expect(userError.stderr).toContain("unit id must not be empty");

    const missingUnit = runCli([
      "--store",
      directory,
      "unit",
      "get",
      "missing",
    ]);
    expect(missingUnit.code).toBe(2);
    expect(missingUnit.stderr).toContain("unit missing not found");

    const missingLedger = runCli([
      "--store",
      directory,
      "--json",
      "ledger",
      "check",
      "184530",
      "abc123",
    ]);
    expect(missingLedger.code).toBe(2);
    expect(JSON.parse(missingLedger.stdout)).toEqual({
      pr: "184530",
      sha: "abc123",
      verdict: "NOT-VERIFIED",
    });
    expect(missingLedger.stderr).toBe("");
  }, 30000);
});
