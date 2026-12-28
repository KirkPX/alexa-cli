# Security policy

Report a vulnerability privately through
[GitHub's security advisory form](https://github.com/KirkPX/alexa-cli/security/advisories/new).
Do not open a public issue. Only the latest release is supported.

## Amazon session storage

- The system keychain stores Alexa sessions under service `alexa-cli`. Each account has its own entry.
- Where the keychain is unavailable, the CLI saves a private `credentials.json` file. On macOS and Linux its mode is 600. On Windows it relies on the profile folder's permissions.
- The CLI migrates the previous default session after it saves and reads back the replacement.
- An `ALEXA_API_KEY` override is temporary unless you explicitly save it with `alexa auth --login`.
- Amazon sign-in uses Amazon's own browser page. The terminal masks the final address, password and authenticator code. Session data reaches the local Python process through a private pipe.
- Run `alexa logout` to remove the session for the selected account.
