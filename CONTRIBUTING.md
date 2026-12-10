# Contributing

Thanks for helping. This page covers setup, tests, and what a pull request needs.

## Development setup

Requires Python 3.13.

```bash
git clone https://github.com/hareware-labs/ha-alula.git
cd ha-alula

# with uv
uv venv --python 3.13
source .venv/bin/activate
uv pip install aiohttp pytest pytest-asyncio

# or with venv
python3.13 -m venv .venv
source .venv/bin/activate
pip install aiohttp pytest pytest-asyncio
```

`pip install -e ".[dev]"` installs the full toolset, including Home Assistant and mitmproxy. It is only needed for running the integration locally or capturing traffic.

## Running tests

```bash
python -m pytest -q tests
```

CI runs the same command, plus HACS validation and hassfest, on every push and pull request.

## Repository layout

| Path | Contents |
|---|---|
| `pyalula/` | The API client library. **Edit this copy.** |
| `custom_components/alula/` | The Home Assistant integration. |
| `custom_components/alula/pyalula/` | Bundled copy of `pyalula/`. Do not edit by hand. |
| `tests/` | Unit tests. |
| `scripts/` | Helper scripts. |

## Changing pyalula

1. Edit the files in the repo-root `pyalula/`.
2. Run `scripts/vendor_pyalula.sh` to copy them into `custom_components/alula/pyalula/`.
3. Commit both copies together.

`tests/test_vendored.py` fails if the two copies differ, or if the integration imports `pyalula` from anywhere other than the bundled copy.

## Commits and pull requests

- Branch from the default branch. One logical change per pull request.
- Write commit subjects in the imperative, under about 70 characters ("Reconnect WebSocket after heartbeat timeout").
- Add or update tests for behavior changes.
- Add an entry under **Unreleased** in [CHANGELOG.md](CHANGELOG.md) for anything a user would notice.
- Say which panel model you tested on, or that you did not test on hardware.
- Fill in the pull request template.

## Capturing debug logs safely

Logs and traffic captures contain secrets. Before posting any of them in an issue or pull request:

- Replace access and refresh tokens, passwords, PINs and codes with `REDACTED`.
- Replace email addresses, account IDs, user IDs, panel IDs and serial numbers with placeholders.
- Never post raw mitmproxy captures or HAR files. Extract the relevant messages and redact them.
- Prefer the integration's **Download diagnostics** file, which redacts these fields, then review it anyway.

PINs are masked in debug logs, but account and panel identifiers are not.

## AI-assisted contributions

Contributions generated or substantially written with AI tools are accepted, but must say so. State in the pull request which tool was used and for which parts. You are responsible for every line you submit: read it, test it, and be able to explain it.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
