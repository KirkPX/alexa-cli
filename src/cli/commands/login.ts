import { z } from "zod";
import { callAlexa } from "../../client.js";
import { storeLabel, validateSession } from "../../auth.js";
import { resolveConfig } from "../../config.js";
import { LoginError, UsageError } from "../../errors.js";
import { promptLine, promptSecret } from "../../login/prompt.js";
import { assertWritable, type GuardOptions } from "../guardrails.js";
import { reporter } from "../output.js";

export type LoginOptions = GuardOptions & { password?: boolean; paste?: boolean };
const storage = z.object({ account: z.string(), credentialStore: z.enum(["keyring", "file", "memory"]) });

export async function loginCommand(opts: LoginOptions, call = callAlexa) {
  assertWritable(opts);
  if (opts.paste && opts.password) throw new UsageError("Choose either --paste or --password.");
  const cfg = resolveConfig(opts);
  const envPassword = process.env.ALEXA_PASSWORD;
  let result: unknown;
  if (opts.password || (!opts.paste && envPassword)) {
    const envEmail = process.env.ALEXA_EMAIL;
    const envOtp = process.env.ALEXA_OTP;
    if (!process.stdin.isTTY && (!envEmail || !envPassword || !envOtp)) {
      throw new LoginError("Set ALEXA_EMAIL, ALEXA_PASSWORD and ALEXA_OTP, or run this command in a terminal.");
    }
    const email = envEmail || await promptLine("Amazon account email or phone: ");
    const password = envPassword || await promptSecret("Amazon password: ");
    const code = envOtp || await promptSecret("Amazon authenticator code: ");
    if (!email || !password || !/^\d{6}$/.test(code)) {
      throw new LoginError("Enter your Amazon account, password and six-digit authenticator code.");
    }
    result = await call("login", [email, password, code], { account: cfg.account, saveSession: true });
  } else if (opts.paste || cfg.noBrowser || cfg.apiKey) {
    const apiKey = cfg.apiKey || await promptSecret("Paste the Amazon session JSON: ");
    validateSession(apiKey);
    result = await call("whoami", [], { account: cfg.account, apiKey, saveSession: true });
  } else {
    if (!process.stdin.isTTY) throw new LoginError("Run `alexa login` in an interactive terminal.");
    result = await call("browser-login", [], {
      account: cfg.account, saveSession: true,
      browser: async (address, signal) => {
        process.stderr.write(`Open this Amazon sign-in link in a browser.\n\n${address}\n\n`);
        process.stderr.write("Complete Amazon’s sign-in steps, then copy the final address from the browser.\n");
        return await promptSecret("Paste the final Amazon address here: ", signal);
      },
    });
  }
  const saved = storage.parse(result);
  const persistent = saved.credentialStore !== "memory";
  reporter(opts).result({ saved: persistent, ...saved, persistent },
    persistent ? `Alexa sign-in saved for "${saved.account}" in the ${storeLabel(saved.credentialStore)}.` :
      "Amazon accepted the sign-in. The memory credential store lasts for this command only.");
}
