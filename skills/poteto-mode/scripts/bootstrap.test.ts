import { afterEach, describe, expect, spyOn, test } from "bun:test";
import { existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { ensureDependenciesInstalled, INSTALL_TIMEOUT_MS } from "./bootstrap.ts";

const installKeyPath = join(
  import.meta.dir,
  "node_modules",
  ".poteto-mode-tools-install-key"
);
const originalSpawnSync = Bun.spawnSync;
let savedKey: string | null = null;

function breakInstallKey(): void {
  savedKey = existsSync(installKeyPath)
    ? readFileSync(installKeyPath, "utf8")
    : null;
  writeFileSync(installKeyPath, "stale-key\n", "utf8");
}

afterEach(() => {
  Bun.spawnSync = originalSpawnSync;
  // Restore original key state exactly: rewrite when it existed, remove
  // when the test created it (mocked success must not mark install current).
  if (savedKey !== null) writeFileSync(installKeyPath, savedKey, "utf8");
  else rmSync(installKeyPath, { force: true });
  savedKey = null;
});

describe("ensureDependenciesInstalled spawn timeout", () => {
  test("install spawn carries timeout+SIGKILL and forwards output on kill", () => {
    breakInstallKey();
    const calls: unknown[] = [];
    Bun.spawnSync = ((...args: unknown[]) => {
      calls.push(args);
      return {
        exitCode: null,
        signalCode: "SIGKILL",
        success: false,
        stdout: Buffer.from("partial install output\n"),
        stderr: Buffer.from("registry error\n"),
      };
    }) as typeof Bun.spawnSync;
    const outSpy = spyOn(process.stdout, "write").mockImplementation((() => true) as never);
    const errSpy = spyOn(process.stderr, "write").mockImplementation((() => true) as never);

    expect(() => ensureDependenciesInstalled()).toThrow(
      new RegExp(
        `terminated by signal SIGKILL \\(timeout cap ${INSTALL_TIMEOUT_MS}ms\\)`
      )
    );
    // Captured child output is relayed before the throw, not swallowed.
    expect(outSpy).toHaveBeenCalledWith(Buffer.from("partial install output\n"));
    expect(errSpy).toHaveBeenCalledWith(Buffer.from("registry error\n"));
    outSpy.mockRestore();
    errSpy.mockRestore();
    expect(calls).toHaveLength(1);
    expect(calls[0]).toEqual([
      [process.execPath, "install", "--frozen-lockfile"],
      {
        cwd: import.meta.dir,
        timeout: INSTALL_TIMEOUT_MS,
        killSignal: "SIGKILL",
      },
    ]);
  });

  test("successful install restarts via spawnSync and exits with its code", () => {
    breakInstallKey();
    const calls: unknown[][] = [];
    Bun.spawnSync = ((...args: unknown[]) => {
      calls.push(args);
      const isInstall = Array.isArray(args[0]) && args[0].includes("install");
      return {
        exitCode: isInstall ? 0 : 7,
        signalCode: null,
        success: true,
        stdout: Buffer.alloc(0),
        stderr: Buffer.alloc(0),
      };
    }) as typeof Bun.spawnSync;
    const exitSpy = spyOn(process, "exit").mockImplementation((() => {
      throw new Error("process.exit called");
    }) as never);

    expect(() => ensureDependenciesInstalled()).toThrow("process.exit called");
    expect(exitSpy).toHaveBeenCalledWith(7);
    expect(calls).toHaveLength(2);
    expect(calls[0][1]).toMatchObject({ timeout: INSTALL_TIMEOUT_MS });
    exitSpy.mockRestore();
  });

  test("real SIGTERM-ignoring child does not outlive timeout+SIGKILL", async () => {
    if (process.platform === "win32") return; // POSIX signal semantics
    const { mkdtempSync, writeFileSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const dir = mkdtempSync(join(tmpdir(), "bootstrap-sigterm-"));
    const child = join(dir, "ignore-sigterm.ts");
    writeFileSync(
      child,
      'process.on("SIGTERM", () => {});\nsetTimeout(() => {}, 30000);\n'
    );
    const start = Date.now();
    const result = Bun.spawnSync([process.execPath, child], {
      timeout: 300,
      killSignal: "SIGKILL",
    });
    expect(Date.now() - start).toBeLessThan(3000);
    expect(result.exitCode).toBeNull();
    expect(result.signalCode).toBe("SIGKILL");
  });
});
