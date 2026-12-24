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

Without the note **Tested**, a command was read from the firmware's PHP server source and
not run on hardware. For tested reading commands, the response lists the fields the KWB-AC35
really returned; for all others, the fields the web interface uses. The meaning of most
fields is not documented.
**Refused for the installer** means that the account `admin` gets the status `parameter` and
no data; which account may use which command is listed in full in
[README.md](README.md#differences-between-the-accounts), read from the server source.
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
| `get_status` | `client` | `tbl_status`: `user`, `userStatus`, `errorCode`, `userUpdate`, `temperature1`, `temperature2`, `temperature3`, `l1Powerd`, `l2Powerd`, `l3Powerd`, `ocppStatus`, `ocppDlmStatus`, `pvStatus`, `smartmeterStatus`, `iso15118Status`, `cpStatus`, `ppStatus`, `dlmStatus`, `p14Status`, `eebusStatus`, `ethernetStatus`, `powerPV`, `powerGrid`, `powerEVSE`, `powerHouse`, `setPointMaxCurrentmA`, `setPointNoOfPhases`, `relaisStatus`, `setPointModule`, `in1Powerd`, `in2Powerd`, `out1Powerd`, `u12V`, `i12V`, `lteQuality`, `wlanQuality`, `internetStatus` | Reads. **Tested.** **Sensitive:** may name the user. |
| `get_mid_status` | `client` (sometimes omitted) | `tbl_mid_meter`: `powerL1` to `powerL3`, `recCurrent`, `recPhases`, `energyTotal`, `voltageL1` to `voltageL3`, `currentL1` to `currentL3`, `frequency`, `lastUpdate`, `status`. The web interface divides power by 1,000,000 and the other values by 1,000. | Reads. **Tested.** |
| `get_schedule` | `client` | `tbl_statistic` of the current session: `energy`, `user`, `start` (was empty in the test) | Reads. **Tested.** **Sensitive.** Refused for the installer. |
| `get_event_log` | `client` | `tbl_eventlog`: `id`, `time`, `level`, `module`, `messageDE`, `message` | Reads. **Tested.** **Sensitive:** check the messages. |

### Settings

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_settings` | `client` (sometimes omitted) | `tbl_settings`: `maxCurrent`, `minCurrent`, `maxCurrentInstall`, `maxCurrentOperator`, `maxCurrentTemp`, `noOfPhasesInstall`, `l1WiredTo`, `l2WiredTo`, `l3WiredTo`, `allowSinglePhaseCharing`, `in1`, `in2`, `out1`, `modbusTCP`, `freeCharging`, `ocpp`, `calibration`, `mid`, `lte`, `outlet`, `color`, `colorFrame`, `colorBody`, `oemLevel`, `loggingEnabled`, `publicAccess`, `outletConfig`, `midError`, `ignoreMidError`, `stopChargingWithTag`, `paragraph14Clients`, `duo`, `torEnabled`, `torUVPerCent`, `torUVSec`, `torReconnectSec`, `p14Master`, `dlmMaster`, `p14Clients`. Currents are in A. | Reads. **Tested.** |
| `get_price` | `client` | `tbl_price`: list with `info`, `price`, `start`, `stop`; `price` is divided by 1,000,000 | Reads. **Tested.** Refused for the installer. |
| `get_selfconsumption` | `client` | `tbl_selfconsumption`: `enabled`, `invers`, `storage`, `minPower`, `smartmeter`, `ip`, `port`, `unitID`, `phases`, `threshhold`, `hysteresis`, `adjustmentSec`, `adjustmentTyp` | Reads. **Tested.** |
| `get_smartmeter` | `client` | `tbl_smartmeter`, the supported meters: `id`, `name`, `supplier`, `port`, `typ`, `alphaOrder` | Reads. **Tested.** |
| `get_modbus` | `client` | `tbl_modbus_server`: `enabled`, `port`, `mapping`, `maxCurrent`, `noOfPhases`, `timeOutTime`, `timeOutMaxCurrent`, `timeOutNoOfPhases`, `dlmControl`, `authMode` | Reads. **Tested.** |
| `get_network` | `client` | `tbl_networksettings`: `id`, `typ`, `ip`, `subnet`, `gateway`, `dhcp`, `ssid`, `pass`, `lte_enabled`, `lte_pin`, `lte_apn`, `lte_user`, `lte_pass`, `dhcpServer`, `dns` | Reads. **Tested.** **Sensitive:** Wi-Fi and LTE credentials, SIM PIN. |
| `get_lte` | `client` | `tbl_lte`: `lteStatus`, `ltePuk`, `lteSimCount`, `ltePukCount`, `lteOpertor` (sic), `lteTechnology`, `lteQuality`, `lteImsi`, `lteIccid` | Reads. **Tested.** **Sensitive:** SIM PUK, IMSI, and ICCID. |
| `get_ocpp` | `client` | `tbl_ocpp`: `ocppEnabled`, `chargePointId`, `uri`, `security`, `password`, `reverse` | Reads. **Tested.** **Sensitive:** password. |
| `get_ocpp_dlm` | `client` | `tbl_ocpp_dlm`: `ocppEnabled`, `chargePointId`, `uri`, `security`, `password`, `reverse` | Reads. **Tested.** **Sensitive:** password. |
| `get_eebus_settings` | `client` | `tbl_eebus_settings`: `id`, `enabled`, `scanDevices`, `ski`, `shipId`, `remoteSki` | Reads. **Tested.** **Sensitive:** device identifiers. |
| `get_eebus_devices` | `client` | `tbl_eebus_devices`: list, including `ski` | Reads. **Sensitive:** device identifiers. |
| `get_puplic_access` (sic) | | `tbl_public_access`: `id`, `headline`, `logo`, `background`, `token`, `schema` | Reads. **Tested.** **Sensitive:** token of the public page. Refused for the installer. |
| `get_mail_settings` | | `tbl_mailsettings`: `typ`, `sender`, `port`, `host`, `user`, `starttls` | Reads. **Tested.** **Sensitive.** Refused for the installer. |
| `get_reports` | | `tbl_report`: `filter`, `nextExecution`, `lastExecution` (was empty in the test) | Reads. **Tested.** **Sensitive:** may name mail recipients. Refused for the installer. |
| `get_backup_config` | | `tbl_backup`: `delaySecStatistic`, `delaySecSettings`, `delaySecToken`, `noStatistic`, `noSettings`, `noToken`, `enableStatistic`, `enableSettings`, `enableToken`, `useUSB` | Reads. **Tested.** Refused for the installer. |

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
| `client_info` | mostly none, on some pages `id` or `client` | `tbl_clientsettings`: `id`, `groupId`, `idx`, `ip`, `hostname`, `serial`, `name`, `info`, `gpsLong`, `gpsLat`, `wallboxStatus`, `chargingMode`, `mac`, `article`, `groupVersion`, `p14Master`. The web interface also uses `ocpp`, which was not returned. | Reads. **Tested.** **Sensitive:** serial number, MAC address, and GPS position. |
| `get_clients` | | `tbl_clients`: `id`, `groupId`, `idx`, `ip`, `port`, `hostname`, `p14Master`, `name`, `info`, `serial`, `wallboxStatus`, `chargingMode`, `chargingUser`, `wallboxTyp` | Reads. **Tested.** **Sensitive:** serial numbers. |
| `get_groups` | | `tbl_groups`: `id`, `version`, `idx`, `name`, `info`, `priority`, `viewId` | Reads. **Tested.** |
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
| `user_reload` | | `tbl_user`: `userId`, `name`, `alias`, `address`, `reference`, `info`, `email`, `creation`, `authorizedClients.clients[].serial` | Reads. **Tested.** **Sensitive:** personal data. Refused for the installer. Was empty in the test. |
| `user_update` | `user_id`, `user_name`, `user_alias`, `user_email`, `user_address`, `user_status`, `user_reference`, `user_info`; or only `user_id` and `user_status` | `status` | Changes |
| `user_update_clients` | `user_id`, `user_clients`: JSON `{"clients": [...]}` | `status` | Changes |
| `user_delete` | `user_id` | `status` | Changes: deletes the user |

## dlm.php

Load management between several Wallboxes ("easyBalance").

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `get_dlm_master_settings` | `client` | `tbl_dlm_master`: `enabled`, `config`, `clients`. The web interface uses `config.maxPower`, `config.minCurrentEv`, `config.timeoutCurrent`, `config.smartmeter`, and `clients.clients`; in the test, `clients` was a number. | Reads. **Tested.** **Sensitive:** probably serial numbers. |
| `dlm_reload_status` | | `tbl_remote_dlm_status`: `client`, `powerL1` to `powerL3` | Reads, polled every 2 seconds |
| `sync_dlm_master_settings` | `dlmEnabled`, `dlmConfig` (JSON), `dlmClients`: JSON `{"clients": [{"serial": "<SERIAL>"}]}` | `status` | **Critical:** changes the load limits |

`maxPower`, `minCurrentEv`, and `timeoutCurrent` are transferred multiplied by 1,000.

## checkin.php

Signing in at a central card reader ("easyCheck").

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `search_master` | | `master` (`-1` = none) | Reads |
| `get_checkin_settings` | `client` | `tbl_checkin_settings`: `enabled`, `master`, `licensed`, `reader`, `autoEnableToken`, `useCheckinToken` | Reads. **Tested.** Refused for the installer. |
| `update_checkin_settings` | `client`, `enabled`, `reader_available`, `auto_enabled=-1` | `status` | Changes |

## mesh.php

| Command | Parameters | Response | Effect |
|---|---|---|---|
| `mesh_get_settings` | `client` | `tbl_mesh_settings`: `rfid_enc`, `rfid_enc_only`, `rfid_enc_subsequent`, `lastUpdate`, `status`, `tblPairingUpdate`, `mesh_id` | Reads. **Tested.** |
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
