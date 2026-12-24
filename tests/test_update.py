"""Tests for the firmware entity."""

import asyncio
import json
from datetime import timedelta
from http import HTTPStatus

import pytest
from conftest import CREDENTIALS, HOST
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_PASSWORD, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from modbus_connection.encode import encode_string
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kathrein_wallbox.const import DOMAIN
from custom_components.kathrein_wallbox.model import (
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)
from custom_components.kathrein_wallbox.update import format_changes

BASE_URL = f"https://{HOST}/wallbox"
ACCEPTED = '{"login": {"status": "ok", "token": "secret-token"}}'
REJECTED = '{"login": {"status": "parameter", "token": ""}}'
LOCKED = '{"login": {"status": "locked", "token": ""}}'
CHECK = ["login.php", "info.php", "update.php"]
RESULT_READ = ["login.php", "info.php"]
SEARCH_TIME = timedelta(minutes=5)
CHANGES = (
    "Version 2.10.0 (10.11.2026) <br>- §14a EnWG über EEBUS<br>- PHP-Update<br><br>"
    "Version 2.9.3 (27.07.2026) <br>- Neues Ereignisprotokoll<br><br>"
    "Version 2.8.4 (17.03.2026)<br>- Behebt ein Problem"
)
NOTES_2_10_0 = (
    r"## Version 2\.10\.0 \(10\.11\.2026\)" + "\n\n"
    r"- §14a EnWG über EEBUS" + "\n" + r"- PHP\-Update"
)
NOTES_2_9_3 = r"## Version 2\.9\.3 \(27\.07\.2026\)" + "\n\n- Neues Ereignisprotokoll"


@pytest.fixture
def serve(aioclient_mock):
    """Return a function that sets the answers of the web interface."""

    def _serve(
        installed: str = "2.9.3",
        latest: str | None = "2.10.0",
        login: str = ACCEPTED,
        info: dict | None = None,
        search: dict | None = None,
    ) -> None:
        aioclient_mock.clear_requests()
        table = {
            "apiVersion": "4.7",
            "linuxVersion": installed,
            "otiVersion": latest,
            "otiInfo": CHANGES,
        }
        info = info or {"text": json.dumps({"status": "ok", "tbl_version": table})}
        aioclient_mock.get(f"{BASE_URL}/login.php", text=login)
        aioclient_mock.get(f"{BASE_URL}/info.php", **info)
        aioclient_mock.get(f"{BASE_URL}/update.php", **(search or {}))

    return _serve


@pytest.fixture
def set_up_and_check(hass, web_entry, setup_integration):
    """Return a function that sets up the entry and waits for the first check."""

    async def _async_set_up_and_check() -> None:
        await setup_integration()
        await hass.async_block_till_done(wait_background_tasks=True)

    return _async_set_up_and_check


@pytest.fixture
def pass_time(hass, freezer):
    """Return a function that lets time pass, including a due check."""

    async def _async_pass_time(delta: timedelta) -> None:
        freezer.tick(delta + timedelta(seconds=2))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    return _async_pass_time


def _pages(aioclient_mock) -> list[str]:
    return [url.name for _, url, _, _ in aioclient_mock.mock_calls]


@pytest.mark.parametrize(
    ("installed", "latest", "expected_state", "expected_latest"),
    [
        ("2.9.3", "2.10.0", STATE_ON, "2.10.0"),
        ("2.10.0", "2.10.0", STATE_OFF, "2.10.0"),
        ("2.10.0", "", STATE_OFF, "2.10.0"),
        ("2.10.0", None, STATE_OFF, "2.10.0"),
        ("2.10.0", "2.10.0 ", STATE_OFF, "2.10.0"),
        ("2.10.0", "2.9.3", STATE_OFF, "2.9.3"),
        ("2.10.0", "unknown", STATE_OFF, "unknown"),
    ],
    ids=["newer", "same", "none", "null", "space", "older", "not-comparable"],
)
async def test_entity_shows_the_versions(
    hass,
    serve,
    set_up_and_check,
    entity_id_of,
    installed,
    latest,
    expected_state,
    expected_latest,
) -> None:
    """Offer only a newer version."""
    serve(installed, latest)

    await set_up_and_check()

    state = hass.states.get(entity_id_of("update", "firmware"))
    assert state.state == expected_state
    assert state.attributes["installed_version"] == installed
    assert state.attributes["latest_version"] == expected_latest
    assert state.attributes["supported_features"] == (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )


async def test_check_reads_and_searches_once_a_day(
    serve, set_up_and_check, pass_time, aioclient_mock
) -> None:
    """Sign in for the check and for its result and never request an installation."""
    serve()

    await set_up_and_check()

    assert _pages(aioclient_mock) == CHECK
    assert [dict(url.query) for _, url, _, _ in aioclient_mock.mock_calls[1:]] == [
        {"action": "get_version", "client": "-1", "user": "secret-token"},
        {"action": "search_update_online_async", "user": "secret-token"},
    ]
    await pass_time(SEARCH_TIME)
    assert _pages(aioclient_mock) == [*CHECK, *RESULT_READ]
    await pass_time(timedelta(hours=23))
    assert _pages(aioclient_mock) == [*CHECK, *RESULT_READ]
    await pass_time(timedelta(hours=1))
    assert _pages(aioclient_mock) == [*CHECK, *RESULT_READ, *CHECK]


async def test_found_version_shows_up_after_the_search(
    serve, set_up_and_check, pass_time, state_of
) -> None:
    """Do not wait for the next day to read the result of the search."""
    serve(latest="2.9.3")
    await set_up_and_check()
    assert state_of("update", "firmware") == STATE_OFF

    serve(latest="2.10.0")
    await pass_time(SEARCH_TIME)

    assert state_of("update", "firmware") == STATE_ON


async def test_requested_check_searches_and_delays_the_pending_read(
    hass, serve, set_up_and_check, pass_time, entity_id_of, aioclient_mock
) -> None:
    """Read the result once, after the latest search."""
    serve()
    await set_up_and_check()
    await pass_time(SEARCH_TIME / 2)

    await (
        hass.data["update"]
        .get_entity(entity_id_of("update", "firmware"))
        .async_update()
    )
    await pass_time(SEARCH_TIME / 2 + timedelta(seconds=10))
    assert _pages(aioclient_mock) == CHECK * 2

    await pass_time(SEARCH_TIME / 2)
    assert _pages(aioclient_mock) == [*CHECK * 2, *RESULT_READ]


async def test_unload_drops_the_pending_read(
    hass, web_entry, serve, set_up_and_check, pass_time, aioclient_mock
) -> None:
    """Send nothing for an entry that is not loaded."""
    serve()
    await set_up_and_check()

    assert await hass.config_entries.async_unload(web_entry.entry_id)
    await pass_time(SEARCH_TIME)

    assert _pages(aioclient_mock) == CHECK


async def test_release_notes_are_served(
    hass, serve, set_up_and_check, entity_id_of, hass_ws_client
) -> None:
    """Show the changes of the new version."""
    serve()
    await set_up_and_check()
    client = await hass_ws_client(hass)

    await client.send_json_auto_id(
        {
            "type": "update/release_notes",
            "entity_id": entity_id_of("update", "firmware"),
        }
    )

    assert (await client.receive_json())["result"] == NOTES_2_10_0


@pytest.mark.parametrize(
    ("changes", "installed", "expected"),
    [
        (CHANGES, "2.9.3", NOTES_2_10_0),
        (CHANGES, "2.10.0", NOTES_2_10_0),
        (CHANGES, "2.8.4", f"{NOTES_2_10_0}\n\n{NOTES_2_9_3}"),
        (CHANGES, "2.9.4", NOTES_2_10_0),
        (f"Hinweis<br>{CHANGES}", "2.10.0", f"Hinweis\n\n{NOTES_2_10_0}"),
        ("Version 2.9.3", "2.10.0", r"## Version 2\.9\.3" + "\n"),
        ("Kleine Korrekturen", "2.9.3", "Kleine Korrekturen"),
        ("", "2.9.3", None),
    ],
    ids=[
        "one-newer",
        "up-to-date",
        "two-newer",
        "installed-not-listed",
        "introduction",
        "only-older",
        "no-heading",
        "empty",
    ],
)
def test_format_changes_selects_the_versions(changes, installed, expected) -> None:
    """Keep only the versions the user does not have yet."""
    assert format_changes(changes, installed) == expected


def test_format_changes_keeps_no_markup() -> None:
    """Show markup in the untrusted text as text."""
    changes = (
        "Version 2.10.0<br>- <b>A</b> &lt;script&gt;x&lt;/script&gt;<BR/>"
        "- [link](https://example.com)<br># 5 < 6 A"
    )

    assert format_changes(changes, "2.9.3") == (
        "## Version 2\\.10\\.0\n\n"
        "- A \\<script\\>x\\<\\/script\\>\n"
        "- \\[link\\]\\(https\\:\\/\\/example\\.com\\)\n"
        "\\# 5 \\< 6 A"
    )


def test_format_changes_accepts_many_nested_bullets() -> None:
    """Keep only the first bullet of a line, however many follow."""
    assert format_changes("- " * 5000 + "A", "2.9.3") == "- " + r"\- " * 4999 + "A"


@pytest.mark.parametrize(
    "answer",
    [
        {"status": HTTPStatus.INTERNAL_SERVER_ERROR},
        {"exc": TimeoutError()},
        {"text": "<html></html>"},
        {"text": '{"status": "token"}'},
        {"text": '{"status": "ok", "tbl_version": {"linuxVersion": ""}}'},
    ],
)
async def test_failed_check_leaves_modbus_alone_and_is_repeated(
    serve, set_up_and_check, state_of, pass_time, aioclient_mock, caplog, answer
) -> None:
    """Report only the firmware as unavailable and try again after an hour."""
    serve(info=answer)

    await set_up_and_check()

    assert state_of("update", "firmware") == STATE_UNAVAILABLE
    assert state_of("sensor", "charging_state") != STATE_UNAVAILABLE
    assert _pages(aioclient_mock) == ["login.php", "info.php"]
    assert "secret" not in caplog.text
    serve()
    await pass_time(timedelta(hours=1))
    assert state_of("update", "firmware") == STATE_ON


async def test_failed_search_keeps_the_versions(
    serve, set_up_and_check, state_of, aioclient_mock
) -> None:
    """Show the versions although the Wallbox cannot search for new ones."""
    serve(search={"exc": TimeoutError()})

    await set_up_and_check()

    assert _pages(aioclient_mock) == CHECK
    assert state_of("update", "firmware") == STATE_ON


async def test_rejected_password_is_not_tried_again(
    hass, serve, set_up_and_check, state_of, entity_id_of, pass_time, aioclient_mock
) -> None:
    """Ask for the password and stop checking, also on request."""
    serve(login=REJECTED)

    await set_up_and_check()
    await pass_time(timedelta(days=2))
    await (
        hass.data["update"]
        .get_entity(entity_id_of("update", "firmware"))
        .async_update()
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _pages(aioclient_mock) == ["login.php"]
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert state_of("update", "firmware") == STATE_UNAVAILABLE
    assert state_of("sensor", "charging_state") != STATE_UNAVAILABLE


async def test_new_password_resumes_the_checks(
    hass, serve, set_up_and_check, state_of, aioclient_mock
) -> None:
    """Check again right after the user entered the new password."""
    serve(login=REJECTED)
    await set_up_and_check()
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    serve()

    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _pages(aioclient_mock) == ["login.php", *CHECK]
    assert state_of("update", "firmware") == STATE_ON
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_locked_login_waits_for_the_next_day(
    hass, serve, set_up_and_check, pass_time, aioclient_mock
) -> None:
    """Neither ask for a password nor sign in again soon."""
    serve(login=LOCKED)

    await set_up_and_check()
    await pass_time(timedelta(hours=2))

    assert _pages(aioclient_mock) == ["login.php"]
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    await pass_time(timedelta(hours=22))
    assert _pages(aioclient_mock) == ["login.php"] * 2


async def test_check_sends_no_password_to_another_wallbox(
    host_unit, serve, set_up_and_check, state_of, aioclient_mock
) -> None:
    """Compare the serial number at the host first."""
    serve()
    host_unit.holding[SERIAL_ADDRESS] = encode_string(
        "G0R7654321", length=SERIAL_REGISTER_COUNT
    )

    await set_up_and_check()

    assert not aioclient_mock.mock_calls
    assert state_of("update", "firmware") == STATE_UNAVAILABLE


async def test_check_and_restart_do_not_overlap(
    hass, web_entry, serve, set_up_and_check, entity_id_of, aioclient_mock
) -> None:
    """Do not let one login end the other."""
    serve()
    aioclient_mock.get(f"{BASE_URL}/client.php", text='{"status": "ok"}')
    await set_up_and_check()

    async with web_entry.runtime_data.web_lock:
        task = hass.async_create_task(
            hass.services.async_call(
                "button",
                "press",
                {"entity_id": entity_id_of("button", "restart")},
                blocking=True,
            )
        )
        await asyncio.sleep(0.01)
        assert _pages(aioclient_mock) == CHECK
        # A phase switch does not have to wait for the web interface.
        async with asyncio.timeout(1):
            await web_entry.runtime_data.async_wait_for_phase_switch()

    await task
    assert _pages(aioclient_mock) == [*CHECK, "login.php", "client.php"]


async def test_entity_exists_only_with_password(
    hass, web_entry, serial, serve, set_up_and_check, entity_id_of
) -> None:
    """Remove the entity together with the password."""
    serve()
    await set_up_and_check()
    entity_id = entity_id_of("update", "firmware")

    hass.config_entries.async_update_entry(
        web_entry,
        data={k: v for k, v in web_entry.data.items() if k not in CREDENTIALS},
    )
    await hass.config_entries.async_reload(web_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(entity_id) is None
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id("update", DOMAIN, f"{serial}_firmware")
