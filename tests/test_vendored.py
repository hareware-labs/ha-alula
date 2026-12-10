"""hareware-dist: the vendored copy must match the pyalula package exactly."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = ["__init__.py", "client.py", "const.py", "models.py"]


@pytest.mark.parametrize("name", FILES)
def test_vendored_matches_package(name):
    src = (ROOT / "pyalula" / name).read_text()
    vendored = (ROOT / "custom_components" / "alula" / "pyalula" / name).read_text()
    assert vendored == src, f"run scripts/vendor_pyalula.sh ({name} drifted)"


def test_integration_imports_vendored_copy():
    for py in (ROOT / "custom_components" / "alula").glob("*.py"):
        for line in py.read_text().splitlines():
            stripped = line.strip()
            assert not stripped.startswith(("from pyalula", "import pyalula")), f"{py.name}: {line}"


def test_manifest_has_no_pypi_requirement():
    import json

    manifest = json.loads((ROOT / "custom_components" / "alula" / "manifest.json").read_text())
    assert not any(r.startswith("pyalula") for r in manifest["requirements"])
