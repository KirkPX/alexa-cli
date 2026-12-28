// Errors the CLI formats for terminal and JSON output.

export class TimeoutError extends Error {
  readonly operation: string;
  readonly timeoutMs: number;

  constructor(opts: { operation: string; timeoutMs: number }) {
    super(`${opts.operation} timed out after ${opts.timeoutMs}ms`);
    this.name = "TimeoutError";
    this.operation = opts.operation;
    this.timeoutMs = opts.timeoutMs;
  }
}

/**
 * The CLI is not set up correctly, or was invoked in a way it cannot act on.
 * `hint` is the next step, printed by the top-level handler.
 */
export class ConfigError extends Error {
  readonly hint?: string;

  constructor(message: string, hint?: string) {
    super(message);
    this.name = "ConfigError";
    this.hint = hint;
  }
}

/**
 * A malformed invocation: a bad flag value, a missing required combination.
 *
 * A subclass of ConfigError, so anything matching on ConfigError still matches,
 * with a name that says what went wrong.
 */
export class UsageError extends ConfigError {
  constructor(message: string, hint?: string) {
    super(message, hint);
    this.name = "UsageError";
  }
}

/**
 * The person pressed Ctrl-C at a prompt. The top-level handler exits 130, the code
 * a shell gives a command stopped by Ctrl-C.
 */
export class InterruptedError extends Error {
  constructor() {
    super("Cancelled.");
    this.name = "InterruptedError";
  }
}

/** A file system failure in plain words, for a message that also names the file. */
export function fileErrorReason(err: unknown): string {
  const code = (err as NodeJS.ErrnoException)?.code;
  if (code === "ENOENT") return "the file or its folder does not exist";
  if (code === "EISDIR") return "it is a folder, not a file";
  // Windows reports a file in the way of a folder as EEXIST when making the folder.
  if (code === "ENOTDIR" || code === "EEXIST") return "part of the path is a file, not a folder";
  if (code === "EACCES" || code === "EPERM") return "you do not have permission";
  if (code === "EROFS") return "the disk is read-only";
  if (code === "ENOSPC") return "the disk is full";
  return code ?? (err instanceof Error ? err.message : "unknown error");
}

/** Strip inline URL credentials (user:pass@host) from any message before it is printed. */
export function safeErrorMessage(raw: string): string {
  return raw
    .replace(/(?<=:\/{2})[^@\s/]+@/g, "****@")
    .replace(/\b(Bearer)\s+[A-Za-z0-9._~+/=-]{6,}/gi, "$1 ****")
    .replace(/\b(Basic)\s+[A-Za-z0-9+/=]{8,}/gi, "$1 ****")
    .replace(/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?/g, "****")
    .replace(/\b(api_?key|key|password|secret|token|access_token|refresh_token|id_token)=[^&\s"']+/gi, "$1=****");
}


/** A service error with a next step. The response body is never exposed. */
export class ApiError extends ConfigError {
  constructor(readonly status: number, message: string) {
    const hint = status === 401 || status === 403
      ? "Run `alexa login` to renew the Amazon session."
      : status === 429 ? "Wait before trying again." : "Check Alexa before retrying a change.";
    super(message, hint);
    this.name = "ApiError";
  }
}

export class LoginError extends ConfigError {
  constructor(message: string) {
    super(message, "Run `alexa login` or use `alexa login --paste` with a saved Amazon session.");
    this.name = "LoginError";
  }
}

export function redact(value: string): string {
  return value ? "[redacted]" : "";
}
