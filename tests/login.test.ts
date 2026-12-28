import { afterEach, expect, it, vi } from "vitest";
import { authCommand } from "../src/cli/commands/auth.js";
import { loginCommand } from "../src/cli/commands/login.js";
import { fakeSession } from "./session-fixture.js";

afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks(); });

it("verifies pasted session JSON with a read before saving and never opens a browser", async () => {
  vi.stubEnv("ALEXA_API_KEY", fakeSession);
  const consoleLog = vi.spyOn(console, "log").mockImplementation(() => {});
  const call = vi.fn(async () => ({ data: { id: "test-account" }, credentialStore: "memory", account: "test" }));
  await loginCommand({ paste: true, account: "test", json: true }, call);
  expect(call).toHaveBeenCalledExactlyOnceWith("whoami", [], { apiKey: fakeSession, account: "test", saveSession: true });
  expect(consoleLog.mock.calls.flat().join("")).not.toContain("test-refresh");
});

it("passes environment credentials to the terminal sign-in without a browser", async () => {
  vi.stubEnv("ALEXA_EMAIL", "example@example.com");
  vi.stubEnv("ALEXA_PASSWORD", "example-password");
  vi.stubEnv("ALEXA_OTP", "123456");
  vi.spyOn(console, "log").mockImplementation(() => {});
  const call = vi.fn(async () => ({ data: { saved: true }, credentialStore: "memory", account: "default" }));
  await loginCommand({ password: true }, call);
  expect(call).toHaveBeenCalledExactlyOnceWith("login", ["example@example.com", "example-password", "123456"],
    { account: "default", saveSession: true });
});

it("rejects an invalid session without invoking a transport or echoing it", async () => {
  vi.stubEnv("ALEXA_API_KEY", "invalid-private-value");
  const call = vi.fn();
  await expect(loginCommand({ paste: true }, call)).rejects.toThrow("The Amazon session is not valid.");
  expect(call).not.toHaveBeenCalled();
});

it("auth --status wins over --logout and does not emit a fake redacted apiKey", async () => {
  const logs: string[] = [];
  vi.spyOn(console, "log").mockImplementation((msg) => { logs.push(String(msg)); });
  const call = vi.fn(async () => ({ account: "default", authenticated: true, credentialStore: "keyring" }));
  await authCommand({ status: true, logout: true, json: true }, call);
  expect(call).toHaveBeenCalledExactlyOnceWith("auth-status", [], { status: true, logout: true, json: true });
  const payload = JSON.parse(logs[0]!);
  expect(payload).toEqual({ account: "default", authenticated: true, credentialStore: "keyring" });
  expect(payload).not.toHaveProperty("apiKey");
});
