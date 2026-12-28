import { z } from "zod";
import { UsageError } from "./errors.js";

const cloud = z.enum(["online", "offline", "unknown"]);
const alexaDevice = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  mac: z.string().regex(/^(?:[0-9a-f]{2}(?::[0-9a-f]{2}){5})?$/),
  model: z.string().nullish(),
  category: z.string().nullish(),
  cloud,
  availability: z.enum(["AVAILABLE", "UNAVAILABLE", "UNKNOWN"]),
  groups: z.array(z.string()),
  endpoint: z.boolean(),
  power: z.enum(["on", "off"]).optional(),
  hardwareKey: z.string().optional(),
});

export const groupSchema = z.object({ id: z.string().min(1), name: z.string().min(1), members: z.array(z.string()) });
export const snapshotSchema = z.object({ devices: z.array(alexaDevice), groups: z.array(groupSchema) });
export type Snapshot = z.infer<typeof snapshotSchema>;
export type AlexaDevice = Snapshot["devices"][number];

const inventoryDevice = z.object({ mac: z.string().nullish(), id: z.string().optional(), name: z.string().nullish() });
const inventoryReport = z.object({ devices: z.array(inventoryDevice) });
const inventoryInput = z.union([inventoryReport, z.array(inventoryReport)]);
export type ExpectedDevice = { mac: string; name: string };

export type Repair = {
  attempted: boolean;
  result: "fixed" | "failed" | "skipped" | "waiting";
  detail?: string;
};
export type Finding = {
  id: string;
  target: string;
  status: "ok" | "warn" | "fail";
  summary: string;
  cause?: string;
  fix?: { by: "cli" | "person" | "none"; action?: string; step?: string; risk?: "low" | "high" };
  repair?: Repair;
};

export function normalizeMac(value: string): string {
  const digits = value.trim().toLowerCase().replace(/[:-]/g, "");
  return /^[0-9a-f]{12}$/.test(digits) ? digits.match(/../g)!.join(":") : "";
}

export function parseInventory(value: unknown): ExpectedDevice[] {
  const parsed = inventoryInput.safeParse(value);
  if (!parsed.success) throw new UsageError("The inventory must contain a doctor report or an array of doctor reports.");
  const reports = Array.isArray(parsed.data) ? parsed.data : [parsed.data];
  const devices = new Map<string, ExpectedDevice>();
  for (const report of reports) {
    for (const row of report.devices) {
      const mac = normalizeMac(row.mac ?? "") || normalizeMac(row.id ?? "");
      if (mac) devices.set(mac, { mac, name: row.name || mac });
    }
  }
  return [...devices.values()];
}

export const skipped: Repair = { attempted: false, result: "skipped" };
const discoverFix = { by: "cli", action: "alexa.discover", risk: "low" } as const;
type Duplicate = { mac: string; devices: AlexaDevice[]; stale: AlexaDevice[] };

function groupBy<T>(rows: T[], key: (row: T) => string): Map<string, T[]> {
  const output = new Map<string, T[]>();
  for (const row of rows) {
    const id = key(row);
    const list = output.get(id);
    if (list) list.push(row);
    else output.set(id, [row]);
  }
  return output;
}

function duplicates(devices: AlexaDevice[]): Duplicate[] {
  const byMac = groupBy(devices.filter((row) => row.mac), (row) => row.mac);
  return [...byMac].flatMap(([mac, rows]) => {
    if (rows.length < 2) return [];
    const stale = rows.filter((row) => row.cloud === "offline" && row.endpoint && !row.groups.length);
    return [{ mac, devices: rows, stale: rows.filter((row) => row.cloud === "online").length === 1 ? stale : [] }];
  });
}

export function selectSnapshot(snapshot: Snapshot, expected: ExpectedDevice[], query?: string) {
  const match = (name: string, mac: string, id = "") => {
    if (!query) return true;
    const trimmed = query.trim().toLowerCase();
    return Boolean(trimmed) && (name.toLowerCase() === trimmed || id.toLowerCase() === trimmed ||
      Boolean(mac && mac === normalizeMac(trimmed)));
  };
  const matching = snapshot.devices.filter((row) => match(row.name, row.mac, row.id));
  const matchingExpected = expected.filter((row) => match(row.name, row.mac));
  const macs = new Set([...matching, ...matchingExpected].map((row) => row.mac).filter(Boolean));
  const devices = query ? snapshot.devices.filter((row) => matching.includes(row) || macs.has(row.mac)) : snapshot.devices;
  const groupNames = new Set(devices.flatMap((row) => row.groups));
  const groups = query ? snapshot.groups.filter((group) => groupNames.has(group.name)) : snapshot.groups;
  return { devices, groups, expected: matchingExpected };
}

export function diagnoseAlexa(snapshot: Snapshot, expected: ExpectedDevice[], query?: string) {
  const scope = selectSnapshot(snapshot, expected, query);
  const findings: Finding[] = [];
  if (query && !scope.devices.length && !scope.expected.length) {
    findings.push({ id: "alexa.device-not-found", target: normalizeMac(query) || query,
      status: "fail", summary: "No Alexa device matches the requested name, MAC or ID.",
      fix: discoverFix, repair: skipped });
  }
  for (const device of scope.devices) {
    if (device.cloud === "offline" || device.availability === "UNAVAILABLE") {
      findings.push({ id: "alexa.device-unreachable", target: device.mac || device.id,
        status: "fail", summary: `${device.name} is unreachable from Alexa.`, fix: discoverFix, repair: skipped });
    }
  }
  const byName = groupBy(scope.groups, (group) => group.name.trim().toLowerCase());
  for (const entries of byName.values()) {
    if (entries.length > 1) findings.push({
      id: "alexa.group-duplicate", target: entries[0]!.name, status: "warn",
      summary: `Alexa has ${entries.length} groups named "${entries[0]!.name}".`,
      fix: { by: "person", step: "Review the group IDs in `alexa groups` and rename or remove the extra group in Alexa." },
    });
  }
  const duplicateDevices = duplicates(scope.devices);
  for (const duplicate of duplicateDevices) {
    findings.push({ id: "alexa.device-duplicate", target: duplicate.mac, status: "warn",
      summary: `Alexa has ${duplicate.devices.length} entries for one device: ${duplicate.devices.map((row) => row.name).join(", ")}.`,
      fix: duplicate.stale.length ? { by: "cli", action: "alexa.forget-stale", risk: "low" } :
        { by: "person", step: "Review these entries and any groups or routines that use them in Alexa." },
      repair: skipped });
  }
  const flagged = new Set(duplicateDevices.flatMap((entry) => entry.devices.map((device) => device.id)));
  const hardware = groupBy(scope.devices.filter((row) => row.hardwareKey && !flagged.has(row.id)), (row) => row.hardwareKey!);
  for (const rows of hardware.values()) {
    if (rows.length < 2 || new Set(rows.map((row) => row.mac).filter(Boolean)).size > 1) continue;
    findings.push({ id: "alexa.device-duplicate", target: rows.find((row) => row.mac)?.mac || rows[0]!.id, status: "warn",
      summary: `Alexa lists "${rows[0]!.name}" with ${rows.length} entries for one manufacturer's device serial number.`,
      fix: { by: "person", step: "Review the entries and any routines that use them before removing an old discovery." } });
  }
  for (const device of scope.expected) {
    if (snapshot.devices.some((row) => row.mac === device.mac)) continue;
    if (snapshot.devices.some((row) => !row.mac && row.name.trim().toLowerCase() === device.name.trim().toLowerCase())) {
      findings.push({ id: "alexa.device-unverified", target: device.mac, status: "warn",
        summary: `Alexa lists "${device.name}" without a MAC address. The match needs checking.` });
    } else {
      findings.push({ id: "alexa.not-discovered", target: device.mac, status: "fail",
        summary: `The brand report lists "${device.name}", but Alexa has no matching device.`, fix: discoverFix, repair: skipped });
    }
  }
  return { devices: scope.devices, findings, stale: duplicateDevices.flatMap((row) => row.stale) };
}
