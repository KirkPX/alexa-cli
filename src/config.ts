import { configDir } from "./paths.js";
import { loadSettings, type Settings } from "./settings.js";
import { UsageError } from "./errors.js";

export type AccountOptions = { account?: string; apiKey?: string };

/** Flags, environment, settings, then defaults. Storage is read inside the session lock. */
export function resolveConfig(opts: AccountOptions = {}, settings: Settings = loadSettings()) {
  const account = opts.account ?? (process.env.ALEXA_ACCOUNT || settings.account || "default");
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$/.test(account)) {
    throw new UsageError("Account names use 1–64 letters, digits, dots, underscores or hyphens and start with a letter or digit.");
  }
  return {
    account,
    apiKey: opts.apiKey ?? (process.env.ALEXA_API_KEY || null),
    timeoutMs: settings.timeoutMs ?? 60_000,
    directory: configDir(),
    noBrowser: Boolean(process.env.ALEXA_CLI_NO_BROWSER),
  };
}
