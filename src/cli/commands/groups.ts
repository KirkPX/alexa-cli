import { z } from "zod";
import { callAlexa } from "../../client.js";
import { snapshotSchema } from "../../diagnose.js";
import { UsageError } from "../../errors.js";
import { assertWritable, confirmDestructive, dryRunSummary, printDryRun, type GuardOptions } from "../guardrails.js";
import { reporter } from "../output.js";

export async function groupsCommand(opts: GuardOptions) {
  const r = reporter(opts);
  const { devices, groups } = snapshotSchema.parse(await callAlexa("groups", [], opts));
  const byId = new Map(devices.map((row) => [row.id, row.name]));
  const rows = groups.map((group) => ({ ...group,
    devices: group.members.map((id) => ({ id, name: byId.get(id) ?? id })) }));
  r.result(rows, rows.map((group) =>
    `${group.name} (${group.id})\n${group.devices.map(({ name }) => `  ${name}`).join("\n")}`).join("\n") ||
    "Alexa has no groups.");
}

export async function groupChangeCommand(
  action: "add" | "remove", group: string, device: string, opts: GuardOptions,
) {
  const r = reporter(opts);
  const summary = action === "add" ? `Add "${device}" to Alexa group "${group}"` :
    `Remove "${device}" from Alexa group "${group}"`;
  if (opts.dryRun) {
    printDryRun(dryRunSummary(true, summary), true, r);
    return;
  }
  assertWritable(opts);
  const confirmation = await confirmDestructive(`${summary}?`, { ...opts, json: r.format === "json" });
  if (!confirmation.confirmed) {
    if (confirmation.reason === "needs-yes") throw new UsageError("Pass --yes to confirm the Alexa group change.");
    printDryRun(dryRunSummary(false, "Group change cancelled."), false, r);
    return;
  }
  const result = z.object({
    changed: z.boolean(), group: z.string(), device: z.string(),
  }).parse(await callAlexa("group-change", [group, device, action === "add"], opts));
  printDryRun(dryRunSummary(result.changed, result.changed ? "Alexa confirmed the group change." :
    "Alexa already has the requested group membership."), false, r, { group: result.group, device: result.device });
}
