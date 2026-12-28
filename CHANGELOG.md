# Changelog

## 0.3.1

- Update the library that keeps your sign-in in the system keychain.

## 0.3.0

- When Amazon refuses a device control, show Amazon's reason, such as `ENDPOINT_UNREACHABLE`.
- Show each smart-home device's Alexa type (`category`, such as `LIGHT` or `SMARTPLUG`) in `devices` and `status`. Routine actions need it.

## 0.2.1

- Install and update with one line, with no Git and no build. See the README.
- Error messages hide sign-in tokens and keys, as well as a password inside an address.

## 0.2.0

- Run the Python tests on GitHub for every change.
- Allow `alexa logout` when read-only mode is on, check `--status` first in `alexa auth`, and drop the dummy redacted `apiKey` field from `alexa auth --json`.
- Validate numeric options (`--seconds`, `--limit`, `--days`) before calling the backend.
- Add the test-isolation suite (`tests/isolation.test.ts`) and align the README and package description with the standard layout.
- Check Alexa devices and groups from `doctor`. Compare brand reports by MAC address and run guarded discovery or stale duplicate removal.
- List and edit group membership and rename smart-home devices from the terminal.

## 0.1.0

- Sign in on Amazon once and run Alexa commands from a terminal.
- Read devices, routines and lists. Control playback and volume, run routines, send announcements and edit list items.
