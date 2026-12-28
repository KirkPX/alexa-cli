import { afterEach, describe, expect, it, vi } from "vitest";
import { doctorCommand } from "../src/cli/commands/doctor.js";
import { type Snapshot } from "../src/diagnose.js";
import { repairAlexa } from "../src/cli/commands/doctor-repair.js";
import { reporterFor } from "../src/cli/output.js";

const mac = "00:11:22:33:44:55";
const shared = { mac, model: "Plug", endpoint: true, availability: "AVAILABLE" } as const;
const healthy = { ...shared, id: "active", name: "Kitchen", cloud: "online", groups: ["Kitchen"] } as const;
const inactive = { ...shared, id: "stale", name: "Old Kitchen", cloud: "offline", groups: [] } as const;
const unknown = { ...shared, id: "unknown", name: "Light", mac: "", cloud: "unknown", groups: [] } as const;
const good: Snapshot = { devices: [{ ...healthy, groups: [...healthy.groups] }], groups: [] };
const duplicate: Snapshot = { devices: [...good.devices, { ...inactive, groups: [] }, { ...unknown, groups: [] }],
  groups: [{ id: "g1", name: "Kitchen", members: ["active"] }, { id: "g2", name: "kitchen", members: [] }] };

afterEach(() => { process.exitCode = undefined; vi.restoreAllMocks(); });

describe("Alexa doctor", () => {
  it("emits one doctor contract with MACs, groups, reachability, and stable finding IDs", async () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    const call = vi.fn(async () => duplicate);
    await doctorCommand({ json: true, readOnly: true, inventory: JSON.stringify({ devices: [
      { name: "Missing", mac: "AA-BB-CC-DD-EE-FF" }, { name: "Light", mac: "AA-BB-CC-DD-EE-01" },
    ] }) }, call);
    expect(call).toHaveBeenCalledExactlyOnceWith("home-snapshot", undefined, { readOnly: true });
    expect(log).toHaveBeenCalledOnce();
    const report = JSON.parse(String(log.mock.calls[0]?.[0]));
    expect(report).toMatchObject({ cli: "alexa", ok: false, checkedAt: expect.any(String),
      devices: expect.arrayContaining([expect.objectContaining({ mac, cloud: "online", groups: ["Kitchen"] }),
        expect.objectContaining({ mac: null, cloud: "unknown", local: "unknown" })]),
      findings: expect.arrayContaining([
        expect.objectContaining({ id: "alexa.device-unreachable", target: mac, status: "fail" }),
        expect.objectContaining({ id: "alexa.device-duplicate", target: mac, status: "warn" }),
        expect.objectContaining({ id: "alexa.group-duplicate", status: "warn" }),
        expect.objectContaining({ id: "alexa.not-discovered", target: "aa:bb:cc:dd:ee:ff" }),
        expect.objectContaining({ id: "alexa.device-unverified", target: "aa:bb:cc:dd:ee:01" }),
      ]) });
    expect(report.devices.every((row: object) => !Object.hasOwn(row, "online"))).toBe(true);
    expect(process.exitCode).toBe(1);
  });

  it("keeps install mode offline, including when --connection is also present", async () => {
    vi.spyOn(console, "log").mockImplementation(() => {});
    vi.spyOn(console, "error").mockImplementation(() => {});
    const call = vi.fn(async () => duplicate);
    await doctorCommand({ install: true, connection: true }, call);
    expect(call).not.toHaveBeenCalled();
  });

  it("fails closed when Amazon returns malformed device data", async () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    await doctorCommand({ json: true }, async () => ({ devices: null, groups: [] }));
    expect(JSON.parse(String(log.mock.calls[0]?.[0]))).toMatchObject({
      ok: false, devices: [], findings: [expect.objectContaining({ id: "alexa.connection", status: "fail" })],
    });
  });
});

describe("Alexa repair", () => {
  const out = reporterFor("json");
  it.each([{ repair: true, readOnly: true, yes: true }, { repair: true }, { repair: true, dryRun: true, yes: true }])(
    "keeps Alexa unchanged when confirmation is missing, read-only, or dry run", async (flags) => {
      const call = vi.fn(async () => duplicate);
      await repairAlexa(duplicate, [], flags, out, call);
      expect(call).not.toHaveBeenCalled();
    },
  );

  it("discovers first and removes a rechecked stale duplicate only after --yes", async () => {
    const call = vi.fn()
      .mockResolvedValueOnce({ started: true })
      .mockResolvedValueOnce(duplicate)
      .mockResolvedValueOnce({ changed: true })
      .mockResolvedValueOnce(good);
    const result = await repairAlexa(duplicate, [], { repair: true, yes: true, wait: 0, device: mac }, out, call);
    expect(call.mock.calls).toEqual([["discover"], ["home-snapshot"], ["forget-stale", ["stale", mac]], ["home-snapshot"]]);
    expect(result.devices).toEqual(good.devices);
    expect(result.findings).toContainEqual(expect.objectContaining({
      id: "alexa.device-duplicate", status: "ok", repair: expect.objectContaining({ attempted: true, result: "fixed" }),
    }));
  });
});
