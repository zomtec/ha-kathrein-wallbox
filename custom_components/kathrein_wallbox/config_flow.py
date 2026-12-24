"""Config flow for Kathrein Wallbox."""

import logging
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError

from .const import (
    CONF_ALLOW_CONTROL,
    CONF_PROXY_HOST,
    CONF_PROXY_PORT,
    CONF_UNIT_ID,
    DEFAULT_ALLOW_CONTROL,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DEVICE_NAME,
    DOMAIN,
    EXPECTED_MAPPING_VERSION,
    MAX_PORT,
    MAX_SCAN_INTERVAL_SECONDS,
    MAX_UNIT_ID,
    MIN_PORT,
    MIN_SCAN_INTERVAL_SECONDS,
    MIN_UNIT_ID,
    get_allow_control,
    get_modbus_params,
    get_scan_interval,
)
from .model import WallboxIdentity
from .web import WebError, WebLoginRejected, async_login

_LOGGER = logging.getLogger(__name__)

CONF_ADVANCED = "advanced"
CONF_REMOVE_CREDENTIALS = "remove_credentials"
WEB_ACCESS_KEYS = (CONF_HOST, CONF_USERNAME, CONF_PASSWORD)
PROXY_KEYS = (CONF_PROXY_HOST, CONF_PROXY_PORT)
ERROR_CANNOT_CONNECT = "cannot_connect"
ERROR_INCOMPLETE_CREDENTIALS = "incomplete_credentials"
ERROR_INCOMPLETE_PROXY = "incomplete_proxy"
ERROR_INVALID_AUTH = "invalid_auth"
ERROR_UNSUPPORTED_DEVICE = "unsupported_device"
ERROR_WEB_CANNOT_CONNECT = "web_cannot_connect"
ERROR_WEB_OTHER_WALLBOX = "web_other_wallbox"
# The Wallbox registers in DHCP as "KWB" followed by its serial number.
DHCP_HOSTNAME_PREFIX = "kwb"


def _number_selector(minimum: int, maximum: int) -> probatio.All[int]:
    """Return a whole-number input box limited to the given range."""
    return probatio.All(
        selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=minimum,
                max=maximum,
                step=1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        probatio.Coerce(int),
    )


# Forms are prefilled with suggested values; a cleared field keeps the shown value.
MODBUS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_PORT): _number_selector(MIN_PORT, MAX_PORT),
        probatio.Optional(CONF_UNIT_ID): _number_selector(MIN_UNIT_ID, MAX_UNIT_ID),
    }
)
CONNECTION_SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): str}).extend(
    MODBUS_SCHEMA.schema
)
USERNAME_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(autocomplete="username")
)
PASSWORD_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(
        type=selector.TextSelectorType.PASSWORD, autocomplete="current-password"
    )
)
CREDENTIALS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): USERNAME_SELECTOR,
        probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
# Unlike the other fields, a cleared proxy field removes the stored value.
ADVANCED_FIELDS = {
    probatio.Optional(CONF_PROXY_HOST): str,
    probatio.Optional(CONF_PROXY_PORT): _number_selector(MIN_PORT, MAX_PORT),
    probatio.Optional(CONF_USERNAME): USERNAME_SELECTOR,
    probatio.Optional(CONF_PASSWORD): PASSWORD_SELECTOR,
}
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_SCAN_INTERVAL): _number_selector(
            MIN_SCAN_INTERVAL_SECONDS, MAX_SCAN_INTERVAL_SECONDS
        ),
        probatio.Optional(CONF_ALLOW_CONTROL): bool,
    }
)
DEFAULT_OPTIONS = {
    CONF_SCAN_INTERVAL: int(DEFAULT_SCAN_INTERVAL.total_seconds()),
    CONF_ALLOW_CONTROL: DEFAULT_ALLOW_CONTROL,
}
SETUP_DEFAULTS = {
    CONF_PORT: DEFAULT_PORT,
    CONF_UNIT_ID: DEFAULT_UNIT_ID,
    **DEFAULT_OPTIONS,
}


class InvalidWallbox(Exception):
    """Raised when the device does not report a supported mapping."""


def _advanced_schema(*, removable_credentials: bool = False) -> dict[Any, Any]:
    """Return the collapsed section with the optional proxy and web access."""
    fields = dict(ADVANCED_FIELDS)
    if removable_credentials:
        fields[probatio.Optional(CONF_REMOVE_CREDENTIALS)] = bool
    return {
        probatio.Required(CONF_ADVANCED): section(
            probatio.Schema(fields), {"collapsed": True}
        )
    }


def _without_proxy(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the connection data that reaches the Wallbox directly."""
    return {key: value for key, value in data.items() if key not in PROXY_KEYS}


def _flatten_advanced(user_input: dict[str, Any]) -> dict[str, Any]:
    """Move the filled advanced fields to the top level."""
    advanced = user_input[CONF_ADVANCED]
    return {
        **{key: value for key, value in user_input.items() if key != CONF_ADVANCED},
        **{key: value for key, value in advanced.items() if value},
    }


async def _async_read_identity(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> WallboxIdentity:
    """Read the identity registers through the proxy or directly."""
    params = get_modbus_params(data)
    async with async_get_temporary_unit(hass, params, data[CONF_UNIT_ID]) as unit:
        identity = WallboxIdentity(unit)
        await identity.async_update()
    return identity


async def _async_validate_input(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[str, str]:
    """Check the mapping version and retrieve the device identity."""
    identity = await _async_read_identity(hass, user_input)
    if identity.mapping_version != EXPECTED_MAPPING_VERSION or not identity.serial:
        raise InvalidWallbox
    return identity.serial, identity.device_type or DEVICE_NAME


async def _async_validate_for_form(
    hass: HomeAssistant, user_input: dict[str, Any], errors: dict[str, str]
) -> tuple[str, str] | None:
    """Return the device identity, or None after adding the matching form error."""
    if (CONF_PROXY_HOST in user_input) != (CONF_PROXY_PORT in user_input):
        errors["base"] = ERROR_INCOMPLETE_PROXY
        return None
    if (CONF_USERNAME in user_input) != (CONF_PASSWORD in user_input):
        errors["base"] = ERROR_INCOMPLETE_CREDENTIALS
        return None
    try:
        return await _async_validate_input(hass, user_input)
    except InvalidWallbox:
        errors["base"] = ERROR_UNSUPPORTED_DEVICE
    except (HomeAssistantError, ModbusError) as err:
        _LOGGER.warning("Unable to connect to the Kathrein Wallbox: %s", err)
        errors["base"] = ERROR_CANNOT_CONNECT
    return None


async def _async_validate_web_access(
    hass: HomeAssistant, data: Mapping[str, Any], serial: str, errors: dict[str, str]
) -> bool:
    """Sign in with the entered credentials or add the matching form error."""
    if CONF_PASSWORD not in data:
        return True
    try:
        identity = await _async_read_identity(hass, _without_proxy(data))
    except (HomeAssistantError, ModbusError) as err:
        # A Wallbox behind a proxy may not accept a second Modbus connection.
        _LOGGER.debug("Unable to check the serial number at the host: %s", err)
    else:
        # Do not send the password to a different device than the one set up.
        if identity.serial != serial:
            errors["base"] = ERROR_WEB_OTHER_WALLBOX
            return False
    try:
        await async_login(
            hass, data[CONF_HOST], data[CONF_USERNAME], data[CONF_PASSWORD]
        )
    except WebLoginRejected:
        errors["base"] = ERROR_INVALID_AUTH
    except WebError:
        errors["base"] = ERROR_WEB_CANNOT_CONNECT
    return not errors


async def _async_reports_serial(
    hass: HomeAssistant, connection_data: Mapping[str, Any], serial: str
) -> bool:
    """Return whether the connection reaches the Wallbox with this serial number."""
    try:
        reported_serial, _ = await _async_validate_input(hass, dict(connection_data))
    except (InvalidWallbox, HomeAssistantError, ModbusError) as err:
        _LOGGER.debug("No Wallbox at %s: %s", connection_data[CONF_HOST], err)
        return False
    return reported_serial == serial


async def _async_wallbox_moved(
    hass: HomeAssistant, entry: ConfigEntry, serial: str, ip: str
) -> bool:
    """Return whether the Wallbox no longer answers at its stored host but at the IP."""
    # Entries without a proxy field may still have a Modbus proxy as host, so only
    # replace an address that failed.
    direct = _without_proxy(entry.data)
    if direct[CONF_HOST] == ip or await _async_reports_serial(hass, direct, serial):
        return False
    return await _async_reports_serial(hass, {**direct, CONF_HOST: ip}, serial)


class KathreinWallboxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a user-configured or discovered Wallbox."""

    VERSION = 1
    _discovered_host: str

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow for the polling interval and control permission."""
        return KathreinWallboxOptionsFlowHandler()

    async def _async_create_validated_entry(
        self,
        user_input: dict[str, Any],
        errors: dict[str, str],
        *,
        raise_on_progress: bool = True,
    ) -> ConfigFlowResult | None:
        """Create the entry if the device validates, otherwise add form errors."""
        user_input = {**SETUP_DEFAULTS, **_flatten_advanced(user_input)}
        identity = await _async_validate_for_form(self.hass, user_input, errors)
        if identity is None:
            return None
        serial, device_type = identity
        await self.async_set_unique_id(serial, raise_on_progress=raise_on_progress)
        self._abort_if_unique_id_configured()
        if not await _async_validate_web_access(self.hass, user_input, serial, errors):
            return None
        options = {key: user_input[key] for key in DEFAULT_OPTIONS}
        data = {key: value for key, value in user_input.items() if key not in options}
        return self.async_create_entry(title=device_type, data=data, options=options)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate the connection and create a config entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            # Manual setup, e.g. through a proxy, takes over an open discovery.
            result = await self._async_create_validated_entry(
                user_input, errors, raise_on_progress=False
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA.extend(OPTIONS_SCHEMA.schema).extend(
                    _advanced_schema()
                ),
                SETUP_DEFAULTS,
            ),
            errors=errors,
        )

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a Wallbox found by DHCP and update the address of a known one."""
        serial = discovery_info.hostname[len(DHCP_HOSTNAME_PREFIX) :].upper()
        await self.async_set_unique_id(serial)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, serial
        )
        # An ignored entry has no connection data to check or update.
        if (
            entry is not None
            and entry.source != config_entries.SOURCE_IGNORE
            and await _async_wallbox_moved(self.hass, entry, serial, discovery_info.ip)
        ):
            self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        self._abort_if_unique_id_configured()
        self._discovered_host = discovery_info.ip
        self.context["title_placeholders"] = {CONF_HOST: discovery_info.ip}
        return await self.async_step_dhcp_confirm()

    async def async_step_dhcp_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered Wallbox after reading it like a manual setup."""
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._async_create_validated_entry(
                {CONF_HOST: self._discovered_host, **user_input}, errors
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="dhcp_confirm",
            data_schema=self.add_suggested_values_to_schema(
                MODBUS_SCHEMA.extend(OPTIONS_SCHEMA.schema).extend(_advanced_schema()),
                SETUP_DEFAULTS,
            ),
            description_placeholders={CONF_HOST: self._discovered_host},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow changing the connection parameters after the initial setup."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            data = {**_without_proxy(entry.data), **_flatten_advanced(user_input)}
            if data.pop(CONF_REMOVE_CREDENTIALS, False):
                data.pop(CONF_USERNAME, None)
                data.pop(CONF_PASSWORD, None)
            identity = await _async_validate_for_form(self.hass, data, errors)
            if identity is not None:
                serial, _ = identity
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_mismatch()
                # A web interface that is down must not block other changes.
                web_access_changed = any(
                    data.get(key) != entry.data.get(key) for key in WEB_ACCESS_KEYS
                )
                if not web_access_changed or await _async_validate_web_access(
                    self.hass, data, serial, errors
                ):
                    return self.async_update_reload_and_abort(entry, data=data)

        # The stored password is never sent to the form; an empty field keeps it.
        advanced = {
            key: value for key, value in entry.data.items() if key != CONF_PASSWORD
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA.extend(
                    _advanced_schema(removable_credentials=CONF_PASSWORD in entry.data)
                ),
                {**entry.data, CONF_ADVANCED: advanced},
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for new credentials after the web interface rejected the stored ones."""
        self.context["title_placeholders"] = {CONF_HOST: entry_data[CONF_HOST]}
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Test and store new credentials."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None and await _async_validate_web_access(
            self.hass, {**entry.data, **user_input}, str(entry.unique_id), errors
        ):
            return self.async_update_reload_and_abort(entry, data_updates=user_input)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA, {CONF_USERNAME: entry.data.get(CONF_USERNAME)}
            ),
            description_placeholders={"title": entry.title},
            errors=errors,
        )


class KathreinWallboxOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    """Handle the polling interval and control permission after initial setup."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options; connection settings belong to reconfigure."""
        current = {
            CONF_SCAN_INTERVAL: int(
                get_scan_interval(self.config_entry).total_seconds()
            ),
            CONF_ALLOW_CONTROL: get_allow_control(self.config_entry),
        }
        if user_input is not None:
            return self.async_create_entry(data={**current, **user_input})

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(OPTIONS_SCHEMA, current),
        )
