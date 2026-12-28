import { z } from "zod";
import { callAlexa, type Argument } from "../../client.js";
import { UsageError } from "../../errors.js";
import { assertWritable, confirmDestructive, dryRunSummary, printDryRun, type GuardOptions } from "../guardrails.js";
import { reporter } from "../output.js";

export async function readCommand(op: string, args: Argument[], opts: GuardOptions) {
  const data = await callAlexa(op, args, opts);
  const rows = z.array(z.object({ name: z.string().nullable(), id: z.string().optional(),
    online: z.boolean().optional(), cloud: z.string().optional(), status: z.string().optional(),
    operations: z.array(z.string()).optional(), instance: z.string().nullable().optional() })).safeParse(data);
  const pretty = rows.success ? rows.data.map((row) => [
    row.name ?? row.id, row.online === undefined ? (row.cloud ?? row.status) : row.online ? "online" : "offline",
    row.id ? `(${row.id})` : undefined, row.instance ?? undefined, row.operations?.join(", "),
  ].filter(Boolean).join("  ")).join("\n") || "No results." : undefined;
  reporter(opts).result(data, pretty);
}

export async function writeCommand(
  op: string, args: Argument[], description: string, opts: GuardOptions,
) {
  const out = reporter(opts);
  const target = String(args[0] ?? "");
  const summary = target ? `${description} for "${target}"` : description;
  if (opts.dryRun) {
    printDryRun(dryRunSummary(true, summary), true, out);
    return;
  }
  assertWritable(opts);
  const confirmation = await confirmDestructive(`${summary}?`, { ...opts, json: out.format === "json" });
  if (!confirmation.confirmed) {
    if (confirmation.reason === "needs-yes") throw new UsageError("Pass --yes to confirm the Alexa action.");
    printDryRun(dryRunSummary(false, "Alexa action cancelled."), false, out);
    return;
  }
  const data = await callAlexa(op, args, opts);
  const changed = z.object({ changed: z.literal(false) }).safeParse(data).success === false;
  const result = z.object({ id: z.string().optional(), started: z.boolean().optional() }).safeParse(data);
  printDryRun(dryRunSummary(changed, changed ? "Alexa accepted the request." : "The item already has that status."),
    false, out, result.success ? result.data : {});
}

export async function renameCommand(device: string, name: string, opts: GuardOptions) {
  const r = reporter(opts);
  const summary = `Rename Alexa device "${device}" to "${name}"`;
  if (opts.dryRun) {
    printDryRun(dryRunSummary(true, summary), true, r);
    return;
  }
  assertWritable(opts);
  const confirmation = await confirmDestructive(`${summary}?`, { ...opts, json: r.format === "json" });
  if (!confirmation.confirmed) {
    if (confirmation.reason === "needs-yes") throw new UsageError("Pass --yes to confirm the Alexa rename.");
    printDryRun(dryRunSummary(false, "Alexa rename cancelled."), false, r);
    return;
  }
  const result = z.object({ changed: z.boolean(), name: z.string(), mac: z.string() })
    .parse(await callAlexa("rename", [device, name], opts));
  printDryRun(dryRunSummary(result.changed, result.changed ? `Alexa lists the device as "${result.name}".` :
    `Alexa already lists the device as "${result.name}".`), false, r, { device: result });
}

