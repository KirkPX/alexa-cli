import { z } from "zod";
import { callAlexa } from "../../client.js";
import { storeLabel } from "../../auth.js";
import type { GuardOptions } from "../guardrails.js";
import { reporter } from "../output.js";

export type AuthOptions = GuardOptions & { status?: boolean; login?: boolean; logout?: boolean };

export async function authCommand(opts: AuthOptions, call: typeof callAlexa = callAlexa) {
  if (!opts.status) {
    if (opts.logout) return logoutCommand(opts, call);
    if (opts.login) {
      const { loginCommand } = await import("./login.js");
      return loginCommand({ ...opts, paste: true });
    }
  }
  const data = z.object({ account: z.string(), authenticated: z.boolean(),
    credentialStore: z.enum(["keyring", "file", "memory", "environment"]) })
    .parse(await call("auth-status", [], opts));
  const location = data.credentialStore === "environment" ? "environment" : storeLabel(data.credentialStore);
  reporter(opts).result(data,
    `Account:       ${data.account}\nAuthenticated: ${data.authenticated ? "yes" : "no"}\nStore:         ${location}`);
}

export async function logoutCommand(opts: GuardOptions, call: typeof callAlexa = callAlexa) {
  const data = z.object({ cleared: z.boolean(), account: z.string() }).parse(await call("logout", [], opts));
  reporter(opts).result(data, data.cleared ? `Removed the saved Alexa session for "${data.account}".` :
    `No saved Alexa session for "${data.account}".`);
}

export async function whoamiCommand(opts: GuardOptions, call: typeof callAlexa = callAlexa) {
  const data = z.object({ id: z.string(), country: z.string().nullable() }).parse(await call("whoami", [], opts));
  reporter(opts).result(data, `Amazon account ${data.id}${data.country ? ` (${data.country})` : ""}`);
}
