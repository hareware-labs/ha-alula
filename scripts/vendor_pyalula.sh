#!/bin/sh
# Copy the repo-root pyalula package into the integration (hareware-dist branch).
# Run after changing pyalula/; tests/test_vendored.py fails if they drift.
set -e
cd "$(dirname "$0")/.."
for f in __init__.py client.py const.py models.py; do
  cp "pyalula/$f" "custom_components/alula/pyalula/$f"
done
echo "vendored pyalula -> custom_components/alula/pyalula"
