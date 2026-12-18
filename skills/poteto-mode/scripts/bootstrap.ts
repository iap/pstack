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

function takeOverStaleLock(
  lockDirectory: string,
  expected: InstallLockState
): boolean {
  // Re-verify before parking: two starters can both judge the same dead lock
  // stale, and the loser must not rename the winner's fresh lock away (a
  // third starter could then acquire the free path and run bun install
  // alongside the winner; the restore loop cannot undo that overlap).
  const current = readInstallLock(lockDirectory);
  if (
    current.pid !== expected.pid ||
    (expected.ino !== undefined && current.ino !== expected.ino)
  ) {
    return false;
  }
  const parked = `${lockDirectory}.takeover.${process.pid}.${randomUUID()}`;
  try {
    renameSync(lockDirectory, parked);
  } catch (error) {
    return errorCode(error) === "ENOENT";
  }
  const parkedState = readInstallLock(parked);
  const sameInstance =
    parkedState.pid === expected.pid &&
    (expected.ino === undefined || parkedState.ino === expected.ino);
  if (sameInstance) {
    rmSync(parked, { recursive: true, force: true });
    return true;
  }
  const deadline = Date.now() + LOCK_RESTORE_TIMEOUT_MS;
  for (;;) {
    try {
      renameSync(parked, lockDirectory);
      return false;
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

function acquireInstallLock(lockDirectory: string): () => void {
  mkdirSync(dirname(lockDirectory), { recursive: true });
  const deadline = Date.now() + LOCK_WAIT_MS;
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
    if (
      state.ino !== undefined &&
      lockIsStale(state) &&
      takeOverStaleLock(lockDirectory, state)
    ) {
      continue;
    }
    if (Date.now() >= deadline) {
      throw new Error(
        `timed out waiting for another bun install (lock ${lockDirectory}${
          state.pid !== undefined ? ` held by pid ${state.pid}` : ""
        })`
      );
    }
    sleepSync(LOCK_POLL_MS);
  }
}

export function ensureDependenciesInstalled(
  options: EnsureDependenciesOptions = {}
): void {
  const keyPath = options.installKeyPath ?? installKeyPath;
  const lockDirectory = `${keyPath}.lock`;
  if (isInstallCurrent(keyPath, currentInstallKey())) return;

  const releaseLock = acquireInstallLock(lockDirectory);
  try {
    const installKey = currentInstallKey();
    if (isInstallCurrent(keyPath, installKey)) return;

    const result = Bun.spawnSync(
      [process.execPath, "install", "--frozen-lockfile"],
      { cwd: packageRoot, timeout: INSTALL_TIMEOUT_MS, killSignal: "SIGKILL" }
    );
    // Bun spawnSync omits signalCode on success; exitCode is null only when
    // the child was killed (timeout cap or external signal — indistinguishable,
    // so report the signal without asserting the deadline elapsed).
    if (result.exitCode === null) {
      process.stdout.write(result.stdout);
      process.stderr.write(result.stderr);
      throw new Error(
        `bun install --frozen-lockfile terminated by signal ${result.signalCode ?? "unknown"} (timeout cap ${INSTALL_TIMEOUT_MS}ms)`
      );
    }
    if (result.exitCode !== 0) {
      process.stdout.write(result.stdout);
      process.stderr.write(result.stderr);
      throw new Error(
        `bun install --frozen-lockfile exited with status ${result.exitCode}`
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
