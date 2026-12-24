"""Tests for the restart button."""

import asyncio
from http import HTTPStatus

import pytest
from conftest import CREDENTIALS, HOST
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_UNAVAILABLE, Platform
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from modbus_connection import ModbusError
from modbus_connection.encode import encode_string

from custom_components.kathrein_wallbox.const import DOMAIN, PLATFORMS
from custom_components.kathrein_wallbox.model import (
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

LOGIN_URL = f"https://{HOST}/wallbox/login.php"
RESTART_URL = f"https://{HOST}/wallbox/client.php"
RESTARTED = '{"status": "ok"}'
ACCEPTED = '{"login": {"token": "secret-token"}}'
REJECTED = '{"login": {"status": "parameter", "token": ""}}'
LOCKED = '{"login": {"status": "locked", "token": ""}}'


@pytest.fixture
def allow_control() -> bool:
    """Show that the button does not need control by Home Assistant."""
    return False


@pytest.fixture(autouse=True)
def without_firmware_check(monkeypatch) -> None:
    """Leave the web interface to the button."""
    platforms = tuple(name for name in PLATFORMS if name != Platform.UPDATE)
    monkeypatch.setattr("custom_components.kathrein_wallbox.PLATFORMS", platforms)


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
    aioclient_mock.get(RESTART_URL, text=RESTARTED)
    await setup_integration()

    await press()

    assert _requests(aioclient_mock) == [
        ("login.php", {"action": "login", "account": "operator", "pass": "web-secret"}),
        (
            "client.php",
            {"action": "reboot", "user": "secret-token", "id": "-1"},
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
    aioclient_mock.get(RESTART_URL, text=RESTARTED)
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


async def test_press_does_not_blame_the_password_for_a_locked_login(
    hass, web_entry, setup_integration, press, aioclient_mock
) -> None:
    """Report the lock without asking for a new password."""
    aioclient_mock.get(LOGIN_URL, text=LOCKED)
    await setup_integration()

    with pytest.raises(HomeAssistantError) as raised:
        await press()
    await hass.async_block_till_done()

    assert raised.value.translation_key == "restart_login_locked"
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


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


@pytest.mark.parametrize(
    "answer", ['{"status": "token"}', '{"status": ""}', "[]", "<html>"]
)
async def test_press_reports_a_restart_the_wallbox_did_not_accept(
    web_entry, setup_integration, press, aioclient_mock, answer
) -> None:
    """Count only a confirmed request as a restart, if there is an answer at all."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL, text=answer)
    await setup_integration()

    with pytest.raises(HomeAssistantError) as raised:
        await press()

    assert raised.value.translation_key == "restart_failed"


async def test_press_accepts_an_empty_answer(
    web_entry, setup_integration, press, aioclient_mock
) -> None:
    """Do not report a failure if the Wallbox goes down while it answers."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL, text="")
    await setup_integration()

    await press()

    assert len(aioclient_mock.mock_calls) == 2


async def test_press_waits_for_a_running_phase_switch(
    hass, web_entry, setup_integration, press, aioclient_mock
) -> None:
    """Do not restart while charging is paused for a phase switch."""
    aioclient_mock.get(LOGIN_URL, text=ACCEPTED)
    aioclient_mock.get(RESTART_URL, text=RESTARTED)
    await setup_integration()

    async with web_entry.runtime_data._phase_switch_lock:
        task = hass.async_create_task(press())
        await asyncio.sleep(0.01)
        assert not aioclient_mock.mock_calls

    await task
    assert len(aioclient_mock.mock_calls) == 2
