<p align="center">
  <img src="custom_components/alula/brand/logo@2x.png" alt="Alula" width="256">
</p>

# Alula for Home Assistant

Control Alula alarm panels (Connect+, Helix) from Home Assistant through the Alula cloud.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hareware-labs/ha-alula)
[![GitHub release](https://img.shields.io/github/v/release/hareware-labs/ha-alula)](https://github.com/hareware-labs/ha-alula/releases)
[![Validate](https://img.shields.io/github/actions/workflow/status/hareware-labs/ha-alula/validate.yml?label=validate)](https://github.com/hareware-labs/ha-alula/actions/workflows/validate.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.11%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![License: MIT](https://img.shields.io/github/license/hareware-labs/ha-alula)](LICENSE)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=hareware-labs&repository=ha-alula&category=integration)
[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=alula)

> [!NOTE]
> This is a maintained fork of [pschorf/ha-alula](https://github.com/pschorf/ha-alula). It adds arm/disarm support for Connect+ panels. See [Relationship to upstream](#relationship-to-upstream).

![Alarm panel card](docs/images/alarm-panel-card.png)

## Contents

- [Features](#features)
- [Supported panels](#supported-panels)
- [Installation](#installation)
- [Configuration](#configuration)
- [Entities](#entities)
- [Actions](#actions)
- [Automation example](#automation-example)
- [Security notes](#security-notes)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)
- [Relationship to upstream](#relationship-to-upstream)
- [Contributing](#contributing)
- [Credits](#credits)
- [Disclaimer](#disclaimer)
- [License](#license)

## Features

| Feature | Status |
|---|---|
| Arm home, arm away, disarm | Tested on a Connect+ panel |
| Arm night | Supported, not tested on hardware |
| Panel rejections (`nak`) shown as errors in Home Assistant | Tested on a Connect+ panel |
| Automatic fallback to legacy commands on panels without `partitionArmingLevelChange` | Supported |
| PIN masked in debug logs | Supported |
| No PyPI dependency (`pyalula` is bundled) | Supported |
| WebSocket heartbeat and automatic reconnect | Unreleased |
| Zone polling turned off for panels that reject it | Unreleased |
| Exit and entry delay status | Unreleased |
| Optional local code for arm and disarm | Unreleased |
| Reauthentication when the password changes | Unreleased |
| Diagnostics download with sensitive data redacted | Unreleased |
| Translated error messages | Unreleased |

"Unreleased" items are not in a tagged release yet. See the [changelog](CHANGELOG.md).

## Supported panels

| Panel | Arm / disarm | Zone sensors |
|---|---|---|
| **Connect+** | Works. Verified on real hardware with Home Assistant 2026.11.3. | Not available. The panel rejects zone status requests, so zone sensors show as unavailable. |
| **Helix** | Uses the legacy command path. Not verified by this fork. | Expected to work (upstream behavior). Not verified by this fork. |

Only partition 1 is controlled. If you have tested another panel or a multi-partition setup, please [open an issue](https://github.com/hareware-labs/ha-alula/issues) with the result.

## Installation

Requires Home Assistant 2026.11 or newer.

### HACS / Marketplace (recommended)

From Home Assistant 2026.11, HACS is built in as **Settings > Marketplace**. This repository is not in the default catalog, so add it by link.

1. Click the **Open your Home Assistant instance** button above, or go to **Settings > Marketplace**, select **Add from link**, and enter `hareware-labs/ha-alula` (type: Integration).
2. Select **Alula** and click **Install**.
3. Restart Home Assistant.

### Manual

1. Download the source archive from the [latest release](https://github.com/hareware-labs/ha-alula/releases/latest).
2. Copy `custom_components/alula` into `<config>/custom_components/`.
3. Restart Home Assistant.

## Configuration

Go to **Settings > Devices & services > Add integration > Alula**, or use the **Start setting up a new integration** button above.

![Setup dialog](docs/images/config-flow.png)

| Field | Required | Description |
|---|---|---|
| Email | Yes | The email you use in the Alula app. |
| Password | Yes | Your Alula account password. |
| Panel ID | No | Only needed if your account has more than one panel. Find it in the Alula app under device settings. |

Each Alula account can be added once. If the password changes, Home Assistant prompts you to sign in again (reauthentication, unreleased).

### Options

Open **Settings > Devices & services > Alula > Configure**.

![Options dialog](docs/images/options-flow.png)

| Option | Default | Description |
|---|---|---|
| Local code (unreleased) | Off | Requires a code in Home Assistant to arm or disarm. Stored as a salted hash, never in plain text. Checked locally and never sent to Alula. |

## Entities

All entities belong to one device per panel.

![Device page](docs/images/device-page.png)

| Entity | Platform | Description |
|---|---|---|
| `alarm_control_panel.<panel_name>` | Alarm control panel | Arm state: disarmed, armed home, armed away, armed night, triggered. |
| `binary_sensor.<panel_name>_<zone_name>` | Binary sensor | One per zone. Device class from the zone type: door, window, motion, smoke, CO, glass break (vibration), other (opening). Attribute `bypassed`. Not available on Connect+. |

Arm state is polled every 30 seconds. Keypad arm and disarm events pushed over the WebSocket trigger an immediate refresh.

## Actions

The integration uses the standard alarm panel actions. It adds no custom ones.

| Action | Panel command |
|---|---|
| `alarm_control_panel.alarm_arm_home` | Arm stay |
| `alarm_control_panel.alarm_arm_away` | Arm away |
| `alarm_control_panel.alarm_arm_night` | Arm night |
| `alarm_control_panel.alarm_disarm` | Disarm |

If the panel rejects a command, the action fails with the panel's reason, for example `Alula could not arm away: zone open`.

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
        entity_id: alarm_control_panel.home
        state: disarmed
    actions:
      - action: alarm_control_panel.alarm_arm_away
        target:
          entity_id: alarm_control_panel.home
```

Replace `alarm_control_panel.home` with your entity ID.

## Security notes

- **The Alula account is the authorization.** The official Alula app sends no PIN to arm or disarm, and neither does this integration. Anyone who can sign in to your Alula account can disarm the panel.
- **Home Assistant access is alarm access.** Any user, dashboard, voice assistant or automation that can reach the alarm entity can disarm it. Set the [local code](#options) option to require a code in Home Assistant, and limit who can reach the entity.
- **Credentials** are stored in the Home Assistant config entry, like other cloud integrations.
- **Logs** mask the PIN, but debug logs still contain account and panel identifiers. Redact them before sharing.

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| Error such as `Alula could not arm away: ...` | The panel rejected the command (`nak`). The text after the colon is the panel's reason. | Fix the reason (for example close the open zone), then retry. Check that the same action works in the Alula app. |
| Zone sensors are unavailable | Connect+ panels reject zone status requests. | Expected on Connect+. Arm and disarm are not affected. |
| Setup fails with "Could not connect to the Alula API" | Home Assistant cannot reach the Alula cloud. | Check DNS and outbound HTTPS from the Home Assistant host to `api.alula.net` and `api.alulaprod.com`. |
| Setup fails with "Invalid email or password" | Wrong credentials. | Sign in to the Alula app with the same email and password to confirm them. |
| Entity stops updating after some hours ("Stops responding") | The WebSocket connection dropped and was not re-established. | Reload the integration. The unreleased heartbeat and reconnect fixes this ([upstream issue #1](https://github.com/pschorf/ha-alula/issues/1)). |
| Log warning `No reply from panel ... within 10s` | The panel did not answer the command in time. | Check the panel's connection in the Alula app. The arm state refreshes on the next poll. |

### Debug logging

Enable it from **Settings > Devices & services > Alula > ⋮ > Enable debug logging**, reproduce the problem, then disable it to download the log. Or add this to `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.alula: debug
```

Before posting logs, replace tokens, email addresses, account IDs and panel IDs with placeholders.

### Diagnostics

Go to **Settings > Devices & services > Alula > ⋮ > Download diagnostics** and attach the file to your issue. Credentials, tokens and identifiers are redacted (unreleased; on older versions, review the file before sharing).

## How it works

The integration talks to the same Alula cloud API as the official app. It never connects to the panel directly.

```mermaid
sequenceDiagram
    participant HA as Home Assistant
    participant Cloud as Alula cloud
    participant Panel as Alarm panel
    HA->>Cloud: Sign in (REST)
    loop Every 30 s
        HA->>Cloud: Get panel status (REST)
    end
    HA->>Cloud: Open WebSocket
    HA->>Cloud: partitionArmingLevelChange
    Cloud->>Panel: Command
    Panel-->>Cloud: ack or nak
    Cloud-->>HA: ack or nak
    Panel-->>Cloud: Keypad arm/disarm event
    Cloud-->>HA: Push event, triggers refresh
```

- **Status** comes from REST polling. Keypad events pushed over the WebSocket trigger an early refresh.
- **Commands** go over the WebSocket. The integration sends `partitionArmingLevelChange`, the command the official Alula Security iOS app uses. If the panel reports it as unsupported, it falls back to the legacy commands (`writeMfd armingLevel`, and `changeArmingLevelUsingCode` for disarm with a code).
- **Replies** are awaited for up to 10 seconds. A `nak` becomes an error in Home Assistant instead of being dropped.
- **Library:** the API client, `pyalula`, is bundled in `custom_components/alula/pyalula`, so nothing is installed from PyPI.

## Relationship to upstream

This fork exists because Connect+ panels ignore the legacy arm commands upstream uses. The fix is proposed upstream as [pschorf/ha-alula#4](https://github.com/pschorf/ha-alula/pull/4).

When upstream merges that change and publishes a release, switch back: remove this repository from the Marketplace, add `pschorf/ha-alula`, install it and restart. Both use the `alula` domain, so the existing config entry is reused.

## Contributing

Bug reports, test results from other panels, and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Credits

Written by [Paul Schorfheide](https://github.com/pschorf), who reverse-engineered the Alula API and wrote `pyalula` and the original integration. This fork is maintained by [hareware-labs](https://github.com/hareware-labs).

## Disclaimer

Not affiliated with or endorsed by Alula. It uses the same cloud API as the official Alula app, which may change without notice. An alarm system protects people and property: do not rely on this integration as your only way to arm, disarm or monitor it. Use at your own risk.

## License

[MIT](LICENSE)
