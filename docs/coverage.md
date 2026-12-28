152 of 153 covered, 78 proven live

# Alexa capability coverage

A covered row has a documented command and a test that uses fake Alexa data. Writes require confirmation and have a dry run. A live read proves only the named read. The scope follows the Alexa fleet gaps, [alexa-remote2](https://github.com/Apollon77/alexa-remote/blob/master/alexa-remote.js), [AlexaPy](https://alexapy.readthedocs.io/en/stable/), and the Alexa app research. Add a row when a source identifies another user-facing capability.

| Capability | API | Command | Tested with fakes | Proven live |
| --- | --- | --- | --- | --- |
| Amazon sign-in | Cloud | `login` / `login --paste` / `login --password` | Yes | Saved session verified |
| Session renewal | Cloud | `Automatic during account commands` | Yes | Pending |
| Account identity | Cloud | `whoami` | Yes | Yes |
| Smart-home device inventory | Cloud | `devices` | Yes | Yes |
| Smart-home device state | Cloud | `status <device>` | Yes | Yes |
| Device diagnostics | Cloud | `doctor` | Yes | Yes |
| Device discovery | Cloud | `discover` | Yes | Pending |
| Automatic discovery repair | Cloud | `doctor --repair` | Yes | Pending |
| Stale duplicate removal | Cloud | `doctor --repair --yes` | Yes | Pending |
| Smart-home device rename | Cloud | `rename <device> <name>` | Yes | Yes |
| Smart-home device removal | Cloud | `forget <id-or-mac>` | Yes | Yes |
| Smart-home device enable | Cloud | `enable <device>` | Yes | Yes |
| Smart-home device disable | Cloud | `disable <device>` | Yes | Yes |
| Power on | Cloud | `on <device>` | Yes | Yes |
| Power off | Cloud | `off <device>` | Yes | Yes |
| Device feature inventory | Cloud | `endpoint features <device>` | Yes | Yes |
| Invoke a device feature | Cloud | `endpoint apply <device> <feature> <operation>` | Yes | Yes |
| Room and group inventory | Cloud | `groups` | Yes | Yes |
| Add group member | Cloud | `group add <group> <device>` | Yes | Yes |
| Remove group member | Cloud | `group remove <group> <device>` | Yes | Yes |
| Create a room or group | Cloud | `group create <name>` | Yes | Yes |
| Rename a room or group | Cloud | `group rename <group> <name>` | Yes | Yes |
| Delete a room or group | Cloud | `group delete <group>` | Yes | Yes |
| List routines | Cloud | `routine list` | Yes | Yes |
| View routine triggers and actions | Cloud | `routine show <routine>` | Yes | Yes |
| Create a routine | Cloud | `routine create <name> --data-file <path>` | Yes | Yes |
| Edit a routine | Cloud | `routine edit <routine> --data-file <path>` | Yes | Yes |
| Enable a routine | Cloud | `routine enable <routine>` | Yes | Yes |
| Disable a routine | Cloud | `routine disable <routine>` | Yes | Yes |
| Delete a routine | Cloud | `routine delete <routine>` | Yes | Yes |
| Run a routine | Cloud | `run <routine>` | Yes | Accepted, execution unverified |
| Routine skill and action catalogs | Cloud | `routine catalog <kind>` | Yes | Yes |
| List Echo devices | Cloud | `echo list` | Yes | Yes |
| Read Echo device details | Cloud | `device <name>` | Yes | Yes |
| Rename an Echo | Cloud | `echo rename <device> <name>` | Yes | Pending |
| Remove an Echo from the account | Cloud | `echo remove <device>` | Yes | Pending |
| Echo preferences | Cloud | `echo preferences <device>` | Yes | Yes |
| Echo time zone | Cloud | `echo time-zone <device> <zone>` | Yes | Pending |
| Read Echo wake words | Cloud | `echo wake-word <device>` | Yes | Yes |
| Change an Echo wake word | Cloud | `echo set-wake-word <device> <word>` | Yes | Pending |
| Echo Wi-Fi details | Cloud | `echo wifi <device>` | Yes | Yes |
| Read DND state | Cloud | `echo dnd <device>` | Yes | Yes |
| Set DND state | Cloud | `dnd <device> --state <state>` | Yes | Pending |
| Read DND schedule | Cloud | `echo dnd-schedule <device>` | Yes | Yes |
| Set DND schedule | Cloud | `echo set-dnd-schedule <device> --state <state>` | Yes | Pending |
| Restart an Echo | Cloud | `restart <device>` | Yes | Pending |
| Media state | Cloud | `echo media <device>` | Yes | Yes |
| Current player | Cloud | `echo player <device>` | Yes | Yes |
| Player queue | Cloud | `echo queue <device>` | Yes | Yes |
| Media playback controls | Cloud | `media <device> --action <action>` | Yes | Pending |
| Read Echo volume | Cloud | `echo volume <device>` | Yes | Yes |
| Set Echo volume | Cloud | `volume <device> <percent>` | Yes | Pending |
| Speak text on Echo | Cloud | `speak <device> <text>` | Yes | Pending |
| Household announcement | Cloud | `announce <device> <text>` | Yes | Pending |
| Send a text command | Cloud | `ask <device> <text>` | Yes | Pending |
| List paired Bluetooth devices | Cloud | `echo bluetooth <device>` | Yes | Yes |
| Pair or connect a Bluetooth speaker | Cloud | `echo pair <device> <address>` | Yes | Pending |
| Disconnect Bluetooth audio | Cloud | `echo disconnect <device>` | Yes | Pending |
| Unpair Bluetooth device | Cloud | `echo unpair <device> <address>` | Yes | Pending |
| Read equalizer | Cloud | `echo equalizer <device>` | Yes | Yes |
| Read supported equalizer range | Cloud | `echo equalizer-range <device>` | Yes | Yes |
| Read equalizer availability | Cloud | `echo equalizer-enabled <device>` | Yes | Yes |
| Set equalizer bands | Cloud | `echo set-equalizer <device> --bass <db> --mid <db> --treble <db>` | Yes | Pending |
| Read analog audio port state | Cloud | `echo aux <device>` | Yes | Available Echo returned HTTP 400 |
| Change analog audio port direction | Cloud | `echo set-aux <device> <port> --direction <direction>` | Yes | Pending |
| Read connected speaker selection | Cloud | `echo get <device> connectedSpeakerOption` | Yes | Yes |
| Change connected speaker selection | Cloud | `echo set <device> connectedSpeakerOption <json>` | Yes | Pending |
| List speaker groups | Cloud | `speaker-group list` | Yes | Yes |
| Create a speaker group | Cloud | `speaker-group create <name> <room> <devices...>` | Yes | Pending |
| Change speaker group membership | Cloud | `speaker-group members <group> <devices...>` | Yes | Pending |
| Rename a speaker group | Cloud | `speaker-group rename <group> <name>` | Yes | Pending |
| Delete a speaker group | Cloud | `speaker-group delete <group>` | Yes | Pending |
| List music services | Cloud | `music providers` | Yes | Yes |
| Play from a music service | Cloud | `music play <device> <provider-id> <phrase>` | Yes | Pending |
| Search radio stations | Cloud | `music radio-search <phrase>` | Yes | Yes |
| Play a radio station | Cloud | `music radio-play <device> <station-id>` | Yes | Pending |
| Play an audiobook | Cloud | `music audible <device> <book>` | Yes | Pending |
| List reminders | Cloud | `alert list --kind reminder` | Yes | Yes |
| Create reminder | Cloud | `alert reminder-create <device> <time> <label>` | Yes | Pending |
| Edit reminder | Cloud | `alert reminder-edit <id> <label>` | Yes | Pending |
| Delete reminder | Cloud | `alert delete reminder <id>` | Yes | Pending |
| List alarms | Cloud | `alert list --kind alarm` | Yes | Yes |
| Create alarm | Cloud | `alert alarm-create <device> <time>` | Yes | Pending |
| Edit alarm | Cloud | `alert alarm-edit <id> <time>` | Yes | Pending |
| Delete alarm | Cloud | `alert delete alarm <id>` | Yes | Pending |
| List timers | Cloud | `alert list --kind timer` | Yes | Yes |
| Create timer | Cloud | `alert timer-create <label> --data-file <path>` | Yes | Pending |
| Cancel timer | Cloud | `alert timer-cancel <id>` / `alert delete timer <id>` | Yes | Pending |
| List available alarm and timer sounds | Cloud | `alert sounds <device> --kind <kind>` | Yes | Yes |
| Read alarm volume | Cloud | `alert alarm-volume <device>` | Yes | Yes |
| Set alarm volume | Cloud | `alert set-alarm-volume <device> <percent>` | Yes | Pending |
| Read default notification sound | Cloud | `alert default-sound <device> --kind <kind>` | Yes | Yes |
| Set default notification sound | Cloud | `alert set-default-sound <device> <id>` | Yes | Pending |
| Read escalating alarm setting | Cloud | `alert ascending <device>` | Yes | Yes |
| Set escalating alarm setting | Cloud | `alert set-ascending <device> --state <state>` | Yes | Pending |
| Voice history | Cloud | `history --days <days> --limit <count>` | Yes | Yes |
| List installed skills | Cloud | `skill list` | Yes | Yes |
| Launch a skill | Cloud | `skill launch <device> <skill-id>` | Yes | Pending |
| Enable a skill | Cloud | `skill enable <skill>` | Yes | Pending |
| Disable a skill | Cloud | `skill disable <skill>` | Yes | Pending |
| List household members and communication identities | Cloud | `comms household` / `comms identities` | Yes | Yes |
| List contacts | Cloud | `comms contacts` | Yes | Yes |
| List conversations | Cloud | `comms conversations` | Yes | Yes |
| Send a message | Cloud | `comms send <conversation-id> <text>` | Yes | Pending |
| Delete a conversation | Cloud | `comms delete <conversation-id>` | Yes | Pending |
| Read Echo communications settings | Cloud | `comms state <device>` | Yes | Yes |
| Change Echo calling permission | Cloud | `comms set-calling <device> --state <state>` | Yes | Pending |
| Change Echo Drop In permission | Cloud | `comms set-dropin <device> --state <state>` | Yes | Pending |
| Change Echo announcement permission | Cloud | `comms set-announcements <device> --state <state>` | Yes | Pending |
| Start a Drop In | Cloud | `comms drop-in <source-echo> <destination>` | Yes | Pending |
| Start a call | Cloud | `comms call <source-echo> <contact>` | Yes | Pending |
| List shopping and to-do lists | Cloud | `lists` | Yes | Yes |
| Read list items | Cloud | `list items <list>` | Yes | Yes |
| Add list item | Cloud | `list add <list> <name>` | Yes | Yes |
| Rename list item | Cloud | `list rename <list> <item> <name>` | Yes | Yes |
| Remove list item | Cloud | `list remove <list> <item>` | Yes | Yes |
| Complete or reopen list item | Cloud | `list check <list> <item> --state <state>` | Yes | Yes |
| Echo device onboarding and Wi-Fi provisioning | Local and cloud | — | No | Needs a spare Echo in setup mode |
| Alexa live event stream | Cloud | `events --seconds <count>` | Yes | Connected, no event received |
| Skip a routine occurrence | Cloud | `routine skip <routine> <control-id> <from> <until>` | Yes | Amazon server error |
| Snooze a routine occurrence | Cloud | `routine snooze <routine> <control-id> <occurrence> <run-at>` | Yes | Amazon server error |
| Cancel a routine override | Cloud | `routine cancel-override <routine> <control-id>` | Yes | Pending |
| Cancel reminder occurrence | Cloud | `alert reminder-cancel <id>` | Yes | Pending |
| Enable alarm | Cloud | `alert alarm-enable <id> <time>` | Yes | Pending |
| Disable alarm | Cloud | `alert alarm-disable <id>` | Yes | Pending |
| Skip alarm occurrence | Cloud | `alert alarm-skip <id>` | Yes | Pending |
| List compatible multiroom speakers | Cloud | `speaker-group candidates` | Yes | Yes |
| Play an Alexa sound | Cloud | `music sound <device> <sound-id>` | Yes | Pending |
| List smart-home scenes | Cloud | `scene list` | Yes | Yes |
| Activate a smart-home scene | Cloud | `scene activate <scene>` | Yes | Pending |
| List linked calendars | Cloud | `calendar accounts` | Yes | Yes |
| Read calendar events | Cloud | `calendar events <from> <until>` | Yes | Yes |
| Read Alexa schedule | Cloud | `calendar schedule <from> <until>` | Yes | Yes |
| Create custom shopping list | Cloud | `list create <name>` | Yes | Yes |
| Rename custom shopping list | Cloud | `list set-name <list> <name>` | Yes | Yes |
| Archive custom shopping list | Cloud | `list archive <list>` | Yes | Yes |
| Restore custom shopping list | Cloud | `list restore <list>` | Yes | Yes |
| Delete custom shopping list | Cloud | `list delete <list>` | Yes | Yes |
| Read Follow-up Listening | Cloud | `echo get <device> attentionSpan` | Yes | Yes |
| Change Follow-up Listening | Cloud | `echo set <device> attentionSpan <json>` | Yes | Pending |
| Read Alexa Gestures | Cloud | `echo get <device> alexaGestures` | Yes | Yes |
| Change Alexa Gestures | Cloud | `echo set <device> alexaGestures <json>` | Yes | Pending |
| Read Echo display power | Cloud | `echo get <device> displayPower` | Yes | Available Echo returned HTTP 400 |
| Change Echo display power | Cloud | `echo set <device> displayPower <json>` | Yes | Pending |
| Read adaptive Echo brightness | Cloud | `echo get <device> adaptiveBrightness` | Yes | Available Echo returned HTTP 400 |
| Change adaptive Echo brightness | Cloud | `echo set <device> adaptiveBrightness <json>` | Yes | Pending |
| Read Echo brightness | Cloud | `echo get <device> brightness` | Yes | Available Echo returned HTTP 400 |
| Change Echo brightness | Cloud | `echo set <device> brightness <json>` | Yes | Pending |
| Read Echo clock format | Cloud | `echo get <device> timeFormat` | Yes | Yes |
| Change Echo clock format | Cloud | `echo set <device> timeFormat <json>` | Yes | Pending |
| Pause a household timer | Cloud | `alert timer-pause <id>` | Yes | Pending |
| Resume a household timer | Cloud | `alert timer-resume <id>` | Yes | Pending |
| Search iHeartRadio stations | Cloud | `music iheart-search <phrase>` | Yes | Yes |

## Known limits

- An Echo without a display or an analog jack returns HTTP 400 for display and jack reads.
- Event subscriptions need an active access token, so they are unavailable in read-only mode.
- WiZ exports rooms as devices during Alexa discovery. If a WiZ room has the same name as an Alexa group, remove the virtual room from Alexa or rename it in WiZ. See the [WiZ Alexa guide](https://faq.wizconnected.com/hc/en/7-wiz-v2/faq/540-alexa/).
