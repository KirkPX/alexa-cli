import { Command, Option } from "commander";
import type { Actions } from "./echo-commands.js";
import { parseId } from "./parse.js";

export function registerMediaCommands(program: Command, { read, write, guarded, name }: Actions) {
  const audio = program.command("speaker-group").description("Manage Alexa multiroom music groups");
  audio.command("list").description("List multiroom music groups").action(() => read("speaker-groups-read", "list"));
  audio.command("candidates").description("List compatible speakers").action(() => read("speaker-groups-read", "candidates"));
  guarded(audio.command("create <name> <room> <devices...>").description("Create a multiroom music group (destructive)"))
    .action((selection: string, room: string, devices: string[], opts) =>
      write("speaker-groups-change", [name(selection), "create", room, ...devices],
        `Create a speaker group in "${room}" with ${devices.join(", ")}`, opts));
  guarded(audio.command("rename <group> <name>").description("Rename a multiroom music group (destructive)"))
    .action((selection: string, next: string, opts) =>
      write("speaker-groups-change", [selection, "rename", name(next)], `Set the group name to "${next}"`, opts));
  guarded(audio.command("members <group> <devices...>").description("Replace all speakers in a multiroom group (destructive)"))
    .action((selection: string, devices: string[], opts) =>
      write("speaker-groups-change", [selection, "members", ...devices], `Set the complete speaker list to ${devices.join(", ")}`, opts));
  guarded(audio.command("delete <group>").description("Delete a multiroom music group (destructive)"))
    .action((selection: string, opts) => write("speaker-groups-change", [selection, "delete"], "Delete the speaker group", opts));

  const music = program.command("music").description("Find and play music and radio");
  music.command("providers").description("List music providers").action(() => read("media-read", "providers"));
  guarded(music.command("play <device> <provider-id> <phrase>").description("Play music from one provider (destructive)"))
    .action((device: string, provider: string, phrase: string, opts) =>
      write("music-play", [device, provider, name(phrase)], `Play music from "${provider}"`, opts));
  music.command("radio-search <phrase>").description("Search the TuneIn radio catalog")
    .action((phrase: string) => read("media-read", "radio-search", name(phrase)));
  music.command("iheart-search <phrase>").description("Search the public iHeartRadio catalog")
    .action((phrase: string) => read("media-read", "iheart-search", name(phrase)));
  guarded(music.command("radio-play <device> <station-id>").description("Play a TuneIn station (destructive)"))
    .addOption(new Option("--kind <kind>").choices(["station", "show"]).default("station"))
    .action((device: string, station: string, opts) =>
      write("radio-play", [device, opts.kind, name(station)], `Play TuneIn ${opts.kind} "${station}"`, opts));
  guarded(music.command("sound <device> <sound-id>").description("Play an Alexa sound (destructive)"))
    .action((device: string, sound: string, opts) => write("sound-play", [device, sound], `Play sound "${sound}"`, opts));
  guarded(music.command("audible <device> <book>").description("Play an Audible book (destructive)"))
    .action((device: string, book: string, opts) => write("audible-play", [device, name(book)], "Play the selected Audible book", opts));
  program.command("history").description("Read Alexa voice history for this account")
    .option("--days <days>", "Number of days to read", parseId, 1)
    .option("--limit <count>", "Maximum number of records", parseId, 20)
    .action((opts) => read("voice-history", String(opts.days), String(opts.limit)));

  const skill = program.command("skill").description("List and launch Alexa skills");
  skill.command("list").description("List Alexa skills").action(() => read("media-read", "skills"));
  guarded(skill.command("launch <device> <skill-id>").description("Launch an Alexa skill (destructive)"))
    .action((device: string, id: string, opts) => write("skill-launch", [device, id], `Launch skill "${id}"`, opts));
  for (const action of ["enable", "disable"] as const) {
    guarded(skill.command(`${action} <skill>`).description(`${action} an Alexa skill (destructive)`))
      .addOption(new Option("--stage <stage>").choices(["live", "development"]).default("live"))
      .action((id: string, opts) => write("skill-change", [id, action === "enable", opts.stage], `${action} the Alexa skill`, opts));
  }

  const comms = program.command("comms").description("Manage Echo communications");
  for (const action of ["household", "identities", "contacts", "conversations"] as const) {
    comms.command(action).description(`List Alexa ${action}`)
      .option("--identity <id>", "Use one Alexa communications identity", "")
      .action((opts) => read("comms-read", action, opts.identity));
  }
  comms.command("state <device>").description("Read the Echo communications settings")
    .action((device: string) => read("comms-state", device));
  for (const key of ["calling", "announcements", "dropin"] as const) {
    const states = key === "dropin" ? ["all", "home", "off"] : ["on", "off"];
    guarded(comms.command(`set-${key} <device>`).description(`Change the Echo ${key} setting (destructive)`))
      .addOption(new Option("--state <state>").choices(states).makeOptionMandatory())
      .action((device: string, opts) => write(`comms-${key}`, [device, opts.state], `Set ${key} to ${opts.state}`, opts));
  }
  guarded(comms.command("send <conversation-id> <text>").description("Send text in one Alexa conversation (destructive)"))
    .option("--identity <id>", "Use one Alexa communications identity", "")
    .action((id: string, text: string, opts) => write("comms-change", [id, "send", opts.identity, name(text)], "Send the Alexa text message", opts));
  guarded(comms.command("delete <conversation-id>").description("Delete one Alexa conversation (destructive)"))
    .option("--identity <id>", "Use one Alexa communications identity", "")
    .action((id: string, opts) => write("comms-change", [id, "delete", opts.identity], "Delete the Alexa conversation", opts));
  for (const action of ["call", "drop-in"] as const) {
    guarded(comms.command(`${action} <source-echo> <destination>`).description(`Start ${action} from an Echo (destructive)`))
      .option("--identity <id>", "Use one Alexa communications identity", "")
      .action((echo: string, destination: string, opts) => write("comms-start", [echo, action, name(destination), opts.identity],
        `Start ${action} to "${destination}"`, opts));
  }
}
