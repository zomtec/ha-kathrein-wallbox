"""Access to the web interface of the Wallbox."""

import json
from http import HTTPStatus

from aiohttp import (
    ClientError,
    ClientHandlerType,
    ClientOSError,
    ClientRequest,
    ClientResponse,
    ClientTimeout,
    ServerDisconnectedError,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

LOGIN_PATH = "/wallbox/login.php"
REQUEST_TIMEOUT = ClientTimeout(total=10)


class WebError(Exception):
    """Raised without details when the web interface gives no usable answer."""


class WebLoginRejected(WebError):
    """Raised when the web interface does not accept the credentials."""


async def _async_send_once(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    """Hide a lost connection from aiohttp, which would send the request again."""
    try:
        return await handler(request)
    except ClientOSError, ServerDisconnectedError:
        pass
    raise WebError


async def _async_get(
    hass: HomeAssistant, host: str, path: str, query: dict[str, str]
) -> str:
    """Return the text of a page of the web interface."""
    # The Wallbox has a self-signed certificate.
    session = async_get_clientsession(hass, verify_ssl=False)
    try:
        url = URL.build(scheme="https", host=host, path=path, query=query)
        async with session.get(
            url,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=False,
            middlewares=(_async_send_once,),
        ) as response:
            if response.status == HTTPStatus.OK:
                return await response.text()
    except ClientError, TimeoutError, ValueError:
        pass
    # Raised outside the handler, as the original error can contain URL and password.
    raise WebError


async def async_login(
    hass: HomeAssistant, host: str, username: str, password: str
) -> str:
    """Sign in and return the token for further requests."""
    text = await _async_get(
        hass,
        host,
        LOGIN_PATH,
        {"action": "login", "account": username, "pass": password},
    )
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    match answer:
        # A rejected login is answered with status 200 and an empty token.
        case {"login": {"token": ""}}:
            raise WebLoginRejected
        case {"login": {"token": str(token)}}:
            return token
    raise WebError
