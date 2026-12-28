import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { getCredentialStore, getSavedSession, validateSession } from "./auth.js";
import { isReadOnly, type GuardOptions } from "./cli/guardrails.js";
import { resolveConfig, type AccountOptions } from "./config.js";
import { ApiError, ConfigError, LoginError, TimeoutError } from "./errors.js";

export type Argument = string | number | boolean;
export type RetryNotice = { status: number; delayMs: number };
export type ClientOptions = AccountOptions & Pick<GuardOptions, "readOnly" | "dryRun" | "verbose"> & {
  browser?: (address: string, signal: AbortSignal) => Promise<string>;
  saveSession?: boolean;
  onRetry?: (notice: RetryNotice) => void;
};

const eventSchema = z.union([
  z.strictObject({ ready: z.literal(true) }),
  z.strictObject({ browser: z.url() }),
  z.strictObject({ retry: z.object({ status: z.number().int(), delayMs: z.number().nonnegative() }) }),
  z.strictObject({ sessionNotice: z.string().min(1) }),
  z.strictObject({ reauth: z.literal(true) }),
  z.strictObject({ authTrace: z.object({ signIns: z.number().int().nonnegative(),
    tokenRequests: z.number().int().nonnegative(), registrations: z.number().int().nonnegative() }) }),
  z.strictObject({ renewedSession: z.string().min(1) }),
  z.strictObject({ ok: z.literal(true), data: z.unknown(), session: z.string().optional() }),
  z.strictObject({ ok: z.literal(false), message: z.string().min(1), status: z.number().int().optional(), login: z.boolean().optional() }),
]);
const helper = fileURLToPath(new URL("../backend/alexa.py", import.meta.url));
let replacementSignInStarted = false;

export async function callAlexa(op: string, args: Argument[] = [], opts: ClientOptions = {}): Promise<unknown> {
  const cfg = resolveConfig(opts);
  const renewal = isReadOnly(opts) || opts.dryRun || opts.saveSession ? "off" :
    cfg.apiKey ? "on-rejection" : "scheduled";
  const startedAt = Date.now() / 1000;
  const timeoutMs = opts.browser ? 15 * 60_000 : cfg.timeoutMs;
  return await new Promise((resolve, reject) => {
    const env = { ...process.env };
    delete env.ALEXA_API_KEY;
    delete env.ALEXA_EMAIL;
    delete env.ALEXA_PASSWORD;
    delete env.ALEXA_OTP;
    const child = spawn("uv", ["run", "--quiet", "--locked", "--script", helper, join(cfg.directory, "session.lock")], {
      stdio: ["pipe", "pipe", "ignore"], windowsHide: true, env,
    });
    const abort = new AbortController();
    let finished = false;
    let failed = false;
    let started = false;
    let answer: unknown;
    const timeout = setTimeout(() => fail(new TimeoutError({ operation: "Alexa request", timeoutMs })), timeoutMs);
    const lines = createInterface({ input: child.stdout });
    let bytes = 0;
    child.stdout.on("data", (chunk: Buffer) => {
      bytes += chunk.length;
      if (bytes > 8 * 1024 * 1024) fail(new ConfigError("Alexa returned more data than the CLI could read."));
    });

    function fail(error: unknown) {
      if (failed) return;
      failed = true;
      clearTimeout(timeout);
      abort.abort();
      lines.close();
      child.stdin.destroy();
      child.kill();
      reject(error);
    }

    async function handle(line: string) {
      let event: z.infer<typeof eventSchema>;
      try {
        event = eventSchema.parse(JSON.parse(line));
      } catch {
        throw new ConfigError("The Alexa connection returned an unreadable result.");
      }
      if ("ready" in event) {
        if (started) throw new ConfigError("The Alexa connection tried to open the session twice.");
        started = true;
        // Python holds the session lock until this process finishes saving or deleting credentials.
        const store = getCredentialStore();
        const login = op === "login" || op === "browser-login";
        if (login) {
          const existing = store.getApiKey(cfg.account);
          let signedInAt: unknown;
          try {
            signedInAt = existing ? validateSession(existing).signedInAt : null;
          } catch (error) {
            if (!(error instanceof LoginError)) throw error;
          }
          if (typeof signedInAt === "number" && signedInAt > startedAt) {
            answer = { data: { saved: true }, account: cfg.account, credentialStore: store.location?.(cfg.account) ?? store.kind };
            finished = true;
            child.stdin.end();
            return;
          }
        }
        const session = login ? null : op === "logout" ? getSavedSession(cfg.account, store) :
          cfg.apiKey ?? getSavedSession(cfg.account, store);
        if (op === "auth-status" || op === "logout") {
          if (op === "logout" && session) store.deleteApiKey(cfg.account);
          answer = op === "logout" ? { cleared: Boolean(session), account: cfg.account } :
            { account: cfg.account, authenticated: Boolean(session),
              credentialStore: cfg.apiKey ? "environment" : store.location?.(cfg.account) ?? store.kind };
          finished = true;
          child.stdin.end();
          return;
        }
        if (!login && !session) throw new LoginError("No saved Alexa session.");
        if (session) validateSession(session);
        const credentials = [process.env.ALEXA_EMAIL, process.env.ALEXA_PASSWORD, process.env.ALEXA_OTP];
        const canReauth = renewal === "scheduled" && !replacementSignInStarted && credentials.every(Boolean);
        child.stdin.write(JSON.stringify({ op, args, session, renewal, canReauth, verbose: opts.verbose }) + "\n");
        return;
      }
      if (!started) throw new ConfigError("The Alexa connection did not open the session.");
      if ("sessionNotice" in event) {
        process.stderr.write(`${event.sessionNotice}\n`);
        return;
      }
      if ("reauth" in event) {
        const credentials = [process.env.ALEXA_EMAIL, process.env.ALEXA_PASSWORD, process.env.ALEXA_OTP];
        const authorized = renewal === "scheduled" && !replacementSignInStarted && credentials.every(Boolean);
        if (authorized) replacementSignInStarted = true;
        child.stdin.write(JSON.stringify(authorized ? credentials : null) + "\n");
        return;
      }
      if ("authTrace" in event) {
        if (opts.verbose) {
          const { signIns, tokenRequests, registrations } = event.authTrace;
          process.stderr.write(`Alexa auth requests: ${signIns} sign-in, ${tokenRequests} token exchange, ${registrations} capability registration.\n`);
        }
        return;
      }
      if ("renewedSession" in event) {
        if (renewal === "off") throw new ConfigError("The Alexa connection tried to renew a read-only session.");
        validateSession(event.renewedSession);
        if (!cfg.apiKey) saveSession(event.renewedSession);
        child.stdin.write('"saved"\n');
        return;
      }
      if ("retry" in event) {
        // The Python HTTP transport parses Retry-After and sends a notice before waiting.
        const onRetry = opts.onRetry ?? ((notice: RetryNotice) =>
          process.stderr.write(`Amazon returned HTTP ${notice.status}. Retrying in ${notice.delayMs / 1000}s.\n`));
        onRetry(event.retry);
        return;
      }
      if ("browser" in event) {
        const address = new URL(event.browser);
        if (!opts.browser || cfg.noBrowser || address.origin !== "https://www.amazon.com" || address.pathname !== "/ap/signin") {
          throw new LoginError("Browser sign-in is unavailable.");
        }
        const callback = await opts.browser(address.href, abort.signal);
        if (!abort.signal.aborted) child.stdin.write(JSON.stringify(callback) + "\n");
        return;
      }
      if (!event.ok) {
        if (event.login) throw new LoginError(event.message);
        if (event.status) throw new ApiError(event.status, event.message);
        throw new ConfigError(event.message);
      }
      const session = event.session ?? (opts.saveSession ? cfg.apiKey : null);
      if (session && (opts.saveSession || (!cfg.apiKey && renewal !== "off"))) {
        const credentialStore = saveSession(session);
        answer = opts.saveSession ? { data: event.data, credentialStore, account: cfg.account } : event.data;
      } else {
        answer = event.data;
      }
      finished = true;
      child.stdin.end();
    }

    function saveSession(session: string) {
      validateSession(session);
      const store = getCredentialStore();
      const credentialStore = store.setApiKey(cfg.account, session) ?? store.kind;
      if (store.getApiKey(cfg.account) !== session) throw new LoginError("The saved Alexa session could not be read back.");
      if (cfg.account === "default" && store.persistent) getSavedSession(cfg.account, store);
      return store.location?.(cfg.account) ?? credentialStore;
    }

    lines.on("line", (line) => {
      if (!finished && !failed) void handle(line).catch(fail);
    });
    child.stdin.on("error", fail);
    child.once("error", (error: NodeJS.ErrnoException) => {
      fail(new ConfigError(error.code === "ENOENT" ? "Python runner (uv) is missing." : "Could not start the Alexa connection.",
        "Install uv and put it on PATH."));
    });
    child.once("close", (code) => {
      clearTimeout(timeout);
      abort.abort();
      if (finished && !failed && code === 0) resolve(answer);
      else fail(new ConfigError("The Alexa connection could not start or finish.",
        "Run `uv --version` and check that uv can install or find Python 3.13 or later."));
    });
  });
}
