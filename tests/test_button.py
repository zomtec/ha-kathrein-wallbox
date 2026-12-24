"""Tests for the restart button."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus

import pytest
from conftest import HOST
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_PASSWORD, STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from modbus_connection import ModbusError
from modbus_connection.encode import encode_string
from modbus_connection.mock import MockModbusConnection, MockModbusUnit

from custom_components.kathrein_wallbox import model
from custom_components.kathrein_wallbox.const import (
    CONF_PROXY_HOST,
    CONF_PROXY_PORT,
    DOMAIN,
)
from custom_components.kathrein_wallbox.model import (
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

LOGIN_URL = f"https://{HOST}/wallbox/login.php"
RESTART_URL = f"https://{HOST}/wallbox/test.php"
ACCEPTED = '{"login": {"token": "secret-token"}}'
REJECTED = '{"login": {"status": "parameter", "token": ""}}'
# Entries of v2.0.0-pre also have a username, which is no longer used.
CREDENTIALS = {"username": "old", CONF_PASSWORD: "web-secret"}


@pytest.fixture
def allow_control() -> bool:
    """Show that the button does not need control by Home Assistant."""
    return False


@pytest.fixture
def host_unit(monkeypatch, serial) -> MockModbusUnit:
    """Serve the unit that answers directly at the host, not through the proxy."""
    unit = MockModbusUnit(MockModbusConnection(), 1)
    unit.holding[SERIAL_ADDRESS] = encode_string(serial, length=SERIAL_REGISTER_COUNT)

    @asynccontextmanager
    async def temporary_unit(hass, params, unit_id) -> AsyncIterator[MockModbusUnit]:
        assert (params.host, params.port) == (HOST, 502)
        yield unit

    monkeypatch.setattr(model, "async_get_temporary_unit", temporary_unit)
    return unit


@pytest.fixture
def web_entry(hass, entry, host_unit):
    """Store credentials in an entry that uses a Modbus proxy."""
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            **CREDENTIALS,
            CONF_PROXY_HOST: "proxy.local",
            CONF_PROXY_PORT: 1502,
        },
    )
    return entry


@pytest.fixture
def press(hass, entity_id_of):
    """Return a function that presses the restart button."""

    async def _async_press() -> None:
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id_of("button", "restart")},
            blocking=True,
        )

    return _async_press


def _requests(aioclient_mock) -> list[tuple[str, dict]]:
    return [
        (url.path.rsplit("/", 1)[1], dict(url.query))
        for _, url, _, _ in aioclient_mock.mock_calls
    ]


async def test_button_exists_only_with_credentials(
    hass, web_entry, serial, setup_integration, entity_id_of
) -> None:
    """Remove the button together with the credentials."""
    await setup_integration()
    entity_id = entity_id_of("button", "restart")
    assert hass.states.get(entity_id)

    hass.config_entries.async_update_entry(
        web_entry,
        data={k: v for k, v in web_entry.data.items() if k not in CREDENTIALS},
    )
    await hass.config_entries.async_reload(web_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(entity_id) is None
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id("button", DOMAIN, f"{serial}_restart")


async def test_press_signs_in_and_restarts_once(
    web_entry, setup_integration, press, aioclient_mock
) -> None:
    """Use a new token for the restart, at the host and not at the proxy."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL)
    await setup_integration()

    await press()

    assert _requests(aioclient_mock) == [
        ("login.php", {"action": "login", "account": "operator", "pass": "web-secret"}),
        (
            "test.php",
            {"mode": "", "value": "", "action": "reboot", "user": "secret-token"},
        ),
    ]


async def test_press_works_while_modbus_fails(
    web_entry,
    mock_modbus_unit,
    host_unit,
    setup_integration,
    poll,
    press,
    state_of,
    aioclient_mock,
) -> None:
    """Keep the button available when a restart is needed most."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL)
    await setup_integration()
    for unit in (mock_modbus_unit, host_unit):
        unit.fail_requests(ModbusError("no answer"))
    await poll()
    assert state_of("sensor", "charging_state") == STATE_UNAVAILABLE
    assert state_of("button", "restart") != STATE_UNAVAILABLE

    await press()

    assert len(aioclient_mock.mock_calls) == 2


async def test_press_does_not_restart_another_wallbox(
    web_entry, host_unit, setup_integration, press, aioclient_mock
) -> None:
    """Send neither password nor restart to a different Wallbox."""
    host_unit.holding[SERIAL_ADDRESS] = encode_string(
        "G0R7654321", length=SERIAL_REGISTER_COUNT
    )
    await setup_integration()

    with pytest.raises(HomeAssistantError) as raised:
        await press()

    assert raised.value.translation_key == "restart_other_wallbox"
    assert not aioclient_mock.mock_calls


async def test_press_asks_for_new_credentials_after_a_rejected_login(
    hass, web_entry, setup_integration, press, state_of, aioclient_mock
) -> None:
    """Start reauthentication without a restart and keep reading by Modbus."""
    aioclient_mock.get(LOGIN_URL, text=REJECTED)
    await setup_integration()

    with pytest.raises(HomeAssistantError) as raised:
        await press()
    await hass.async_block_till_done()

    assert raised.value.translation_key == "restart_login_rejected"
    assert [path for path, _ in _requests(aioclient_mock)] == ["login.php"]
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert state_of("sensor", "charging_state") != STATE_UNAVAILABLE


@pytest.mark.parametrize("failing_url", [LOGIN_URL, RESTART_URL])
async def test_press_reports_a_failed_request_without_secrets(
    web_entry, setup_integration, press, aioclient_mock, caplog, failing_url
) -> None:
    """Report an error status of either request."""
    aioclient_mock.get(failing_url, status=HTTPStatus.INTERNAL_SERVER_ERROR)
    if failing_url != LOGIN_URL:
        aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    await setup_integration()

    with pytest.raises(HomeAssistantError) as raised:
        await press()

    assert raised.value.translation_key == "restart_failed"
    assert "secret" not in caplog.text


async def test_press_waits_for_a_running_phase_switch(
    hass, web_entry, setup_integration, press, aioclient_mock
) -> None:
    """Do not restart while charging is paused for a phase switch."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL)
    await setup_integration()

    async with web_entry.runtime_data._phase_switch_lock:
        task = hass.async_create_task(press())
        await asyncio.sleep(0.01)
        assert not aioclient_mock.mock_calls

    await task
    assert len(aioclient_mock.mock_calls) == 2
