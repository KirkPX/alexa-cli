# Configuration

Use `alexa config path` to find the settings and `alexa config show` to read them. Use `alexa config set <name> <value>` or `alexa config unset <name>` to change them.

| Setting | Default | Purpose |
| --- | --- | --- |
| `timeoutMs` | 60000 | Time limit for ordinary requests, in milliseconds. |
| `account` | `default` | Local name of the Amazon session to use. |
| `readOnly` | false | Block changes to Alexa and the saved CLI session. |

`ALEXA_CLI_CONFIG_FILE` selects another settings file. `ALEXA_READ_ONLY=1` enables read-only mode and `ALEXA_READ_ONLY=0` overrides the file. The `--read-only` flag takes precedence.

Set `ALEXA_ACCOUNT` to select a session through the environment. The `--account` flag takes precedence over the environment and settings.

The CLI saves sessions in the OS keychain. If it cannot use the keychain, it saves them in `credentials.json`, readable only by your user on macOS and Linux. `ALEXA_CLI_CREDENTIALS_FILE` selects a different fallback file. `ALEXA_CLI_CREDENTIAL_STORE=file` selects file storage directly, and `memory` keeps a session for one invocation only. `ALEXA_CLI_NO_BROWSER=1` selects the terminal sign-in path.
