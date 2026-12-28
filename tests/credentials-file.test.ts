import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FileCredentialStore, getSavedSession, KeyringWithFileFallback, type KeyStore } from "../src/auth.js";
import { setSetting } from "../src/settings.js";
import { fakeSession } from "./session-fixture.js";

let folder: string;
let path: string;

beforeEach(() => {
  folder = mkdtempSync(join(tmpdir(), "alexa credentials é "));
  path = join(folder, "credentials.json");
  vi.stubEnv("ALEXA_CLI_CREDENTIALS_FILE", path);
  vi.stubEnv("ALEXA_CLI_CONFIG_FILE", join(folder, "config.json"));
});
afterEach(() => { vi.unstubAllEnvs(); rmSync(folder, { recursive: true, force: true }); });

function keyring(): KeyStore {
  const keys = new Map<string, string>();
  return {
    setApiKey(account, value) { keys.set(account, value); },
    getApiKey(account) { return keys.get(account) ?? null; },
    deleteApiKey(account) { keys.delete(account); },
  };
}

describe("credential files", () => {
  it("stores distinct accounts in the fallback and protects files", () => {
    const store = new FileCredentialStore();
    store.setApiKey("first", fakeSession);
    store.setApiKey("second", "other");
    store.deleteApiKey("second");
    expect(JSON.parse(readFileSync(path, "utf8"))).toEqual({ "apiKey:first": fakeSession });
    setSetting("account", "first");
    if (process.platform !== "win32") {
      expect(statSync(path).mode & 0o777).toBe(0o600);
      expect(statSync(join(folder, "config.json")).mode & 0o777).toBe(0o600);
    }
  });

  it("restores a legacy session to the keychain and removes the plaintext copy", () => {
    const legacy = join(folder, "session.json");
    writeFileSync(legacy, fakeSession);
    const keys = keyring();
    const store = new KeyringWithFileFallback(keys, new FileCredentialStore());
    expect(getSavedSession("other", store, legacy)).toBeNull();
    expect(existsSync(legacy)).toBe(true);
    expect(getSavedSession("default", store, legacy)).toBe(fakeSession);
    expect(keys.getApiKey("default")).toBe(fakeSession);
    expect(existsSync(legacy)).toBe(false);
    expect(existsSync(path)).toBe(false);
  });

  it("uses the fallback when a keychain write cannot be read back", () => {
    const keys = { ...keyring(), setApiKey: vi.fn() };
    const file = new FileCredentialStore();
    const store = new KeyringWithFileFallback(keys, file);
    const legacy = join(folder, "session.json");
    writeFileSync(legacy, fakeSession);
    expect(getSavedSession("default", store, legacy)).toBe(fakeSession);
    expect(file.getApiKey("default")).toBe(fakeSession);
    expect(store.location("default")).toBe("file");
    expect(existsSync(legacy)).toBe(false);
  });

  it("restores the newer fallback session when the keychain reopens", () => {
    const keys = keyring();
    const file = new FileCredentialStore();
    const store = new KeyringWithFileFallback(keys, file);
    keys.setApiKey("default", fakeSession.replace("test-refresh", "older-refresh"));
    file.setApiKey("default", fakeSession);
    expect(store.getApiKey("default")).toBe(fakeSession);
    expect(keys.getApiKey("default")).toBe(fakeSession);
    expect(existsSync(path)).toBe(false);
  });

  it("keeps the original session if the replacement cannot be read back", () => {
    const legacy = join(folder, "session.json");
    writeFileSync(legacy, fakeSession);
    const broken = { ...keyring(), kind: "keyring" as const, persistent: true, setApiKey: vi.fn() };
    expect(() => getSavedSession("default", broken, legacy)).toThrow(/could not be read back/);
    expect(readFileSync(legacy, "utf8")).toBe(fakeSession);
  });
});
