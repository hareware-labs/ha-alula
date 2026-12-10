# Contributing

Setup, tests, and what a pull request needs.

## Development setup

```bash
git clone https://github.com/hareware-labs/ha-alula.git
cd ha-alula
python3.13 -m venv .venv
source .venv/bin/activate
pip install aiohttp pytest pytest-asyncio
```

This runs the library tests. The Home Assistant integration tests in `tests/integration` also need Python 3.14 and `pytest-homeassistant-custom-component` (the version CI pins is in [`validate.yml`](.github/workflows/validate.yml)). Without that package, `tests/conftest.py` skips them.

`pip install -e ".[dev]"` adds Home Assistant and mitmproxy, for running the integration locally (Python 3.14) or capturing traffic.

## Running tests

```bash
python -m pytest -q tests
```

CI runs HACS validation, hassfest, the library tests (Python 3.13) and the full suite with Home Assistant (Python 3.14) on every push, every pull request and once a day.

## Repository layout

| Path | Contents |
|---|---|
| `pyalula/` | The API client library. **Edit this copy.** |
| `custom_components/alula/` | The Home Assistant integration. |
| `custom_components/alula/pyalula/` | Bundled copy of `pyalula/`. Do not edit by hand. |
| `tests/` | Library tests, plus translation and bundling checks. |
| `tests/integration/` | Home Assistant integration tests. |
| `scripts/` | `vendor_pyalula.sh` (copies `pyalula/` into the integration) and `monitor_arm_state.py` (logs polls and keypad pushes). |

## Changing pyalula

1. Edit the files in the repo-root `pyalula/`.
2. Run `scripts/vendor_pyalula.sh` to copy `__init__.py`, `client.py`, `const.py` and `models.py` into `custom_components/alula/pyalula/`. The other files in `pyalula/` are developer tools and are not bundled.
3. Commit both copies together.

`tests/test_vendored.py` fails if the two copies differ, or if the integration imports `pyalula` from anywhere other than the bundled copy.

## Commits and pull requests

- Branch from the default branch. One logical change per pull request.
- Write commit subjects in the imperative, under about 70 characters ("Reconnect WebSocket after heartbeat timeout").
- Add or update tests for behavior changes.
- Put new UI text in `strings.json` and copy it to `translations/en.json`. `tests/test_translations.py` fails if they differ.
- Add an entry under **Unreleased** in [CHANGELOG.md](CHANGELOG.md) for anything a user would notice.
- Say which panel model you tested on, or that you did not test on hardware.
- Fill in the pull request template.

## Capturing debug logs safely

Logs and traffic captures contain secrets. Before posting any of them in an issue or pull request:

- Replace access and refresh tokens, passwords, PINs and codes with `REDACTED`.
- Replace email addresses, account IDs, user IDs, panel IDs and serial numbers with placeholders.
- Never post raw mitmproxy captures or HAR files. Extract the relevant messages and redact them.
- Prefer the integration's **Download diagnostics** file, which redacts these fields, then review it anyway.

PINs and tokens are masked in the integration's logs, but account and panel identifiers are not.

## AI-assisted contributions

Contributions generated or substantially written with AI tools are accepted, but must say so. State in the pull request which tool was used and for which parts. You are responsible for every line you submit: read it, test it, and be able to explain it.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
