"""strings.json, translations/en.json and the code must agree (no HA needed)."""

from __future__ import annotations

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "custom_components" / "alula"


def _strings() -> dict:
    return json.loads((INTEGRATION / "strings.json").read_text())


def test_en_translation_matches_strings() -> None:
    en = json.loads((INTEGRATION / "translations" / "en.json").read_text())
    assert en == _strings()


def test_exception_translation_keys_exist() -> None:
    exceptions = _strings()["exceptions"]
    used: set[str] = set()
    for py in INTEGRATION.glob("*.py"):
        # Exceptions pass translation_domain=DOMAIN; entity descriptions don't.
        used.update(
            re.findall(
                r'translation_domain=DOMAIN,\s*translation_key="([a-z_]+)"',
                py.read_text(),
            )
        )
    assert used, "expected translated exceptions"
    assert used <= exceptions.keys(), used - exceptions.keys()


def test_entity_translation_keys_exist() -> None:
    names = _strings()["entity"]["binary_sensor"]
    source = (INTEGRATION / "binary_sensor.py").read_text()
    used = set(re.findall(r'translation_key="([a-z_]+)"', source))
    assert used, "expected translated entity names"
    assert used <= names.keys(), used - names.keys()


def test_flow_error_keys_exist() -> None:
    strings = _strings()
    source = (INTEGRATION / "config_flow.py").read_text()
    config_errors = set(strings["config"]["error"])
    option_errors = set(strings["options"]["error"])
    aborts = set(strings["config"]["abort"])
    for key in re.findall(r'return "([a-z_]+)"', source):
        assert key in config_errors, key
    for key in re.findall(r'errors\[CONF_[A-Z_]+\] = "([a-z_]+)"', source):
        assert key in option_errors, key
    for key in re.findall(r'reason="([a-z_]+)"', source):
        assert key in aborts, key
    for key in ("already_configured", "reauth_successful", "reconfigure_successful"):
        assert key in aborts, key
