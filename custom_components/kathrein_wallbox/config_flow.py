"""Config flow for Kathrein Wallbox."""

import logging
from collections.abc import Mapping
from typing import Any, NamedTuple

import probatio
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError

from .const import (
    CONF_ALLOW_CONTROL,
    CONF_CONTROL_METHOD,
    CONF_PROXY_HOST,
    CONF_PROXY_PORT,
    CONF_UNIT_ID,
    CONTROL_METHOD_CURRENT,
    CONTROL_METHODS,
    DEFAULT_ALLOW_CONTROL,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DEVICE_NAME,
    DOMAIN,
    MAX_PORT,
    MAX_SCAN_INTERVAL_SECONDS,
    MAX_UNIT_ID,
    MIN_PORT,
    MIN_SCAN_INTERVAL_SECONDS,
    MIN_UNIT_ID,
    SUPPORTED_MAPPING_VERSIONS,
    get_allow_control,
    get_control_method,
    get_modbus_params,
    get_scan_interval,
    without_proxy,
)
from .model import async_read_identity, describe_connection, describe_error
from .web import (
    WebError,
    WebLoginLocked,
    WebLoginRejected,
    WebOtherWallbox,
    async_sign_in,
)

_LOGGER = logging.getLogger(__name__)

SECTION_WEB_INTERFACE = "web_interface"
CONF_REMOVE_PASSWORD = "remove_password"
SETUP_STEPS = ["direct", "proxy"]
RECONFIGURE_STEPS = ["reconfigure_direct", "reconfigure_proxy"]
WEB_ACCESS_KEYS = (CONF_HOST, CONF_PASSWORD)
ERROR_CANNOT_CONNECT = "cannot_connect"
ERROR_INVALID_AUTH = "invalid_auth"
ERROR_UNSUPPORTED_DEVICE = "unsupported_device"
ERROR_WEB_CANNOT_CONNECT = "web_cannot_connect"
ERROR_WEB_LOGIN_LOCKED = "web_login_locked"
ERROR_WEB_OTHER_WALLBOX = "web_other_wallbox"
# Form errors for web interface errors with a known cause.
WEB_ERROR_KEYS: dict[type[WebError], str] = {
    WebLoginLocked: ERROR_WEB_LOGIN_LOCKED,
    WebLoginRejected: ERROR_INVALID_AUTH,
    WebOtherWallbox: ERROR_WEB_OTHER_WALLBOX,
}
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
UNIT_ID_SCHEMA = probatio.Schema(
    {probatio.Optional(CONF_UNIT_ID): _number_selector(MIN_UNIT_ID, MAX_UNIT_ID)}
)
HOST_SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): str})
DIRECT_SCHEMA = probatio.Schema(
    {probatio.Optional(CONF_PORT): _number_selector(MIN_PORT, MAX_PORT)}
).extend(UNIT_ID_SCHEMA.schema)
PROXY_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_PROXY_HOST): str,
        probatio.Required(CONF_PROXY_PORT): _number_selector(MIN_PORT, MAX_PORT),
    }
).extend(UNIT_ID_SCHEMA.schema)
PASSWORD_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(
        type=selector.TextSelectorType.PASSWORD, autocomplete="current-password"
    )
)
REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR})
WEB_INTERFACE_SCHEMA = probatio.Schema(
    {probatio.Optional(CONF_PASSWORD): PASSWORD_SELECTOR}
)
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_SCAN_INTERVAL): _number_selector(
            MIN_SCAN_INTERVAL_SECONDS, MAX_SCAN_INTERVAL_SECONDS
        ),
        probatio.Optional(CONF_ALLOW_CONTROL): bool,
    }
)
CONTROL_METHOD_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_CONTROL_METHOD): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(CONTROL_METHODS),
                mode=selector.SelectSelectorMode.LIST,
                translation_key=CONF_CONTROL_METHOD,
            )
        )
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


class ValidatedWallbox(NamedTuple):
    """What a flow needs to know about a Wallbox it has read."""

    serial: str
    device_type: str
    supports_target_power: bool


def _web_interface_section(*, removable_password: bool = False) -> dict[Any, Any]:
    """Return the collapsed section for the optional web interface password."""
    schema = WEB_INTERFACE_SCHEMA
    if removable_password:
        schema = schema.extend({probatio.Optional(CONF_REMOVE_PASSWORD): bool})
    return {
        probatio.Required(SECTION_WEB_INTERFACE): section(schema, {"collapsed": True})
    }


def _flatten_section(user_input: dict[str, Any]) -> dict[str, Any]:
    """Move the filled fields of the web interface section to the top level."""
    data = dict(user_input)
    web_interface = data.pop(SECTION_WEB_INTERFACE)
    return data | {key: value for key, value in web_interface.items() if value}


async def _async_validate_input(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> ValidatedWallbox:
    """Check the mapping version and retrieve the device identity."""
    identity = await async_read_identity(hass, user_input)
    if (
        identity.mapping_version not in SUPPORTED_MAPPING_VERSIONS
        or not identity.serial
    ):
        raise InvalidWallbox(
            f"mapping version {identity.mapping_version}, "
            f"model {identity.device_type!r}, "
            f"serial number {'present' if identity.serial else 'missing'}"
        )
    return ValidatedWallbox(
        identity.serial,
        identity.device_type or DEVICE_NAME,
        identity.supports_target_power,
    )


async def _async_validate_for_form(
    hass: HomeAssistant, user_input: dict[str, Any], errors: dict[str, str]
) -> ValidatedWallbox | None:
    """Return the device identity, or None after adding the matching form error."""
    try:
        return await _async_validate_input(hass, user_input)
    except InvalidWallbox as err:
        _LOGGER.warning(
            "Unsupported device at %s: %s", describe_connection(user_input), err
        )
        errors["base"] = ERROR_UNSUPPORTED_DEVICE
    except (HomeAssistantError, ModbusError) as err:
        _LOGGER.warning(
            "Unable to connect to the Kathrein Wallbox at %s: %s",
            describe_connection(user_input),
            describe_error(err),
        )
        errors["base"] = ERROR_CANNOT_CONNECT
    return None


async def _async_validate_web_access(
    hass: HomeAssistant, data: Mapping[str, Any], serial: str, errors: dict[str, str]
) -> bool:
    """Sign in with the entered password or add the matching form error."""
    if CONF_PASSWORD not in data:
        return True
    try:
        await async_sign_in(hass, data, serial)
    except WebError as err:
        _LOGGER.warning(
            "Unable to sign in to the web interface at %s: %s", data[CONF_HOST], err
        )
        errors["base"] = WEB_ERROR_KEYS.get(type(err), ERROR_WEB_CANNOT_CONNECT)
    return not errors


async def _async_reports_serial(
    hass: HomeAssistant, connection_data: Mapping[str, Any], serial: str
) -> bool:
    """Return whether the connection reaches the Wallbox with this serial number."""
    try:
        wallbox = await _async_validate_input(hass, dict(connection_data))
    except (InvalidWallbox, HomeAssistantError, ModbusError) as err:
        _LOGGER.debug("No Wallbox at %s: %s", connection_data[CONF_HOST], err)
        return False
    return wallbox.serial == serial


async def _async_wallbox_moved(
    hass: HomeAssistant, entry: ConfigEntry, serial: str, ip: str
) -> bool:
    """Return whether the Wallbox no longer answers at its stored host but at the IP."""
    # Entries without a proxy field may still have a Modbus proxy as host, so only
    # replace an address that failed.
    direct = without_proxy(entry.data)
    if direct[CONF_HOST] == ip or await _async_reports_serial(hass, direct, serial):
        return False
    return await _async_reports_serial(hass, {**direct, CONF_HOST: ip}, serial)


class KathreinWallboxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a user-configured or discovered Wallbox."""

    VERSION = 1
    _discovered_host: str
    # Kept while the control method is chosen.
    _new_entry: dict[str, Any]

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
    ) -> ConfigFlowResult | None:
        """Create the entry if the device validates, otherwise add form errors."""
        user_input = {**SETUP_DEFAULTS, **_flatten_section(user_input)}
        wallbox = await _async_validate_for_form(self.hass, user_input, errors)
        if wallbox is None:
            return None
        serial = wallbox.serial
        # Manual setup, e.g. through a proxy, takes over an open discovery.
        await self.async_set_unique_id(
            serial, raise_on_progress=self.source != config_entries.SOURCE_USER
        )
        self._abort_if_unique_id_configured()
        if not await _async_validate_web_access(self.hass, user_input, serial, errors):
            return None
        options = {key: user_input[key] for key in DEFAULT_OPTIONS}
        data = {key: value for key, value in user_input.items() if key not in options}
        self._new_entry = {
            "title": wallbox.device_type,
            "data": data,
            "options": options,
        }
        if options[CONF_ALLOW_CONTROL] and wallbox.supports_target_power:
            return await self.async_step_control_method()
        return self.async_create_entry(**self._new_entry)

    async def async_step_control_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the setpoints for a Wallbox that supports the target power."""
        default = {CONF_CONTROL_METHOD: CONTROL_METHOD_CURRENT}
        if user_input is not None:
            self._new_entry["options"] |= default | user_input
            return self.async_create_entry(**self._new_entry)

        return self.async_show_form(
            step_id="control_method",
            data_schema=self.add_suggested_values_to_schema(
                CONTROL_METHOD_SCHEMA, default
            ),
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to connect directly or through a Modbus proxy."""
        return self.async_show_menu(step_id="user", menu_options=SETUP_STEPS)

    async def async_step_direct(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a Wallbox that Home Assistant connects to directly."""
        return await self._async_set_up("direct", DIRECT_SCHEMA, user_input)

    async def async_step_proxy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a Wallbox behind a Modbus proxy."""
        return await self._async_set_up("proxy", PROXY_SCHEMA, user_input)

    async def _async_set_up(
        self,
        step_id: str,
        connection_schema: probatio.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Validate the connection and create a config entry."""
        errors: dict[str, str] = {}
        discovered = self.source == config_entries.SOURCE_DHCP
        if user_input is not None:
            if discovered:
                user_input = {CONF_HOST: self._discovered_host, **user_input}
            result = await self._async_create_validated_entry(user_input, errors)
            if result is not None:
                return result

        schema = (
            connection_schema
            if discovered
            else HOST_SCHEMA.extend(connection_schema.schema)
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema.extend(OPTIONS_SCHEMA.schema).extend(_web_interface_section()),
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
        """Ask how to connect to the discovered Wallbox before adding it."""
        return self.async_show_menu(
            step_id="dhcp_confirm",
            menu_options=SETUP_STEPS,
            description_placeholders={CONF_HOST: self._discovered_host},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how to connect from now on and name the address in use."""
        params = get_modbus_params(self._get_reconfigure_entry().data)
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=RECONFIGURE_STEPS,
            description_placeholders={"address": f"{params.host}:{params.port}"},
        )

    async def async_step_reconfigure_direct(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change to or edit a direct connection."""
        return await self._async_change_connection(
            "reconfigure_direct", DIRECT_SCHEMA, user_input
        )

    async def async_step_reconfigure_proxy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change to or edit a connection through a Modbus proxy."""
        return await self._async_change_connection(
            "reconfigure_proxy", PROXY_SCHEMA, user_input
        )

    async def _async_change_connection(
        self,
        step_id: str,
        connection_schema: probatio.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Validate and store the changed connection parameters."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            data = {**without_proxy(entry.data), **_flatten_section(user_input)}
            # The old host was the proxy, so the stored port is not the Wallbox's.
            if (
                CONF_PROXY_HOST in data
                and CONF_PROXY_HOST not in entry.data
                and data[CONF_HOST] != entry.data[CONF_HOST]
            ):
                data[CONF_PORT] = DEFAULT_PORT
            if data.pop(CONF_REMOVE_PASSWORD, False):
                data.pop(CONF_PASSWORD, None)
            wallbox = await _async_validate_for_form(self.hass, data, errors)
            if wallbox is not None:
                serial = wallbox.serial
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
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                HOST_SCHEMA.extend(connection_schema.schema).extend(
                    _web_interface_section(
                        removable_password=CONF_PASSWORD in entry.data
                    )
                ),
                entry.data,
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for the password after the web interface rejected the stored one."""
        self.context["title_placeholders"] = {CONF_HOST: entry_data[CONF_HOST]}
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Test and store the new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None and await _async_validate_web_access(
            self.hass, {**entry.data, **user_input}, str(entry.unique_id), errors
        ):
            return self.async_update_reload_and_abort(entry, data_updates=user_input)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"title": entry.title},
            errors=errors,
        )


class KathreinWallboxOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    """Handle the polling interval and control settings after initial setup."""

    _options: dict[str, Any]

    @property
    def _supports_target_power(self) -> bool:
        """Return whether the Wallbox of a loaded entry supports the target power."""
        return (
            self.config_entry.state is config_entries.ConfigEntryState.LOADED
            and self.config_entry.runtime_data.device.identity.supports_target_power
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options; connection settings belong to reconfigure."""
        entry = self.config_entry
        allow_control = get_allow_control(entry)
        current = {
            **entry.options,
            CONF_SCAN_INTERVAL: int(get_scan_interval(entry).total_seconds()),
            CONF_ALLOW_CONTROL: allow_control,
        }
        if user_input is not None:
            self._options = {**current, **user_input}
            if (
                self._options[CONF_ALLOW_CONTROL]
                and not allow_control
                and self._supports_target_power
            ):
                return await self.async_step_control_method()
            return self.async_create_entry(data=self._options)

        schema = OPTIONS_SCHEMA
        # A form cannot react to its own fields, so a second step asks for the
        # method when control is only being allowed now.
        if allow_control and self._supports_target_power:
            schema = schema.extend(CONTROL_METHOD_SCHEMA.schema)
            current[CONF_CONTROL_METHOD] = get_control_method(entry)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, current),
        )

    async def async_step_control_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the setpoints once control has been allowed."""
        current = {CONF_CONTROL_METHOD: get_control_method(self.config_entry)}
        if user_input is not None:
            return self.async_create_entry(
                data={**self._options, **current, **user_input}
            )

        return self.async_show_form(
            step_id="control_method",
            data_schema=self.add_suggested_values_to_schema(
                CONTROL_METHOD_SCHEMA, current
            ),
        )
