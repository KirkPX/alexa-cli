# alexa-cli

[![CI](https://github.com/KirkPX/alexa-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/KirkPX/alexa-cli/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Control Amazon Alexa devices, routines, lists, groups, and announcements from a terminal.

```bash
alexa devices                             # every device Alexa knows
alexa routines --json                     # your routines, for a script
alexa volume "Kitchen Echo" 35 --dry-run  # preview a change, send nothing
alexa doctor --json                       # what is wrong, and why
```

After one Amazon sign-in, commands reuse the saved session without an Android phone, emulator,
browser, or Home Assistant. Output is readable at a terminal and JSON in a pipe, every write can
be previewed or blocked, and your session stays in the OS keychain.

Unofficial: this project is not affiliated with Amazon. Automated tests run on macOS, Windows and Linux, but nobody has tried it on a real Windows computer yet.

## Install

You need **Node.js 22.18, 24.11 or newer** and [uv](https://docs.astral.sh/uv/getting-started/installation/)
on your PATH. `uv` finds or installs Python 3.13 or later and the Alexa library from the lock file.

```bash
npm install -g https://github.com/KirkPX/alexa-cli/releases/latest/download/alexa-cli.tgz
```

To update, run the same install line again. `alexa doctor` checks the install and prints the fix
for anything wrong.

On Windows, install Node with `winget install OpenJS.NodeJS.LTS`, install `uv`, then use a **new**
PowerShell window, because an open window keeps the old PATH.

### Install from source

To read or change the code, clone it. This also needs Git (`winget install Git.Git` on Windows).

```bash
cd ~
git clone https://github.com/KirkPX/alexa-cli.git
cd alexa-cli
npm run setup
```

To update it, run `git pull` and `npm run setup` in that folder.

## Sign in

Run `alexa login` in a terminal. Open the Amazon link it prints in any browser and finish the
sign-in steps on Amazon. When the browser reaches Amazon’s final page, copy its address back into
the same terminal. The page can display “Page Not Found” and still have a valid sign-in address.
The prompt hides the address because it contains a one-time authorization code.

```bash
alexa login               # prints the Amazon sign-in URL and reads the final URL
alexa login --paste       # verify and save existing Amazon session JSON from stdin/prompt
alexa login --password    # terminal password and authenticator prompts
alexa logout
```

You can supply password credentials through `ALEXA_EMAIL`, `ALEXA_PASSWORD`, and `ALEXA_OTP`. If
Amazon requests a browser check, use `alexa login`.

For CI and agents, where no keychain exists, set `ALEXA_API_KEY` to a saved session JSON string:

```bash
export ALEXA_API_KEY='<session-json>'
```

```powershell
$env:ALEXA_API_KEY = '<session-json>'
```

The keychain keeps the access token, refresh token, session cookies and ID, and device keys
together. Commands reuse them until renewal is due (using Amazon's expiry or a four-day interval
for cookies without one). Parallel commands share updates through a session lock. On HTTP 401, the
CLI refreshes once and retries once when safe. The CLI honors `Retry-After` on rate limits.

`alexa auth --status` checks the local store. `alexa doctor --json` reuses the saved session. Add
`--read-only --verbose` to make a read with renewal disabled and print auth request counts on stderr.

## Configure

Highest wins:

1. Command flags (for example `--account`)
2. Environment variables (`ALEXA_API_KEY`, `ALEXA_ACCOUNT`, `ALEXA_READ_ONLY`, `ALEXA_CLI_NO_BROWSER`)
3. The settings file, and the keychain for the saved session
4. Built-in defaults

```bash
alexa config path                     # where the settings file lives
alexa config show                     # check the file and print it
alexa config set timeoutMs 90000      # change the request time limit
alexa config set readOnly true        # block every change
alexa config unset readOnly           # remove it
```

On a headless host, set `ALEXA_CLI_NO_BROWSER=1` to use the session paste prompt by default. To
select the private credentials file explicitly, set `ALEXA_CLI_CREDENTIAL_STORE=file` (and
optionally `ALEXA_CLI_CREDENTIALS_FILE`). See [docs/configuration.md](docs/configuration.md) and
[examples/config.json](examples/config.json).

## First command

```bash
alexa devices                  # human-readable in a terminal
alexa routines --json          # machine-readable
alexa lists > lists.json       # JSON when redirected, with no flag
alexa doctor
```

Use the exact name or ID from the list commands.

## Commands

| Command | What it does |
| --- | --- |
| `doctor`, `doctor --repair` | Check Alexa and smart-home devices. Repairs can start discovery or remove a verified stale duplicate. |
| `groups`, `group add <group> <device>`, `group remove <group> <device>` | Read or edit Alexa group membership. |
| `group create <name>`, `group rename <group> <name>`, `group delete <group>` | Manage room and group names. Deletion requires an empty group with no parent or routine references. |
| `rename <device> <new-name>` | Change the name Alexa uses. A future discovery may pick up the name from the device maker. |
| `discover` | Start a scan for smart-home devices without running doctor repairs. |
| `forget <device-id-or-mac>` | Remove one smart-home device by its Alexa ID or MAC address. The device must be out of its Alexa groups and routines. |
| `devices`, `status <device>` | List smart-home devices or read one by name, MAC address or Alexa ID. |
| `on <device>`, `off <device>` | Change power on a device that supports it. |
| `auth`, `whoami` | Check saved session status or confirm the account with Amazon. Use `--account <name>` to select a saved account. |
| `features <device>`, `feature-set <device> <feature> <operation>` | Inspect the controls a device reports and apply one. Use `--data-file` for operations that take settings. |
| `routines`, `run <routine>` | List routines or run one. |
| `ask <device> <text>` | Send a text command as if someone spoke to Alexa. |
| `speak <device> <text>`, `announce <device> <text>` | Make a device speak or play an announcement. |
| `volume <device> <percent>` | Set volume from 0 to 100. |
| `media <device> --action <name>` | Send Play, Pause, Stop, Next, Previous, Rewind or FastForward. |
| `dnd <device> --state <on\|off>`, `restart <device>` | Change Do Not Disturb or restart a device. |
| `lists`, `list items <list>` | Show Alexa lists and their items. |
| `list add`, `list rename`, `list remove`, `list check` | Change list items. Use the command's `--help` for arguments. |

```bash
alexa run "Good morning" --dry-run
alexa volume "Kitchen Echo" 35 --yes
alexa list add Shopping "Coffee" --yes
```

[Capability coverage](docs/coverage.md) records tests and live checks for each command.

### Echo settings and audio

- Use `echo list` for Echo names and IDs. Use `echo preferences <device>`, `echo wifi <device>`, `echo dnd <device>`, and `echo dnd-schedule <device>` to read settings. `echo rename`, `echo remove`, and `echo time-zone` change the selected Echo. `echo set-dnd-schedule <device> --state on --start 03:00 --end 12:00` uses UTC for both times.
- Use `echo wake-word <device>` to see its current and available wake words. Use `echo set-wake-word <device> <word>` to select one.
- Use `echo media`, `echo player`, `echo queue`, and `echo volume` with an Echo name or ID to read playback and volume.
- Use `echo bluetooth <device>` to list paired devices. Use `echo pair <device> <address>`, `echo disconnect <device>`, and `echo unpair <device> <address>` to manage Bluetooth audio.
- Use `echo equalizer <device>`, `echo equalizer-range <device>`, and `echo equalizer-enabled <device>` to inspect sound settings. Use `echo set-equalizer <device> --bass 0 --mid 0 --treble 0 --yes` to set all three bands.
- Use `echo aux <device>` and `echo set-aux <device> <port> --direction INPUT` on an Echo with a configurable analog audio jack. `OUTPUT` is also available.
- Use `echo get <device> <setting>` and `echo set <device> <setting> <json-value>` for individual settings. See `echo set --help` for setting names. Use JSON values such as `false`, `40`, or `'"ON"'`.

### Routines, alerts and media

- Use `routine list`, `routine show <routine>`, and `routine catalog <kind>` to inspect routines and available smart-home, Fire TV, or sound actions. Use `routine create <name> --data-file <path>` or `routine edit <routine> --data-file <path>` with Amazon's routine JSON. Use `routine show --json` to inspect the trigger and sequence format. A new routine defaults to disabled. Use `routine enable`, `routine disable`, and `routine delete` to manage its status. `routine skip`, `routine snooze`, and `routine cancel-override` manage individual scheduled occurrences. Use ISO dates with time zones for the skip and snooze commands.
- Use `alert list --kind alarm|reminder|timer` to get alert IDs. `alert alarm-create`, `alert alarm-edit`, and `alert alarm-enable` use the Echo's local time, such as `2027-01-01T09:00:00`. Use `--sound` for a tone ID or `--recurrence-file` for a repeat rule such as `{"freq":"DAILY"}`. Use `alert alarm-disable` to switch off an alarm and `alert alarm-skip` for one occurrence.
- Use `alert reminder-create <device> <local-date-time> <label>` to set a reminder. `alert reminder-edit` changes its label and `alert reminder-cancel` cancels an occurrence. `alert delete <kind> <id>` removes an alert. `alert timer-create <label> --data-file <path>` accepts the timer data, for example `{"duration":"PT60S"}`. Use `alert timer-pause`, `alert timer-resume`, and `alert timer-cancel` with the household timer ID.
- Use `alert sounds`, `alert default-sound`, `alert alarm-volume`, and `alert ascending` with an Echo name or ID. Use `alert set-default-sound`, `alert set-alarm-volume`, and `alert set-ascending` to change those settings.
- Use `speaker-group list` and `speaker-group candidates` for Alexa multiroom music. Create a group with `speaker-group create <name> <room> <echoes...>`. `speaker-group members` replaces the complete speaker list. `speaker-group rename` and `speaker-group delete` use the group name or ID.
- Use `music providers` for provider IDs and `music play <device> <provider-id> <phrase>` to play music. `music radio-search` finds TuneIn IDs. If Alexa's TuneIn search is unavailable, the CLI queries TuneIn's public directory without Amazon credentials. Use `music iheart-search` for the iHeartRadio catalog. Use `music radio-play`, `music audible`, and `music sound` to play a station, a book, or a sound.
- Use `skill list` for skill IDs, `skill launch <device> <skill-id>` to run a skill, and `skill enable` or `skill disable` to change its availability. If a skill requires provider consent, complete that link in Alexa first. Use `history --days 1 --limit 20` to read recent voice history.

### Smart-home controls and account reads

- Use `endpoint features <device>` to see the operations advertised by a smart-home device. Use `endpoint apply <device> <feature> <operation> --data-file <path>` to send an advertised operation. Use `--instance` when a device reports more than one instance of the same feature. Use `enable <device>` or `disable <device>` to change whether Alexa can control it. Use `scene list` and `scene activate <scene>` for Alexa scenes.
- Use `events --seconds 10` to sample Alexa's event stream. It opens an authenticated connection, collects up to 200 events, and closes the connection at the end of the sample. It does not open a subscription in read-only mode.
- Use `comms household` and `comms identities` to list profiles and communication identities. Use `comms contacts` and `comms conversations` to get contact names and conversation IDs. Add `--identity <id>` when Alexa has several communications identities. Use `comms state` and `comms set-calling`, `comms set-dropin`, and `comms set-announcements` to manage Echo permissions.
- Use `comms send <conversation-id> <text>` and `comms delete <conversation-id>` to change a conversation. `comms call <source-echo> <contact>` and `comms drop-in <source-echo> <destination>` start the call on the source Echo. Use that Echo for the audio.
- Use `calendar accounts`, `calendar events <from> <until>`, and `calendar schedule <from> <until>` to read calendars already linked to Alexa. Enter both dates with a time zone.
- Use `list create`, `list set-name`, `list archive`, `list restore`, and `list delete` for custom Alexa lists. These commands protect the built-in shopping and to-do lists. Use the item commands to change entries in those lists.

Initial device pairing, skill consent linking, and household account settings remain app tasks.

### Diagnose Alexa connections

```bash
alexa doctor --json
alexa doctor --device 00:11:22:33:44:55
alexa doctor --inventory @brand-doctor.json
alexa doctor --repair --dry-run
alexa doctor --repair --yes --wait 30
```

`doctor --json` returns one report with install checks, smart-home devices, and findings. It exits
1 if any check still fails. `--install` runs only the install checks. Use `--inventory @file` or
`--inventory -` to compare a brand doctor report, or an array of reports. This lets Alexa report
devices it has missed. A `null` MAC means Alexa did not expose one. Device MACs in the report use
lowercase letters and colons.

`--repair` asks before starting discovery. It then waits eight seconds by default and reads the
device list again. A stale duplicate requires `--yes`. The CLI only removes an unreachable entry
when Alexa shows an online entry for the same MAC, and the unreachable entry has no known group or
routine references. `--dry-run` reads the report and previews the repairs without applying them.

## Output

Every command prints **human-readable** output in a terminal and **JSON** when the output
is piped or redirected, or when you pass `--json`. A command that fails leaves stdout
empty and prints the reason on stderr.

## Safety

Commands that change Alexa:

- refuse to run in read-only mode (`--read-only`, `ALEXA_READ_ONLY=1`, or `"readOnly": true` in the settings file)
- ask for confirmation, or take `--yes` to skip the question
- never ask in `--json` or non-interactive mode: pass `--yes`
- support `--dry-run` to preview without contacting Amazon

## Troubleshooting

```bash
alexa doctor            # install, settings file, Amazon session, and devices
npm run doctor          # from source: the same check, when the command is not found
```

- **Amazon refuses a saved session**: run `alexa login` again.
- **Ambiguous Alexa name**: list the devices or lists and use the ID.
- **"Invalid settings"**: the settings file has a typo or an unknown key. The message names it.
- **`alexa on PATH: shadowed`**: another program of the same name comes first on your PATH.
- **"running scripts is disabled on this system"** (PowerShell): the execution policy blocks npm's `.ps1` launcher. Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- The CLI uses the same [aioamazondevices library](https://github.com/chemelli74/aioamazondevices) as [Home Assistant's Alexa Devices integration](https://www.home-assistant.io/integrations/alexa_devices). Amazon changes can affect which commands work.

## Uninstall

```bash
alexa logout            # removes the saved session; run this first
npm uninstall -g alexa-cli
```

If you installed from source, delete the `~/alexa-cli` folder too. The settings file stays.
`alexa config path` shows where it is, before you uninstall.

## Develop

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE). To report a security problem, see [SECURITY.md](SECURITY.md).
