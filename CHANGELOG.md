# Changelog

All notable changes to this fork are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow upstream `pyalula` with a fourth component for fork releases.

## [Unreleased]

## [0.1.2.2] - 2026-12-10

### Changed
- Listed as "Alula / Cove Security" so the integration can be found by either name. Cove Security systems run on Alula Connect+ hardware; arm, disarm and status are verified on a Cove system.

## [0.1.2.1]

First release of this fork. Changes are relative to upstream [pschorf/ha-alula](https://github.com/pschorf/ha-alula) v0.1.1.

### Added
- Ready to arm, low battery and system trouble binary sensors from the panel's partition status.
- Arm home, arm away and disarm on Connect+ panels, using `partitionArmingLevelChange` (the command the official Alula app sends). Verified on a Connect+ panel. Arm night is implemented but not verified on hardware.
- Fallback to the legacy commands when a panel reports `partitionArmingLevelChange` as unsupported: `writeMfd armingLevel` to arm, and `changeArmingLevelUsingCode` to disarm when a code was entered.
- Panel rejections (`nak`) are raised as errors in Home Assistant, with the panel's reason.
- Arming, Pending and Triggered states from the panel's partition status (exit delay, entry delay, zones in alarm). Pending and Triggered only apply while armed.
- Optional local alarm code under **Configure**: 4 to 12 digits, stored as a salted PBKDF2 hash, checked in constant time. **Require the code to arm** makes it apply to arming too.
- Reauthentication when Alula rejects the stored password, and a **Reconfigure** step to change the password or panel.
- Diagnostics download with credentials, tokens and identifiers redacted.
- Translated error messages.
- CI: HACS validation, hassfest, library tests, and Home Assistant integration tests.

### Changed

- Minimum Home Assistant version is 2026.11.0.
- `pyalula` is bundled in `custom_components/alula/pyalula`. The integration no longer installs anything from PyPI.
- Zone requests stop for the session after a panel rejects all of them. On Connect+ this removes the 5 second wait and the log warning on every poll, and no zone entities are created.
- Zone unique IDs include the panel ID, so two panels no longer collide. Existing entity IDs are kept.
- Config entries created by upstream get a unique ID (the account email, lowercased) so duplicate detection and reauthentication work.

### Fixed
- A command the panel never confirms is reported as an error instead of success.
- Commands wait for the WebSocket handshake to finish before sending.
- A Panel ID that is not on the account is rejected instead of silently using the first panel.
- An unrecognized arm state shows as Unknown instead of Disarmed.
- Stale partition status is ignored, so Arming or Triggered cannot stick after a lost connection.
- Concurrent legacy commands no longer share a request ID.
- An expired token during a command signs in again and retries once instead of asking to re-authenticate.
- Reconfigure works for entries created by upstream.
- A connection lost after a command was sent is reported as unconfirmed, not failed.
- A closed client cannot be reopened by a late re-login, so no stray connection is left after unloading.
- The integration stops updating after the WebSocket drops ([pschorf/ha-alula#1](https://github.com/pschorf/ha-alula/issues/1)). The WebSocket now sends a heartbeat and reconnects on the next poll or command.
- Commands waiting for a reply fail at once when the WebSocket drops, instead of waiting for the timeout.
- An expired or revoked token triggers one sign-in with the stored credentials before Home Assistant asks for reauthentication. Concurrent token refreshes are serialized.

### Security
- Diagnostics redact the panel and zone names.
- PINs and access and refresh tokens are masked in logs.

[Unreleased]: https://github.com/hareware-labs/ha-alula/compare/v0.1.2.2...HEAD
[0.1.2.2]: https://github.com/hareware-labs/ha-alula/compare/v0.1.2.1...v0.1.2.2
[0.1.2.1]: https://github.com/hareware-labs/ha-alula/releases/tag/v0.1.2.1
