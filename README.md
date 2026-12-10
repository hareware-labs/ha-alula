# Alula for Home Assistant

> **hareware-labs fork (`hareware-dist` branch / `v0.1.2.x` releases):** includes the Connect+ arming fix from [pschorf/ha-alula#4](https://github.com/pschorf/ha-alula/pull/4) with `pyalula` vendored inside `custom_components/alula/pyalula`, so it installs without a PyPI release. Install: in HACS add `https://github.com/hareware-labs/ha-alula` as a custom repository (category *Integration*), or copy `custom_components/alula` from the [latest release](https://github.com/hareware-labs/ha-alula/releases/latest) into `/config/custom_components/` and restart Home Assistant. Switch back to upstream once it ships `pyalula 0.1.2`.

A [Home Assistant](https://www.home-assistant.io/) custom integration for [Alula](https://www.alula.com/) security alarm panels (Connect+, Helix, etc.).

## Features

- **Alarm control panel** entity with arm away, arm home, arm night, and disarm
- **Binary sensor** entities for each zone (doors, motion, glass break, smoke, CO)
- Near-instant state updates via WebSocket push events
- Arm/disarm via `partitionArmingLevelChange` (the command the official Alula app sends), which Connect+ panels require; falls back to the legacy commands on panels that do not support it
- Panel rejections (`nak`) are reported as errors in Home Assistant instead of failing silently
- Optional PIN for disarming (only used by the legacy fallback)

## Installation

### HACS (recommended)

1. Open HACS in your Home Assistant instance
2. Go to **Integrations** > three-dot menu > **Custom repositories**
3. Add `pschorf/ha-alula` as an **Integration**
4. Click **Install**
5. Restart Home Assistant

### Manual

Copy the `custom_components/alula` directory into your Home Assistant `custom_components/` folder and restart.

## Setup

After installation, go to **Settings > Devices & Services > Add Integration > Alula** and enter:

- **Email** -- your Alula account email
- **Password** -- your Alula account password
- **Panel ID** -- leave blank unless you have multiple panels on one account

## pyalula

The integration is powered by [pyalula](https://pypi.org/project/pyalula/), a standalone async Python client for the Alula API. It can also be used independently:

```python
from pyalula import AlulaClient

async with AlulaClient() as client:
    await client.login("user@example.com", "password")
    panel = await client.get_panel_status()
    print(panel.arm_state)
    await client.arm("away")
```

## Development

```bash
pip install -e ".[dev]"

# Library smoke test (requires real credentials):
ALULA_USER=you@example.com ALULA_PASS=secret python -m pyalula.smoke_test

# With debug logging:
DEBUG=1 ALULA_USER=you@example.com ALULA_PASS=secret python -m pyalula.smoke_test
```

## Disclaimer

This project is not affiliated with or endorsed by Alula. It uses the same API as the official Alula mobile app. Use at your own risk.

## License

MIT
