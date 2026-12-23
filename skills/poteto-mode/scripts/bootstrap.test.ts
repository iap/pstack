import { afterEach, beforeEach, describe, expect, spyOn, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ensureDependenciesInstalled, INSTALL_TIMEOUT_MS } from "./bootstrap.ts";

let tempDirectory = "";
let installKeyPath = "";
const originalSpawnSync = Bun.spawnSync;
const originalSpawn = Bun.spawn;

beforeEach(() => {
  tempDirectory = mkdtempSync(join(tmpdir(), "poteto-bootstrap-"));
  installKeyPath = join(tempDirectory, ".poteto-mode-tools-install-key");
});

function breakInstallKey(): void {
  writeFileSync(installKeyPath, "stale-key\n", "utf8");
}

function emptyStream(): ReadableStream<Uint8Array> {
  return new Blob([""]).stream();
}

function fakeInstaller(
  exitCode: number,
  options: {
    signalCode?: string | null;
    stdout?: string;
    stderr?: string;
    onWait?: () => void;
  } = {}
) {
  return {
    pid: 4242,
    signalCode: options.signalCode ?? null,
    exitCode,
    exited: Promise.resolve(exitCode).then((code) => {
      options.onWait?.();
      return code;
    }),
    stdout: new Blob([options.stdout ?? ""]).stream(),
    stderr: new Blob([options.stderr ?? ""]).stream(),
  };
}

function mockRestart() {
  // Fake only the restart (it invokes this executable); leave real helpers
  // such as the `ps` probe inside the orphan guard untouched.
  Bun.spawnSync = ((...args: Parameters<typeof Bun.spawnSync>) => {
    const command = args[0];
    if (Array.isArray(command) && command[0] === process.execPath) {
      return {
        exitCode: 7,
        signalCode: null,
        success: false,
        stdout: Buffer.alloc(0),
        stderr: Buffer.alloc(0),
      };
    }
    return originalSpawnSync(...args);
  }) as typeof Bun.spawnSync;
  return spyOn(process, "exit").mockImplementation((() => {
    throw new Error("process.exit called");
  }) as never);
}

afterEach(() => {
  Bun.spawnSync = originalSpawnSync;
  Bun.spawn = originalSpawn;
  if (tempDirectory) rmSync(tempDirectory, { recursive: true, force: true });
  tempDirectory = "";
  installKeyPath = "";
});

describe("ensureDependenciesInstalled spawn timeout", () => {
  test("install spawn carries timeout+SIGKILL and forwards output on kill", async () => {
    breakInstallKey();
    const calls: unknown[] = [];
    Bun.spawn = ((...args: unknown[]) => {
      calls.push(args);
      return fakeInstaller(0, {
        signalCode: "SIGKILL",
        stdout: "partial install output\n",
        stderr: "registry error\n",
      });
    }) as unknown as typeof Bun.spawn;
    const outSpy = spyOn(process.stdout, "write").mockImplementation((() => true) as never);
    const errSpy = spyOn(process.stderr, "write").mockImplementation((() => true) as never);

    await expect(
      ensureDependenciesInstalled({ installKeyPath })
    ).rejects.toThrow(
      new RegExp(
        `terminated by signal SIGKILL \\(timeout cap ${INSTALL_TIMEOUT_MS}ms\\)`
      )
    );
    // Captured child output is relayed before the throw, not swallowed.
    expect(outSpy).toHaveBeenCalledWith("partial install output\n");
    expect(errSpy).toHaveBeenCalledWith("registry error\n");
    outSpy.mockRestore();
    errSpy.mockRestore();
    expect(calls).toHaveLength(1);
    expect(calls[0]).toEqual([
      [process.execPath, "install", "--frozen-lockfile"],
      {
        cwd: import.meta.dir,
        stdout: "pipe",
        stderr: "pipe",
        timeout: INSTALL_TIMEOUT_MS,
        killSignal: "SIGKILL",
      },
    ]);
  });

  test("successful install restarts via spawnSync and exits with its code", async () => {
    breakInstallKey();
    Bun.spawn = (() => fakeInstaller(0)) as unknown as typeof Bun.spawn;
    const exitSpy = mockRestart();

    await expect(
      ensureDependenciesInstalled({ installKeyPath })
    ).rejects.toThrow("process.exit called");
    expect(exitSpy).toHaveBeenCalledWith(7);
    exitSpy.mockRestore();
  });

  test("records the installer pid while it runs and releases the lock after", async () => {
    breakInstallKey();
    const lockDirectory = `${installKeyPath}.lock`;
    let observed: string | undefined;
    Bun.spawn = (() =>
      fakeInstaller(0, {
        onWait: () => {
          observed = readFileSync(join(lockDirectory, "installer"), "utf8").trim();
        },
      })) as unknown as typeof Bun.spawn;
    const exitSpy = mockRestart();

    await expect(
      ensureDependenciesInstalled({ installKeyPath })
    ).rejects.toThrow("process.exit called");
    expect(observed).toBe("4242");
    expect(existsSync(lockDirectory)).toBe(false);
    exitSpy.mockRestore();
  });

  test("real SIGTERM-ignoring child does not outlive timeout+SIGKILL", async () => {
    if (process.platform === "win32") return; // POSIX signal semantics
    const dir = mkdtempSync(join(tmpdir(), "bootstrap-sigterm-"));
    const child = join(dir, "ignore-sigterm.ts");
    writeFileSync(
      child,
      'process.on("SIGTERM", () => {});\nsetTimeout(() => {}, 30000);\n'
    );
    const start = Date.now();
    // Same API and options as the install spawn: the timeout cap is only
    // proven on the path the installer actually uses.
    const proc = Bun.spawn([process.execPath, child], {
      stdout: "pipe",
      stderr: "pipe",
      timeout: 300,
      killSignal: "SIGKILL",
    });
    await proc.exited;
    expect(Date.now() - start).toBeLessThan(3000);
    expect(proc.signalCode).toBe("SIGKILL");
  });
});

describe("stale takeover and the orphaned installer", () => {
  async function deadPid(): Promise<number> {
    const exited = Bun.spawn([process.execPath, "-e", "process.exit(0)"]);
    await exited.exited;
    return exited.pid;
  }

  function alive(pid: number): boolean {
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  }

  async function runWithStaleLock(installerPid: number): Promise<void> {
    breakInstallKey();
    const lockDirectory = `${installKeyPath}.lock`;
    const holder = await deadPid();
    mkdirSync(lockDirectory, { recursive: true });
    writeFileSync(join(lockDirectory, "pid"), `${holder}\n`, "utf8");
    writeFileSync(join(lockDirectory, "installer"), `${installerPid}\n`, "utf8");
    Bun.spawn = (() => fakeInstaller(0)) as unknown as typeof Bun.spawn;
    const exitSpy = mockRestart();
    await expect(
      ensureDependenciesInstalled({ installKeyPath })
    ).rejects.toThrow("process.exit called");
    exitSpy.mockRestore();
  }

  test.skipIf(process.platform === "win32")(
    "kills a recorded orphan that still looks like the installer",
    async () => {
      // The orphaned child's argv still carries the install command.
      const orphan = Bun.spawn([
        process.execPath,
        "--eval",
        "setTimeout(() => {}, 30000)",
        "install",
        "--frozen-lockfile",
      ]);
      await runWithStaleLock(orphan.pid);
      await expect(
        Promise.race([
          orphan.exited,
          new Promise((_, reject) => setTimeout(() => reject(new Error("orphan survived")), 10_000)),
        ])
      ).resolves.toBeDefined();
    },
    20_000
  );

  test.skipIf(process.platform === "win32")(
    "a healthy holder times out with a plain message",
    async () => {
      breakInstallKey();
      const lockDirectory = `${installKeyPath}.lock`;
      const holder = Bun.spawn([
        process.execPath,
        "--eval",
        "setTimeout(() => {}, 30000)",
      ]);
      try {
        Bun.spawnSync(["mkdir", "-p", lockDirectory]);
        writeFileSync(join(lockDirectory, "pid"), `${holder.pid}\n`, "utf8");
        await expect(
          ensureDependenciesInstalled({ installKeyPath, lockWaitMs: 300 })
        ).rejects.toThrow(/timed out waiting for another bun install/);
        await expect(
          ensureDependenciesInstalled({ installKeyPath, lockWaitMs: 100 })
        ).rejects.not.toThrow(/could not be inspected|never registered/);
      } finally {
        holder.kill("SIGKILL");
        await holder.exited;
      }
    },
    20_000
  );

  test.skipIf(process.platform === "win32")(
    "a pending marker defers takeover until the lock wait expires",
    async () => {
      // Age is not proof of death (a dead holder removed Bun's timeout), so a
      // pending marker always defers, and the waiter times out with a message
      // an operator can act on. The lock and its record must survive.
      breakInstallKey();
      const lockDirectory = `${installKeyPath}.lock`;
      const holder = await deadPid();
      Bun.spawnSync(["mkdir", "-p", lockDirectory]);
      writeFileSync(join(lockDirectory, "pid"), `${holder}\n`, "utf8");
      const marker = join(lockDirectory, "installer");
      writeFileSync(marker, "pending\n", "utf8");
      const old = new Date(Date.now() - 10 * 60_000);
      utimesSync(marker, old, old);
      Bun.spawn = (() => fakeInstaller(0)) as unknown as typeof Bun.spawn;
      await expect(
        ensureDependenciesInstalled({ installKeyPath, lockWaitMs: 300 })
      ).rejects.toThrow(/timed out waiting for another bun install.*pid was never registered/);
      expect(readFileSync(marker, "utf8").trim()).toBe("pending");
    },
    20_000
  );

  test.skipIf(process.platform !== "win32")(
    "win32 recovers a stale lock whose recorded installer pid is dead",
    async () => {
      // Existence is provable on win32 even though identity is not: a dead
      // recorded pid is a confirmed mismatch, so takeover proceeds.
      const dead = await deadPid();
      await runWithStaleLock(dead);
    },
    20_000
  );

  test.skipIf(process.platform !== "win32")(
    "win32 defers instead of signalling an unidentifiable recorded pid",
    async () => {
      // tasklist shows only the image name, so the win32 probe is always
      // "unknown": takeover defers and the recorded (possibly recycled)
      // pid is never signalled.
      const stranger = Bun.spawn([
        process.execPath,
        "--eval",
        "setTimeout(() => {}, 30000)",
      ]);
      try {
        breakInstallKey();
        const lockDirectory = `${installKeyPath}.lock`;
        const holder = await deadPid();
        mkdirSync(lockDirectory, { recursive: true });
        writeFileSync(join(lockDirectory, "pid"), `${holder}\n`, "utf8");
        writeFileSync(
          join(lockDirectory, "installer"),
          `${stranger.pid}\n`,
          "utf8"
        );
        await expect(
          ensureDependenciesInstalled({ installKeyPath, lockWaitMs: 300 })
        ).rejects.toThrow(
          /timed out waiting for another bun install.*could not be inspected/
        );
        expect(alive(stranger.pid)).toBe(true);
      } finally {
        stranger.kill("SIGKILL");
        await stranger.exited;
      }
    },
    20_000
  );

  test.skipIf(process.platform === "win32")(
    "never kills a live process that does not look like the installer",
    async () => {
      const stranger = Bun.spawn([
        process.execPath,
        "--eval",
        "setTimeout(() => {}, 30000)",
      ]);
      try {
        await runWithStaleLock(stranger.pid);
        expect(alive(stranger.pid)).toBe(true);
      } finally {
        stranger.kill("SIGKILL");
        await stranger.exited;
      }
    },
    20_000
  );
});
