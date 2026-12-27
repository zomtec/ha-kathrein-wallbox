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

The integration targets the KATHREIN KWB-AC series:

| Model | Status |
| --- | --- |
| KWB-AC20 | Should work if the Wallbox reports mapping version `0x0002` or `0x0003`. |
| KWB-AC35 | Tested. |
| KWB-AC40 | Should work if the Wallbox reports mapping version `0x0002` or `0x0003`. |
| KWB-AC40 E | Should work if the Wallbox reports mapping version `0x0002` or `0x0003`. |
| KWB-AC60 | Should work if the Wallbox reports mapping version `0x0002` or `0x0003`. |
| KWB-AC60 E | Should work if the Wallbox reports mapping version `0x0002` or `0x0003`. |

The setup flow rejects Wallboxes that report neither mapping version `0x0002` nor `0x0003`. If you use a model other than the KWB-AC35, please report whether it works by [opening an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues).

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

1. In Home Assistant, open **Settings > Devices & services > Add integration** and search for **Kathrein Wallbox**, or use the setup button above after installation.
2. Choose how Home Assistant reaches the Wallbox: **Directly**, or **Through a Modbus proxy** if another system provides the connection, see [Modbus proxy](#modbus-proxy).
3. Enter the host or IP address of the Wallbox itself. The default Modbus TCP port is `502`; the default unit ID is `0` (recommended by the register manual).
4. Choose a polling interval. It defaults to `15` seconds and can be set from `5` to `300` seconds.
5. Decide whether to turn on **Allow control by Home Assistant**. It is off by default, see [Control by Home Assistant](#control-by-home-assistant). If you turn it on for a Wallbox with mapping version `0x0003`, the next step asks for the [control method](#control-method).

To change the connection type, host, port, unit ID, Modbus proxy, or web interface password later, use **Reconfigure**; it refuses a device with a different serial number. The polling interval, **Allow control by Home Assistant** and the control method are changed in the integration options (**Configure**).

The Wallbox must report mapping version `0x0002` or `0x0003` and a readable serial number during setup. The integration uses the serial number to identify the device and prevent duplicate entries. The device page shows the device number as model ID and links to the Wallbox web interface at `http://<host>`.

### Modbus proxy

If another system, such as evcc, already holds the Modbus connection and offers a proxy, choose **Through a Modbus proxy** during setup or in **Reconfigure** and enter the host and port of that proxy. The integration then reads and controls the Wallbox only through the proxy, using the configured unit ID. It does not switch to a direct connection if the proxy fails. **Wallbox host or IP address** stays the address of the Wallbox itself and is used for the link to the web interface and for discovery. The form does not ask for the Modbus port of the Wallbox: it is only needed to check that the host is the right Wallbox, for which the integration uses port `502` or the port already stored.

Entries that already have the proxy as host keep working. To get the correct link to the web interface, open **Reconfigure**, choose **Through a Modbus proxy**, enter the Wallbox as host, and enter the previous host and port as those of the proxy. To connect directly again, choose **Directly** in **Reconfigure**.

### Web interface password

Some functions, such as restarting the Wallbox and showing firmware updates, are only available through its web interface and not through Modbus. To use them, enter the password you use for the web interface under **Password for the Wallbox web interface (optional)**, during setup or in **Reconfigure**. It is optional; everything else works without it.

- The integration tests the password when you save it. Before that, it compares the serial number at the configured host, so the password is not sent to a different Wallbox. If the host does not answer through Modbus, for example because the Wallbox accepts no second connection next to a proxy, this check is skipped.
- Home Assistant stores the password unencrypted in its configuration, which is also part of backups. It is never written to logs or diagnostics.
- The connection uses HTTPS. The Wallbox has a self-signed certificate, so the integration cannot verify that it is talking to the real device. Use the password only in a network you trust.
- The integration signs in when you save the password, for every restart, and twice a day for the [firmware check](#firmware-updates).
- If the Wallbox rejects the stored password later, Home Assistant asks for the new one. Modbus keeps working.
- To delete the password, turn on **Remove password** in **Reconfigure**.

### Discovery

Home Assistant discovers a Wallbox on the local network through DHCP, by its hostname `KWB<serial number>` and the Kathrein MAC address prefix `00:D0:55`. A discovered Wallbox shows up under **Settings > Devices & services** as **Discovered**. Add it, choose the connection type, check the Modbus settings, and choose the polling interval and **Allow control by Home Assistant** as in a manual setup; the integration reads the Wallbox before adding it. Discovery relies on the Home Assistant DHCP integration, which is part of the default configuration. If the Wallbox is not discovered, add it manually as described above.

When a configured Wallbox gets a new IP address, discovery stores the new address in its entry and reloads the integration, but only if the Wallbox no longer answers at the configured host and does answer at the new IP address with the configured port and unit ID. A working host is never replaced. With a Modbus proxy, the integration checks the address of the Wallbox directly in the same way and never changes the proxy. This only works if the Wallbox accepts a short second Modbus connection next to the proxy. Otherwise the old host stays in the entry and has to be changed through **Reconfigure**.

On every start, the integration also compares the serial number with the one of its entry. If another Wallbox answers at the configured host or through the Modbus proxy, for example because two Wallboxes swapped their IP addresses, the entry is not set up and nothing is written to that device. Home Assistant keeps retrying while discovery or **Reconfigure** provides the correct address.

## What it provides

| Group | Entities |
| --- | --- |
| Meter | Per-phase voltage, current, and active power; total active power and energy; grid frequency. Created only when a meter is detected. |
| Charging | Charging state, session duration and energy, granted charging current and power; authorization tag and session ID of the current or last charging session. |
| EVSE diagnostics | Proximity pilot (PP) and control pilot (CP) states; relay states; EVSE fault flags. |
| EMS | Readbacks for the timeout period and the timeout fallback phases and current. |
| EMS controls | `Charging current` number input box (0 A to pause, or 6 to 32 A in 0.06 A steps) and `Phases` select (`Phase 1` or `3 Phases`). With the [control method](#control-method) **Target power**, a `Target power` number input box in W instead. |
| EMS diagnostics | `EMS control` binary sensor showing whether EMS control is active, whether turned on by Home Assistant or by another energy manager. |
| Restart | `Restart` button. Created only when a [web interface password](#web-interface-password) is stored. See [Restarting the Wallbox](#restarting-the-wallbox). |
| Firmware | `Firmware` update entity with the installed and the latest version and the release notes. Created only when a [web interface password](#web-interface-password) is stored. See [Firmware updates](#firmware-updates). |
| Meter diagnostics | A binary sensor indicating whether a meter was detected. Once detected, it stays on. |

Detail entities are disabled by default and can be enabled from the entity registry: per-phase voltage, current and active power, grid frequency, PP and CP states, relay states, EMS readbacks, EVSE fault flags, authorization tag and charging session ID. Enable the fault flags if you want automations for them. Disabling an EMS readback does not affect the [EMS keep-alive](#ems-keep-alive).

`Total energy` and the charging session energy are shown in kWh. Sensors created by an earlier version keep showing Wh; to switch, open the sensor's settings in Home Assistant, set **Unit of measurement** to `kWh`, and check automations or templates that use the number. If you remove the integration and add it again, these sensors also switch to kWh, at the latest after the next Home Assistant restart.

The authorization tag sensor shows the tag that authorized the current or last charging session as reported by the Wallbox, for example `RFID:A07E3F27FFE0`, or `VOID` when the Wallbox is set to charge without authentication. The tag is personal data: Home Assistant records its history once you enable it. The charging session ID is the GUID the Wallbox assigns to each charging session. If the Wallbox does not answer for these registers (`0x0070`-`0x0099`), both sensors become unavailable without affecting the other entities.

Meter readings are optional and do not prevent EVSE and charging data from updating. The meter is checked on the first successful read of its registers after setup against plausible mains references (voltage `80`-`300 V`, frequency `45`-`65 Hz`), and the result is stored. A detected meter stays detected; later failed reads only make meter entities unavailable until the meter answers again, and implausible single values are shown as unknown. `Total energy` and the charging session energy are also unknown while neither a mains voltage nor the grid frequency is plausible in the same poll, so that a meter dropout reading zeros is not booked as a counter reset in the energy statistics. A new charging session still starts at 0. Without a detected meter, its registers are not read again until the integration is reloaded; each reload or Home Assistant restart repeats the check once. Meter entities, including the charging session energy, are created only when a meter is detected at setup; a meter detected later gets its entities at the next reload. The meter diagnostics binary sensor is always created.

## Control by Home Assistant

Home Assistant does not change charging current or phases until you turn on **Allow control by Home Assistant** during setup or later in the integration options (**Configure**). Control has to be allowed explicitly because wallboxes may already be controlled by an energy manager such as evcc. If Home Assistant wrote charging current or phases at the same time, the two systems would overwrite each other.

While control is not allowed:

- all sensors and binary sensors keep updating;
- the `Charging current` and `Target power` numbers and the `Phases` select are not created;
- every EMS service except `set_ems_control_enabled` is rejected with an error and writes nothing;
- the [EMS keep-alive](#ems-keep-alive) does not run.

The option does not affect the `Restart` button, which has its own requirement: a stored web interface password.

Leave the option off if another energy manager controls the Wallbox. Turn it on if Home Assistant should control charging.

When you allow control again, Home Assistant creates them again and restores their settings, such as entity ID, name, and area; entities you disabled yourself stay disabled.

### Control method

A Wallbox with mapping version `0x0003` can be controlled in two ways. Choose one under **Control method**:

| Control method | Entities | Who chooses current and phases |
| --- | --- | --- |
| **Charging current and phases** (default) | `Charging current`, `Phases` | You |
| **Target power** | `Target power` | The Wallbox, see [Target power](#target-power) |

Only the entities of the chosen method exist. With **Target power**, the services `set_charging_current` and `set_relay_matrix` are rejected with an error, so they cannot overwrite the target power.

In the integration options (**Configure**), the choice is shown below **Allow control by Home Assistant** while control is allowed. If you are only just allowing control, the next step asks for it. The Wallbox must be connected for this. With mapping version `0x0002`, there is no choice and the integration always uses charging current and phases.

## EMS controls

The number and select entities write the same EMS registers as the services below and can be used on dashboards or by tools such as evcc:

| Entity | Register | Values |
| --- | --- | --- |
| `Charging current` number | `0x00A2` | `0` pauses charging; otherwise `6` to `32` A, or `6` to `16` A on an 11 kW Wallbox, rounded down to [0.06 A steps](#rounding-of-the-charging-current). Other values are rejected with an error and nothing is written, as with the services. |
| `Phases` select | `0x00A1` | `Phase 1` or `3 Phases`. |
| `Target power` number | `0x00A6` | Only with the control method **Target power**, in whole watts. `0` pauses charging; see [Target power](#target-power) for the other values. |

These entities only exist while control by Home Assistant is allowed. Every write from them first enables EMS control (`0x00A0`).

Turning off **Allow control by Home Assistant** writes nothing to the Wallbox and leaves EMS control as it is, so another energy manager such as evcc can take over. Home Assistant also stops the [EMS keep-alive](#ems-keep-alive). If no other system writes a new setpoint, what happens next depends on the EMS timeout:

- above `0 s`: the Wallbox switches to the timeout fallback phases and current once the timeout expires;
- `0 s`: the last setpoint written by Home Assistant stays in effect, including a paused charge.

To hand the Wallbox back to its own control, call `set_ems_control_enabled` with `enabled: false`.

After every write, from these entities or from the services, the integration reads the Wallbox again so the readback sensors update right away.

### Rounding of the charging current

With normal charging, the Wallbox tells the car the available current through the duty cycle of the CP signal. It sets this in steps of `0.06` A and cuts off the rest. The integration rounds the charging current down in the same way before writing it, so the entity shows what the Wallbox really releases. For example, `7.25` A becomes `7.2` A, `10` A becomes `9.96` A, and `16` A becomes `15.96` A. This also applies to the timeout fallback current.

### Target power

With the [control method](#control-method) **Target power**, the Wallbox derives the charging current and the phases from a target power:

| Wallbox | Pause | One phase | Three phases |
| --- | --- | --- | --- |
| 11 kW | `0` W | `1380` to `3680` W | `4140` to `11040` W |
| 22 kW | `0` W | `1380` to `4139` W | `4140` to `22080` W |

Other values are rejected with an error and nothing is written. The limits assume 230 V, so the actual power can differ slightly.

- Every whole watt is written unchanged. With normal charging, the Wallbox rounds the current down itself, see [Rounding of the charging current](#rounding-of-the-charging-current).
- The Wallbox switches the phases itself. It switches to one phase at once, but to three phases only `60 s` after the last single-phase target power. Until then it charges on one phase.
- Writing a target power turns on EMS control.
- If you turn EMS control off, or change the control method and then set a charging current or phases, while the Wallbox still waits to switch to three phases, the integration first replaces the waiting target power, so it cannot take effect later. Another energy manager that writes current or phases does not do this.
- If another energy manager sets the charging current or the phases, the entity shows the matching power, calculated with 230 V. For example, `10` A on three phases is `6900` W. Nothing is written to the Wallbox for that.
- A 22 kW Wallbox can charge on one phase with more than `4139` W if the current and phases are set, for example `7360` W at `32` A. The entity shows this power, but setting the same value as target power charges on three phases.

### Phase switching

So that the relays switch without load, the `Phases` select and the `set_relay_matrix` action pause charging for the switch whenever the phases change while the charging current setpoint is between `0` and `32` A:

1. Write `0` A.
2. Wait until every phase current is below `1` A, at most `5 s`. Without a detected meter, or if the meter cannot be read, the wait is always `5 s`.
3. Write the phases, even if current still flows after `5 s`, then restore the previous setpoint.

The select and the action finish only after these steps, so they can take a little over `5 s`. If the setpoint is `0` A or a cancel value, or the phases stay the same, only the phases are written. EMS control is enabled first, as with every write, also if it was off before.

A charging current set from Home Assistant during the switch is applied after the phases are written, so the relays still switch without load; the number entity shows `0` A until then, and the last setting wins. A pause takes effect at once. A setpoint another energy manager writes to the Wallbox during the wait is kept, unless Home Assistant sets a current as well. A pause that another system writes directly to the Wallbox during the wait cannot be told apart from the integration's own `0` A and is overwritten by the previous setpoint.

If writing the phases fails, the integration restores the setpoint and reports the error. If restoring the setpoint fails, it is tried again every second for about `10 s`, and at least a second time; if that fails too, the error is reported and charging can stay paused until a new setpoint is written. Unloading the integration and stopping Home Assistant wait for a running switch.

The Wallbox can report the released charging current and power as `0` for a few seconds after charging resumes. To keep that from staying until the next poll, the integration reads once more about `8 s` after a switch that paused charging.

Switches that another system, such as evcc, performs itself are not affected.

### EMS keep-alive

With an EMS timeout period above `0 s` (register `0x00A3`), the Wallbox falls back to the timeout fallback phases and current unless a setpoint is written again before the timeout expires. The integration does this automatically while control by Home Assistant is allowed and EMS control is enabled: it reads the charging-current setpoint (`0x00A2`) and writes the same value again every half timeout period, but never more often than every `5 s`. For example, it writes every `30 s` for a `60 s` timeout and every `5 s` for an `8 s` timeout. A timeout of `5 s` or less cannot be kept alive reliably.

This also keeps a [target power](#target-power) alive, because the Wallbox stores the current it derives from it in the same register. The target power itself (`0x00A6`) is never rewritten, so it cannot replace a charging current that was set later. The setpoint is read right before each write, so a value another energy manager has set since the last poll is kept as well.

With a timeout of `0 s`, or while control is not allowed, no keep-alive is written.

## EMS control services

These Home Assistant services write EMS setpoints to Modbus holding registers. Every service requires `device_id`, which selects the Wallbox device.

| Service | Register | Additional field and allowed values |
| --- | --- | --- |
| `set_ems_control_enabled` | `0x00A0` | `enabled`: `true` or `false` |
| `set_relay_matrix` | `0x00A1` | `value`: `phase_1` or `three_phases` |
| `set_charging_current` | `0x00A2` | `value`: `0` or `6` to `32` A, rounded down to 0.06 A steps |
| `set_timeout_period` | `0x00A3` | `value`: `0` (off), `30`, `60`, `120`, `180`, `300`, or `600` seconds |
| `set_timeout_fallback_relay_matrix` | `0x00A4` | `value`: `phase_1` or `three_phases` |
| `set_timeout_fallback_current` | `0x00A5` | `value`: `0` or `6` to `32` A, rounded down to 0.06 A steps |

`set_ems_control_enabled` is always available, even while control by Home Assistant is not allowed. `set_relay_matrix` and `set_charging_current` enable EMS control before writing the setpoint; both are rejected with the control method **Target power**. While control by Home Assistant is not allowed, all other services are rejected with an error and write nothing. While EMS control is off, the timeout services are rejected with an error and write nothing.

Requests of `1` to `5 A` are rejected with an error for both the charging-current setpoint and timeout fallback, because the Wallbox cannot charge below `6 A`. Other values are [rounded down to 0.06 A steps](#rounding-of-the-charging-current). For an 11 kW Wallbox, requests above `16 A` are rejected for both the charging-current setpoint and timeout fallback. A `0 A` value pauses charging and grants no charging current; it is accepted by both the charging-current setpoint and the timeout fallback. The timeout fallback relay-matrix sensor reports `phase_1`, `phase_2`, `phase_3`, or `three_phases`; the services only accept the values the register manual defines as supported.

Unsupported values, devices that are not a Kathrein Wallbox, and inactive Wallboxes are rejected with a validation error before anything is written. A failed register write is reported as an error.

Example service call to request `16 A` (replace the placeholder with the Wallbox's device ID; in the automation editor, pick the Wallbox from the device list instead):

```yaml
action: kathrein_wallbox.set_charging_current
data:
  device_id: "<device-id>"
  value: 16
```

These services write directly to the Wallbox. Check the phase selection, current, timeout, fallback behavior, and Wallbox rating before using them in automations. The integration does not write authentication tags or tariff registers.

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

## Restarting the Wallbox

The `Restart` button restarts the Wallbox through its web interface, for example when Modbus no longer answers. It exists once a [web interface password](#web-interface-password) is stored.

- The restart takes about 2 to 2.5 minutes. Until then the other entities are unavailable; they return on their own.
- The button also works while charging. A restart can interrupt the charging session, so pause charging first if that matters.
- While starting up, the Wallbox can charge for a few seconds even if the charging current is set to 0 A. A test on a KWB-AC35 showed about 3 seconds with up to 3.5 kW.
- The integration signs in for every restart and sends the request only once. It reports an error if the login fails, a different Wallbox answers at the configured host or the Wallbox does not accept the request. If the connection drops after the request, that counts as a restart.
- For Wallboxes connected in a mesh, it has not been tested which one restarts.
- A running phase switch is finished first.
- The button stays available while Modbus fails. If Home Assistant itself is started or the integration is reloaded during such a failure, the button is missing until Modbus answers again.

## Firmware updates

The `Firmware` update entity shows the installed firmware, the latest version the Wallbox knows of, and the changes since the installed version. It exists once a [web interface password](#web-interface-password) is stored. You can start the update from the entity.

- The integration checks when it is loaded and then once a day, through the web interface and separately from Modbus. A failed check makes only this entity unavailable and is repeated after an hour.
- With each check, the Wallbox is asked to search for a new version online, which needs an internet connection. The integration reads the result 5 minutes later.
- To check right away, for example after an update, call the `homeassistant.update_entity` action for this entity. This also starts a search, so a new version can appear 5 minutes later.
- If the Wallbox rejects the password, Home Assistant asks for the new one and the checks stop until then or until the integration is reloaded.
- The release notes are shown as the Wallbox provides them. On a KWB-AC35 they are in German.
- To stop the daily check, disable the entity.

### Installing an update

- The Wallbox downloads the update from the internet itself and restarts, so its other entities are unavailable for a while. Home Assistant shows the update as in progress, without a percentage while the Wallbox downloads and installs it. During the restart that follows, the progress runs from 0 to 99% within 120 seconds, the time the web interface expects a restart to take. The update is complete as soon as the Wallbox reports the new version, which can be earlier or later. This can take several minutes in total. Do not disconnect the Wallbox from power meanwhile.
- The update is not started while the Wallbox is charging or its charging state is unknown. Stop charging first.
- A Wallbox connected to others in a mesh is not updated. Use the web interface instead.
- The `Restart` button, phase switches and a second update are rejected until the update has finished. If its result stays unknown, for example because Home Assistant was restarted meanwhile, they are rejected for up to 25 minutes. Right after a restart of the Wallbox, wait about 3 minutes before you start an update.
- If the Wallbox still reports a different version one minute after its restart, Home Assistant reports that the update failed.
- The request is sent only once. If the Wallbox does not confirm the new version in time, Home Assistant reports an error although the update may still be running or complete. Check the installed version in the web interface before you try again.
- Older versions are not offered. To go back to one, use the web interface.

## Troubleshooting

| Symptom | Checks |
| --- | --- |
| Cannot connect during setup | Confirm the host, port, and unit ID; make sure the Modbus server is enabled in the Wallbox web interface under **Settings > Modbus TCP control** and the Home Assistant host can reach the Wallbox on the network. The Home Assistant log names the address in use, whether it is a Modbus proxy, and the cause. |
| Device is not supported | Confirm the device reports mapping version `0x0002` or `0x0003` and a readable serial number. |
| Meter entities are missing or unavailable | Meter data is optional. Check the meter diagnostics binary sensor and the reference ranges above. If the Wallbox has a meter that was not detected, reload the integration to repeat the check; the meter entities are created once it is detected. |
| Repair issue about an invalid phase rotation | The Wallbox reports a line mapping marked as invalid phase rotation (L1-L3-L2, L2-L1-L3 or L3-L2-L1). Have the supply connection and the line mapping set during installation checked by a qualified electrician. The integration checks the line mapping only at startup; reload the integration or restart Home Assistant after the fix. |
| Repair issue about an unsupported mapping version | The Wallbox reports a register mapping version other than `0x0002` and `0x0003`, for example after a firmware update. Reading and control continue, but values may be wrong and commands may reach the wrong register, so check them and [open an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues). The integration checks the version when it is loaded and after a failed poll, so a restart short enough to fall between two polls is only noticed at the next load. The issue disappears once the Wallbox reports a supported version again or an updated integration supports the new version. |
| Need more information for a report | Download diagnostics from the Kathrein Wallbox config entry under **Settings > Devices & services** and attach them to an issue, after reviewing the data. |

Since Home Assistant 2026.11, the repair issues of a disabled Wallbox are hidden. Since 2026.12, a Wallbox that does not answer is logged at info instead of error level.

## Compatibility and register notes

The integration uses local Modbus TCP and was developed against Register Mapping V1.5 and V1.6. The setup flow checks for mapping version `0x0002` or `0x0003`; this does not establish compatibility with every Wallbox model or firmware. Verify readings and write behavior on your specific device before relying on automated control.

The register manual describes FLOAT32 values as IEEE 754 but does not specify word order. The integration currently decodes them using big-endian word order; compare measurements with the Wallbox before relying on them. The manual describes register `0x005C` as energy in Wh. Session energy uses the UINT32 counter at `0x0069`, also in Wh.

## Diagnostics and privacy

Downloaded config-entry diagnostics include model and mapping information, the polling interval, whether control is allowed, meter detection, the outcome of the last update and poll, the last error, and which register blocks answered. Register snapshots come from the identity (including the line mapping `0x001A`), EVSE, EMS control, meter, and session-energy blocks; a failing block does not remove the others. If the integration could not be set up, only the settings, the model (if the Wallbox was set up before) and the error are included. Serial-number registers `0x0011`-`0x0018` are removed, and the authorization tag and charging session ID registers (`0x0070`-`0x0099`) are not included. The configured host, the serial number and IP addresses are redacted from error messages. Review diagnostics before sharing them publicly.

## Removing the integration

1. Open **Settings > Devices & services**, select **Kathrein Wallbox**, open the menu (⋮) of the entry, and choose **Delete**.
2. Optionally, uninstall **Kathrein Wallbox** in **Settings > Marketplace** (repository page, menu (⋮), **Uninstall**), or delete `custom_components/kathrein_wallbox` for a manual installation.
3. Restart Home Assistant.

Removing the integration does not reset anything on the Wallbox. EMS control and the last setpoint stay as they were last written, see [EMS controls](#ems-controls). To hand the Wallbox back to its own control, call `set_ems_control_enabled` with `enabled: false` before removing the integration.

## Support

Please [open an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues) for bug reports or feature requests. Include your Home Assistant version, Wallbox model and firmware if known, and relevant diagnostics with personal or network details reviewed.

## Acknowledgments

This integration was created with substantial assistance from Claude, an AI assistant by Anthropic.

## License

Original project materials are licensed under the MIT License. The Kathrein brand graphics and the Modbus register manual (including its extracted text) are excluded and remain subject to their respective rights holders' terms. See [LICENSE](LICENSE) and [LICENSE-SCOPE.md](LICENSE-SCOPE.md) for the license and exclusions.

## Brand assets

The Home Assistant brand images are sourced from the official Kathrein website:

- Icon: [Kathrein favicon](https://www.kathrein-ds.com/wp-content/uploads/2026/04/kathrein_favicon.webp)
- Logo: [Kathrein Digital Systems](https://www.kathrein-ds.com/wp-content/uploads/2026/04/kathrein_logo_600px.webp)

Home Assistant shows these images on the integration and device pages.
