"""Tests for the access to the Wallbox web interface."""

import asyncio
import traceback
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from aiohttp import ClientError, ClientTimeout
from yarl import URL

from custom_components.kathrein_wallbox import web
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

    assert await async_login(hass, "192.0.2.10", "p&ss +%ä") == "abc"

    [(_, url, _, _)] = aioclient_mock.mock_calls
    assert url.query == {"action": "login", "account": "operator", "pass": "p&ss +%ä"}
    assert "p%26ss+%2B%25%C3%A4" in str(url)


async def test_login_error_does_not_carry_the_original_error(
    hass, aioclient_mock
) -> None:
    """Drop errors of the HTTP client, which may contain the password."""
    aioclient_mock.get(LOGIN_URL, exc=ClientError(f"{LOGIN_URL}?pass=secret"))

    with pytest.raises(WebError) as raised:
        await async_login(hass, "192.0.2.10", "secret")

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
        await async_login(hass, "127.0.0.1", "secret")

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


async def test_restart_reports_a_connection_that_is_never_made(
    hass, monkeypatch
) -> None:
    """Do not take a timeout before sending for a restart."""

    async def _hang(*args, **kwargs) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(hass.loop, "create_connection", _hang)
    assert web.REQUEST_TIMEOUT.sock_connect < web.REQUEST_TIMEOUT.total
    monkeypatch.setattr(
        web, "REQUEST_TIMEOUT", ClientTimeout(total=1, sock_connect=0.05)
    )
    monkeypatch.setattr("aiohttp.connector.aiohappyeyeballs.start_connection", _hang)

    with pytest.raises(WebError) as raised:
        await async_restart(hass, "127.0.0.1", "token")

    assert type(raised.value) is WebError


async def test_restart_accepts_an_answer_in_another_encoding(
    hass, socket_enabled
) -> None:
    """Do not report a failed restart because of the text of the answer."""

    async def _answer(reader, writer) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=UTF-8\r\n"
            b'Content-Length: 26\r\n\r\n{"status": "ok", "a": "\xfc"}'
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(_answer, "127.0.0.1", 0)
    url = URL.build(
        scheme="http", host="127.0.0.1", port=server.sockets[0].getsockname()[1]
    )
    async with server:
        with patch(
            "custom_components.kathrein_wallbox.web.URL.build", return_value=url
        ):
            await async_restart(hass, "127.0.0.1", "token")
