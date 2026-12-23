import { createHash, randomUUID } from "node:crypto";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";

const scriptsDirectory = import.meta.dir;
// After the poteto tooling moved under skills/poteto-mode/scripts/, the
// package.json/bun.lock/node_modules live alongside this file, not in its parent.
const packageRoot = scriptsDirectory;
const nodeModulesDirectory = join(packageRoot, "node_modules");
const commanderPackagePath = join(
  nodeModulesDirectory,
  "commander",
  "package.json"
);
const installKeyPath = join(
  nodeModulesDirectory,
  ".poteto-mode-tools-install-key"
);
// First-run `bun install` on a slow network can legitimately take minutes;
// cap it so a hung install cannot wedge every entrypoint forever.
export const INSTALL_TIMEOUT_MS = 300_000;
const LOCK_WAIT_MS = INSTALL_TIMEOUT_MS + 60_000;
const LOCK_POLL_MS = 100;
const LOCK_RESTORE_TIMEOUT_MS = 5_000;

export type EnsureDependenciesOptions = {
  installKeyPath?: string;
  // Bound on waiting for another install's lock (tests and embedders).
  lockWaitMs?: number;
};

type InstallLockState = {
  readonly pid: number | undefined;
  readonly ino: number | undefined;
  readonly mtimeMs: number | undefined;
};

function errorCode(error: unknown): string | null {
  if (
    error !== null &&
    typeof error === "object" &&
    "code" in error &&
    typeof error.code === "string"
  ) {
    return error.code;
  }
  return null;
}

function sleepSync(ms: number): void {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function currentInstallKey(): string {
  return createHash("sha256")
    .update(readFileSync(join(packageRoot, "package.json")))
    .update("\0")
    .update(readFileSync(join(packageRoot, "bun.lock")))
    .digest("hex");
}

function isInstallCurrent(keyPath: string, installKey: string): boolean {
  return (
    existsSync(commanderPackagePath) &&
    existsSync(keyPath) &&
    readFileSync(keyPath, "utf8").trim() === installKey
  );
}

function writeInstallKey(keyPath: string, installKey: string): void {
  mkdirSync(dirname(keyPath), { recursive: true });
  const temporary = `${keyPath}.${process.pid}.${randomUUID()}.tmp`;
  try {
    writeFileSync(temporary, `${installKey}\n`, { encoding: "utf8", flag: "wx" });
    renameSync(temporary, keyPath);
  } finally {
    rmSync(temporary, { force: true });
  }
}

function readInstallLock(lockDirectory: string): InstallLockState {
  try {
    const info = statSync(lockDirectory);
    let pid: number | undefined;
    try {
      const text = readFileSync(join(lockDirectory, "pid"), "utf8").trim();
      const parsed = Number.parseInt(text, 10);
      if (Number.isSafeInteger(parsed) && parsed > 0 && String(parsed) === text) {
        pid = parsed;
      }
    } catch {}
    return { pid, ino: Number(info.ino), mtimeMs: info.mtimeMs };
  } catch {
    return { pid: undefined, ino: undefined, mtimeMs: undefined };
  }
}

function lockIsStale(state: InstallLockState): boolean {
  if (state.ino === undefined) return false;
  if (state.pid === undefined || state.pid === process.pid) return true;
  try {
    process.kill(state.pid, 0);
    // A live holder keeps its lock however old it is: a process paused after
    // acquisition must never be reclaimed by age, or two installers could
    // run at once. The waiter reaches its own timeout instead.
    return false;
  } catch (error) {
    if (errorCode(error) === "ESRCH") return true;
    if (errorCode(error) === "EPERM") return false; // exists, another user
  }
  // Liveness is undeterminable: fall back to age so a wedged lock cannot
  // block forever.
  return state.mtimeMs !== undefined && Date.now() - state.mtimeMs > LOCK_WAIT_MS;
}

function isContention(error: unknown): boolean {
  const code = errorCode(error);
  return (
    code === "EEXIST" ||
    code === "ENOTEMPTY" ||
    code === "ENOTDIR" ||
    code === "EPERM" ||
    code === "EACCES"
  );
}

const INSTALLER_PID_FILE = "installer";
const INSTALLER_KILL_WAIT_MS = 5_000;

type InstallerRecord =
  | { readonly kind: "none" }
  | { readonly kind: "pending" }
  | { readonly kind: "pid"; readonly pid: number };

function readInstallerRecord(directory: string): InstallerRecord {
  try {
    const text = readFileSync(join(directory, INSTALLER_PID_FILE), "utf8").trim();
    if (text === "pending") return { kind: "pending" };
    const parsed = Number.parseInt(text, 10);
    if (Number.isSafeInteger(parsed) && parsed > 0 && String(parsed) === text) {
      return { kind: "pid", pid: parsed };
    }
  } catch {}
  return { kind: "none" };
}

type Probe = "match" | "mismatch" | "unknown";

// Recycled-pid guard: only a process that still looks like the orphaned
// `bun install --frozen-lockfile` is killed. "unknown" (the process table
// cannot be read) is NOT a confirmed mismatch - the caller must not treat it
// as permission to run a second installer.
function probeInstaller(pid: number): Probe {
  try {
    if (process.platform === "win32") {
      // tasklist reports only the image name on this path, not the command
      // line, so it can prove existence but never identity. A dead pid is a
      // confirmed mismatch (safe takeover, nothing to signal); a live pid is
      // "unknown" - after PID reuse it could be an unrelated Bun process, so
      // defer instead of signalling ("unknown" is never permission to kill).
      const result = Bun.spawnSync(
        ["tasklist", "/FI", `PID eq ${pid}`, "/FO", "CSV", "/NH"],
        { timeout: 10_000 }
      );
      if (result.exitCode !== 0) return "unknown";
      // The no-match message is localized ("INFO:" is English-only), so
      // existence comes from the CSV PID column: a matched row is
      // "image","pid",...; no row with this pid means the process is gone.
      const exists = result.stdout
        .toString()
        .split(/\r?\n/)
        .some((line) => {
          const row = line.match(/^"[^"]*","(\d+)"/);
          return row !== null && Number(row[1]) === pid;
        });
      return exists ? "unknown" : "mismatch";
    }
    const result = Bun.spawnSync(["ps", "-p", String(pid), "-o", "command="], {
      timeout: 10_000,
    });
    if (result.exitCode === 1) return "mismatch"; // ps: no such process
    if (result.exitCode !== 0) return "unknown";
    const command = result.stdout.toString();
    return command.includes("install") && command.includes("--frozen-lockfile")
      ? "match"
      : "mismatch";
  } catch {
    return "unknown";
  }
}

// Would taking over now risk running beside a live orphan? Age is NOT proof
// of death: Bun enforces the install timeout from the holder, so a holder
// that died removed the timeout and the child may run forever. A pending
// marker (no pid registered yet) or an uninspectable pid therefore always
// defers; the waiter times out with a message an operator can act on.
function installerRecordDefers(record: InstallerRecord): boolean {
  if (record.kind === "pending") return true;
  if (record.kind === "pid" && record.pid !== process.pid) {
    return probeInstaller(record.pid) === "unknown";
  }
  return false;
}

// A holder that died mid-install leaves its bun install running. Called on the
// PARKED lock (exclusively ours, bound to the verified stale instance), so the
// signal cannot hit a healthy install recorded by a newer holder.
function stopOrphanedInstaller(parkedLockDirectory: string): boolean {
  const record = readInstallerRecord(parkedLockDirectory);
  if (record.kind === "none") return true;
  if (record.kind === "pending") return false; // not yet registered
  if (record.pid === process.pid) return true;
  const probe = probeInstaller(record.pid);
  if (probe === "mismatch") return true;
  if (probe === "unknown") return false; // never signal what we cannot identify
  try {
    process.kill(record.pid, "SIGTERM");
  } catch {
    return true; // already gone
  }
  const deadline = Date.now() + INSTALLER_KILL_WAIT_MS;
  while (Date.now() < deadline) {
    try {
      process.kill(record.pid, 0);
    } catch {
      return true;
    }
    sleepSync(50);
  }
  try {
    process.kill(record.pid, "SIGKILL");
  } catch {}
  return true;
}

function releaseInstallLock(lockDirectory: string): () => void {
  let released = false;
  return () => {
    if (released) return;
    released = true;
    try {
      if (readInstallLock(lockDirectory).pid === process.pid) {
        rmSync(lockDirectory, { recursive: true, force: true });
      }
    } catch (error) {
      if (errorCode(error) !== "ENOENT") throw error;
    }
  };
}

type TakeoverResult = "none" | "retry" | "handoff";

function takeOverStaleLock(
  lockDirectory: string,
  expected: InstallLockState
): TakeoverResult {
  // Re-verify before touching anything: two starters can both judge the same
  // dead lock stale, and the loser must not displace the winner's lock.
  const current = readInstallLock(lockDirectory);
  if (
    current.pid !== expected.pid ||
    (expected.ino !== undefined && current.ino !== expected.ino)
  ) {
    return "retry";
  }
  // Cheap pre-check on the canonical path; the definitive decision runs on the
  // parked copy below.
  if (installerRecordDefers(readInstallerRecord(lockDirectory))) return "none";

  const parked = `${lockDirectory}.takeover.${process.pid}.${randomUUID()}`;
  try {
    renameSync(lockDirectory, parked);
  } catch (error) {
    return errorCode(error) === "ENOENT" ? "retry" : "none";
  }
  const parkedState = readInstallLock(parked);
  const sameInstance =
    parkedState.pid === expected.pid &&
    (expected.ino === undefined || parkedState.ino === expected.ino);
  if (!sameInstance) {
    const deadline = Date.now() + LOCK_RESTORE_TIMEOUT_MS;
    for (;;) {
      try {
        renameSync(parked, lockDirectory);
        return "none";
      } catch (error) {
        if (!isContention(error) || Date.now() >= deadline) {
          throw new Error(
            `install lock changed during stale takeover; displaced lock kept at ${parked}`
          );
        }
        sleepSync(10);
      }
    }
  }

  // Reserve the canonical path with OUR lock BEFORE the cleanup: the parked
  // copy is exclusively ours, and no other starter can take the path while we
  // stop the orphan. (Killing after freeing the path would let a third
  // installer start beside the orphan.)
  const staging = `${lockDirectory}.${process.pid}.${randomUUID()}.tmp`;
  try {
    mkdirSync(staging);
    writeFileSync(join(staging, "pid"), `${process.pid}\n`, "utf8");
    // Carry the installer record across: if this process dies during the stop
    // wait, the next starter must still find the orphan's pid in the lock.
    try {
      const record = readFileSync(
        join(parked, INSTALLER_PID_FILE),
        "utf8"
      );
      writeFileSync(join(staging, INSTALLER_PID_FILE), record, "utf8");
    } catch {}
    renameSync(staging, lockDirectory);
  } catch (error) {
    rmSync(staging, { recursive: true, force: true });
    // Lost the path to another starter: put the stale lock back if we can.
    try {
      renameSync(parked, lockDirectory);
    } catch {}
    return "none";
  }

  if (!stopOrphanedInstaller(parked)) {
    // Recent, uninspectable installer: give the path back and defer.
    rmSync(lockDirectory, { recursive: true, force: true });
    try {
      renameSync(parked, lockDirectory);
    } catch {}
    return "none";
  }
  rmSync(parked, { recursive: true, force: true });
  return "handoff";
}

function acquireInstallLock(
  lockDirectory: string,
  waitMs: number = LOCK_WAIT_MS
): () => void {
  mkdirSync(dirname(lockDirectory), { recursive: true });
  const deadline = Date.now() + waitMs;
  for (;;) {
    const staging = `${lockDirectory}.${process.pid}.${randomUUID()}.tmp`;
    let staged = false;
    try {
      mkdirSync(staging);
      staged = true;
      writeFileSync(join(staging, "pid"), `${process.pid}\n`, "utf8");
      try {
        renameSync(staging, lockDirectory);
        staged = false;
        return releaseInstallLock(lockDirectory);
      } catch (error) {
        if (!isContention(error)) throw error;
      }
    } finally {
      if (staged) rmSync(staging, { recursive: true, force: true });
    }

    const state = readInstallLock(lockDirectory);
    if (state.ino !== undefined && lockIsStale(state)) {
      const takeover = takeOverStaleLock(lockDirectory, state);
      if (takeover === "handoff") return releaseInstallLock(lockDirectory);
      if (takeover === "retry") continue;
    }
    if (Date.now() >= deadline) {
      // Only a stale lock we could not take over needs the installer detail:
      // a healthy holder is simply still installing.
      const installer = lockIsStale(state)
        ? readInstallerRecord(lockDirectory)
        : ({ kind: "none" } as InstallerRecord);
      const detail =
        installer.kind === "pending"
          ? "; a previous installer's pid was never registered - check for a running bun install and remove the lock when clear"
          : installer.kind === "pid" && probeInstaller(installer.pid) === "unknown"
            ? `; its installer pid ${installer.pid} could not be inspected`
            : "";
      throw new Error(
        `timed out waiting for another bun install (lock ${lockDirectory}${
          state.pid !== undefined ? ` held by pid ${state.pid}` : ""
        })${detail}`
      );
    }
    sleepSync(LOCK_POLL_MS);
  }
}

export async function ensureDependenciesInstalled(
  options: EnsureDependenciesOptions = {}
): Promise<void> {
  const keyPath = options.installKeyPath ?? installKeyPath;
  const lockDirectory = `${keyPath}.lock`;
  if (isInstallCurrent(keyPath, currentInstallKey())) return;

  const releaseLock = acquireInstallLock(lockDirectory, options.lockWaitMs);
  try {
    const installKey = currentInstallKey();
    if (isInstallCurrent(keyPath, installKey)) return;

    // Async spawn so the child's pid is recorded in the lock BEFORE it can
    // outlive us: a holder that dies mid-install leaves an orphan the next
    // taker must find (killOrphanedInstaller). The pid file lives in the lock
    // directory, so releasing the lock removes it too.
    // Register "pending" BEFORE the child exists: a holder that dies between
    // the spawn and the pid write then leaves a marker the next taker defers
    // on (bounded by the child's own timeout) instead of starting a second
    // install beside an untracked one. A failed write here has no child yet.
    writeFileSync(join(lockDirectory, INSTALLER_PID_FILE), "pending\n", "utf8");
    const child = Bun.spawn(
      [process.execPath, "install", "--frozen-lockfile"],
      {
        cwd: packageRoot,
        stdout: "pipe",
        stderr: "pipe",
        timeout: INSTALL_TIMEOUT_MS,
        killSignal: "SIGKILL",
      }
    );
    try {
      writeFileSync(
        join(lockDirectory, INSTALLER_PID_FILE),
        `${child.pid}\n`,
        "utf8"
      );
    } catch (error) {
      // Without a saved pid the next starter cannot find this child: stop it
      // and reap it before the finally releases the lock.
      try {
        child.kill("SIGKILL");
      } catch {}
      await child.exited;
      throw error;
    }
    const exitCode = await child.exited;
    const stdout = await new Response(child.stdout).text();
    const stderr = await new Response(child.stderr).text();
    // signalCode is set only when the child was killed (timeout cap or an
    // external signal — indistinguishable, so report the signal without
    // asserting the deadline elapsed).
    if (child.signalCode !== null && child.signalCode !== undefined) {
      process.stdout.write(stdout);
      process.stderr.write(stderr);
      throw new Error(
        `bun install --frozen-lockfile terminated by signal ${child.signalCode} (timeout cap ${INSTALL_TIMEOUT_MS}ms)`
      );
    }
    if (exitCode !== 0) {
      process.stdout.write(stdout);
      process.stderr.write(stderr);
      throw new Error(
        `bun install --frozen-lockfile exited with status ${exitCode}`
      );
    }
    if (!existsSync(commanderPackagePath)) {
      throw new Error(
        "bun install --frozen-lockfile completed without installing commander"
      );
    }

    writeInstallKey(keyPath, installKey);
  } finally {
    releaseLock();
  }

  const restarted = Bun.spawnSync([process.execPath, ...process.argv.slice(1)], {
    cwd: process.cwd(),
    env: process.env,
    stdin: "inherit",
    stdout: "inherit",
    stderr: "inherit",
  });
  process.exit(restarted.exitCode ?? 1);
}
