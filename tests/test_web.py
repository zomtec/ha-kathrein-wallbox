"""Tests for the access to the Wallbox web interface."""

import asyncio
import traceback
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from aiohttp import ClientError
from yarl import URL

from custom_components.kathrein_wallbox.web import (
    WebError,
    async_login,
    async_restart,
)

LOGIN_URL = "https://192.0.2.10/wallbox/login.php"


async def test_login_returns_the_token(hass, aioclient_mock) -> None:
    """Read the token although the answer is not marked as JSON."""
    aioclient_mock.get(
        LOGIN_URL,
        text='{"login": {"token": "abc"}}',
        headers={"Content-Type": "text/html; charset=UTF-8"},
    )

    assert await async_login(hass, "192.0.2.10", "owner", "p&ss +%ä") == "abc"

    [(_, url, _, _)] = aioclient_mock.mock_calls
    assert url.query == {"action": "login", "account": "owner", "pass": "p&ss +%ä"}
    assert "p%26ss+%2B%25%C3%A4" in str(url)


async def test_login_error_does_not_carry_the_original_error(
    hass, aioclient_mock
) -> None:
    """Drop errors of the HTTP client, which may contain the password."""
    aioclient_mock.get(LOGIN_URL, exc=ClientError(f"{LOGIN_URL}?pass=secret"))

    with pytest.raises(WebError) as raised:
        await async_login(hass, "192.0.2.10", "owner", "secret")

    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert "secret" not in "".join(traceback.format_exception_only(raised.value))


@pytest.fixture
async def dropped_requests(hass, socket_enabled) -> AsyncIterator[list[bytes]]:
    """Serve a web interface that closes every connection without an answer."""
    requests: list[bytes] = []

    async def _close_without_answer(reader, writer) -> None:
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.close()

    server = await asyncio.start_server(_close_without_answer, "127.0.0.1", 0)
    url = URL.build(
        scheme="http", host="127.0.0.1", port=server.sockets[0].getsockname()[1]
    )
    async with server:
        with patch(
            "custom_components.kathrein_wallbox.web.URL.build", return_value=url
        ):
            yield requests


async def test_login_is_sent_only_once(hass, dropped_requests) -> None:
    """Do not repeat a request after the Wallbox closed the connection."""
    with pytest.raises(WebError) as raised:
        await async_login(hass, "127.0.0.1", "owner", "secret")

    assert len(dropped_requests) == 1
    assert raised.value.__context__ is None


async def test_restart_is_sent_only_once_and_needs_no_answer(
    hass, dropped_requests
) -> None:
    """Accept that the Wallbox goes down before it answers."""
    await async_restart(hass, "127.0.0.1", "token")

    assert len(dropped_requests) == 1


async def test_restart_reports_a_refused_connection(hass, socket_enabled) -> None:
    """Report a request that never reached the Wallbox."""
    server = await asyncio.start_server(lambda *_: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    url = URL.build(scheme="http", host="127.0.0.1", port=port)

    with (
        patch("custom_components.kathrein_wallbox.web.URL.build", return_value=url),
        pytest.raises(WebError),
    ):
        await async_restart(hass, "127.0.0.1", "token")
