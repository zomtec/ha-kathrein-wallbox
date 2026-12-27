# Control and EMS

How Home Assistant controls charging, in detail. Back to the [README](../README.md).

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

## Control method

A Wallbox with mapping version `0x0003` can be controlled in two ways. Choose one under **Control method**:

| Control method | Entities | Who chooses current and phases |
| --- | --- | --- |
| **Charging current and phases** (default) | `Charging current`, `Phases` | You |
| **Target power** | `Target power` | The Wallbox, see [Target power](#target-power) |

Only the entities of the chosen method exist. With **Target power**, the services `set_charging_current` and `set_relay_matrix` are rejected with an error, so they cannot overwrite the target power. With **Charging current and phases**, `set_target_power` is rejected in the same way.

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

## Rounding of the charging current

With normal charging, the Wallbox tells the car the available current through the duty cycle of the CP signal. It sets this in steps of `0.06` A and cuts off the rest. The integration rounds the charging current down in the same way before writing it, so the entity shows what the Wallbox really releases. For example, `7.25` A becomes `7.2` A, `10` A becomes `9.96` A, and `16` A becomes `15.96` A. This also applies to the timeout fallback current.

## Target power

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

## Phase switching

So that the relays switch without load, the `Phases` select and the `set_relay_matrix` action pause charging for the switch whenever the phases change while the charging current setpoint is between `0` and `32` A:

1. Write `0` A.
2. Wait until every phase current is below `1` A, at most `5 s`. Without a detected meter, or if the meter cannot be read, the wait is always `5 s`.
3. Write the phases, even if current still flows after `5 s`, then restore the previous setpoint.

The select and the action finish only after these steps, so they can take a little over `5 s`. If the setpoint is `0` A or a cancel value, or the phases stay the same, only the phases are written. EMS control is enabled first, as with every write, also if it was off before.

A charging current set from Home Assistant during the switch is applied after the phases are written, so the relays still switch without load; the number entity shows `0` A until then, and the last setting wins. A pause takes effect at once. A setpoint another energy manager writes to the Wallbox during the wait is kept, unless Home Assistant sets a current as well. A pause that another system writes directly to the Wallbox during the wait cannot be told apart from the integration's own `0` A and is overwritten by the previous setpoint.

If writing the phases fails, the integration restores the setpoint and reports the error. If restoring the setpoint fails, it is tried again every second for about `10 s`, and at least a second time; if that fails too, the error is reported and charging can stay paused until a new setpoint is written. Unloading the integration and stopping Home Assistant wait for a running switch.

The Wallbox can report the released charging current and power as `0` for a few seconds after charging resumes. To keep that from staying until the next poll, the integration reads once more about `8 s` after a switch that paused charging.

Switches that another system, such as evcc, performs itself are not affected.

## EMS keep-alive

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
| `set_target_power` | `0x00A6` | `value`: whole watts, see [Target power](#target-power) for the allowed values |
| `set_timeout_period` | `0x00A3` | `value`: `0` (off), `30`, `60`, `120`, `180`, `300`, or `600` seconds |
| `set_timeout_fallback_relay_matrix` | `0x00A4` | `value`: `phase_1` or `three_phases` |
| `set_timeout_fallback_current` | `0x00A5` | `value`: `0` or `6` to `32` A, rounded down to 0.06 A steps |

`set_ems_control_enabled` is always available, even while control by Home Assistant is not allowed. `set_relay_matrix` and `set_charging_current` enable EMS control before writing the setpoint; both are rejected with the control method **Target power**. `set_target_power` writes only the target power, which turns on EMS control by itself; it is rejected with the control method **Charging current and phases** and with mapping version `0x0002`. While control by Home Assistant is not allowed, all other services are rejected with an error and write nothing. While EMS control is off, the timeout services are rejected with an error and write nothing.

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
