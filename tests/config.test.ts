import { afterEach, describe, expect, it, vi } from "vitest";
import { resolveConfig } from "../src/config.js";

afterEach(() => vi.unstubAllEnvs());

describe("config precedence", () => {
  it("uses flags, then environment, then the stored account", () => {
    expect(resolveConfig({}, { account: "settings" }).account).toBe("settings");
    vi.stubEnv("ALEXA_ACCOUNT", "environment");
    expect(resolveConfig({}, { account: "settings" }).account).toBe("environment");
    expect(resolveConfig({ account: "flag" }, { account: "settings" }).account).toBe("flag");
  });

  it("resolves a temporary session override, timeout and browser setting", () => {
    vi.stubEnv("ALEXA_API_KEY", "test-session");
    expect(resolveConfig({ apiKey: "argument" }, { timeoutMs: 9000 })).toMatchObject({
      apiKey: "argument", timeoutMs: 9000, noBrowser: true,
    });
    expect(resolveConfig({}, {}).apiKey).toBe("test-session");
  });

  it("rejects invalid account names", () => {
    expect(() => resolveConfig({ account: "../another" }, {})).toThrow(/Account names/);
  });
});
