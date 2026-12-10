# Changelog

All notable changes to this fork are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow upstream `pyalula` with a fourth component for fork releases.

## [Unreleased]

### Added

- WebSocket heartbeat and automatic reconnect, so the integration recovers after the connection drops ([pschorf/ha-alula#1](https://github.com/pschorf/ha-alula/issues/1)).
- Exit and entry delay status parsed from the partition status.
- Optional local code for arm and disarm, set under **Configure**. Stored as a salted hash and checked in constant time.
- Reauthentication flow when the Alula password changes.
- Diagnostics download with credentials, tokens and identifiers redacted.
- Translated error messages.

### Changed

- Zone polling is turned off automatically for panels that reject zone requests. This removes the 5 second delay and the log warning on every poll on Connect+ panels.

## [0.1.2.1]

### Added

- Arm home, arm away and disarm on Connect+ panels, using `partitionArmingLevelChange` (the command the official Alula Security iOS app sends). Tested on a Connect+ panel with Home Assistant 2026.11.3.
- Automatic fallback to the legacy commands when a panel reports `partitionArmingLevelChange` as unsupported.
- Panel rejections (`nak`) are raised as errors in Home Assistant, with the panel's reason.
- HACS validation, hassfest and pytest in CI.

### Changed

- `pyalula` is bundled in `custom_components/alula/pyalula`. The integration no longer installs anything from PyPI.

### Security

- PINs are masked in debug logs.

[Unreleased]: https://github.com/hareware-labs/ha-alula/compare/v0.1.2.1...HEAD
[0.1.2.1]: https://github.com/hareware-labs/ha-alula/releases/tag/v0.1.2.1
