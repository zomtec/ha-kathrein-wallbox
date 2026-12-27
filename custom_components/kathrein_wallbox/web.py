"""Access to the web interface of the Wallbox."""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

from aiohttp import (
    ClientConnectorError,
    ClientError,
    ClientHandlerType,
    ClientOSError,
    ClientPayloadError,
    ClientRequest,
    ClientResponse,
    ClientTimeout,
    ConnectionTimeoutError,
    ServerDisconnectedError,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from modbus_connection import ModbusError
from yarl import URL

from .const import without_proxy
from .model import async_read_identity

_LOGGER = logging.getLogger(__name__)

LOGIN_PATH = "/wallbox/login.php"
# The web interface asks only for a password, but the request needs an account.
LOGIN_ACCOUNT = "operator"
CLIENT_PATH = "/wallbox/client.php"
INFO_PATH = "/wallbox/info.php"
UPDATE_PATH = "/wallbox/update.php"
# The web interface sends this ID unless the Wallbox is part of a mesh. Which Wallbox
# of a mesh it addresses is unknown.
THIS_WALLBOX = "-1"
REQUEST_TIMEOUT = ClientTimeout(total=10, sock_connect=5)
# The Wallbox may download the whole update before it answers.
UPDATE_START_MAX_S = 600.0
UPDATE_START_TIMEOUT = ClientTimeout(total=UPDATE_START_MAX_S, sock_connect=5)
# Answers of the web interface to a request it did not carry out; "storage" means the
# Wallbox could not write the downloaded file, so the update did not start.
REFUSED_STATUSES = ("network", "parameter", "storage", "token")


class WebError(Exception):
    """Raised without URL or credentials when there is no usable answer."""


class WebNotSent(WebError):
    """Raised when no connection was made, so a request cannot have arrived."""


class WebAnswerLost(WebError):
    """Raised when a request may have arrived but its answer did not."""


class WebOtherWallbox(WebError):
    """Raised when a different Wallbox answers at the host."""


class WebTokenRejected(WebError):
    """Raised when a token is no longer valid, for example after a restart."""


class WebLoginRejected(WebError):
    """Raised when the web interface does not accept the password."""


class WebLoginLocked(WebError):
    """Raised when the web interface temporarily accepts no login at all."""


@dataclass(frozen=True, slots=True)
class FirmwareInfo:
    """Firmware versions known to the Wallbox."""

    installed_version: str
    latest_version: str
    # HTML with the changes of the latest and older versions, newest first.
    changes: str


async def _async_send_once(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    """Hide a lost connection from aiohttp, which would send the request again."""
    try:
        return await handler(request)
    except ClientConnectorError as err:
        error: WebError = WebNotSent(type(err).__name__)
    except (ClientOSError, ServerDisconnectedError) as err:
        error = WebAnswerLost(type(err).__name__)
    raise error


async def _async_get(
    hass: HomeAssistant,
    host: str,
    path: str,
    query: dict[str, str],
    request_timeout: ClientTimeout = REQUEST_TIMEOUT,
) -> str:
    """Return the text of a page of the web interface."""
    # The Wallbox has a self-signed certificate.
    session = async_get_clientsession(hass, verify_ssl=False)
    try:
        url = URL.build(scheme="https", host=host, path=path, query=query)
        async with session.get(
            url,
            timeout=request_timeout,
            allow_redirects=False,
            middlewares=(_async_send_once,),
        ) as response:
            if response.status == HTTPStatus.OK:
                return await response.text(errors="replace")
            error = WebError(f"HTTP status {response.status}")
    except ConnectionTimeoutError as err:
        error = WebNotSent(type(err).__name__)
    except (ClientPayloadError, TimeoutError) as err:
        error = WebAnswerLost(type(err).__name__)
    except (ClientError, ValueError) as err:
        error = WebError(type(err).__name__)
    # Raised outside the handler, as the original error can contain URL and password.
    raise error


async def _async_get_json(
    hass: HomeAssistant,
    host: str,
    path: str,
    query: dict[str, str],
    request_timeout: ClientTimeout = REQUEST_TIMEOUT,
) -> Any:
    """Return the decoded JSON of a page, which is not marked as JSON."""
    text = await _async_get(hass, host, path, query, request_timeout)
    if not text.strip():
        # Without a stated length, a connection cut off early looks like an empty page.
        raise WebAnswerLost("empty answer")
    try:
        return json.loads(text)
    except ValueError:
        return None


async def async_login(hass: HomeAssistant, host: str, password: str) -> str:
    """Sign in and return the token for further requests."""
    answer = await _async_get_json(
        hass,
        host,
        LOGIN_PATH,
        {"action": "login", "account": LOGIN_ACCOUNT, "pass": password},
    )
    match answer:
        case {"login": {"status": "locked"}}:
            raise WebLoginLocked("login locked")
        # A rejected login is answered with status 200 and an empty token.
        case {"login": {"token": ""}}:
            raise WebLoginRejected("password rejected")
        case {"login": {"token": str(token)}}:
            return token
    raise WebError("unexpected answer")


async def async_sign_in(
    hass: HomeAssistant, data: Mapping[str, Any], serial: str
) -> str:
    """Sign in with the stored connection data if the host is the right Wallbox."""
    try:
        identity = await async_read_identity(hass, without_proxy(data))
    except (HomeAssistantError, ModbusError) as err:
        # Modbus may hang, or accept no second connection next to a proxy.
        _LOGGER.debug("Unable to check the serial number at the host: %s", err)
    else:
        # Do not send the password to a different device than the one set up.
        if identity.serial != serial:
            raise WebOtherWallbox("a different Wallbox answers")
    return await async_login(hass, data[CONF_HOST], data[CONF_PASSWORD])


async def async_restart(hass: HomeAssistant, host: str, token: str) -> None:
    """Restart the Wallbox."""
    try:
        answer = await _async_get_json(
            hass,
            host,
            CLIENT_PATH,
            {"action": "reboot", "user": token, "id": THIS_WALLBOX},
        )
    except WebAnswerLost:
        # The Wallbox may go down before it answers.
        _LOGGER.debug("The Wallbox did not answer the restart request")
        return
    match answer:
        case {"status": "ok"}:
            return
        case {"status": str(status)}:
            _LOGGER.debug("The Wallbox refused to restart with status %r", status)
        case _:
            _LOGGER.debug("The Wallbox gave no status for the restart request")
    raise WebError


async def async_read_firmware(
    hass: HomeAssistant, host: str, token: str
) -> FirmwareInfo:
    """Read the installed version and the latest one the Wallbox has found."""
    answer = await _async_get_json(
        hass,
        host,
        INFO_PATH,
        {"action": "get_version", "client": THIS_WALLBOX, "user": token},
    )
    match answer:
        case {
            "status": "ok",
            "tbl_version": {
                "linuxVersion": str(installed),
                "otiVersion": str() | None as latest,
                "otiInfo": str() | None as changes,
            },
        } if installed.strip():
            # The latest version is empty while the Wallbox knows of none.
            installed = installed.strip()
            latest = (latest or "").strip() or installed
            return FirmwareInfo(installed, latest, changes or "")
        case {"status": "token"}:
            raise WebTokenRejected
    raise WebError


async def async_search_firmware(hass: HomeAssistant, host: str, token: str) -> None:
    """Let the Wallbox look for a new version online, without installing it."""
    await _async_get(
        hass,
        host,
        UPDATE_PATH,
        {"action": "search_update_online_async", "user": token},
    )


async def async_is_in_mesh(hass: HomeAssistant, host: str, token: str) -> bool:
    """Return whether the Wallbox is connected to others, reachable or not."""
    answer = await _async_get_json(
        hass, host, CLIENT_PATH, {"action": "get_clients", "user": token}
    )
    match answer:
        case {"status": "ok", "tbl_clients": "" | [] | [_]}:
            return False
        case {"status": "ok", "tbl_clients": [_, _, *_]}:
            return True
    raise WebError


async def async_start_update(hass: HomeAssistant, host: str, token: str) -> None:
    """Let the Wallbox download and install its latest version.

    Raises only if the Wallbox refused or was not reached. Without a clear answer the
    update may be running, so the caller has to compare the versions and must not send
    it again.
    """
    try:
        answer = await _async_get_json(
            hass,
            host,
            UPDATE_PATH,
            {"action": "update_online", "client": THIS_WALLBOX, "user": token},
            UPDATE_START_TIMEOUT,
        )
    except WebNotSent:
        raise
    except WebError:
        _LOGGER.debug("The Wallbox gave no usable answer to the update request")
        return
    match answer:
        case {"status": str(status)} if status in REFUSED_STATUSES:
            raise WebError
