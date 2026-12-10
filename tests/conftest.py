"""Root test configuration.

The Home Assistant tests in ``tests/integration`` need
``pytest-homeassistant-custom-component`` (Python 3.14 for HA 2026.x). When it
is not installed, those tests are left out so the library tests still run.
"""

import importlib.util

collect_ignore: list[str] = []
if importlib.util.find_spec("pytest_homeassistant_custom_component") is None:
    collect_ignore.append("integration")
