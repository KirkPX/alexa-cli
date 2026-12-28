import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import { fakeSession } from "./session-fixture.js";

const distIndex = path.resolve(import.meta.dirname ?? ".", "../dist/index.js");

const dirs: string[] = [];
function tempDir(prefix = "alexa cfg "): string {
  const dir = mkdtempSync(path.join(tmpdir(), prefix));
  dirs.push(dir);
  return dir;
}

afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true });
});

type Run = { code: number | null; stdout: string; stderr: string };

/** Run the built CLI. stdin is closed unless `input` is given, so nothing can hang on it. */
function run(
  args: string[],
  opts: { env?: Record<string, string>; input?: string; nodeArgs?: string[] } = {}
): Promise<Run> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [...(opts.nodeArgs ?? []), distIndex, ...args], {
      env: { ...process.env, ...opts.env },
      stdio: [opts.input === undefined ? "ignore" : "pipe", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout!.on("data", (chunk) => (stdout += chunk));
    child.stderr!.on("data", (chunk) => (stderr += chunk));
    child.on("error", reject);
    child.on("close", (code) => resolve({ code, stdout, stderr }));
    if (opts.input !== undefined) child.stdin!.end(opts.input);
  });
}

describe("built binary smoke test", () => {
  it("--help exits 0 and prints usage", async () => {
    const { code, stdout } = await run(["--help"]);
    expect(code).toBe(0);
    expect(stdout).toContain("alexa");
    expect(stdout).toContain("--help");
    expect(stdout).toContain("--version");
    expect(stdout).toContain("login");
    expect(stdout).toContain("devices");
  });

  it("--version matches package.json", async () => {
    const { stdout } = await run(["--version"]);
    const pkg = JSON.parse(readFileSync(path.resolve(path.dirname(distIndex), "../package.json"), "utf-8"));
    expect(stdout.trim()).toBe(pkg.version);
  });

  // A piped run is machine-readable whether or not --json was passed.
  it("doctor --install exits 0 and emits parseable checks when piped", async () => {
    const { code, stdout } = await run(["doctor", "--install"]);
    expect(code).toBe(0);
    const parsed = JSON.parse(stdout);
    expect(parsed).toHaveProperty("ok");
    const names = parsed.checks.map((c: { name: string }) => c.name);
    expect(names).toContain("Node.js");
    expect(names).toContain("Platform");
    expect(names).toContain("alexa on PATH");
  });

  it("doctor --install keeps its verdict out of stdout", async () => {
    const { stdout, stderr } = await run(["doctor", "--install"]);
    expect(() => JSON.parse(stdout)).not.toThrow();
    expect(stderr).toMatch(/Installed\.|Almost there/);
  });

  it("the signed-in doctor path emits the hub contract and filters by MAC", async () => {
    const preload = path.join(tempDir(), "fake-alexa-bridge.mjs");
    writeFileSync(preload, `import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
childProcess.spawn = (program) => {
  if (program !== "uv") throw new Error("Unexpected child executable.");
  const output = new EventEmitter();
  output.stdout = new PassThrough();
  output.stdin = new PassThrough();
  output.stdin.on("data", (chunk) => {
    const request = JSON.parse(String(chunk));
    if (request.op !== "home-snapshot" || request.renewal !== "off") throw new Error("Unexpected Alexa operation.");
    output.stdout.write(JSON.stringify({ ok: true, data: {
      devices: [
        { id: "d1", name: "Desk", mac: "00:11:22:33:44:55", cloud: "offline", availability: "AVAILABLE", groups: ["Study"], endpoint: true },
        { id: "d2", name: "Light", mac: "", cloud: "unknown", availability: "AVAILABLE", groups: [], endpoint: true }
      ],
      groups: [{ id: "g", name: "Study", members: ["d1"] }]
    }}) + "\\n");
  });

  output.stdin.on("finish", () => {
    output.stdout.end();
    output.emit("close", 0);
  });
  output.kill = () => {};
  setImmediate(() => output.stdout.write('{"ready":true}\\n'));
  return output;
};
syncBuiltinESMExports();
`);
    const result = await run(["doctor", "--json", "--read-only", "--device", "00-11-22-33-44-55"], {
      nodeArgs: ["--import", pathToFileURL(preload).href],
      env: { ALEXA_API_KEY: fakeSession },
    });
    expect(result.code).toBe(1);
    expect(result.stderr).toBe("");
    expect(JSON.parse(result.stdout)).toMatchObject({
      cli: "alexa", checkedAt: expect.any(String), ok: false,
      devices: [{ name: "Desk", mac: "00:11:22:33:44:55", cloud: "offline", groups: ["Study"] }],
      findings: [{ id: "alexa.device-unreachable", target: "00:11:22:33:44:55", status: "fail" }],
    });
  });

  it("saves renewed credentials before the backend continues, even if the command later fails", async () => {
    const dir = tempDir();
    const credentials = path.join(dir, "credentials.json");
    const config = path.join(dir, "config.json");
    const preload = path.join(dir, "fake-renewal.mjs");
    const renewed = fakeSession.replace("test-refresh", "renewed-test-refresh");
    writeFileSync(credentials, JSON.stringify({ "apiKey:default": fakeSession }), { mode: 0o600 });
    writeFileSync(preload, `import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { readFileSync } from "node:fs";
childProcess.spawn = (program) => {
  if (program !== "uv") throw new Error("Unexpected child executable.");
  const output = new EventEmitter();
  output.stdout = new PassThrough();
  output.stdin = new PassThrough();
  const send = (data) => setImmediate(() => output.stdout.write(JSON.stringify(data) + "\\n"));
  output.stdin.on("data", (chunk) => {
    const message = JSON.parse(String(chunk));
    if (message === "saved") {
      const account = JSON.parse(readFileSync(process.env.ALEXA_CLI_CREDENTIALS_FILE, "utf8"));
      if (account["apiKey:default"] !== ${JSON.stringify(renewed)}) throw new Error("Session was not saved.");
      send({ ok: false, message: "Device request failed after renewing the session." });
    } else {
      if (message.op !== "whoami" || message.renewal !== "scheduled") throw new Error("Unexpected request.");
      send({ renewedSession: ${JSON.stringify(renewed)} });
    }
  });
  output.kill = () => {};
  send({ ready: true });
  return output;
};
syncBuiltinESMExports();
`);
    const result = await run(["whoami", "--json"], {
      nodeArgs: ["--import", pathToFileURL(preload).href],
      env: { ALEXA_API_KEY: "", ALEXA_READ_ONLY: "0", ALEXA_ACCOUNT: "default", ALEXA_CLI_CONFIG_FILE: config,
        ALEXA_CLI_CREDENTIALS_FILE: credentials, ALEXA_CLI_CREDENTIAL_STORE: "file" },
    });
    expect(result.code).toBe(1);
    expect(result.stdout).toBe("");
    expect(JSON.parse(result.stderr)).toMatchObject({ message: "Device request failed after renewing the session." });
    expect(result.stderr).not.toContain("renewed-test-refresh");
    expect(JSON.parse(readFileSync(credentials, "utf8"))).toEqual({ "apiKey:default": renewed });
  });

  it.each([
    ["discover"],
    ["forget", "00:11:22:33:44:55"],
    ["rename", "Old name", "New name"],
    ["on", "Desk"],
    ["off", "Desk"],
    ["group", "add", "Office", "Desk"],
    ["group", "remove", "Office", "Desk"],
    ["group", "create", "Office"],
    ["group", "rename", "Office", "Study"],
    ["group", "delete", "Office"],
    ["echo", "remove", "Office Echo"],
    ["echo", "rename", "Office Echo", "Temporary Name"],
    ["echo", "time-zone", "Office Echo", "America/Chicago"],
    ["echo", "set-wake-word", "Office Echo", "Echo"],
    ["echo", "pair", "Office Echo", "00:11:22:33:44:55"],
    ["echo", "disconnect", "Office Echo"],
    ["echo", "unpair", "Office Echo", "00:11:22:33:44:55"],
    ["echo", "set", "Office Echo", "brightness", "40"],
    ["echo", "set-equalizer", "Office Echo", "--bass", "0", "--mid", "0", "--treble", "0"],
    ["echo", "set-aux", "Office Echo", "aux0", "--direction", "INPUT"],
  ])("blocks a confirmed %s change when read-only, and reports a dry run", async (...args: string[]) => {
    const blocked = await run([...args, "--read-only", "--yes"]);
    expect(blocked.code).toBe(1);
    expect(JSON.parse(blocked.stderr).message).toContain("Read-only mode");
    const planned = await run([...args, "--dry-run"]);
    expect(planned.code).toBe(0);
    expect(JSON.parse(planned.stdout)).toMatchObject({ dryRun: true, changed: false });
  });

  it("refuses an unconfirmed routine run before connecting to Amazon", async () => {
    const { code, stdout, stderr } = await run(["run", "Morning"]);
    expect(code).toBe(1);
    expect(stdout).toBe("");
    expect(JSON.parse(stderr)).toMatchObject({ error: true, message: "Pass --yes to confirm the Alexa action." });
  });

  it("read-only refuses an otherwise confirmed action", async () => {
    const { code, stderr } = await run(["run", "Morning", "--yes", "--read-only"]);
    expect(code).toBe(1);
    expect(JSON.parse(stderr).message).toContain("Read-only mode");
  });

  it("allows logout even when read-only mode is on", async () => {
    const preload = path.join(tempDir(), "fake-logout.mjs");
    writeFileSync(preload, `import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
childProcess.spawn = () => {
  const output = new EventEmitter();
  output.stdout = new PassThrough();
  output.stdin = new PassThrough();
  output.stdin.on("finish", () => { output.stdout.end(); output.emit("close", 0); });
  output.kill = () => {};
  setImmediate(() => output.stdout.write('{"ready":true}\\n'));
  return output;
};
syncBuiltinESMExports();
`);
    const res = await run(["logout", "--read-only", "--json"], {
      nodeArgs: ["--import", pathToFileURL(preload).href],
    });
    expect(res.code).toBe(0);
    expect(JSON.parse(res.stdout)).toMatchObject({ cleared: false, account: "default" });
  });

  it.each([
    ["events", "--seconds", "abc"],
    ["echo", "queue", "Kitchen", "--limit", "abc"],
    ["history", "--days", "abc"],
    ["history", "--limit", "0"],
  ])("rejects invalid number option on %s %s %s before running the backend", async (...args: string[]) => {
    const res = await run([...args, "--json"]);
    expect(res.code).toBe(1);
    expect(res.stdout).toBe("");
    expect(JSON.parse(res.stderr)).toMatchObject({
      error: true,
      message: expect.stringMatching(/option .* invalid|Expected /i),
    });
  });
});

describe("settings file", () => {
  it("config path honors the override", async () => {
    const file = path.join(tempDir(), "config.json");
    const { stdout } = await run(["config", "path"], {
      env: { ALEXA_CLI_CONFIG_FILE: file },
    });
    expect(JSON.parse(stdout)).toEqual({ path: file });
  });

  it("config show reports a broken settings file and doctor survives it", async () => {
    const file = path.join(tempDir(), "config.json");
    writeFileSync(file, JSON.stringify({ readonly: true }));
    const env = { ALEXA_CLI_CONFIG_FILE: file };

    const failed = await run(["config", "show"], { env });
    expect(failed.code).toBe(1);
    expect(failed.stderr).toContain("Invalid settings");

    const doctor = await run(["doctor", "--install"], { env });
    expect(doctor.code).toBe(0);
    const check = JSON.parse(doctor.stdout).checks.find((c: { name: string }) => c.name === "Config file");
    expect(check.ok).toBe(false);
    expect(check.fix.join(" ")).toContain("Invalid settings");
  });

  it("reads a settings file at a path with spaces and non-English characters", async () => {
    const dir = path.join(tempDir("alexa tést 日本語 "), "Configuración de prueba");
    mkdirSync(dir);
    const file = path.join(dir, "ajustes 設定.json");
    writeFileSync(file, JSON.stringify({ timeoutMs: 1234 }), "utf-8");

    const { code, stdout } = await run(["config", "show"], {
      env: { ALEXA_CLI_CONFIG_FILE: file },
    });
    expect(code).toBe(0);
    expect(JSON.parse(stdout)).toEqual({
      path: file,
      settings: { timeoutMs: 1234 },
    });
  });
});

describe("closed pipes", () => {
  // console.log swallows a write error by itself, so an ordinary command proves
  // nothing about the listener in src/index.ts. This file loads before the CLI and
  // acts once the command is done, so it reaches the listener the way a direct
  // stream write would (commander, a large result, a progress line).
  function preload(body: string): string {
    const file = path.join(tempDir(), "after-command.mjs");
    writeFileSync(file, `let done = false;
process.on("beforeExit", () => {
  if (done) return;
  done = true;
  ${body}
});
`);
    return pathToFileURL(file).href;
  }

  /** Start the CLI with a reader that closes stdout before the CLI writes anything. */
  function runWithClosedStdout(args: string[], nodeArgs: string[] = []): Promise<Run> {
    return new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [...nodeArgs, distIndex, ...args], {
        stdio: ["ignore", "pipe", "pipe"],
      });
      child.stdout.destroy();
      let stderr = "";
      child.stderr.on("data", (chunk) => (stderr += chunk));
      child.on("error", reject);
      child.on("close", (code) => resolve({ code, stdout: "", stderr }));
    });
  }

  it.each([[["--help"]], [["config", "path"]]])(
    "%j exits 0 with no stack trace when the reader closes early",
    async (args) => {
      const { code, stderr } = await runWithClosedStdout(args);
      expect(stderr).toBe("");
      expect(code).toBe(0);
    }
  );

  it("exits 0 when a direct stream write hits the closed pipe", async () => {
    const hook = preload(`process.stdout.write("more output\\n");`);
    const { code, stderr } = await runWithClosedStdout(["config", "show"], ["--import", hook]);
    expect(stderr).toBe("");
    expect(code).toBe(0);
  });

  it.each(["stdout", "stderr"])("exits 0 on an EPIPE from %s", async (stream) => {
    const hook = preload(
      `process.${stream}.emit("error", Object.assign(new Error("write EPIPE"), { code: "EPIPE" }));`
    );
    const { code } = await run(["config", "path"], { nodeArgs: ["--import", hook] });
    expect(code).toBe(0);
  });

  it("does not hide any other stream error", async () => {
    const hook = preload(
      `process.stdout.emit("error", Object.assign(new Error("disk trouble"), { code: "EIO" }));`
    );
    const { code, stderr } = await run(["config", "path"], { nodeArgs: ["--import", hook] });
    expect(code).not.toBe(0);
    expect(stderr).toContain("disk trouble");
  });
});

describe("bare command", () => {
  it("shows help without connecting to Amazon", async () => {
    const { code, stdout } = await run([]);
    expect(code).toBe(0);
    expect(stdout).toContain("Usage: alexa");
  });
});
