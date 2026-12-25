"""Tests for installing a firmware update."""

import asyncio
import json
from datetime import timedelta
from http import HTTPStatus

import pytest
from aiohttp import ConnectionTimeoutError
from conftest import HOST, SERIAL
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from modbus_connection import ModbusError
from modbus_connection.encode import encode_string
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.kathrein_wallbox import coordinator, update
from custom_components.kathrein_wallbox.const import CONF_UPDATE_REQUEST, DOMAIN
from custom_components.kathrein_wallbox.model import (
    CHARGING_STATE_ADDRESS,
    EMS_RELAY_MATRIX_OPTIONS,
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
    ChargingState,
)

BASE_URL = f"https://{HOST}/wallbox"
START = {"action": "update_online", "client": "-1", "user": "token-1"}
NO_ANSWER = object()
OPTION = next(iter(EMS_RELAY_MATRIX_OPTIONS))


class FakeWebInterface:
    """Web interface of a Wallbox that restarts with the latest version."""

    def __init__(self) -> None:
        self.installed = "2.9.3"
        self.latest = "2.10.0"
        self.clients: object = {"status": "ok", "tbl_clients": ""}
        self.login_status = "ok"
        self.reboot_answer: object = {"status": "ok"}
        self.start_answer: object = {"status": "ok"}
        self.start_status = HTTPStatus.OK
        self.start_error: Exception | None = None
        # Requests that stay unanswered after the start, while the Wallbox restarts.
        self.restart_requests = 2
        self.updates = True
        # Answers after the restart that still contain the old version.
        self.stale_answers = 0
        self.requests: list[dict[str, str]] = []
        self.on_start = None
        self.silenced = asyncio.Event()
        self._token = 0
        self._silent = 0

    @property
    def starts(self) -> list[dict[str, str]]:
        return [query for query in self.requests if query["action"] == "update_online"]

    async def answer(self, method, url, data) -> AiohttpClientMockResponse:
        query = dict(url.query)
        self.requests.append(query)
        status = HTTPStatus.OK
        if self._silent:
            self._silent -= 1
            self.silenced.set()
            raise TimeoutError
        match query["action"]:
            case "login" if self.login_status == "ok":
                self._token += 1
                answer = {"login": {"status": "ok", "token": f"token-{self._token}"}}
            case "login":
                answer = {"login": {"status": self.login_status, "token": ""}}
            case _ if query["user"] != f"token-{self._token}":
                answer = {"status": "token"}
            case "get_version":
                installed = self.installed
                if self.starts and self.stale_answers:
                    self.stale_answers -= 1
                    installed = "2.9.3"
                table = {
                    "linuxVersion": installed,
                    "otiVersion": self.latest,
                    "otiInfo": "",
                }
                answer = {"status": "ok", "tbl_version": table}
            case "get_clients":
                answer = self.clients
            case "reboot":
                answer = self.reboot_answer
            case "update_online" if self.start_error:
                raise self.start_error
            case "update_online":
                answer, status = self.start_answer, self.start_status
                if self.on_start:
                    await self.on_start()
                self._silent = self.restart_requests
                self._token += 1
                if self.updates:
                    self.installed = self.latest
                if answer is NO_ANSWER:
                    raise TimeoutError
            case _:
                answer = {"status": "ok"}
        return AiohttpClientMockResponse(
            method, url, status=status, text=json.dumps(answer)
        )


@pytest.fixture
def web(aioclient_mock, monkeypatch) -> FakeWebInterface:
    """Serve a fake web interface and do not wait between checks."""
    monkeypatch.setattr(coordinator, "INSTALL_CHECK_INTERVAL_S", 0.001)
    web = FakeWebInterface()
    for page in ("login", "info", "client", "update"):
        aioclient_mock.get(f"{BASE_URL}/{page}.php", side_effect=web.answer)
    return web


@pytest.fixture
async def install(hass, web, web_entry, setup_integration, entity_id_of):
    """Set up the entry and return a function that installs the update."""
    await setup_integration()
    await hass.async_block_till_done(wait_background_tasks=True)
    web.requests.clear()
    web._token = 0

    async def _async_install() -> None:
        await hass.services.async_call(
            "update",
            "install",
            {"entity_id": entity_id_of("update", "firmware")},
            blocking=True,
        )

    return _async_install


async def _assert_not_started(web, install, key: str) -> None:
    with pytest.raises(HomeAssistantError) as raised:
        await install()
    assert raised.value.translation_key == key
    assert not web.starts


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"status": "ok"}, HTTPStatus.OK),
        ({"status": ""}, HTTPStatus.OK),
        (NO_ANSWER, HTTPStatus.OK),
        ({"status": "ok"}, HTTPStatus.INTERNAL_SERVER_ERROR),
    ],
    ids=["ok", "empty-status", "no-answer", "server-error"],
)
async def test_install_waits_for_the_new_version(
    hass, web, install, state_of, entity_id_of, answer, status
) -> None:
    """Send the update once, whatever the answer, and let the version decide."""
    web.start_answer, web.start_status = answer, status
    seen = []

    async def on_start() -> None:
        seen.append(hass.states.get(entity_id_of("update", "firmware")).attributes)

    web.on_start = on_start

    await install()

    assert web.starts == [START]
    assert seen[0]["in_progress"] is True
    assert seen[0]["update_percentage"] is None
    state = hass.states.get(entity_id_of("update", "firmware"))
    assert state.state == STATE_OFF
    assert state.attributes["installed_version"] == "2.10.0"
    assert state.attributes["in_progress"] is False


@pytest.mark.parametrize("clients", ["", [], [{"id": 1}]])
async def test_single_wallbox_is_updated(web, install, clients) -> None:
    """Accept every form in which a single Wallbox may be listed."""
    web.clients = {"status": "ok", "tbl_clients": clients}

    await install()

    assert web.starts == [START]


@pytest.mark.parametrize(
    ("clients", "key"),
    [
        ({"status": "ok", "tbl_clients": [{"id": 1}, {"id": 2}]}, "install_mesh"),
        ({"status": "ok", "tbl_clients": None}, "install_failed"),
        ({"status": "ok", "tbl_clients": {"id": 1}}, "install_failed"),
        ({"status": "ok"}, "install_failed"),
        ({"status": "error", "tbl_clients": []}, "install_failed"),
        ([], "install_failed"),
    ],
    ids=["mesh", "null", "object", "missing", "status", "list"],
)
async def test_mesh_or_unclear_answer_prevents_the_update(
    web, install, clients, key
) -> None:
    """Update only a Wallbox that is known to be alone."""
    web.clients = clients

    await _assert_not_started(web, install, key)


@pytest.mark.parametrize(
    "state", [ChargingState.CHARGING_ACTIVE, 99], ids=["charging", "unknown"]
)
async def test_charging_prevents_the_update(
    web, install, mock_modbus_unit, state
) -> None:
    """Read the state again, as the last poll may be out of date."""
    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = state

    await _assert_not_started(web, install, "install_charging")


async def test_unreadable_charging_state_prevents_the_update(
    web, install, mock_modbus_unit
) -> None:
    """Do not trust the last state once Modbus fails."""
    mock_modbus_unit.fail_requests(ModbusError("no answer"))

    await _assert_not_started(web, install, "install_charging")


@pytest.mark.parametrize(
    ("installed", "latest"), [("2.9.3", "2.11.0"), ("2.10.0", "2.10.0")]
)
async def test_changed_versions_prevent_the_update(
    hass, web, install, entity_id_of, installed, latest
) -> None:
    """Install nothing the user has not seen, and show the versions of now."""
    web.installed, web.latest = installed, latest

    await _assert_not_started(web, install, "install_not_offered")

    state = hass.states.get(entity_id_of("update", "firmware"))
    assert state.attributes["installed_version"] == installed
    assert state.attributes["latest_version"] == latest


async def test_older_version_is_not_installed(hass, web, install, entity_id_of) -> None:
    """Reject a downgrade, which Home Assistant itself would let through."""
    web.latest = "2.8.4"
    await (
        hass.data["update"]
        .get_entity(entity_id_of("update", "firmware"))
        .async_update()
    )
    web.requests.clear()

    await _assert_not_started(web, install, "install_not_offered")

    assert not web.requests


@pytest.mark.parametrize(
    ("status", "key", "asks_for_password"),
    [
        ("parameter", "web_login_rejected", True),
        ("locked", "install_login_locked", False),
    ],
)
async def test_failed_login_prevents_the_update(
    hass, web, install, status, key, asks_for_password
) -> None:
    """Ask for the password only if it was rejected."""
    web.login_status = status

    await _assert_not_started(web, install, key)

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == (
        [SOURCE_REAUTH] if asks_for_password else []
    )


async def test_other_wallbox_is_not_updated(web, install, host_unit) -> None:
    """Compare the serial number at the host first."""
    host_unit.holding[SERIAL_ADDRESS] = encode_string(
        "G0R7654321", length=SERIAL_REGISTER_COUNT
    )

    await _assert_not_started(web, install, "install_other_wallbox")

    assert not web.requests


@pytest.mark.parametrize("status", ["network", "parameter", "storage", "token"])
async def test_refused_update_is_reported_at_once(web, install, status) -> None:
    """Do not wait for an update the Wallbox did not start."""
    web.start_answer = {"status": status}

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_failed"
    assert web.requests[-1] == START


async def test_missing_confirmation_is_reported(
    web, install, state_of, monkeypatch
) -> None:
    """Give up after the maximum wait without sending the update again."""
    monkeypatch.setattr(coordinator, "INSTALL_MAX_WAIT_S", 0.1)
    web.updates = False

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_not_confirmed"
    assert raised.value.translation_placeholders == {"version": "2.10.0"}
    assert web.starts == [START]
    assert state_of("update", "firmware") == STATE_ON


async def test_old_version_right_after_the_restart_is_no_failure(
    web, install, state_of
) -> None:
    """Give the Wallbox time to report the version it started with."""
    web.stale_answers = 3

    await install()

    assert state_of("update", "firmware") == STATE_OFF


async def test_wrong_version_after_the_restart_is_reported(
    web, web_entry, install, state_of, monkeypatch
) -> None:
    """Do not wait any longer once the Wallbox stays on another version."""
    monkeypatch.setattr(coordinator, "INSTALL_VERSION_SETTLE_S", 0.01)
    web.updates = False

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_wrong_version"
    assert raised.value.translation_placeholders == {
        "version": "2.10.0",
        "installed_version": "2.9.3",
    }
    assert state_of("update", "firmware") == STATE_ON
    assert CONF_UPDATE_REQUEST not in web_entry.data


@pytest.mark.parametrize("ends_token", [True, False], ids=["other-login", "running"])
async def test_old_version_without_a_restart_is_no_failure(
    web, install, monkeypatch, ends_token
) -> None:
    """Keep waiting while the Wallbox is still installing."""
    monkeypatch.setattr(coordinator, "INSTALL_VERSION_SETTLE_S", 0)
    monkeypatch.setattr(coordinator, "INSTALL_MAX_WAIT_S", 0.1)
    web.updates = False
    web.restart_requests = 0

    async def on_start() -> None:
        if not ends_token:
            web._token -= 1

    web.on_start = on_start

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_not_confirmed"


async def test_progress_runs_during_the_restart(
    hass, web, install, entity_id_of
) -> None:
    """Show no percentage before the restart and never complete it unconfirmed."""
    firmware = hass.data["update"].get_entity(entity_id_of("update", "firmware"))
    web.restart_requests = 10**9
    seen = []

    async def show(silent_for: float | None) -> None:
        firmware.coordinator._install_silent_since = (
            None if silent_for is None else hass.loop.time() - silent_for
        )
        delay = update.PROGRESS_INTERVAL * 1.5 * (len(seen) + 1)
        async_fire_time_changed(hass, dt_util.utcnow() + delay)
        attributes = hass.states.get(firmware.entity_id).attributes
        assert attributes["in_progress"] is True
        seen.append(attributes["update_percentage"])

    async def on_start() -> None:
        await show(None)

    web.on_start = on_start
    task = asyncio.create_task(install())
    await web.silenced.wait()
    for silent_for in (0, 60, 119.9, 500):
        await show(silent_for)
    web._silent = 0
    await task

    assert seen == [None, 0, 50, 99, 99]
    attributes = hass.states.get(firmware.entity_id).attributes
    assert attributes["in_progress"] is False
    assert attributes["update_percentage"] is None


@pytest.mark.parametrize("status", ["parameter", "locked"])
async def test_failed_login_after_the_restart_ends_the_wait(
    web, install, status
) -> None:
    """Do not sign in again and again with a password that does not work."""

    async def on_start() -> None:
        web.login_status = status

    web.on_start = on_start

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_not_confirmed"
    assert [query["action"] for query in web.requests].count("login") == 2


async def test_restart_and_phase_switch_are_rejected_during_the_update(
    hass, web, install, entity_id_of, mock_modbus_unit
) -> None:
    """Neither interrupt the update nor risk a pause that stays."""
    keys = []

    async def on_start() -> None:
        for domain, service, key, data in (
            ("button", "press", "restart", {}),
            ("select", "select_option", "ems_relay_matrix", {"option": OPTION}),
        ):
            with pytest.raises(HomeAssistantError) as raised:
                await hass.services.async_call(
                    domain,
                    service,
                    {"entity_id": entity_id_of(domain, key), **data},
                    blocking=True,
                )
            keys.append(raised.value.translation_key)

    web.on_start = on_start

    await install()

    assert keys == ["install_running"] * 2
    assert not mock_modbus_unit.writes
    # Both work again afterwards.
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id_of("button", "restart")},
        blocking=True,
    )
    assert web.requests[-1]["action"] == "reboot"


async def test_update_waits_for_a_phase_switch(web, web_entry, install) -> None:
    """Do not restart the Wallbox while a switch pauses charging."""
    async with web_entry.runtime_data._phase_switch_lock:
        task = asyncio.create_task(install())
        await asyncio.sleep(0.01)
        assert not web.requests

    await task
    assert web.starts == [START]


async def _start_without_result(web, install) -> asyncio.Task[None]:
    started = asyncio.Event()

    async def on_start() -> None:
        started.set()

    web.updates = False
    web.on_start = on_start
    task = asyncio.create_task(install())
    await started.wait()
    return task


async def _pass_check_interval(hass) -> None:
    delay = coordinator.INTERRUPTED_INSTALL_CHECK_INTERVAL + timedelta(seconds=2)
    async_fire_time_changed(hass, dt_util.utcnow() + delay)
    await hass.async_block_till_done(wait_background_tasks=True)


def _press_restart(hass, entity_id_of):
    return hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id_of("button", "restart")},
        blocking=True,
    )


async def test_second_click_does_not_start_a_second_update(
    web, install, monkeypatch
) -> None:
    """Reject it at once instead of repeating the update after an unclear end."""
    monkeypatch.setattr(coordinator, "INSTALL_MAX_WAIT_S", 0.1)
    web.updates = False

    results = await asyncio.gather(install(), install(), return_exceptions=True)

    assert all(isinstance(result, HomeAssistantError) for result in results)
    assert web.starts == [START]


async def test_reload_during_the_update_does_not_allow_a_second_one(
    hass, web, web_entry, install, state_of, entity_id_of
) -> None:
    """Remember the request beyond the entry's runtime and check the version soon."""
    task = await _start_without_result(web, install)
    web._silent = 0

    assert await hass.config_entries.async_reload(web_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    with pytest.raises(HomeAssistantError) as raised:
        await task
    assert raised.value.translation_key == "install_not_confirmed"

    for call in (install(), _press_restart(hass, entity_id_of)):
        with pytest.raises(HomeAssistantError) as raised:
            await call
        assert raised.value.translation_key == "install_running"
    assert len(web.starts) == 1
    # Only the check before the reload may have searched.
    assert "search_update_online_async" not in [
        query["action"] for query in web.requests
    ]

    web.installed = web.latest
    await _pass_check_interval(hass)

    assert state_of("update", "firmware") == STATE_OFF
    assert CONF_UPDATE_REQUEST not in web_entry.data
    await _press_restart(hass, entity_id_of)
    assert web.requests[-1]["action"] == "reboot"


async def test_cancelled_call_does_not_allow_a_second_update(
    hass, web, web_entry, install, state_of
) -> None:
    """Keep the lock and look for the version when the caller is gone."""
    task = await _start_without_result(web, install)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    web._silent = 0

    with pytest.raises(HomeAssistantError) as raised:
        await install()
    assert raised.value.translation_key == "install_running"

    web.installed = web.latest
    await _pass_check_interval(hass)
    assert state_of("update", "firmware") == STATE_OFF


async def test_unknown_result_blocks_only_for_a_while(
    hass, web, web_entry, install, monkeypatch
) -> None:
    """Allow another try once the first update cannot be running any more."""
    web_entry.runtime_data.async_store_update_request("2.10.0")
    await _assert_not_started(web, install, "install_running")

    monkeypatch.setattr(coordinator, "INSTALL_MAX_RUN_S", 0)
    await install()

    assert web.starts == [START]


async def test_restart_prevents_the_update_for_a_while(
    hass, web, web_entry, install, entity_id_of
) -> None:
    """The web interface still answers for a while before the Wallbox goes down."""
    await _press_restart(hass, entity_id_of)
    await _assert_not_started(web, install, "install_restarting")

    web_entry.runtime_data.restarting_until = 0.0
    web.requests.clear()
    web._token = 0
    await install()
    assert web.starts == [START]


async def test_unclear_restart_prevents_the_update_too(
    hass, web, install, entity_id_of
) -> None:
    """A restart reported as failed may still happen."""
    web.reboot_answer = "unclear"
    with pytest.raises(HomeAssistantError) as raised:
        await _press_restart(hass, entity_id_of)
    assert raised.value.translation_key == "restart_failed"

    await _assert_not_started(web, install, "install_restarting")


async def test_unreachable_wallbox_is_not_reported_as_requested(
    hass, web, web_entry, install
) -> None:
    """Do not wait for an update whose request cannot have arrived."""
    web.start_error = ConnectionTimeoutError()

    with pytest.raises(HomeAssistantError) as raised:
        await install()

    assert raised.value.translation_key == "install_failed"
    assert CONF_UPDATE_REQUEST not in web_entry.data


async def test_unreadable_serial_after_the_restart_does_not_end_the_wait(
    web, install, host_unit
) -> None:
    """Modbus may answer before the Wallbox knows its serial number."""
    empty = encode_string("", length=SERIAL_REGISTER_COUNT)

    def know_the_serial_again() -> None:
        host_unit.holding[SERIAL_ADDRESS] = encode_string(
            SERIAL, length=SERIAL_REGISTER_COUNT
        )

    async def on_start() -> None:
        web.restart_requests = 0
        host_unit.holding[SERIAL_ADDRESS] = empty
        asyncio.get_running_loop().call_later(0.05, know_the_serial_again)

    web.on_start = on_start

    await install()

    assert web.starts == [START]


async def test_update_does_not_log_secrets(web, install, state_of, caplog) -> None:
    """Keep password and token out of the log."""
    web.start_answer = NO_ANSWER

    await install()

    assert "token-" not in caplog.text
    assert "web-secret" not in caplog.text
    assert state_of("update", "firmware") != STATE_UNAVAILABLE
