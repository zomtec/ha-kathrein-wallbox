# Readings and diagnostics

Details on the sensors, the register map and the diagnostics download. Back to the [README](../README.md).

## Entities disabled by default

Detail entities are disabled by default and can be enabled from the entity registry: per-phase voltage, current and active power, grid frequency, PP and CP states, relay states, EMS readbacks, EVSE fault flags, authorization tag and charging session ID. Enable the fault flags if you want automations for them. Disabling an EMS readback does not affect the [EMS keep-alive](control.md#ems-keep-alive).

## Units

`Total energy` and the charging session energy are shown in kWh. Sensors created by an earlier version keep showing Wh; to switch, open the sensor's settings in Home Assistant, set **Unit of measurement** to `kWh`, and check automations or templates that use the number. If you remove the integration and add it again, these sensors also switch to kWh, at the latest after the next Home Assistant restart.

## Authorization tag and session ID

The authorization tag sensor shows the tag that authorized the current or last charging session as reported by the Wallbox, for example `RFID:A07E3F27FFE0`, or `VOID` when the Wallbox is set to charge without authentication. The tag is personal data: Home Assistant records its history once you enable it. The charging session ID is the GUID the Wallbox assigns to each charging session. If the Wallbox does not answer for these registers (`0x0070`-`0x0099`), both sensors become unavailable without affecting the other entities.

## Meter detection

Meter readings are optional and do not prevent EVSE and charging data from updating. The meter is checked on the first successful read of its registers after setup against plausible mains references (voltage `80`-`300 V`, frequency `45`-`65 Hz`), and the result is stored. A detected meter stays detected; later failed reads only make meter entities unavailable until the meter answers again, and implausible single values are shown as unknown. `Total energy` and the charging session energy are also unknown while neither a mains voltage nor the grid frequency is plausible in the same poll, so that a meter dropout reading zeros is not booked as a counter reset in the energy statistics. A new charging session still starts at 0. Without a detected meter, its registers are not read again until the integration is reloaded; each reload or Home Assistant restart repeats the check once. Meter entities, including the charging session energy, are created only when a meter is detected at setup; a meter detected later gets its entities at the next reload. The meter diagnostics binary sensor is always created.

## Repair issues

- **Invalid phase rotation:** The Wallbox reports a line mapping marked as invalid phase rotation (L1-L3-L2, L2-L1-L3 or L3-L2-L1). Have the supply connection and the line mapping set during installation checked by a qualified electrician. The integration checks the line mapping only at startup; reload the integration or restart Home Assistant after the fix.
- **Unsupported mapping version:** The Wallbox reports a register mapping version other than `0x0002` and `0x0003`, for example after a firmware update. Reading and control continue, but values may be wrong and commands may reach the wrong register, so check them and [open an issue](https://github.com/zomtec/ha-kathrein-wallbox/issues). The integration checks the version when it is loaded and after a failed poll, so a restart short enough to fall between two polls is only noticed at the next load. The issue disappears once the Wallbox reports a supported version again or an updated integration supports the new version.

Since Home Assistant 2026.11, the repair issues of a disabled Wallbox are hidden. Since 2026.12, a Wallbox that does not answer is logged at info instead of error level.

## Compatibility and register notes

The integration uses local Modbus TCP and was developed against Register Mapping V1.5 and V1.6. The setup flow checks for mapping version `0x0002` or `0x0003`; this does not establish compatibility with every Wallbox model or firmware. Verify readings and write behavior on your specific device before relying on automated control.

The register manual describes FLOAT32 values as IEEE 754 but does not specify word order. The integration currently decodes them using big-endian word order; compare measurements with the Wallbox before relying on them. The manual describes register `0x005C` as energy in Wh. Session energy uses the UINT32 counter at `0x0069`, also in Wh.

## Diagnostics and privacy

Downloaded config-entry diagnostics include model and mapping information, the polling interval, whether control is allowed, meter detection, the outcome of the last update and poll, the last error, and which register blocks answered. Register snapshots come from the identity (including the line mapping `0x001A`), EVSE, EMS control, meter, and session-energy blocks; a failing block does not remove the others. If the integration could not be set up, only the settings, the model (if the Wallbox was set up before) and the error are included. Serial-number registers `0x0011`-`0x0018` are removed, and the authorization tag and charging session ID registers (`0x0070`-`0x0099`) are not included. The configured host, the serial number and IP addresses are redacted from error messages. Review diagnostics before sharing them publicly.
