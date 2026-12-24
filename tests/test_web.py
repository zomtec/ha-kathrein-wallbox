"""Tests for the access to the Wallbox web interface."""

import traceback

import pytest
from aiohttp import ClientError

from custom_components.kathrein_wallbox.web import WebError, async_login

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
