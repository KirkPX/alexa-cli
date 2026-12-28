import { mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "vitest/config";

// A throwaway home folder for this run. Removed when the run ends.
const scratch = join(tmpdir(), `alexa-cli-test-${process.pid}`);
mkdirSync(scratch, { recursive: true });
process.on("exit", () => rmSync(scratch, { recursive: true, force: true }));

export default defineConfig({
  test: {
    // Checks the settings below before each test file, and refuses real network calls.
    setupFiles: ["./tests/setup.ts"],
    // os.homedir() reads the process's real environment. A worker thread has only a
    // copy, so the throwaway home folder needs one process per worker.
    pool: "forks",
    // Tests that drive the built CLI start a Node process each, which is slow on
    // a loaded Windows runner.
    testTimeout: 30_000,
    env: {
      HOME: scratch,
      USERPROFILE: scratch,
      APPDATA: join(scratch, "AppData", "Roaming"),
      XDG_CONFIG_HOME: join(scratch, ".config"),
      ALEXA_CLI_CONFIG_FILE: join(scratch, "config.json"),
      ALEXA_READ_ONLY: "",
      ALEXA_ACCOUNT: "",
      ALEXA_API_KEY: "",
      ALEXA_EMAIL: "",
      ALEXA_PASSWORD: "",
      ALEXA_OTP: "",
      ALEXA_CLI_CREDENTIAL_STORE: "memory",
      ALEXA_CLI_CREDENTIALS_FILE: join(scratch, "credentials.json"),
      ALEXA_CLI_NO_BROWSER: "1",
    },
  },
});
