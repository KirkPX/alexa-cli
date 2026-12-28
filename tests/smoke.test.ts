// Unit smoke tests for rules that cut across commands. Extend with per-command tests.
// The built CLI is tested in built-binary.test.ts.

import { describe, it, expect } from "vitest";
import { safeErrorMessage } from "../src/errors.js";
import { resolveFormat } from "../src/cli/output.js";

describe("redact", () => {
  it("strips URL credentials", () => {
    expect(safeErrorMessage("failed https://user:pass@api.example.com/x")).toBe(
      "failed https://****@api.example.com/x"
    );
  });
});

describe("resolveFormat", () => {
  it("returns json when --json is passed", () => {
    expect(resolveFormat({ json: true })).toBe("json");
  });
});

