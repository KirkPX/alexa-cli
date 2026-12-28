# Agent instructions

Follow [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/cross-platform.md](docs/cross-platform.md).

- Register commands in `src/index.ts`. Load their implementations when called.
- Use `src/client.ts` for the local Python process and `backend/alexa.py` for Alexa operations. Keep SDK versions pinned in the script and the uv lock file.
- Use `src/cli/output.ts` for CLI output and `src/cli/guardrails.ts` for changes.
- Keep authentication data out of command arguments, logs and test fixtures.
- Use test doubles for Amazon calls. Run `npm run typecheck`, `npm test` and `npm run smoke`.
