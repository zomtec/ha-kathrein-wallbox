# Commands of the web interface

Read [README.md](README.md) first: access, meaning of `client` and `id`, and the source and
limits of this list.

Every command is called as `GET /wallbox/<file>.php?action=<command>&user=<TOKEN>` plus the
parameters listed. `user` is not repeated in the tables. `POST` commands are marked.

**Effect**

- **Reads:** probably only returns data.
- **Changes:** changes settings, data, or the charging session.
- **Triggers:** starts a process, such as a search or a synchronization.
- **Critical:** restarts, resets, or updates the Wallbox, or can make it unreachable or
  affect its electrical limits.

Without the note **Tested**, a command was only read from the JavaScript and never sent.
**Sensitive** marks responses that must not be published.

| File | Commands | Topic |
|---|---|---|
| [login.php](#loginphp) | 3 | Sign in and out |
| [info.php](#infophp) | 28 | Status, measured values, reading settings |
| [charging.php](#chargingphp) | 3 | Charging |
| [client.php](#clientphp) | 12 | Wallboxes, groups, restart |
| [settings.php](#settingsphp) | 23 | Changing settings |
| [update.php](#updatephp) | 5 | Firmware and backups |
| [pairing.php](#pairingphp) | 13 | RFID cards |
| [user.php](#userphp) | 4 | Card users |
| [dlm.php](#dlmphp) | 3 | Load management |
| [checkin.php](#checkinphp) | 3 | Central card reader |
| [mesh.php](#meshphp) | 3 | Mesh |
| [public.php](#publicphp) | 3 | Public overview page |

## login.php

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_serial` | none, not even `user` | `status`, `serial` | Reads. **Sensitive:** returns the serial number without signing in. |
| `login` | `account`, `pass`, no `user` | `login.status`, `login.token` | Signs in. **Sensitive. Tested.** |
| `logout` | | `status`, `message` | Signs out |

## info.php

### Status and measured values

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_version` | `client` | `tbl_version`: `dbVersion`, `apiVersion`, `guiVersion`, `picVersion`, `everestVersion`, `linuxVersion` (installed firmware), `otiVersion` (latest firmware), `otiInfo` (release notes as HTML) | Reads. **Tested.** |
| `get_status` | `client` | `tbl_status`: `internetStatus`, `dlmStatus`, `p14Status`, `ocppStatus`, `ocppDlmStatus`, `wlanQuality`, `lteQuality`, `smartmeterStatus`, `powerGrid`, `errorCode` | Reads |
| `get_mid_status` | `client` (sometimes omitted) | `tbl_mid_meter`: `energyTotal`, `voltageL1` to `voltageL3`, `currentL1` to `currentL3`, `powerL1` to `powerL3`, `frequency`, `lastUpdate`. The web interface divides power by 1,000,000 and the other values by 1,000. | Reads |
| `get_schedule` | `client` | `tbl_statistic` of the current session: `energy`, `user`, `start` | Reads. **Sensitive.** |
| `get_event_log` | `client` | `tbl_eventlog`: `time`, `level`, `message` | Reads |

### Settings

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_settings` | `client` (sometimes omitted) | `tbl_settings`: `maxCurrent`, `maxCurrentInstall`, `maxCurrentOperator`, `minCurrent`, `noOfPhasesInstall`, `freeCharging`, `stopChargingWithTag`, `outletConfig`, `ignoreMidError`, `mid`, `midError`, `l1WiredTo` to `l3WiredTo`, `torEnabled`, `torReconnectSec`, `torUVPerCent`, `torUVSec`, `ocpp`, `lte`, `publicAccess` | Reads |
| `get_price` | `client` | `tbl_price`: list; `price` is divided by 1,000,000 | Reads |
| `get_selfconsumption` | `client` | `tbl_selfconsumption`: `enabled`, `invers`, `storage`, `minPower`, `smartmeter`, `ip`, `port`, `unitID`, `phases`, `threshhold`, `hysteresis`, `adjustmentSec`, `adjustmentTyp` | Reads |
| `get_smartmeter` | `client` | `tbl_smartmeter`, the supported meters: `id`, `name`, `supplier`, `alphaOrder` | Reads |
| `get_modbus` | `client` | `tbl_modbus_server`: `enabled`, `authMode` | Reads |
| `get_network` | `client` | `tbl_networksettings` | Reads. **Sensitive:** Wi-Fi and LTE credentials. |
| `get_lte` | `client` | `tbl_lte`: `lteStatus`, `lteOpertor` (sic), `lteTechnology`, `lteQuality`, `lteSimCount`, `ltePukCount`, `ltePuk` | Reads. **Sensitive:** SIM PUK. |
| `get_ocpp` | `client` | `tbl_ocpp`: `ocppEnabled`, `chargePointId`, `uri`, `security`, `password`, `reverse` | Reads. **Sensitive:** password. |
| `get_ocpp_dlm` | `client` | `tbl_ocpp_dlm`: `ocppEnabled`, `chargePointId`, `uri`, `security`, `password` | Reads. **Sensitive:** password. |
| `get_eebus_settings` | `client` | `tbl_eebus_settings`: `enabled`, `remoteSki`, `shipId`, `ski`, `scanDevices` | Reads. **Sensitive:** device identifiers. |
| `get_eebus_devices` | `client` | `tbl_eebus_devices`: list, including `ski` | Reads. **Sensitive:** device identifiers. |
| `get_puplic_access` (sic) | | `tbl_public_access`: `id`, `logo`, `background`, `token` | Reads. **Sensitive:** token of the public page. |
| `get_mail_settings` | | `tbl_mailsettings`: `user`, `host`, `port`, `starttls`, `sender` | Reads. **Sensitive.** |
| `get_reports` | | `tbl_report`: `filter`, `nextExecution`, `lastExecution` | Reads |
| `get_backup_config` | | `tbl_backup`: `useUSB`, `enableSettings`, `enableToken`, `enableStatistic`, `noSettings`, `noToken`, `noStatistic` | Reads |

### Charging sessions and cards

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `load_remote_statistic` | `client` (`all`, `-1`, or an ID), `start`, `end`, `token` (card), `group`; `-1` is sent for no filter | `tbl_remote_statistic`, `table_pages`, `table_pages_index` | Triggers: compiles the statistics. **Sensitive.** |
| `get_remote_statistic` | `index` (page) | `tbl_remote_statistic` | Reads. **Sensitive.** |
| `get_remote_statistic_csv` | `timeoffset` | `link` to a CSV file | Reads, probably creates the file. **Sensitive.** |
| `get_statistic_calibration` | `client`, `remoteId` | `calibration` | Reads |
| `get_request_status` | `id` from `pairing.php?action=search_rfid`, `client` | `status`: `pending` while waiting, `parameter` ends the wait | Reads |

### Searches and logs

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `scan_eebus_devices` | `client` | not known | Triggers: searches for EEBUS devices in the network |
| `zip_everest_logs` | `client=-1` | not known | Triggers: creates [`mainLog.zip`](#other-addresses) |
| `delete_everest_logs` | `client=-1` | not known | Changes: probably deletes the logs |

## charging.php

| Command | Parameters | Effect |
|---|---|---|
| `change_mode_charging` | `client`, `option` = `Solar` or `Fast` | Changes the charging mode |
| `schedule_charging` | `client`, `card`, `time` (`-1` = now, otherwise a timestamp), `option` (JSON, see below) | Starts or schedules charging |
| `abort_charging` | `client`, `card` (`-1` for free charging) | Stops charging |

`option` of `schedule_charging` is one of:

```json
{"mode": "Solar"}
```

```json
{"mode": "Fast", "current": "16000", "phases": "3", "duration": "7200", "energy": "10000"}
```

`current` is in mA, `duration` in seconds. `energy` is sent in steps of 5,000, probably Wh.
Afterwards the web interface waits up to 10 seconds for the matching `wallboxStatus`.

The integration does not use these commands; it controls charging through Modbus.

## client.php

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `client_info` | mostly none, on some pages `id` or `client` | `tbl_clientsettings`: `name`, `info`, `hostname`, `serial`, `ip`, `article`, `chargingMode`, `ocpp` | Reads. **Sensitive:** serial number. |
| `get_clients` | | `tbl_clients`: `id`, `serial`, `name`, `info`, `hostname`, `ip`, `groupId`, `idx`, `wallboxStatus`, `chargingMode` | Reads. **Sensitive:** serial numbers. |
| `get_groups` | | `tbl_groups`: `id`, `name`, `info` | Reads |
| `reload_clients` | | `tbl_clients` | Reads, polled by the web interface. **Sensitive.** |
| `reload_clients_async` | | `tbl_clients` | Reads, polled by the web interface. **Sensitive.** |
| `update_clients_async` | | `status`, `tbl_clients` | Triggers, probably a synchronization. **Sensitive.** |
| `sync_client_time_async` | `time` (`YYYY-MM-DD HH:mm:ss`, UTC), `timezone` (IANA name) | `status` | Changes the clock |
| `update_client` | `id`, `name`, `info`; in a mesh also `groupId`, `idx`, `master`. When sorting, `name` and `info` are sent as `-1`. | `status` | Changes |
| `update_group` | new group: `id=-1`, `idx`, `priority`, `name`, `info`; existing group: `id`, `name`, `info`, `viewId` | `status` | Changes |
| `delete_group` | `id` | `status` | Changes: deletes the group |
| `reboot` | `id` | `status` | **Critical: restarts the Wallbox. Tested** with `id=-1`. |
| `reset_client` | `id` | `status` | **Critical: factory reset.** Shown only to the installer. According to the web interface, the Wallbox must then be set up again with the app easyInstall. |

Values of `wallboxStatus` known to the web interface: `auth_ok`, `booting`, `connected`,
`error`, `idle`, `loading`, `loading_done`, `loading_paused`, `loading_planned`,
`no_connection`, `pairing`, `unknown`, `wait_unlock`.

## settings.php

All commands change something and answer with `status`. `test_mail`, `sync_report`, and
`delete_report` also return `tbl_report`.

### Charging and electrical installation

| Command | Parameters | Effect |
|---|---|---|
| `sync_max_current` | `client`, `freeCharging`, `maxCurrentOperator` in A, from `minCurrent` to `maxCurrentInstall` | Changes the limit set by the user. Sent only for the user. |
| `sync_electrical` | `client`, `freeCharging`, `maxCurrentInstall` in A, from `minCurrent` to `maxCurrent` | **Critical:** changes the limit of the electrical installation. Sent only for the installer. |
| `sync_deauth` | `client`, `stopChargingWithTag` | Changes |
| `sync_ignore_mid_error` | `client`, `ignoreMidError` | Changes |
| `sync_outlet` | `client`, `mode` | Changes |
| `sync_price` | `client`, `table`: JSON list with `info`, `price`, `start`, `stop` | Changes. Shown only to the user. |
| `sync_tor` | `client`, `tor_enabled`, `tor_reconnectsec` (up to 300), `tor_uvpercent` (0 to 100), `tor_uvsec` (0 to 100) | **Critical:** changes the country settings for Austria (OVE R37): reconnection delay in seconds, undervoltage threshold in percent, and its duration in seconds. Shown only to the installer. |
| `sync_consumption` | `client`, `active`, `smartmeter`, `invers`, `port`, `ip`, `phases`, `storage` (`available` or `non`), `unit_id`, `threshhold` (sic), `minPower` | Changes solar charging |

### Network and external control

| Command | Parameters | Effect |
|---|---|---|
| `sync_network`, `typ=lan` | `client`, `dhcp`; for a fixed address also `ip`, `subnet`, `gateway`, `dns_server` | **Critical:** wrong values can make the Wallbox unreachable |
| `sync_network`, `typ=wlan` | like `lan`, plus `ssid`, `pass` | **Critical:** as above |
| `sync_network`, `typ=lte` | `client`, `lte_pin`, `lte_apn`, `lte_user`, `lte_pass`, `dhcp_server`, sometimes `lte_puk`; for a fixed address also `ip`, `subnet`, `gateway` | **Critical:** as above |
| `sync_modbus` | `client`, `enabled`, `auth_mode` | Changes. Turning it off stops this integration. |
| `sync_ocpp` | `client`, `active`, `uri`, `chargepoint`, `security`, `pass`, `reverse` | Changes |
| `sync_ocpp_dlm` | `client`, `active`, `uri`, `chargepoint`, `security`, `pass` | Changes |
| `sync_io_ports` | `client`, `in1` | Changes (section 14a EnWG through relays). Shown only to the installer. |
| `sync_p14` | `client`, `p14Clients`: JSON `{"clients": [...]}` | Changes (section 14a EnWG through relays). Shown only to the installer. |
| `sync_eebus` | `client`, `enabled`, `remote_ski` | Changes (section 14a EnWG through EEBUS). Shown only to the installer. |

### Mail, reports, and public overview page

| Command | Parameters | Effect |
|---|---|---|
| `sync_mail_settings` | `mail_user`, `pass` (`-1` = unchanged), `host`, `port`, `sender`, `starttls` | Changes |
| `test_mail` | `recipient` | Triggers: sends a mail |
| `sync_report` | `report`, `frequency`, `recipient`, `execution`, `filter` | Changes |
| `delete_report` | `report` | Changes: deletes the report |
| `enable_public_access` | `enabled` | Changes |
| `sync_public_access` | `headline`, `schema` (for example `bright`), `id` (`-1` = new) | Changes |
| `sync_public_access_delete` | `id` | Changes: deletes the page |
| `sync_public_file` (`POST`) | form: `fileToUpload`, `file` = `logo` or `background`, `id`, `user`, `action` | Changes: uploads an image |

## update.php

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `search_update_online_async` | | `status` (`ok` or `network`), `tbl_version` | Triggers: searches online for new firmware, installs nothing. **Tested.** |
| `update_online` | `client` | `status`; the web interface treats every value as success | **Critical: installs firmware** |
| `update_file` (`POST`) | form: `fileToUpload` (`.tar`), `user`, `action` | `status` | **Critical: uploads firmware** |
| `search_backup` | `typ` = `settings`, `token`, or `statistic` | `backup`: list with `typ`, `url`, `creation` | Reads. **Sensitive.** |
| `write_backup` | `typ` as above | `status` | Triggers: creates a backup |

The web interface offers an update when `linuxVersion` and `otiVersion` from `get_version`
are both set and differ, so it also offers an older version. There is no progress in percent:
after `update_online` it reads `get_version` every 5 seconds for up to 400 seconds.

## pairing.php

`token` is the card here, not the login token. Card tokens authorize charging, so treat
them like passwords.

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_pairings` | | `tbl_pairing` | Reads. **Sensitive.** |
| `list_dist_pairings` | sometimes `typ` | `tbl_remote_pairing`: `token`, `user`, `info`, `color`, `typ`, `status`, `creation` | Reads. **Sensitive.** |
| `list_pairings` | sometimes `client` or `groupId`, and `typ` (for example `rfid`, `charging_token`) | `tbl_remote_pairing` | Reads. **Sensitive.** |
| `list_clients_to_pairing` | `token` | `tbl_clients` | Reads. **Sensitive.** |
| `export_pairings` | `groupId` (also `all`) or `client`, `timeoffset` | `link` to a CSV file | Triggers: creates the file. **Sensitive.** |
| `refresh_pairings` | | `status` | Triggers a synchronization |
| `refresh_pairings_async` | | `status` (`ok` or `network`) | Triggers a synchronization |
| `search_rfid` | `client` | `status` = `pending`, `id` | Triggers: starts learning a card. The web interface then reads `info.php?action=get_request_status` every second, up to 25 times. |
| `add_pairing` | `userId`, `token`, `info`, `color` (without `#`), `typ`, `client`, `groupId`, sometimes `relation` | `status` | Changes |
| `add_pairing_to` | `client`, `token` | `status` | Changes: allows the card on a Wallbox |
| `remove_pairing_from` | `token`, `client` (also `all`) | `status` | Changes: removes the card from a Wallbox |
| `update_pairing` | `token` and the values to change: `status`, `info`, `color`, `typ`, `userId` | `status` | Changes |
| `update_by_typ` | `typ=rfid`, `newtyp=rfid_checkin` | `status` | Changes **all** cards of this type |

## user.php

Users that cards are assigned to, not the accounts for signing in.

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `user_reload` | | `tbl_user`: `userId`, `name`, `alias`, `address`, `reference`, `info`, `email`, `creation`, `authorizedClients.clients[].serial` | Reads. **Sensitive:** personal data. |
| `user_update` | `user_id`, `user_name`, `user_alias`, `user_email`, `user_address`, `user_status`, `user_reference`, `user_info`; or only `user_id` and `user_status` | `status` | Changes |
| `user_update_clients` | `user_id`, `user_clients`: JSON `{"clients": [...]}` | `status` | Changes |
| `user_delete` | `user_id` | `status` | Changes: deletes the user |

## dlm.php

Load management between several Wallboxes ("easyBalance").

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_dlm_master_settings` | `client` | `tbl_dlm_master`: `enabled`, `config.maxPower`, `config.minCurrentEv`, `config.timeoutCurrent`, `config.smartmeter`, `clients.clients` | Reads. **Sensitive:** probably serial numbers. |
| `dlm_reload_status` | | `tbl_remote_dlm_status`: `client`, `powerL1` to `powerL3` | Reads, polled every 2 seconds |
| `sync_dlm_master_settings` | `dlmEnabled`, `dlmConfig` (JSON), `dlmClients`: JSON `{"clients": [{"serial": "<SERIAL>"}]}` | `status` | **Critical:** changes the load limits |

`maxPower`, `minCurrentEv`, and `timeoutCurrent` are transferred multiplied by 1,000.

## checkin.php

Signing in at a central card reader ("easyCheck").

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `search_master` | | `master` (`-1` = none) | Reads |
| `get_checkin_settings` | `client` | `tbl_checkin_settings`: `enabled`, `licensed`, `reader` | Reads |
| `update_checkin_settings` | `client`, `enabled`, `reader_available`, `auto_enabled=-1` | `status` | Changes |

## mesh.php

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `mesh_get_settings` | `client` | `tbl_mesh_settings`: `rfid_enc`, `rfid_enc_only`, `rfid_enc_subsequent` | Reads |
| `mesh_update_rfid_security` | `rfid_enc` = `aes` or `off`, `rfid_enc_only` = `0` or `1`, `rfid_enc_subsequent` | not evaluated | Changes the card encryption |
| `mesh_sync` | | `status` | Triggers a synchronization |

## public.php

`user` is the token of the public overview page here (`pubtoken` in its address), not the
login token.

| Command | Response | Effect |
|---|---|---|
| `public_groups` | `tbl_groups` | Reads |
| `public_clients` | `tbl_clients` | Reads |
| `public_reload` | `tbl_clients` | Reads |

## Other addresses

| Address | Content |
|---|---|
| `/wallbox/download/mainLog.zip` | Logs, after `info.php?action=zip_everest_logs`. The web interface waits 3 seconds and then tries up to 10 times, once per second. **Sensitive.** |
| `/wallbox/download/Modbus-Server.pdf` | Modbus register description |
| `/wallbox/download/THIRD_PARTY_LICENSES.txt` | Licenses |
| `/wallbox/download/logo_<id>.<type>`, `/wallbox/download/background_<id>.<type>` | Images of the public overview page |
| `link` from `export_pairings` and `get_remote_statistic_csv` | CSV files. **Sensitive.** |
