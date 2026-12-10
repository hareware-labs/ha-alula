<p align="center">
  <img src="custom_components/alula/brand/logo@2x.png" alt="Alula logo" width="256">
</p>

# Alula / Cove Security for Home Assistant

Arm, disarm and monitor Alula alarm panels (Connect+, Helix) from Home Assistant through the Alula cloud. Works with **Cove Security** systems, which run on Alula Connect+ hardware.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hareware-labs/ha-alula)
[![GitHub release](https://img.shields.io/github/v/release/hareware-labs/ha-alula)](https://github.com/hareware-labs/ha-alula/releases)
[![Validate](https://img.shields.io/github/actions/workflow/status/hareware-labs/ha-alula/validate.yml?label=validate)](https://github.com/hareware-labs/ha-alula/actions/workflows/validate.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.11%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![License: MIT](https://img.shields.io/github/license/hareware-labs/ha-alula)](LICENSE)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=hareware-labs&repository=ha-alula&category=integration)
[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=alula)

> [!NOTE]
> This is a maintained fork of [pschorf/ha-alula](https://github.com/pschorf/ha-alula). It adds arm and disarm for Connect+ panels, including Cove Security systems. See [Relationship to upstream](#relationship-to-upstream).

![Alarm panel card in Home Assistant showing the Alula panel with arm and disarm buttons](docs/images/alarm-panel-card.png)

## Contents

- [Features](#features)
- [Supported panels](#supported-panels)
- [Installation](#installation)
- [Configuration](#configuration)
- [Options: alarm code](#options-alarm-code)
- [Entities](#entities)
- [Actions](#actions)
- [Automation example](#automation-example)
- [Security notes](#security-notes)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)
- [Relationship to upstream](#relationship-to-upstream)
- [Contributing](#contributing) · [Credits](#credits) · [Disclaimer](#disclaimer) · [License](#license)

## Features

| Feature | Status |
|---|---|
| Arm home, arm away, disarm | Verified on a Connect+ panel |
| Arm night | Implemented, not verified on hardware |
| Arming, Pending and Triggered states from the panel's exit delay, entry delay and alarm status | Partition status verified on a Connect+ panel |
| Ready to arm, low battery and system trouble sensors | Verified on a Connect+ panel |
| Panel rejections (`nak`) shown as errors with the panel's reason | Verified on a Connect+ panel |
| Fallback to legacy commands on panels that don't support `partitionArmingLevelChange` | Implemented, not verified by this fork |
| Optional local alarm code, stored as a salted hash | Implemented |
| Reauthentication and reconfiguration from the UI | Implemented |
| Diagnostics download with sensitive data redacted | Implemented |
| WebSocket heartbeat and automatic reconnect | Implemented |
| PINs and tokens masked in logs | Implemented |
| No PyPI dependency (`pyalula` is bundled) | Implemented |

Changes per version are in the [changelog](CHANGELOG.md).

## Supported panels

| Panel | Arm / disarm | Partition status | Zone sensors |
|---|---|---|---|
| **Connect+** | Verified on real hardware. | Verified. | None. The panel rejects zone status requests, so no zone entities are created. |
| **Cove Security** (Connect+ hardware) | Verified on a Cove system. | Verified. | None, same as Connect+. |
| **Helix** and others | Legacy command fallback. Not verified by this fork. | Used if the panel answers. | Created per zone when the panel reports them (upstream behavior). Not verified by this fork. |

Other security companies that resell Alula panels under their own brand should work the same way if their system uses the Alula cloud. Only partition 1 is controlled. If you have tested another panel or a multi-partition setup, [open an issue](https://github.com/hareware-labs/ha-alula/issues) with the result.

## Installation

Requires Home Assistant 2026.11 or newer. From that version, HACS is built in as **Settings > Marketplace**.

### Marketplace (recommended)

This repository is not in the default catalog, so add it by URL.

1. Click the **Open your Home Assistant instance** button above. Or open **Settings > Marketplace** and add `https://github.com/hareware-labs/ha-alula` as a custom repository of type **Integration**.
2. Select **Alula** and install it.
3. Restart Home Assistant.

### Manual

1. Download the source archive from the [latest release](https://github.com/hareware-labs/ha-alula/releases/latest).
2. Copy `custom_components/alula` into `<config>/custom_components/`.
3. Restart Home Assistant.

## Configuration

Go to **Settings > Devices & services > Add integration > Alula**, or use the **Start setting up a new integration** button above.

![Connect to Alula setup dialog with Email, Password and Panel ID fields](docs/images/config-flow.png)

| Field | Required | Description |
|---|---|---|
| Email | Yes | The email address you use to sign in to the Alula app. Cove customers: use the credentials for your Alula account. |
| Password | Yes | Your Alula account password. |
| Panel ID | No | Only needed if your account has multiple panels. Found in the Alula app under device settings. Blank uses the first panel on the account. An ID that is not on the account is rejected. |

Each Alula account can be added once.

| Task | How |
|---|---|
| Change the password or panel | **Settings > Devices & services > Alula > ⋮ > Reconfigure**. The email must stay the same. |
| Password changed in the Alula app | Home Assistant shows **Re-authenticate Alula**. Enter the current password. |

## Options: alarm code

Alula authorizes arm and disarm through your account, so by default no code is asked for and no keypad is shown, as in the official app. To require a code in Home Assistant, open **Settings > Devices & services > Alula > Configure**.

![Alarm code options dialog with New code, Require the code to arm and Remove the code](docs/images/options-flow.png)

| Option | Default | Description |
|---|---|---|
| New code | Empty | 4 to 12 digits. Leave blank to keep the current code. |
| Require the code to arm | Off | Off: the code is only needed to disarm. Needs a code to be set. |
| Remove the code | Off | Shown only when a code is set. Removes it, so no code is asked for. |

- The code is checked by Home Assistant before any command is sent. Only a salted PBKDF2 hash is stored.
- With a code set, the alarm card shows a numeric keypad. A wrong or missing code fails with `Invalid or missing alarm code for <entity_id>.`
- **Panels that reject the account-based disarm:** set the code to your panel user code. If the panel reports `partitionArmingLevelChange` as unsupported, the entered code is sent to the panel as its PIN (legacy disarm).
- Saving the options reloads the integration.

## Entities

One device per panel, named after the panel in the Alula app.

![Alula device page with the alarm control panel entity](docs/images/device-page.png)

| Entity | Description |
|---|---|
| `alarm_control_panel.<panel_name>` | Arm state of partition 1. Supports arm home, arm away and arm night. |
| `binary_sensor.<panel_name>_ready_to_arm` | On when the panel reports it is ready to arm. |
| `binary_sensor.<panel_name>_battery` | On when any zone reports a low battery. Diagnostic. |
| `binary_sensor.<panel_name>_system_trouble` | On when the panel reports a system trouble condition. Diagnostic. |
| `binary_sensor.<panel_name>_<zone_name>` | One per zone, on when the zone is open. Attribute `bypassed`. Device class from the zone type: door, window, motion, smoke, CO, vibration (glass break), opening (other). Added as zones appear. Not created on Connect+. |

### Alarm states

| State | When |
|---|---|
| Disarmed | The Alula cloud reports `disarm`. |
| Unknown | The Alula cloud reports a value the integration does not recognize. A warning is logged once per value. |
| Armed home / Armed away / Armed night | The Alula cloud reports `stay` / `away` / `night`. |
| Arming | The panel reports an exit delay. |
| Pending | The panel reports an entry delay while armed. |
| Triggered | The Alula cloud reports `triggered`, or the panel reports zones in alarm while armed. |

Arming, Pending, the zone-alarm case of Triggered, and the three status sensors need the panel to answer partition status requests (Connect+ does). The status sensors are created the first time it answers and are unavailable while the status is stale. Status older than two polls is ignored. Pending and Triggered are only shown while armed, so an alarm-memory flag left after disarming does not show as Triggered.

Status is polled every 30 seconds. Panels that push keypad events trigger an immediate refresh when the arm state changes.

## Actions

The integration uses the standard alarm panel actions and adds no custom ones.

| Action | Panel command |
|---|---|
| `alarm_control_panel.alarm_arm_home` | Arm stay |
| `alarm_control_panel.alarm_arm_away` | Arm away |
| `alarm_control_panel.alarm_arm_night` | Arm night |
| `alarm_control_panel.alarm_disarm` | Disarm |

If the panel rejects a command, the action fails with the panel's reason, for example `Alula could not arm away: Panel rejected partitionArmingLevelChange: <reason>`.

## Automation example

Arm away when everyone has left:

```yaml
automation:
  - alias: "Arm alarm when everyone leaves"
    triggers:
      - trigger: state
        entity_id: zone.home
        to: "0"
        for: "00:05:00"
    conditions:
      - condition: state
        entity_id: alarm_control_panel.alula_panel
        state: disarmed
    actions:
      - action: alarm_control_panel.alarm_arm_away
        target:
          entity_id: alarm_control_panel.alula_panel
```

Replace `alarm_control_panel.alula_panel` with your entity ID. If you set a code and **Require the code to arm**, add `data: {code: "..."}` to the action.

## Security notes

- **The Alula account is the authorization.** Like the official app, the integration sends no PIN to arm or disarm. Anyone who can sign in to the Alula account can disarm the panel.
- **Home Assistant access is alarm access.** Any user, dashboard, voice assistant or automation that can reach the alarm entity can disarm it. Set an [alarm code](#options-alarm-code) and limit who can reach the entity.
- **The alarm code** is stored only as a salted hash and checked locally. It leaves Home Assistant only as the panel PIN in the legacy disarm fallback.
- **Credentials** (email and password) are stored in the Home Assistant config entry, as with other cloud integrations.
- **Logs** mask PINs and access tokens, but debug logs still contain account and panel identifiers. Redact them before sharing.

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| `Alula could not <action>: Panel rejected ...: <reason>` | The panel rejected the command (`nak`). | Fix the reason (for example close an open zone) and retry. Check that the same action works in the Alula app. |
| `Alula could not <action>: Alula WebSocket connection lost` | The connection to the Alula cloud dropped during the command. | Retry. The connection is re-opened on the next command or poll. |
| `Invalid or missing alarm code for <entity_id>.` | A local code is set and was not entered correctly. | Enter the code, or remove it under [options](#options-alarm-code). |
| Disarm fails on an older panel with `Unsupported command` | The panel needs a PIN for disarm. | Set the alarm code to your panel user code. |
| No zone sensors | Connect+ panels reject zone status requests. The log shows `Panel <id> rejected all <n> zone requests (...); zone polling is disabled for this session` once. | Expected on Connect+. Arm and disarm are not affected. |
| `The panel did not confirm the command. Check the alarm state.` | The panel did not answer within 10 seconds. The command may still have taken effect. | Check the alarm state before retrying. If it keeps happening, check the panel's connection in the Alula app. |
| `The configured Panel ID is not on the Alula account.` | The saved Panel ID is not on the account. Setup stops instead of retrying. | Use **⋮ > Reconfigure** to correct it, or clear it to use the first panel. |
| Home Assistant asks to re-authenticate | Alula rejected the stored password, even after one automatic sign-in retry. | Enter the current password. |
| Setup: `Invalid email or password. Please check your credentials.` | Wrong credentials. | Sign in to the Alula app with the same email and password. |
| Setup: `Could not connect to the Alula API. Please check your internet connection.` | Home Assistant cannot reach the Alula cloud. | Check DNS and outbound HTTPS to `api.alula.net` and `api.alulaprod.com`. |

### Debug logging

Go to **Settings > Devices & services > Alula > ⋮ > Enable debug logging**, reproduce the problem, then disable it to download the log. Or add this to `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.alula: debug
```

Before posting logs, replace email addresses, account IDs and panel IDs with placeholders.

### Diagnostics

Go to **Settings > Devices & services > Alula > ⋮ > Download diagnostics** and attach the file to your issue. Credentials, tokens, account and panel identifiers, the code hash, and address and device details are redacted. Review the file before sharing.

## How it works

The integration uses the same Alula cloud API as the official app. It never connects to the panel directly.

```mermaid
sequenceDiagram
    participant HA as Home Assistant
    participant Cloud as Alula cloud
    participant Panel as Alarm panel
    HA->>Cloud: Sign in (REST)
    loop Every 30 s
        HA->>Cloud: Arm state (REST)
        HA->>Cloud: Partition and zone status (WebSocket)
    end
    HA->>Cloud: partitionArmingLevelChange (WebSocket)
    Cloud->>Panel: Command
    Panel-->>Cloud: ack or nak
    Cloud-->>HA: ack or nak
    Panel-->>Cloud: Keypad event (if supported)
    Cloud-->>HA: Push, triggers refresh
```

| Part | Behavior |
|---|---|
| Arm state | REST (`api.alula.net`) is the source of truth. Partition status from the WebSocket (`api.alulaprod.com`) refines it to Arming, Pending or Triggered. |
| Commands | Sent over the WebSocket as `partitionArmingLevelChange`, the command the official app uses. If the panel reports it as unsupported, arm falls back to `writeMfd armingLevel`, and disarm to `changeArmingLevelUsingCode` when a code was entered. |
| Replies | Awaited for up to 10 seconds. A `nak` becomes an error in Home Assistant. |
| Zones | Requested each poll until the panel rejects every zone request. After that, zones are not requested again until the integration reloads. |
| Connection | WebSocket ping every 30 seconds. A socket with no pong within 15 seconds is closed, pending commands fail at once, and the next poll or command reconnects. |
| Tokens | Refreshed 5 minutes before expiry, one refresh at a time. If a token is rejected, the integration signs in again once with the stored credentials before asking you to re-authenticate. |
| Library | `pyalula` is bundled in `custom_components/alula/pyalula`. Nothing is installed from PyPI. |

## Relationship to upstream

This fork exists because Connect+ panels ignore the legacy arm commands upstream uses. The fix is proposed upstream as [pschorf/ha-alula#4](https://github.com/pschorf/ha-alula/pull/4).

Upgrading from upstream keeps your config entry and entity IDs. To switch back once upstream ships the fix, remove this repository from the Marketplace, add `pschorf/ha-alula`, install it and restart. Both use the `alula` domain. The alarm code option exists only in this fork.

## Contributing

Bug reports, test results from other panels, and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Credits

Written by [Paul Schorfheide](https://github.com/pschorf), who reverse-engineered the Alula API and wrote `pyalula` and the original integration. This fork is maintained by [hareware-labs](https://github.com/hareware-labs).

## Disclaimer

Not affiliated with or endorsed by Alula. The integration uses the same cloud API as the official Alula app, which may change without notice. An alarm system protects people and property: do not rely on this integration as your only way to arm, disarm or monitor it. Use at your own risk.

## License

[MIT](LICENSE)
