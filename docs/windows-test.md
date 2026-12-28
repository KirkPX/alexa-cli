# Windows test

Status pending. Run these checks on a Windows computer with PowerShell, Node.js and uv.

1. Install the CLI from the README, open a new terminal, and run `alexa --version` and `alexa doctor`.
2. Run `alexa login` and finish sign-in in your browser.
3. Run `alexa devices` in the terminal and pipe its output to a JSON file.
4. Run a list change with `--dry-run`. Check that the same change with `--read-only --yes` is refused.
5. Run a read command from a checkout in a path that contains a space and a non-English character.
6. Run `alexa logout` and uninstall the CLI.
