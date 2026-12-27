# Kathrein Wallbox

Integrate a Kathrein Wallbox with Home Assistant over local Modbus TCP. Monitor charging and meter data, inspect EVSE diagnostics, and set supported EMS charging values.

## Disclaimer

This is an independent community project and is not affiliated with, endorsed by, or sponsored by KATHREIN Digital Systems GmbH, the manufacturer of the Wallbox. Kathrein and related product names are trademarks of their respective owners.

[![License](https://img.shields.io/github/license/zomtec/ha-kathrein-wallbox?style=flat-square)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/zomtec/ha-kathrein-wallbox?style=flat-square)](https://github.com/zomtec/ha-kathrein-wallbox/releases/latest)
[![Commit activity](https://img.shields.io/github/commit-activity/y/zomtec/ha-kathrein-wallbox?style=flat-square)](https://github.com/zomtec/ha-kathrein-wallbox/commits)
[![Home Assistant Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5?style=flat-square)](https://www.home-assistant.io/integrations/marketplace/)

> [!IMPORTANT]
> This integration communicates with the Wallbox locally over Modbus TCP. Enable the Modbus server in the Wallbox web interface under **Settings > Modbus TCP control** before adding the integration.

## Supported devices

The integration targets the KATHREIN KWB-AC series. The Wallbox must report mapping version `0x0002` or `0x0003`; others are rejected during setup.

| Model | Status |
| --- | --- |
| KWB-AC35 | Tested. |
| KWB-AC20, KWB-AC40, KWB-AC40 E, KWB-AC60, KWB-AC60 E | Should work. Please [report](https://github.com/zomtec/ha-kathrein-wallbox/issues) whether it does. |

## Installation

### Marketplace

Kathrein Wallbox is listed in the catalog of the Home Assistant [Marketplace](https://www.home-assistant.io/integrations/marketplace/) (formerly HACS).

[![Open this repository in the Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=zomtec&repository=ha-kathrein-wallbox&category=integration)

1. Open **Settings > Marketplace** and search for **Kathrein Wallbox**, or use the button above.
2. Select **Install** and confirm.
3. Restart Home Assistant if a repair asks for it, then [set up the integration](#set-up-the-integration).

Updates appear under **Settings > Updates**.

On Home Assistant 2026.10, which has no Marketplace yet, search for **Kathrein Wallbox** in HACS instead.

### Manual installation

Copy `custom_components/kathrein_wallbox` into the `custom_components` directory of your Home Assistant configuration, restart Home Assistant, then add the integration as described below.

## Set up the integration

[![Add Kathrein Wallbox to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=kathrein_wallbox)

Home Assistant can [discover][discovery] a Wallbox on the local network and then shows it under **Settings > Devices & services**. If it does not, open **Add integration** there and search for **Kathrein Wallbox**, or use the button above.

| Setting | Meaning | Change later |
| --- | --- | --- |
| **Wallbox host or IP address** | Address of the Wallbox itself, not of a proxy. Port `502` and unit ID `0` are fixed. | **Reconfigure** |
| **Modbus proxy (optional)** | Host, port and unit ID (default `0`) of a [Modbus proxy][proxy], for example if evcc already holds the Modbus connection. | **Reconfigure** |
| **Password for the Wallbox web interface (optional)** | Needed only for [restarting and firmware updates](#restart-and-firmware-updates). Home Assistant stores it unencrypted, and the certificate of the Wallbox cannot be verified, so use it only in a network you trust. [Details][password] | **Reconfigure** |
| Polling interval | How often the Wallbox is read: `5` to `300` seconds, default `15`. | **Configure** |
| **Allow control by Home Assistant** | Off by default, see [Control by Home Assistant](#control-by-home-assistant). | **Configure** |
| **Control method** | Only with mapping version `0x0003` and control allowed: **Charging current and phases** (default) or **Target power**. | **Configure** |

The serial number identifies the Wallbox. **Reconfigure** refuses a device with a different one.

## What it provides

| Group | Entities |
| --- | --- |
| Meter | Per-phase voltage, current, and active power; total active power and energy; grid frequency. |
| Charging | Charging state, session duration and energy, granted charging current and power; authorization tag and session ID. |
| Control | `Charging current` number and `Phases` select, or `Target power` number. Created only while control is allowed. |
| EMS diagnostics | Whether EMS control is active (also if another energy manager turned it on), timeout period, timeout fallback phases and current. |
| EVSE diagnostics | Proximity pilot (PP) and control pilot (CP) states, relay states, EVSE fault flags, meter detected. |
| Web interface | `Restart` button and `Firmware` update entity. Created only when a web interface password is stored. |

- **Disabled by default:** per-phase values, grid frequency, PP and CP states, relay states, EMS timeout readbacks, fault flags, authorization tag, and session ID. Enable them on the device page if you need them.
- **Meter:** the meter entities, including the session energy, are created only when a [meter is detected][meter]. Everything else works without one.
- **Privacy:** the authorization tag is personal data, and Home Assistant records its history once you enable it.

More on [units, the authorization tag, and meter detection][readings].

## Control by Home Assistant

Turn on **Allow control by Home Assistant** only if no other energy manager, such as evcc, controls the Wallbox; otherwise the two overwrite each other. While it is off, all sensors keep updating, but the control entities do not exist and all services except `set_ems_control_enabled` are rejected.

| Entity | Values |
| --- | --- |
| `Charging current` | `0` A pauses charging; otherwise `6` to `32` A (`16` A on an 11 kW Wallbox), rounded down to steps of `0.06` A. |
| `Phases` | `Phase 1` or `3 Phases`. |
| `Target power` | `0` W pauses charging; otherwise `1380` to `11040` W on an 11 kW or `22080` W on a 22 kW Wallbox, except `3681` to `4139` W on 11 kW. The Wallbox chooses current and phases itself: below `4140` W one phase, from there three. |

- Other values are rejected with an error and nothing is written. Every write turns on EMS control.
- A [phase change][phases] pauses charging for up to about `5 s`, so that the relays switch without load.
- If an EMS timeout is set on the Wallbox, the integration repeats the setpoint in time by itself ([keep-alive][keepalive]). A timeout of `5 s` or less cannot be kept alive reliably.
- **Turning control off, or removing the integration, does not reset the Wallbox.** Without an EMS timeout, the last setpoint stays in effect, even a paused charge. To hand the Wallbox back to its own control, call `set_ems_control_enabled` with `enabled: false`.

### Services

Every service of `kathrein_wallbox` requires the `device_id` of the Wallbox.

| Service | Field and allowed values |
| --- | --- |
| `set_ems_control_enabled` | `enabled`: `true` or `false` |
| `set_charging_current` | `value`: `0` or `6` to `32` A (`16` A on an 11 kW Wallbox) |
| `set_relay_matrix` | `value`: `phase_1` or `three_phases` |
| `set_target_power` | `value`: `0` or `1380` to `11040` W on an 11 kW or `22080` W on a 22 kW Wallbox, except `3681` to `4139` W on 11 kW |
| `set_timeout_period` | `value`: `0` (off), `30`, `60`, `120`, `180`, `300`, or `600` seconds |
| `set_timeout_fallback_relay_matrix` | `value`: `phase_1` or `three_phases` |
| `set_timeout_fallback_current` | `value`: `0` or `6` to `32` A (`16` A on an 11 kW Wallbox) |

`set_charging_current` and `set_relay_matrix` are rejected with the control method **Target power**, `set_target_power` without it, and the timeout services while EMS control is off.

```yaml
action: kathrein_wallbox.set_charging_current
data:
  device_id: "<device-id>"
  value: 16
```

Check current, phases, and fallback behavior against your Wallbox before using them in automations. Registers, rounding, and the exact behavior are described in [Control and EMS][control].

## Use cases

- **Monitor charging and energy.** Follow charging state, power, and session energy, also read-only next to evcc or another energy manager. Add `Total energy` as an individual device in the Home Assistant energy dashboard (**Settings > Dashboards > Energy**) to track the Wallbox's consumption.
- **Get notified about faults.** Use the EVSE fault binary sensors to send a notification when the Wallbox reports a fault.
- **Control charging current and phases.** Set `Charging current` and `Phases` from dashboards, scripts, or automations.

## Automation examples

The examples use the default entity IDs of a Wallbox named `Kathrein Wallbox`; adjust them to the entity IDs on your device page. Replace `notify.mobile_app_phone` with your own notification action.

### Notify on a fault

The EVSE fault binary sensors may be disabled in the entity registry. Enable the ones you want to use on the device page first.

```yaml
alias: Wallbox fault
triggers:
  - trigger: state
    entity_id:
      - binary_sensor.kathrein_wallbox_relay_welded
      - binary_sensor.kathrein_wallbox_residual_dc_current
      - binary_sensor.kathrein_wallbox_internal_error
    to: "on"
actions:
  - action: notify.mobile_app_phone
    data:
      message: "Wallbox fault: {{ trigger.to_state.name }}"
```

### Notify when charging is completed

```yaml
alias: Wallbox charging completed
triggers:
  - trigger: state
    entity_id: sensor.kathrein_wallbox_charging_state
    from: charging_active
    to: charging_completed
actions:
  - action: notify.mobile_app_phone
    data:
      message: >-
        Charging completed:
        {{ states('sensor.kathrein_wallbox_energy_charged') }}
        {{ state_attr('sensor.kathrein_wallbox_energy_charged', 'unit_of_measurement') }}
        charged.
```

### Set the charging current by time of day

This example needs **Allow control by Home Assistant** turned on, see [Control by Home Assistant](#control-by-home-assistant). It charges with `16 A` at night and `6 A` during the day.

```yaml
alias: Wallbox charging current by time
triggers:
  - trigger: time
    at: "22:00:00"
    id: night
  - trigger: time
    at: "06:00:00"
    id: day
actions:
  - action: number.set_value
    target:
      entity_id: number.kathrein_wallbox_charging_current
    data:
      value: "{{ 16 if trigger.id == 'night' else 6 }}"
```

## Restart and firmware updates

Both entities need a stored [web interface password][password].

- **Restart** takes about 2 to 2.5 minutes and also works while charging, which can interrupt the session. While starting up, the Wallbox can charge for a few seconds even at a setpoint of 0 A.
- **Firmware** shows the installed and the latest version with release notes, checks once a day, and can install the update. This takes several minutes, needs an internet connection of the Wallbox, and is not possible while charging. Do not disconnect the Wallbox from power meanwhile.
- **Mesh:** a Wallbox connected to others in a mesh is not updated; use the web interface. It has not been tested which one restarts.

If an update ends with an error, check the installed version in the web interface before you try again. More in [Restart and firmware updates][firmware].

## Troubleshooting

| Symptom | Checks |
| --- | --- |
| Cannot connect during setup | Check the host, the proxy settings if you use one, that the Modbus server is enabled (**Settings > Modbus TCP control**), and that Home Assistant can reach the Wallbox. The Home Assistant log names the address in use and the cause. |
| Device is not supported | The Wallbox must report mapping version `0x0002` or `0x0003` and a readable serial number. |
| Meter entities are missing or unavailable | Check the meter diagnostics binary sensor. If the Wallbox has a meter that was not [detected][meter], reload the integration. |
| Repair issue about an invalid phase rotation | Have the supply connection and the line mapping set during installation checked by a qualified electrician, then reload the integration. |
| Repair issue about an unsupported mapping version | Usually after a firmware update. Values may be wrong and commands may reach the wrong register, so check them and [open an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues). |

[More on the repair issues and on measured values][registers].

## Removing the integration

1. To hand the Wallbox back to its own control, first call `set_ems_control_enabled` with `enabled: false`.
2. Open **Settings > Devices & services**, select **Kathrein Wallbox**, open the menu (⋮) of the entry, and choose **Delete**.
3. Optionally, uninstall **Kathrein Wallbox** in **Settings > Marketplace** (repository page, menu (⋮), **Uninstall**), or delete `custom_components/kathrein_wallbox` for a manual installation.
4. Restart Home Assistant.

## Support

Please [open an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues) for bug reports or feature requests. Include your Home Assistant version, Wallbox model and firmware, and the diagnostics from the menu of the config entry under **Settings > Devices & services**. Serial number, host, and authorization tag are [not included][diagnostics], but review the file before sharing it.

## Acknowledgments

This integration was created with substantial assistance from Claude, an AI assistant by Anthropic.

## License

Original project materials are licensed under the MIT License. The Kathrein brand graphics ([icon](https://www.kathrein-ds.com/wp-content/uploads/2026/04/kathrein_favicon.webp), [logo](https://www.kathrein-ds.com/wp-content/uploads/2026/04/kathrein_logo_600px.webp)) and the Modbus register manual (including its extracted text) are excluded and remain subject to their respective rights holders' terms. See [LICENSE](LICENSE) and [LICENSE-SCOPE.md](LICENSE-SCOPE.md).

[discovery]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/setup.md#discovery
[proxy]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/setup.md#modbus-proxy
[password]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/setup.md#web-interface-password
[readings]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/readings.md
[meter]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/readings.md#meter-detection
[registers]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/readings.md#repair-issues
[diagnostics]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/readings.md#diagnostics-and-privacy
[control]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/control.md
[phases]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/control.md#phase-switching
[keepalive]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/control.md#ems-keep-alive
[firmware]: https://github.com/zomtec/ha-kathrein-wallbox/blob/main/docs/restart-and-firmware.md
