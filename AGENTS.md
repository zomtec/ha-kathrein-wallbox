# AGENTS.md

Binding rules for AI agents working on this repository. They take precedence over
default agent behavior. When a rule conflicts with a user request, say so and ask.

## 1. Project overview

Custom Home Assistant integration (HACS) for Kathrein Wallboxes, communicating over
Modbus TCP. Domain: `kathrein_wallbox`, `iot_class: local_polling`, depends on the core
`modbus` integration and the `modbus_connection` library.

| Path | Responsibility |
|------|----------------|
| `custom_components/kathrein_wallbox/__init__.py` | Entry setup/unload |
| `services.py` | Service registration, schemas and input validation |
| `coordinator.py` | `DataUpdateCoordinator`s for Modbus and the daily firmware check, the only place that polls the device |
| `model.py` | Register definitions (`modbus_connection` components), decoding, enums |
| `entity.py` | Shared base entity (`unique_id`, `device_info`) |
| `sensor.py`, `binary_sensor.py` | Entity descriptions and platform setup |
| `number.py`, `select.py` | EMS control entities (charging current, phases) |
| `button.py` | Restart button, uses the web interface |
| `update.py` | Firmware versions, release notes and installation through the web interface |
| `config_flow.py` | Setup, validation and reconfigure flow |
| `web.py` | Sign-in, restart and firmware updates through the web interface; its errors never contain URLs or credentials |
| `const.py` | Constants and defaults |
| `diagnostics.py` | Redacted diagnostics download |
| `services.yaml`, `strings.json`, `icons.json`, `translations/` | Service, UI text and icon metadata |
| `quality_scale.yaml` | Status of the Integration Quality Scale rules |
| `modbus_register/Modbus-Server.md` | Source of truth for the register map |
| `README.md`, `docs/` | User documentation: overview, details |
| `tests/` | pytest suite (no real hardware) |

## 2. Working rules

- Read the affected code and its tests before changing anything.
- Make the smallest change that solves the task. No drive-by refactoring, renaming,
  reformatting of untouched code, or unrequested features.
- Follow existing patterns in this repository before introducing new ones.
- Fix root causes. Do not add workarounds, retries, or broad `try/except` to hide a
  problem.
- Never guess register addresses, scaling, or device behavior. Check
  `modbus_register/Modbus-Server.md`; if it is not covered there, ask.
- **Ask the user before** any of the following, and wait for the answer:
  - architectural changes (new modules, new patterns, restructuring);
  - adding, removing, or bumping dependencies or `requirements` (exception: see
    "Dependabot pull requests" below);
  - breaking changes: `domain`, `unique_id` format, entity keys, service names or
    schemas, config entry data layout, stored state;
  - raising the minimum Home Assistant version in `hacs.json`;
  - changing `.github/workflows/`, `hacs.json`, or `ruff.toml`.
- When requirements are ambiguous, ask instead of assuming.

### Threads and reviews

- One thread per pull request. A thread takes care of a single pull request, including its
  review findings and CI fixes. Once it is merged, the thread reports the result and any
  open items and is closed. The next pull request starts in a new thread, even if it
  belongs to the same plan.
- A plan for larger changes may have its own thread that manages the plan. That thread
  does not implement any pull requests itself.
- Have larger or complex changes reviewed by a second, independent Claude in a separate
  review thread before merging.

### Dependabot pull requests

- Trivial Dependabot pull requests without direct functional impact may be
  squash-merged without asking once all checks are green. Trivial means GitHub Actions
  bumps and development or test dependencies only; `manifest.json` and the integration
  code stay untouched.
- Report every such merge to the user afterwards. Dev-only bumps need no release.
- Everything else (runtime impact, `manifest.json` requirements, failing checks, pull
  requests or issues from other users): report it and ask first.

## 3. Home Assistant rules

Orientation: the Home Assistant
[Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
(Bronze, then Silver). It is a guide, not a hard gate.

- **Data flow:** all device I/O goes through the coordinator. Entities only read what
  the coordinator has read (`coordinator.data` or the device model); they never poll
  or talk to the device on their own.
- **Runtime state:** store it in `entry.runtime_data` (typed config entry). Do not use
  `hass.data[DOMAIN]`.
- **Async only:** no blocking calls in the event loop. Use `async_*` APIs; if a blocking
  call is unavoidable, use `hass.async_add_executor_job`.
- **Errors:**
  - coordinator update failure: `UpdateFailed`;
  - setup that may succeed later: `ConfigEntryNotReady`;
  - invalid user input in services: `ServiceValidationError`;
  - device or communication failure in services: `HomeAssistantError`.
  - Catch specific exceptions only. Never `except Exception` unless it is a documented
    boundary.
- **Entities:**
  - `_attr_has_entity_name = True`, `translation_key` for names, no hardcoded names;
  - set `device_class`, `state_class`, `native_unit_of_measurement`, and
    `entity_category` where applicable;
  - derive `unique_id` from the device serial and a stable key. Never change it.
  - Prefer declarative entity descriptions over per-entity subclasses.
- **Availability:** reflect real device state (`available`). Optional components (e.g.
  the energy meter) must not break the rest of the device.
- **Config flow:** validate by actually reading the device, abort on duplicates via
  `unique_id`, support reconfigure, and use error keys from `strings.json`.
- **Services:** declare them in `services.yaml` with a probatio schema and
  translatable descriptions. Validate input before writing registers.
- **Diagnostics:** redact serial numbers, host, and other identifying data.
- **Logging:** use `_LOGGER` with lazy `%s` formatting, no f-strings, no `print`. Log
  state transitions once (e.g. "became unavailable"), not on every poll.
- **Storage:** never persist secrets or personal data in logs, diagnostics, or tests.

### Temporary compatibility code

The integration uses newer Home Assistant features only where the running release has
them. **Whenever the minimum version in `hacs.json` is raised, check this list; remove
everything with Home Assistant 2027.6 at the latest:**

- From 2026.11, in `__init__.py`: pass `config_entry_id=entry.entry_id` to
  `ir.async_create_issue` and delete `_issue_entry_link`, `CAN_LINK_ISSUES` and
  `async_remove_entry`.
- From 2026.12, in `coordinator.py`: use `UpdateFailedUnreachable` directly and delete
  `UPDATE_FAILED_UNREACHABLE`.
- Then delete this section and the tests in `tests/test_compat.py` that cover only the
  older releases, moving the remaining ones next to the related tests.

## 4. Modbus and domain rules

- Register addresses, types, scaling, and units live in `model.py` only. Platforms and
  services consume decoded properties and constants, not raw addresses.
- Writable register addresses used by services belong in named constants, not literals
  scattered across the code.
- Keep the supported mapping version (`0x0002`, `0x0003`) check in the config flow. A new
  mapping version requires updating `modbus_register/Modbus-Server.md` and asking the user.
- Document units and scaling of every register where it is defined.

## 5. Code quality

- Python 3.14, full type annotations for all functions, methods, and attributes. Use
  `X | None`, built-in generics, and `from __future__ import annotations` only where
  needed.
- Ruff is the single source of formatting and lint rules (`ruff.toml`). Do not reformat
  by hand or add `# noqa` / `# type: ignore` without a one-line reason.
- Naming: `snake_case` functions, `PascalCase` classes, `UPPER_CASE` constants. Private
  helpers start with `_`. Home Assistant callbacks follow HA naming (`async_*`).
- Keep functions small and single-purpose. Extract duplicated logic instead of copying
  blocks; do not create abstractions for a single use.
- No magic numbers or repeated string literals. Put them in `const.py` or a named
  constant next to their only usage.
- No dead code, commented-out code, unused parameters, or leftover debug output.
- Prefer clear data structures (dataclasses, enums, mappings) over long `if/elif` chains.
- Keep imports at module top, grouped by Ruff's isort ordering. No wildcard imports.
- No new third-party dependency without asking (see section 2).

## 6. Comments and documentation

- Code should explain itself through names and structure. Comment only what the code
  cannot show: why, hardware quirks, protocol constraints, non-obvious decisions.
- Keep comments to one short line. No multi-paragraph comments, no restating the next
  line, no change-log or "fixed X" comments, no TODOs without an owner and context.
- Every module, public class, and public function has a concise docstring (imperative
  or descriptive, one line where possible). Tests are exempt.
- Language of code, comments, docstrings, commit-style text, and README is English.
- User-visible behavior changes (entities, services, options, requirements) must be
  reflected in `README.md`. Keep it short: what every user needs goes there, details and
  special cases go into `docs/`, linked from the README with absolute URLs.

## 7. Translations and metadata

- No hardcoded user-facing text in Python. Use `strings.json` and `translation_key`.
- `strings.json` and `translations/en.json` are the reference. Every new or changed key
  must be mirrored in all files in `translations/` (cs, da, de, en, es, fr, it, nb, nl,
  pl, pt, sv). Missing translations are not acceptable; provide proper translations.
- Translations must use the established EV charging and electrical engineering
  terminology of the target language (e.g. wallbox, phase, relay, charging current,
  active energy), not literal word-for-word translations.
- Keep `services.yaml`, `strings.json`, and `icons.json` consistent with the code
  (service names, fields, selector options, entity translation keys).
- Icons are defined in `icons.json`, not via `_attr_icon`, unless state-dependent logic
  requires it.

## 8. Tests

- Framework: `pytest` with `pytest-homeassistant-custom-component`
  (`asyncio_mode = auto`). Reuse fixtures in `tests/conftest.py`.
- Every behavior change or bug fix comes with a test. A bug fix starts with a failing
  test.
- Never require real hardware or network access. Mock at the Modbus unit level.
- Tests assert behavior (states, raised errors, written registers), not implementation
  details. Keep them small and readable.

Run before declaring work done:

```bash
ruff check .
ruff format --check .
mypy
python -m pytest
```

## 9. Release and HACS

- `manifest.json` keeps `"version": "0.0.0"`. Never edit it manually and never
  increment it.
- Create a release or pre-release only when the user explicitly asks for that release.
  A merge never creates one, and an earlier request does not cover the next release.
- `.github/workflows/release.yml` creates the release. Start it on `main` with the tag
  (`vX.Y.Z`, or `vX.Y.Z-pre`, `vX.Y.Z-pre2`, ... for a pre-release) and the English
  release notes. `dry_run` defaults to `true`, which runs everything except publishing:

  ```bash
  jq -n --arg tag vX.Y.Z --rawfile notes notes.md \
    '{ref: "main", inputs: {tag: $tag, notes: $notes, dry_run: "true"}}' \
    | gh api -X POST repos/{owner}/{repo}/actions/workflows/release.yml/dispatches --input -
  ```

  Do a dry run first, then repeat with `dry_run: "false"`. Afterwards check that the
  release exists with the right tag, pre-release flag and `kathrein_wallbox.zip`.
- The workflow stops unless it runs on `main`, the latest Validate run on that commit is
  green, and the tag is valid, new, and newer than the existing versions (a stable tag is
  compared with stable tags only). Fix the cause instead of bypassing a check.
- It writes the tag into `manifest.json` inside the build and attaches
  `kathrein_wallbox.zip`. A release published by hand in the GitHub UI gets the ZIP too,
  but without these checks.
- `hacs.json` points to that asset (`zip_release: true`,
  `filename: kathrein_wallbox.zip`). Do not change these values without asking.
- `.github/workflows/validate.yml` runs Ruff, mypy, pytest, HACS validation, and hassfest.
  Changes must keep all of them green, including `hassfest` rules for `manifest.json`.
  The `mypy-latest-ha` job also runs mypy against the newest stable Home Assistant
  release, which can be newer than the one used by the tests.

## 10. Definition of done

A task is finished only if all of these hold:

- [ ] The change is minimal and addresses exactly what was requested.
- [ ] `ruff check .`, `ruff format --check .` and `mypy` pass.
- [ ] `python -m pytest` passes and new behavior is covered by tests.
- [ ] No hardcoded UI text; all 12 translation files are consistent.
- [ ] `services.yaml`, `strings.json`, `icons.json`, `README.md`, and `docs/` match the code.
- [ ] No new dependency, breaking change, or workflow change without prior approval.
- [ ] `manifest.json` version is still `0.0.0`.
- [ ] No dead code, debug output, or unexplained `noqa` / `type: ignore`.

## 11. Anti-patterns (do not do these)

- Quick fixes that "work" but bypass the coordinator, entity model, or config flow.
- Probing for several possible method names or signatures instead of using the
  documented API. If an API behaves unexpectedly, ask before adding a workaround.
- Copy-pasting near-identical entity, service, or test blocks instead of
  parametrizing or sharing a helper.
- Swallowing errors, returning `None` silently, or logging and continuing on failures
  that make data invalid.
- Changing `unique_id`, entity keys, or service schemas to "clean up".
- Adding comments, docstrings, or abstractions to look thorough.
