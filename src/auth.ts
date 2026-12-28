import { randomUUID } from "node:crypto";
import { configDir } from "./paths.js";
import { ConfigError, LoginError, fileErrorReason } from "./errors.js";
import { createRequire } from "node:module";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";

const SERVICE = "alexa-cli";
const require = createRequire(import.meta.url);

export type StoreKind = "keyring" | "file" | "memory";

export interface CredentialStore {
  readonly kind: StoreKind;
  readonly persistent: boolean;
  getApiKey(account: string): string | null;
  /** Returns where the key went, which can differ from `kind` for the chained store. */
  setApiKey(account: string, apiKey: string): StoreKind | void;
  deleteApiKey(account: string): void;
  location?(account: string): StoreKind;
}

/** The part of a store the chained store needs. Tests pass a fake keychain here. */
export type KeyStore = Pick<CredentialStore, "getApiKey" | "setApiKey" | "deleteApiKey">;

function accountKey(account: string): string {
  return `apiKey:${account}`;
}

class KeyringCredentialStore implements KeyStore {
  private Entry: typeof import("@napi-rs/keyring").Entry;

  constructor() {
    this.Entry = require("@napi-rs/keyring").Entry;
  }

  private entry(account: string) {
    return new this.Entry(SERVICE, accountKey(account));
  }

  getApiKey(account: string): string | null {
    return this.entry(account).getPassword();
  }

  setApiKey(account: string, apiKey: string): void {
    this.entry(account).setPassword(apiKey);
  }

  deleteApiKey(account: string): void {
    this.entry(account).deletePassword();
  }
}

export function credentialsFilePath(): string {
  return (
    process.env.ALEXA_CLI_CREDENTIALS_FILE ||
    join(configDir(), "credentials.json")
  );
}

/**
 * A private file for the key, readable only by its owner.
 *
 * The keychain is closed to SSH sessions on macOS: reads come back empty and
 * writes fail with "User interaction is not allowed". Linux servers often have
 * no keychain service at all. Without this file, those sessions could not sign in.
 *
 * On Windows the mode bits below have no effect. There the file relies on the
 * permissions of the user's profile folder, and Credential Manager is normally
 * available, so the file is rarely used.
 */
export class FileCredentialStore implements CredentialStore {
  readonly kind = "file" as const;
  readonly persistent = true;

  get path(): string {
    return credentialsFilePath();
  }

  exists(): boolean {
    return existsSync(this.path);
  }

  /**
   * A read for a lookup treats a damaged file as empty. A read before a write
   * is strict: writing over a damaged file would drop the keys for other accounts.
   */
  private read(strict = false): Record<string, string> {
    if (!this.exists()) return {};
    try {
      const data = JSON.parse(readFileSync(this.path, "utf-8"));
      if (data && typeof data === "object" && !Array.isArray(data)) return data;
    } catch (error) {
      if (strict && !(error instanceof SyntaxError)) {
        throw new ConfigError(`Cannot read the credentials file: ${fileErrorReason(error)}.`, `Credentials file: ${this.path}`);
      }
    }
    if (!strict) return {};
    throw new ConfigError(
      "The credentials file is damaged, so the CLI will not write over the keys in it.",
      `Move or delete ${this.path}, then run \`alexa login\`.`
    );
  }

  private write(data: Record<string, string>): void {
    const dir = dirname(this.path);
    const tmp = `${this.path}.${randomUUID()}.tmp`;
    try {
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      // Saving settings can create this CLI's folder first, with the default mode.
      // Tighten that folder only. A folder someone named through the environment
      // variable is theirs, and may hold other files.
      if (dir === configDir()) chmodSync(dir, 0o700);
      writeFileSync(tmp, JSON.stringify(data, null, 2) + "\n", { mode: 0o600, flag: "wx" });
      chmodSync(tmp, 0o600);
      renameSync(tmp, this.path);
    } catch (error) {
      rmSync(tmp, { force: true });
      throw new ConfigError(
        `Cannot save the credentials file: ${fileErrorReason(error)}.`,
        `Credentials file: ${this.path}. Check you can write to that folder, or set ALEXA_API_KEY instead.`
      );
    }
  }

  getApiKey(account: string): string | null {
    const val = this.read(true)[accountKey(account)];
    return typeof val === "string" && val.length > 0 ? val : null;
  }

  setApiKey(account: string, apiKey: string): "file" {
    this.write({ ...this.read(true), [accountKey(account)]: apiKey });
    return "file";
  }

  deleteApiKey(account: string): void {
    const data = this.read(true);
    delete data[accountKey(account)];
    if (Object.keys(data).length === 0) rmSync(this.path, { force: true });
    else this.write(data);
  }
}

/**
 * The keychain first, the private file when the keychain cannot be used.
 *
 * A write goes to the keychain and is read back, because a blocked keychain
 * can accept a write silently and then return nothing. When that fails, the
 * key goes to the file. A successful keychain save removes the fallback copy
 * for the same account.
 */
export class KeyringWithFileFallback implements CredentialStore {
  readonly kind = "keyring" as const;
  readonly persistent = true;

  constructor(
    private readonly keyring: KeyStore,
    private readonly file: FileCredentialStore
  ) {}

  getApiKey(account: string): string | null {
    const fallback = this.file.getApiKey(account);
    if (fallback) {
      // The file can hold a newer session saved while the keychain was closed.
      validateSession(fallback);
      if (this.saveToKeyring(account, fallback)) this.file.deleteApiKey(account);
      return fallback;
    }
    try {
      return this.keyring.getApiKey(account);
    } catch {
      return null;
    }
  }

  location(account: string): StoreKind {
    return this.file.getApiKey(account) ? "file" : "keyring";
  }

  private saveToKeyring(account: string, apiKey: string): boolean {
    try {
      this.keyring.setApiKey(account, apiKey);
      return this.keyring.getApiKey(account) === apiKey;
    } catch {
      return false;
    }
  }

  setApiKey(account: string, apiKey: string): "keyring" | "file" {
    if (!this.saveToKeyring(account, apiKey)) return this.file.setApiKey(account, apiKey);
    if (this.file.exists()) this.file.deleteApiKey(account);
    return "keyring";
  }

  deleteApiKey(account: string): void {
    try {
      if (this.keyring.getApiKey(account)) this.keyring.deleteApiKey(account);
    } catch {
      throw new ConfigError("Cannot remove the Alexa session from the keychain.",
        "Unlock the keychain, then run `alexa logout` again.");
    }
    this.file.deleteApiKey(account);
  }
}

class MemoryCredentialStore implements CredentialStore {
  readonly kind = "memory" as const;
  readonly persistent = false;
  private store = new Map<string, string>();

  getApiKey(account: string): string | null {
    return this.store.get(accountKey(account)) ?? null;
  }

  setApiKey(account: string, apiKey: string): void {
    this.store.set(accountKey(account), apiKey);
  }

  deleteApiKey(account: string): void {
    this.store.delete(accountKey(account));
  }
}

let cachedStore: CredentialStore | null = null;

export function getCredentialStore(): CredentialStore {
  if (cachedStore) return cachedStore;

  if (process.env.ALEXA_CLI_CREDENTIAL_STORE === "memory") {
    cachedStore = new MemoryCredentialStore();
    return cachedStore;
  }

  if (process.env.ALEXA_CLI_CREDENTIAL_STORE === "file") {
    cachedStore = new FileCredentialStore();
    return cachedStore;
  }

  try {
    require.resolve("@napi-rs/keyring");
    const keyring = new KeyringCredentialStore();
    keyring.getApiKey("__cli_probe__"); // a real keychain read, to confirm it works
    cachedStore = new KeyringWithFileFallback(keyring, new FileCredentialStore());
  } catch {
    cachedStore = new FileCredentialStore();
  }

  return cachedStore;
}

export function getCredentialStoreInfo(): { kind: StoreKind; persistent: boolean } {
  const store = getCredentialStore();
  return { kind: store.kind, persistent: store.persistent };
}

/** A plain name for where a key went, for messages to the user. */
export function storeLabel(kind: StoreKind): string {
  if (kind === "file") return `private credentials file (${credentialsFilePath()})`;
  if (kind !== "keyring") return "session (not saved)";
  if (process.platform === "darwin") return "macOS Keychain";
  if (process.platform === "win32") return "Windows Credential Manager";
  return "OS keyring";
}

/** Test seam: drop the cached store so a test can resolve it again. */
export function resetCredentialStore(): void {
  cachedStore = null;
}


export function validateSession(value: string): Record<string, unknown> {
  try {
    const session = JSON.parse(value);
    if (session && typeof session === "object" && !Array.isArray(session) &&
        typeof session.device_info?.device_serial_number === "string" &&
        typeof session.refresh_token === "string" && session.refresh_token &&
        session.website_cookies && typeof session.website_cookies === "object" &&
        !Array.isArray(session.website_cookies) &&
        typeof session.store_authentication_cookie?.cookie === "string" &&
        typeof session.site === "string" && /^https:\/\/www\.amazon\.(?:com(?:\.[a-z]{2})?|co\.[a-z]{2}|[a-z]{2})$/.test(session.site)) {
      return session as Record<string, unknown>;
    }
  } catch {
    // A parser error may quote part of the credential. Keep it private.
  }
  throw new LoginError("The Amazon session is not valid.");
}

export function getSavedSession(
  account: string,
  store: CredentialStore = getCredentialStore(),
  legacyPath: string = join(configDir(), "session.json"),
): string | null {
  const existing = store.getApiKey(account);
  if (account !== "default" || !store.persistent || !existsSync(legacyPath)) return existing;
  if (!existing) {
    const legacy = readFileSync(legacyPath, "utf8");
    validateSession(legacy);
    store.setApiKey(account, legacy);
    if (store.getApiKey(account) !== legacy) {
      throw new LoginError("The saved Alexa session could not be read back after migration.");
    }
    rmSync(legacyPath);
    return legacy;
  }
  // A crash may leave the old file after the new credential was safely written.
  validateSession(existing);
  rmSync(legacyPath);
  return existing;
}
