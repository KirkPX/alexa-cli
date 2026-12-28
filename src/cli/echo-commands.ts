import { Command, Option } from "commander";
import { parseId } from "./parse.js";

export type Actions = {
  read(op: string, ...args: string[]): Promise<void>;
  write(op: string, args: (string | number | boolean)[], description: string, opts: object): Promise<void>;
  guarded(command: Command): Command;
  name(value: string): string;
};

const settings = ["connectedSpeakerOption", "attentionSpan", "alexaGestures", "displayPower",
  "adaptiveBrightness", "timeFormat", "brightness"] as const;

export function registerEchoCommands(program: Command, { read, write, guarded, name }: Actions) {
  const echo = program.command("echo").description("Read and configure Alexa Echo devices");
  echo.command("list").description("List Alexa Echo devices").action(() => read("echo-list"));
  for (const [command, action, description] of [
    ["preferences", "preferences", "Show regional and voice preferences"],
    ["wake-word", "wake-word", "Show the active and supported wake words"],
    ["dnd", "dnd", "Show Do Not Disturb state"],
    ["dnd-schedule", "dnd-schedule", "Show the Do Not Disturb schedule"],
    ["volume", "volume", "Read the Echo speaker and alarm volume"],
    ["wifi", "wifi", "Show the Echo's Wi-Fi connection details"],
    ["bluetooth", "bluetooth", "List paired Bluetooth devices"],
    ["media", "media", "Show Echo media state"],
    ["player", "player", "Show the Echo player"],
    ["equalizer", "equalizer", "Show the current equalizer bands"],
    ["equalizer-range", "equalizer-range", "Show the supported equalizer range"],
    ["equalizer-enabled", "equalizer-enabled", "Check whether the Echo offers an equalizer"],
    ["aux", "aux", "Show analog audio port state"],
  ] as const) {
    echo.command(`${command} <device>`).description(description)
      .action((device: string) => read("echo-read", device, action));
  }
  echo.command("queue <device>").description("Show the current Echo player queue")
    .option("--limit <count>", "Maximum queue entries", parseId, 50)
    .action((device: string, opts) => read("echo-read", device, "queue", String(opts.limit)));
  echo.command("get <device> <setting>").description(`Read one Echo setting. Choose from ${settings.join(", ")}`)
    .action((device: string, setting: string) => read("echo-read", device, "setting", setting));

  for (const [command, operation, description] of [
    ["remove", "remove", "Remove the Echo from the account"],
    ["disconnect", "disconnect", "Disconnect Bluetooth audio"],
  ] as const) {
    guarded(echo.command(`${command} <device>`).description(`${description} (destructive)`))
      .action((device: string, opts) => write("echo-change", [device, operation], description, opts));
  }

  for (const [command, operation, description] of [
    ["rename", "rename", "Set the Echo name"],
    ["time-zone", "time-zone", "Set the Echo time zone"],
    ["set-wake-word", "wake-word", "Set the Echo wake word"],
    ["pair", "pair", "Connect a Bluetooth device"],
    ["unpair", "unpair", "Unpair a Bluetooth device"],
  ] as const) {
    guarded(echo.command(`${command} <device> <value>`).description(`${description} (destructive)`))
      .action((device: string, value: string, opts) => {
        const target = name(value);
        return write("echo-change", [device, operation, target], `${description} to "${target}"`, opts);
      });
  }

  guarded(echo.command("set <device> <setting> <json-value>")
    .description(`Change an Echo setting. Choose from ${settings.join(", ")} (destructive)`))
    .action((device: string, setting: string, value: string, opts) =>
      write("echo-change", [device, "setting", setting, value], `Update the "${setting}" setting`, opts));
  guarded(echo.command("set-equalizer <device>").description("Set Echo equalizer bands in decibels (destructive)"))
    .requiredOption("--bass <db>").requiredOption("--mid <db>").requiredOption("--treble <db>")
    .action((device: string, opts) => write("echo-change", [device, "equalizer", opts.bass, opts.mid, opts.treble],
      `Set bass to ${opts.bass}, midrange to ${opts.mid}, and treble to ${opts.treble} dB`, opts));
  guarded(echo.command("set-aux <device> <port>").description("Set an analog audio port's direction (destructive)"))
    .addOption(new Option("--direction <direction>", "Port direction").choices(["INPUT", "OUTPUT"]).makeOptionMandatory())
    .action((device: string, port: string, opts) => write("echo-change", [device, "aux", port, opts.direction],
      `Set port "${port}" to ${opts.direction}`, opts));
  guarded(echo.command("set-dnd-schedule <device>").description("Set the Do Not Disturb schedule in UTC (destructive)"))
    .addOption(new Option("--state <state>").choices(["on", "off"]).makeOptionMandatory())
    .option("--start <hh:mm>", "Start time in UTC", "")
    .option("--end <hh:mm>", "End time in UTC", "")
    .action((device: string, opts) => write("echo-change", [device, "dnd-schedule", opts.state, opts.start, opts.end],
      `Turn the schedule ${opts.state}${opts.start && opts.end ? ` from ${opts.start} to ${opts.end} UTC` : ""}`, opts));
}
