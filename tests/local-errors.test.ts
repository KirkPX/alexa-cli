import { execFile } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import { afterEach, describe, expect, it } from "vitest";
import { setSetting } from "../src/settings.js";

const exec = promisify(execFile);
const dist = resolve(import.meta.dirname ?? ".", "../dist/index.js");
const scratch = () => mkdtempSync(join(tmpdir(), "alexa erreurs é "));
const savedConfig = process.env.ALEXA_CLI_CONFIG_FILE;

afterEach(() => {
  process.env.ALEXA_CLI_CONFIG_FILE = savedConfig;
});

describe("settings file errors read in plain words", () => {
  it("names the reason when the settings path is a folder", () => {
    const folder = join(scratch(), "config.json");
    mkdirSync(folder);
    process.env.ALEXA_CLI_CONFIG_FILE = folder;
    expect(() => setSetting("readOnly", "true")).toThrow("Cannot read the settings file: it is a folder, not a file.");
  });

  it("names the reason when part of the settings path is a file", () => {
    const blocker = join(scratch(), "not a folder");
    writeFileSync(blocker, "");
    process.env.ALEXA_CLI_CONFIG_FILE = join(blocker, "config.json");
    expect(() => setSetting("readOnly", "true")).toThrow("settings file: part of the path is a file, not a folder.");
  });
});

describe("commander errors follow --json", () => {
  it("prints one JSON object for an unknown command", async () => {
    const failed = await exec(process.execPath, [dist, "no-such-command", "--json"]).catch(
      (e: { stderr: string; code: number }) => e
    );
    const { stderr, code } = failed as { stderr: string; code: number };
    expect(code).toBe(1);
    expect(JSON.parse(stderr)).toMatchObject({ error: true, message: expect.any(String) });
  });
});
