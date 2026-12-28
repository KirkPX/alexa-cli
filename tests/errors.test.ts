import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { ConfigError, TimeoutError, UsageError } from "../src/errors.js";

const SRC = path.resolve(import.meta.dirname ?? ".", "../src");

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry);
    return statSync(full).isDirectory() ? filesUnder(full) : [full];
  });
}

describe("TimeoutError", () => {
  it("reports the operation and time limit", () => {
    expect(new TimeoutError({ operation: "Alexa request", timeoutMs: 5000 }).message)
      .toBe("Alexa request timed out after 5000ms");
  });
});

describe("ConfigError", () => {
  it("stores hint", () => {
    const err = new ConfigError("missing config", "run login");
    expect(err.hint).toBe("run login");
  });
});

describe("UsageError", () => {
  it("carries a hint and is also a config error", () => {
    const error = new UsageError("Wrong page", "Open Alexa.");
    expect(error).toBeInstanceOf(ConfigError);
    expect(error.hint).toBe("Open Alexa.");
  });
});

describe("every throw is typed", () => {
  // All thrown errors come from errors.ts, so the top-level handler can format
  // them uniformly.
  it("no raw `throw new Error(` in src/", () => {
    const offenders = filesUnder(SRC)
      .filter((f) => f.endsWith(".ts"))
      // page.ts contains a browser-side script as a string, not Node code.
      .filter((f) => !f.endsWith(path.join("login", "page.ts")))
      .filter((f) => /throw new Error\s*\(/.test(readFileSync(f, "utf-8")))
      .map((f) => path.relative(SRC, f));

    expect(offenders).toEqual([]);
  });

  it("the top-level handler sets exitCode instead of calling process.exit", () => {
    const source = readFileSync(path.join(SRC, "index.ts"), "utf-8");
    const handler = source.slice(source.indexOf("program.parseAsync"));
    expect(handler).toContain("process.exitCode = 1");
    expect(handler).not.toContain("process.exit(");
  });
});
