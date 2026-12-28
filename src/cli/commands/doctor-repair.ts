import { setTimeout as delay } from "node:timers/promises";
import { z } from "zod";
import { callAlexa } from "../../client.js";
import { diagnoseAlexa, snapshotSchema, type ExpectedDevice, type Finding, type Repair, type Snapshot } from "../../diagnose.js";
import { assertWritable, confirmDestructive, type GuardOptions } from "../guardrails.js";
import type { Reporter } from "../output.js";

export type DoctorOptions = GuardOptions & {
  install?: boolean;
  repair?: boolean;
  connection?: boolean;
  device?: string;
  inventory?: string;
  wait?: number;
};

export const doctorSnapshot = async (call: typeof callAlexa) => snapshotSchema.parse(await call("home-snapshot"));

export async function repairAlexa(
  initial: Snapshot,
  expected: ExpectedDevice[],
  opts: DoctorOptions,
  out: Reporter,
  call: typeof callAlexa,
) {
  const first = diagnoseAlexa(initial, expected, opts.device);
  const targetMacs = new Set(first.devices.map((row) => row.mac).filter(Boolean));
  const target = opts.device && targetMacs.size === 1 ? [...targetMacs][0] : opts.device;
  const diagnose = (snapshot: Snapshot) => diagnoseAlexa(snapshot, expected, target);
  const before = diagnose(initial);
  const discovery: Finding = { id: "alexa.discovery", target: "alexa", status: "ok",
    summary: "Start Alexa device discovery.",
    fix: { by: "cli", action: "alexa.discover", risk: "low" } };
  const repairs: Finding[] = [discovery];
  const attempted = new Map<string, Repair>();
  let latest = initial;
  const canWrite = () => {
    try {
      assertWritable(opts);
      return true;
    } catch (error) {
      discovery.status = "fail";
      discovery.repair = { attempted: false, result: "skipped", detail: (error as Error).message };
      return false;
    }
  };
  if (opts.dryRun) {
    discovery.repair = { attempted: false, result: "skipped", detail: "Dry run. Would start discovery." };
    for (const device of before.stale) attempted.set(device.mac, {
      attempted: false, result: "skipped", detail: opts.yes ?
        "Dry run. Would recheck the duplicate and remove it if it is still safe." :
        "Dry run. Removing the stale entry requires --yes.",
    });
  } else if (canWrite()) {
    const confirmation = await confirmDestructive("Start a new Alexa device discovery?", { ...opts, json: out.format === "json" });
    if (!confirmation.confirmed) {
      if (confirmation.reason === "needs-yes") discovery.status = "fail";
      discovery.repair = { attempted: false, result: "skipped", detail: confirmation.reason === "needs-yes" ?
        "Pass --yes to start discovery from a script." : "Discovery cancelled." };
    } else {
      try {
        await call("discover");
        discovery.summary = "Amazon accepted the Alexa discovery request.";
        discovery.repair = { attempted: true, result: "waiting", detail: "Amazon did not report when discovery finished." };
        await delay((opts.wait ?? 8) * 1000);
        latest = await doctorSnapshot(call);
      } catch (error) {
        discovery.status = "fail";
        discovery.repair = { attempted: true, result: "failed", detail: (error as Error).message };
      }
    }
  }

  const afterDiscovery = diagnose(latest);
  if (!opts.dryRun && discovery.repair?.attempted && discovery.status !== "fail") {
    for (const device of afterDiscovery.stale) {
      if (!opts.yes) {
        attempted.set(device.mac, { attempted: false, result: "skipped", detail: "Removing a stale duplicate requires --yes." });
        continue;
      }
      try {
        const result = z.object({ changed: z.boolean(), detail: z.string().optional() })
          .parse(await call("forget-stale", [device.id, device.mac]));
        if (result.changed) {
          latest = await doctorSnapshot(call);
          if (latest.devices.some((row) => row.id === device.id)) {
            attempted.set(device.mac, { attempted: true, result: "failed", detail: "Alexa still lists the duplicate." });
          } else {
            attempted.set(device.mac, { attempted: true, result: "fixed", detail: `Removed the stale entry for "${device.name}".` });
          }
        } else {
          attempted.set(device.mac, { attempted: true, result: "skipped", detail: result.detail });
        }
      } catch (error) {
        attempted.set(device.mac, { attempted: true, result: "failed", detail: (error as Error).message });
      }
    }
  }
  const after = diagnose(latest);
  const key = (finding: Finding) => `${finding.id}:${finding.target}`;
  const currentKeys = new Set(after.findings.map(key));
  for (const old of before.findings) {
    if (!currentKeys.has(key(old))) {
      const result = old.id === "alexa.device-duplicate" ? attempted.get(old.target) : undefined;
      after.findings.push({ ...old, status: "ok", summary: `Resolved after rechecking ${old.target}.`,
        repair: result ?? { attempted: true, result: "fixed" } });
    }
  }
  for (const finding of after.findings) {
    if (finding.status === "ok") continue;
    const duplicate = finding.id === "alexa.device-duplicate" && attempted.get(finding.target);
    if (duplicate) {
      finding.repair = duplicate;
      if (duplicate.result === "failed") finding.status = "fail";
    } else if (finding.fix?.action === "alexa.discover" && discovery.repair) {
      finding.repair = discovery.repair;
    }
  }
  return { devices: after.devices, findings: [...after.findings, ...repairs] };
}
