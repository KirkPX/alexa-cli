#!/usr/bin/env node
import { createRequire } from "node:module";
import { Command, InvalidArgumentError, Option } from "commander";
import { parseCount, parseId } from "./cli/parse.js";
import { registerEchoCommands } from "./cli/echo-commands.js";
import { registerAlertCommands } from "./cli/alert-commands.js";
import { registerMediaCommands } from "./cli/media-commands.js";

const { version } = createRequire(import.meta.url)("../package.json") as { version: string };

// Exit cleanly when the reader closes the pipe early (`alexa doctor | head -1`).
// Without this, the next write raises an uncaught EPIPE, and the CLI dies with a
// stack trace and a non-zero exit. Any other stream error still propagates.
for (const stream of [process.stdout, process.stderr]) {
  stream.on("error", (err: NodeJS.ErrnoException) => {
    if (err.code === "EPIPE") process.exit(0);
    throw err;
  });
}

const program = new Command();

// Commander's own errors (a missing option, an unknown command) follow the output
// contract too: one JSON object on stderr when the output is JSON. This is set
// before any subcommand is added, because each subcommand copies it when created.
program.configureOutput({
  outputError: (text, write) => {
    const json = process.argv.includes("--json") || !process.stdout.isTTY;
    if (!json) return write(text);
    const message = text.replace(/^error: /, "").trim();
    write(JSON.stringify({ error: true, message, hint: "Run the command with --help to see its options." }) + "\n");
  },
});

// --json is declared once, here on the root. Commander still accepts it after a
// subcommand (`alexa devices --json`), and each action merges
// `program.opts()` so the value reaches the handler. Declaring it again on a
// subcommand would bind each copy to its own command, and the handler would read
// whichever object is empty.
program
  .name("alexa")
  .description("Control Amazon Alexa from a terminal")
  .version(version)
  .option("--account <name>", "select an Amazon session by its local account name")
  .option("--json", "emit machine-readable JSON")
  .option("--read-only", "refuse any command that would change remote data")
  .option("--verbose", "emit diagnostic details");

program.action(() => program.help());

program
  .command("login")
  .description("Sign in on Amazon before using the headless Alexa commands")
  .option("--paste", "Read an existing Amazon session as JSON through standard input")
  .option("--password", "Use your Amazon password and authenticator code at the terminal")
  .action(async (opts) => (await import("./cli/commands/login.js")).loginCommand({ ...program.opts(), ...opts }));

program.command("logout").description("Remove the saved Alexa session")
  .action(async () => (await import("./cli/commands/auth.js")).logoutCommand(program.opts()));

program.command("auth")
  .description("Inspect, save or remove a stored Alexa session")
  .addOption(new Option("--status", "Show session status").conflicts(["login", "logout"]))
  .addOption(new Option("--login", "Verify and save session JSON from standard input").conflicts("logout"))
  .option("--logout", "Remove a saved Alexa session")
  .action(async (opts) => (await import("./cli/commands/auth.js")).authCommand({ ...program.opts(), ...opts }));

program.command("whoami").description("Show the signed-in Amazon account")
  .action(async () => (await import("./cli/commands/auth.js")).whoamiCommand(program.opts()));

program
  .command("doctor")
  .description("Check the install, Alexa connection and smart-home devices")
  .option("--install", "Close with an install verdict")
  .option("--connection", "Check the Alexa connection and devices (same as plain doctor)")
  .option("--device <id>", "Check one device name, MAC address or Alexa ID")
  .option("--inventory <json>", "Compare a brand doctor report, @file, or - for standard input")
  .option("--repair", "Start discovery and remove eligible stale duplicates")
  .option("--yes", "Confirm repairs, including eligible stale duplicate removal")
  .option("--dry-run", "Show the repairs without changing Alexa")
  .option("--wait <seconds>", "Seconds to wait for discovery before checking again", parseCount)
  .action(async (opts) => {
    if (opts.wait !== undefined && (!opts.repair || opts.wait > 120)) {
      throw new InvalidArgumentError("--wait requires --repair and a value from 0 to 120 seconds.");
    }
    const { doctorCommand } = await import("./cli/commands/doctor.js");
    await doctorCommand({ ...program.opts(), ...opts });
  });

const configCmd = program
  .command("config")
  .description("Inspect and change the settings file");

configCmd
  .command("path")
  .description("Print where the settings file lives")
  .action(async (opts) => {
    const { configPath } = await import("./cli/commands/config.js");
    await configPath({ ...program.opts(), ...opts });
  });

configCmd
  .command("show")
  .description("Validate the settings file and print it")
  .action(async (opts) => {
    const { configShow } = await import("./cli/commands/config.js");
    await configShow({ ...program.opts(), ...opts });
  });

configCmd
  .command("set <name> <value>")
  .description("Set one setting, for example `config set readOnly true`")
  .action(async (name: string, value: string, opts) => {
    const { configSet } = await import("./cli/commands/config.js");
    await configSet(name, value, { ...program.opts(), ...opts });
  });

configCmd
  .command("unset <name>")
  .description("Remove one setting")
  .action(async (name: string, opts) => {
    const { configUnset } = await import("./cli/commands/config.js");
    await configUnset(name, { ...program.opts(), ...opts });
  });

async function read(op: string, ...args: string[]) {
  const { readCommand } = await import("./cli/commands/alexa.js");
  await readCommand(op, args, program.opts());
}

function guarded(command: Command) {
  return command.option("--yes", "Confirm the action without prompting")
    .option("--dry-run", "Show the action without contacting Alexa");
}

async function write(op: string, args: (string | number | boolean)[], description: string, opts: object) {
  const { writeCommand } = await import("./cli/commands/alexa.js");
  await writeCommand(op, args, description, { ...program.opts(), ...opts });
}

registerEchoCommands(program, { read, write, guarded, name: alexaName });
registerAlertCommands(program, { read, write, guarded, name: alexaName });
registerMediaCommands(program, { read, write, guarded, name: alexaName });

program.command("devices").description("List smart-home devices and Alexa reachability").action(() => read("smart-devices"));
program.command("status <device>").description("Show one smart-home device by name, MAC or Alexa ID")
  .action((device: string) => read("smart-status", device));
program.command("events").description("Collect a short sample of Alexa events")
  .option("--seconds <count>", "Listen for 1 to 30 seconds", parseId, 10)
  .action((opts) => read("events", String(opts.seconds)));
for (const state of ["on", "off"] as const) {
  guarded(program.command(`${state} <device>`).description(`Turn an Alexa device ${state} (destructive)`))
    .action((device: string, opts) => write("smart-power", [device, state === "on"], `Turn power ${state}`, opts));
}
program.command("device <name>").description("Show one Alexa device").action((name: string) => read("device", name));
guarded(program.command("discover").description("Start a smart-home device discovery (destructive)"))
  .action((opts) => write("discover", [], "Start smart-home discovery", opts));
guarded(program.command("forget <device-id-or-mac>").description("Remove one smart-home device by Alexa ID or MAC (destructive)"))
  .action((id: string, opts) => write("remove-device", [id], "Remove the Alexa smart-home device", opts));
for (const action of ["enable", "disable"] as const) {
  guarded(program.command(`${action} <device>`).description(`Change whether Alexa controls the device (destructive)`))
    .action((name: string, opts) => write("smart-enablement", [name, action === "enable"], `${action} the device in Alexa`, opts));
}
program.command("features <device>").description("List device features and their supported operations")
  .action((name: string) => read("features", name));
const endpoint = program.command("endpoint").description("Inspect and control smart-home device features");
const scene = program.command("scene").description("List and activate Alexa smart-home scenes");
scene.command("list").description("List Alexa smart-home scenes").action(() => read("scenes"));
guarded(scene.command("activate <scene>").description("Activate a smart-home scene (destructive)"))
  .action((name: string, opts) => write("scene-activate", [name], "Activate the Alexa scene", opts));
endpoint.command("features <device>").description("List a smart-home device's features and operations")
  .action((name: string) => read("endpoint-features", name));
guarded(endpoint.command("apply <device> <feature> <operation>").description("Apply one advertised feature operation (destructive)"))
  .option("--instance <id>", "Feature instance ID")
  .option("--data-file <path>", "Operation JSON object, or - for standard input")
  .action(async (device: string, feature: string, operation: string, opts) => {
    const { readJsonBody } = await import("./cli/read-file.js");
    const data = await readJsonBody({ dataFile: opts.dataFile });
    if (data !== undefined && (!data || typeof data !== "object" || Array.isArray(data))) {
      throw new InvalidArgumentError("Use a JSON object for the feature arguments.");
    }
    return write("endpoint-apply", [device, feature, operation, opts.instance ?? "", JSON.stringify(data ?? null)],
      `Apply "${operation}" to the "${feature}" feature`, opts);
  });
guarded(program.command("feature-set <device> <feature> <operation>")
  .description("Apply an operation reported by the device (destructive)"))
  .option("--instance <id>", "Feature instance, if the device lists one")
  .option("--data-file <path>", "Optional JSON object to send with the operation")
  .action(async (device: string, feature: string, operation: string, opts) => {
    const { readJsonBody } = await import("./cli/read-file.js");
    const payload = await readJsonBody({ dataFile: opts.dataFile });
    if (payload !== undefined && (!payload || typeof payload !== "object" || Array.isArray(payload))) {
      throw new InvalidArgumentError("The operation data must be a JSON object.");
    }
    return write("feature-set", [device, feature, operation, opts.instance ?? "", JSON.stringify(payload ?? null)],
      "Apply the selected device feature", opts);
  });
guarded(program.command("rename <device> <new-name>").description("Rename a smart-home device in Alexa (destructive)"))
  .action(async (device: string, name: string, opts) => {
    const trimmed = name.trim();
    if (!trimmed || /[\x00-\x1f\x7f]/.test(trimmed)) throw new InvalidArgumentError("Enter a valid Alexa device name.");
    const { renameCommand } = await import("./cli/commands/alexa.js");
    await renameCommand(device, trimmed, { ...program.opts(), ...opts });
  });
program.command("groups").description("List Alexa groups and the devices in them")
  .action(async () => (await import("./cli/commands/groups.js")).groupsCommand(program.opts()));
const group = program.command("group").description("Change Alexa group membership");
function alexaName(name: string) {
  const clean = name.trim();
  if (!clean || /[\x00-\x1f\x7f]/.test(clean)) throw new InvalidArgumentError("Enter a valid Alexa name.");
  return clean;
}
guarded(group.command("create <name>").description("Create an Alexa group (destructive)"))
  .action((name: string, opts) => write("group-edit", [alexaName(name), "create"], "Create the Alexa group", opts));
guarded(group.command("rename <group> <name>").description("Rename an Alexa group (destructive)"))
  .action((name: string, replacement: string, opts) => {
    const newName = alexaName(replacement);
    return write("group-edit", [name, "rename", newName], `Set the group name to "${newName}"`, opts);
  });
guarded(group.command("delete <group>").description("Delete an empty Alexa group (destructive)"))
  .action((name: string, opts) => write("group-edit", [name, "delete"], "Delete the Alexa group", opts));
for (const action of ["add", "remove"] as const) {
  guarded(group.command(`${action} <group> <device>`).description(`${action === "add" ? "Add a device to" : "Remove a device from"} an Alexa group (destructive)`))
    .action(async (name: string, device: string, opts) => {
      const { groupChangeCommand } = await import("./cli/commands/groups.js");
      await groupChangeCommand(action, name, device, { ...program.opts(), ...opts });
    });
}
program.command("routines").description("List Alexa routines").action(() => read("routines"));
const routine = program.command("routine").description("Inspect and manage Alexa routines");
routine.command("list").description("List routine names, IDs and status").action(() => read("routine-list"));
routine.command("show <routine>").description("Show a routine's triggers and actions")
  .action((name: string) => read("routine-show", name));
routine.command("catalog <kind>").description("Read smart-home, fire-tv or sounds routine actions")
  .action((kind: string) => read("routine-catalog", kind));
for (const action of ["create", "edit"] as const) {
  guarded(routine.command(`${action} <routine>`).description(`${action} an Alexa routine (destructive)`))
    .requiredOption("--data-file <path>", "Routine JSON file, or - for standard input")
    .action(async (name: string, opts) => {
      const { readJsonBody } = await import("./cli/read-file.js");
      const data = await readJsonBody({ dataFile: opts.dataFile });
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new InvalidArgumentError("Use a routine JSON object.");
      return write("routine-save", [alexaName(name), action, JSON.stringify(data)], `${action} the Alexa routine`, opts);
    });
}
for (const action of ["enable", "disable", "delete"] as const) {
  guarded(routine.command(`${action} <routine>`).description(`${action} an Alexa routine (destructive)`))
    .action((name: string, opts) => write("routine-change", [name, action], `${action} the Alexa routine`, opts));
}
for (const [action, start, end] of [["skip", "from", "until"], ["snooze", "occurrence", "run-at"]] as const) {
  guarded(routine.command(`${action} <routine> <control-id> <${start}> <${end}>`)
    .description(`${action} a scheduled routine occurrence (destructive)`))
    .action((name: string, id: string, start: string, end: string, opts) =>
      write("routine-change", [name, action, id, start, end], `${action} the routine from ${start} to ${end}`, opts));
}
guarded(routine.command("cancel-override <routine> <control-id>").description("Cancel a routine skip or snooze (destructive)"))
  .action((name: string, id: string, opts) => write("routine-change", [name, "cancel-override", id], "Cancel the routine override", opts));
guarded(program.command("run <routine>").description("Run an Alexa routine (destructive)"))
  .action((routine: string, opts) => write("run", [routine], "Run the selected routine", opts));

for (const [verb, description] of [
  ["ask", "Send a spoken-style command"],
  ["speak", "Make an Alexa device speak"],
  ["announce", "Play an Alexa announcement"],
] as const) {
  guarded(program.command(`${verb} <device> <text>`).description(`${description} (destructive)`))
    .action((device: string, text: string, opts) => {
      if (!text.trim()) throw new InvalidArgumentError("Enter some text for Alexa.");
      return write(verb, [device, text], description, opts);
    });
}

guarded(program.command("volume <device> <percent>").description("Set Alexa volume to 0–100 (destructive)"))
  .action((device: string, raw: string, opts) => {
    if (!/^(?:100|[1-9]?\d)$/.test(raw)) throw new InvalidArgumentError("Volume must be a whole number from 0 to 100.");
    return write("volume", [device, Number(raw)], "Set the selected device's volume", opts);
  });

const playback = ["Play", "Pause", "Stop", "Next", "Previous", "Rewind", "FastForward"] as const;
guarded(program.command("media <device>").description("Control Alexa playback (destructive)"))
  .addOption(new Option("--action <name>", "Playback action").choices(playback).makeOptionMandatory())
  .action((device: string, opts) => write("media", [device, opts.action], "Send the selected playback action", opts));
guarded(program.command("dnd <device>").description("Set Do Not Disturb (destructive)"))
  .addOption(new Option("--state <state>", "Do Not Disturb setting").choices(["on", "off"]).makeOptionMandatory())
  .action((device: string, opts) => write("dnd", [device, opts.state === "on"], "Set Do Not Disturb", opts));
guarded(program.command("restart <device>").description("Restart an Alexa device (destructive)"))
  .action((device: string, opts) => write("restart", [device], "Restart the selected Alexa device", opts));

program.command("lists").description("List Alexa shopping and to-do lists").action(() => read("lists"));
const list = program.command("list").description("Read and change Alexa list items");
for (const [command, operation] of [["create", "create"], ["archive", "archive"], ["restore", "restore"], ["delete", "delete"]] as const) {
  guarded(list.command(`${command} <list>`).description(`${command} a custom Alexa list (destructive)`))
    .action((name: string, opts) => write("custom-list-change", [alexaName(name), operation], `${command} the custom list`, opts));
}
guarded(list.command("set-name <list> <name>").description("Rename a custom Alexa list (destructive)"))
  .action((name: string, replacement: string, opts) => write("custom-list-change", [name, "rename", alexaName(replacement)],
    `Rename the custom list to "${replacement}"`, opts));
const calendar = program.command("calendar").description("Read calendars linked to Alexa");
calendar.command("accounts").description("List calendar accounts").action(() => read("calendar-read", "accounts"));
for (const action of ["events", "schedule"] as const) {
  calendar.command(`${action} <from> <until>`).description(`Read calendar ${action} for the supplied time range`)
    .action((from: string, until: string) => read("calendar-read", action, from, until));
}
list.command("items <list>").description("Show items in a list").action((name: string) => read("list-items", name));
guarded(list.command("add <list> <name>").description("Add a list item (destructive)"))
  .action((name: string, item: string, opts) => write("list-add", [name, item], "Add the item", opts));
guarded(list.command("rename <list> <item> <name>").description("Rename a list item (destructive)"))
  .action((name: string, item: string, replacement: string, opts) =>
    write("list-rename", [name, item, replacement], "Rename the list item", opts));
guarded(list.command("remove <list> <item>").description("Remove a list item (destructive)"))
  .action((name: string, item: string, opts) => write("list-remove", [name, item], "Remove the list item", opts));
guarded(list.command("check <list> <item>").description("Set a list item's completion status (destructive)"))
  .addOption(new Option("--state <state>", "Completion status").choices(["done", "open"]).makeOptionMandatory())
  .action((name: string, item: string, opts) => write("list-check", [name, item, opts.state], "Set the item's status", opts));

program.parseAsync(process.argv).catch(async (error: unknown) => {
  const { resolveFormat } = await import("./cli/output.js");
  const { InterruptedError, safeErrorMessage } = await import("./errors.js");

  // Ctrl-C at a prompt: a person is at the terminal and knows why it stopped.
  if (error instanceof InterruptedError) {
    console.error(error.message);
    process.exitCode = 130;
    return;
  }

  const raw = error instanceof Error ? error.message : String(error);
  const message = safeErrorMessage(raw);
  // Login and config failures carry a next step. Printing the cause without it
  // leaves the user guessing.
  const rawHint = (error as { hint?: unknown })?.hint;
  const hint = typeof rawHint === "string" && rawHint ? rawHint : undefined;

  // --verbose adds the stack. In json it goes INSIDE the envelope, not as a
  // second stderr write, so stderr stays parseable as one object.
  const verbose = Boolean(program.opts().verbose);
  const stack = verbose && error instanceof Error ? error.stack : undefined;

  if (resolveFormat(program.opts()) === "json") {
    console.error(
      JSON.stringify({
        error: true,
        message,
        ...(hint ? { hint } : {}),
        ...(stack ? { stack: safeErrorMessage(stack) } : {}),
      })
    );
  } else {
    console.error(`Error: ${message}`);
    if (hint) console.error(hint);
    if (stack) console.error(safeErrorMessage(stack));
  }

  // exitCode, not process.exit: exit() can cut off output still buffered for a pipe.
  process.exitCode = 1;
});
