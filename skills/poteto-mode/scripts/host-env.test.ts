import { afterEach, describe, expect, it } from "bun:test";
import { hostEnv } from "./host-env.ts";

const touched = [
  "GIT_DIR",
  "GIT_CONFIG_COUNT",
  "GIT_CONFIG_KEY_0",
  "GIT_CONFIG_VALUE_0",
  "GIT_CONFIG_PARAMETERS",
] as const;
const saved = new Map(touched.map((key) => [key, process.env[key]]));

afterEach(() => {
  for (const [key, value] of saved) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

describe("hostEnv", () => {
  it("scrubs repo overrides and command-scoped Git config", () => {
    process.env.GIT_DIR = "/tmp/other-repo";
    process.env.GIT_CONFIG_COUNT = "1";
    process.env.GIT_CONFIG_KEY_0 = "url.https://example/selected.insteadOf";
    process.env.GIT_CONFIG_VALUE_0 = "https://example/other";
    process.env.GIT_CONFIG_PARAMETERS = "'url.x.insteadOf'='https://example/other'";

    const env = hostEnv();

    expect(env.GIT_DIR).toBeUndefined();
    expect(env.GIT_CONFIG_COUNT).toBeUndefined();
    expect(env.GIT_CONFIG_KEY_0).toBeUndefined();
    expect(env.GIT_CONFIG_VALUE_0).toBeUndefined();
    expect(env.GIT_CONFIG_PARAMETERS).toBeUndefined();
  });

  it("keeps explicit overrides and unrelated config", () => {
    process.env.GIT_CONFIG_COUNT = "1";
    const env = hostEnv({ GIT_DIR: "/tmp/explicit" });
    expect(env.GIT_DIR).toBe("/tmp/explicit");
    expect(env.GIT_CONFIG_COUNT).toBeUndefined();
    expect(env.HOME).toBe(process.env.HOME);
  });
});
