import { Command, InvalidArgumentError, Option } from "commander";
import type { Actions } from "./echo-commands.js";

const kinds = ["alarm", "reminder", "timer"] as const;

export function registerAlertCommands(program: Command, { read, write, guarded, name }: Actions) {
  const group = program.command("alert").description("Read or manage Alexa alerts and sounds");
  group.command("list").description("List alarms, reminders and timers")
    .addOption(new Option("--kind <kind>").choices(["all", ...kinds]).default("all"))
    .action((opts) => read("alert-list", opts.kind));

  for (const [action, arg] of [["create", "device"], ["edit", "id"], ["enable", "id"]] as const) {
    guarded(group.command(`alarm-${action} <${arg}> <local-date-time>`)
      .description(`${action} an Alexa alarm (destructive)`))
      .option("--sound <id>", "Alarm tone ID", "")
      .option("--recurrence-file <path>", "Alarm recurrence JSON, or - for standard input")
      .action(async (target: string, at: string, opts) => {
        const { readJsonBody } = await import("./read-file.js");
        const recurrence = await readJsonBody({ dataFile: opts.recurrenceFile });
        if (recurrence !== undefined && (!recurrence || typeof recurrence !== "object" || Array.isArray(recurrence))) {
          throw new InvalidArgumentError("Use an alarm recurrence JSON object.");
        }
        return write("alert-change", [target, action, "alarm", at, opts.sound, recurrence ? JSON.stringify(recurrence) : ""],
          `${action} the alarm at ${at}`, opts);
      });
  }
  for (const action of ["disable", "skip"] as const) {
    guarded(group.command(`alarm-${action} <id>`).description(`${action} an Alexa alarm (destructive)`))
      .action((id: string, opts) => write("alert-change", [id, action, "alarm"], `${action} the alarm`, opts));
  }
  guarded(group.command("reminder-create <device> <local-date-time> <label>").description("Create a reminder (destructive)"))
    .action((device: string, at: string, label: string, opts) =>
      write("alert-change", [device, "create", "reminder", at, name(label)], `Create a reminder at ${at}`, opts));
  guarded(group.command("reminder-edit <id> <label>").description("Change a reminder label (destructive)"))
    .action((id: string, label: string, opts) =>
      write("alert-change", [id, "edit", "reminder", name(label)], "Change the reminder label", opts));
  guarded(group.command("reminder-cancel <id>").description("Cancel a reminder occurrence (destructive)"))
    .action((id: string, opts) => write("alert-change", [id, "cancel", "reminder"], "Cancel the reminder occurrence", opts));
  guarded(group.command("delete <kind> <id>").description("Remove an alarm, reminder or timer (destructive)"))
    .action((kind: string, id: string, opts) => write("alert-change", [id, "delete", kind], `Delete the ${kind}`, opts));
  guarded(group.command("timer-create <label>").description("Create a household timer (destructive)"))
    .requiredOption("--data-file <path>", "Timer JSON, or - for standard input")
    .action(async (label: string, opts) => {
      const { readJsonBody } = await import("./read-file.js");
      const data = await readJsonBody({ dataFile: opts.dataFile });
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new InvalidArgumentError("Use a timer JSON object.");
      return write("timer-change", [name(label), "create", JSON.stringify(data)], "Create the household timer", opts);
    });
  for (const action of ["pause", "resume", "cancel"] as const) {
    guarded(group.command(`timer-${action} <id>`).description(`${action} a household timer (destructive)`))
      .action((id: string, opts) => write("timer-change", [id, action], `${action} the household timer`, opts));
  }

  for (const [command, action] of [["sounds", "sounds"], ["default-sound", "default"]] as const) {
    group.command(`${command} <device>`).description("Read alert sound settings")
      .addOption(new Option("--kind <kind>").choices(kinds).default("alarm"))
      .action((device: string, opts) => read("alert-device", device, action, opts.kind));
  }
  group.command("alarm-volume <device>").description("Read alarm volume")
    .action((device: string) => read("alert-device", device, "volume"));
  group.command("ascending <device>").description("Read escalating alarm settings")
    .action((device: string) => read("alert-device", device, "ascending"));
  guarded(group.command("set-default-sound <device> <sound-id>").description("Set the default alert sound (destructive)"))
    .addOption(new Option("--kind <kind>").choices(kinds).default("alarm"))
    .action((device: string, sound: string, opts) =>
      write("alert-set-device", [device, "default", opts.kind, sound], `Set the default ${opts.kind} sound to "${sound}"`, opts));
  guarded(group.command("set-alarm-volume <device> <percent>").description("Set alarm volume (destructive)"))
    .action((device: string, volume: string, opts) =>
      write("alert-set-device", [device, "volume", volume], `Set alarm volume to ${volume}%`, opts));
  guarded(group.command("set-ascending <device>").description("Change escalating alarm settings (destructive)"))
    .addOption(new Option("--state <state>").choices(["on", "off"]).makeOptionMandatory())
    .action((device: string, opts) =>
      write("alert-set-device", [device, "ascending", opts.state], `Turn escalating alarms ${opts.state}`, opts));
}
