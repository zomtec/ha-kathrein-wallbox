# Web interface API of the Kathrein Wallbox

Unofficial description of the HTTP requests that the web interface of the Wallbox
("easyOperate") sends to the Wallbox.

- This page: how access works, from signing in to signing out.
- [commands.md](commands.md): all 103 commands in 12 PHP files.

## Where this comes from

| | |
|---|---|
| Source | The web interface JavaScript (read 2026-12-24) and the PHP server source of the firmware 2.10.0 (`ACxx` device, `apiVersion` 4.7, `dbVersion` 25), read 2026-12-25 |
| Device | KWB-AC35, firmware 2.10.0, `apiVersion` 4.7 |
| Official documentation | None known for the HTTP API. A firmware update can change everything described here. The Modbus register map is documented officially, see [`../modbus_register/`](../modbus_register/). |

The commands, their parameters, their access levels and the `status` values below were read
from the PHP server source of the firmware; the access levels in particular are taken
straight from the server's `checkAccess` logic. What the firmware does with each command,
and the exact response fields, still follow the code rather than a live test, so treat
anything not marked **Tested** as derived from the source, not confirmed on hardware. Only
these were really run on the KWB-AC35, and they are marked **Tested** in
[commands.md](commands.md):

| Request | Result |
|---|---|
| `login.php?action=login`, wrong password | HTTP 200, `{"login": {"status": "parameter", "token": ""}}` |
| `login.php?action=login`, accounts `operator` and `admin` | `{"login": {"status": "ok", "token": "<TOKEN>"}}` |
| `info.php?action=get_version` | See the [example](#3-send-commands) |
| `update.php?action=search_update_online_async` | `status` is `ok`; the rest of the response was not recorded |
| `client.php?action=reboot&id=-1` | The Wallbox restarted and was back after 99 seconds; the response was not recorded |
| 26 reading commands, each as `operator` and as `admin` | 18 returned the same fields to both accounts, 8 were refused for `admin`, see [Differences between the accounts](#differences-between-the-accounts) |

## Before you send anything

- Some commands restart the Wallbox, reset it to factory settings, install firmware, or
  can make it unreachable. They are marked **Critical**. Do not try out commands to see
  what they do.
- Do not publish responses unchecked. Several contain passwords, tokens, the SIM PIN and
  PUK, IMSI, serial numbers, MAC addresses, the GPS position, or personal data; they are
  marked **Sensitive**.
- Password and token are part of the URL, so they easily end up in logs, traces, and error
  messages. Treat such URLs like the password itself.

## Access

### Basics

- Base address: `https://<WALLBOX>/wallbox/<file>.php`
- The certificate is self-signed. With certificate verification turned off, the connection
  is encrypted, but the identity of the Wallbox is not checked.
- All commands are `GET` requests with query parameters, including those that change
  something. The only exceptions are three uploads, sent as `POST` with
  `multipart/form-data`.
- URL-encode all values, above all the password.
- Special headers or cookies are not needed.

### 1. Sign in and get the token

```text
GET /wallbox/login.php?action=login&account=<ACCOUNT>&pass=<PASSWORD>
```

| Account | Selection on the login page |
|---|---|
| `operator` | User (default). |
| `admin` | Installer. Has its own password; the request is otherwise the same. |

See [Differences between the accounts](#differences-between-the-accounts).

The status of this response is inside `login`, unlike in all other responses:

```json
{"login": {"status": "ok", "token": "<TOKEN>"}}
```

| `login.status` | Meaning |
|---|---|
| `ok` | Signed in, `login.token` contains the token |
| `parameter` | Wrong password; the token is empty |
| `locked` | The account is locked for 5 minutes. The server locks an account after 5 failed sign-ins and clears the counter on a successful one. |

A rejected sign-in also returns **HTTP 200**, so check that `login.token` is not empty. Do
not repeat a rejected sign-in automatically: five wrong tries lock the account for five
minutes, so a retry loop can lock the operator out.

The login page also offers signing in with an RFID card (`login_rfid`) and a phone pairing
(`login_smart`); both create a restricted `user` token and are not covered further here.

### 2. Use the token

Send the token with every command as the query parameter **`user`**, or as the form field
`user` in uploads. `user` is therefore the token and not the account name. The parameter
`token` usually means an RFID card instead.

Exceptions: `login` and `get_serial` need no token, and `public.php` expects the token of a
public overview page in `user`.

### 3. Send commands

```text
GET /wallbox/info.php?action=get_version&client=-1&user=<TOKEN>
```

```json
{
  "status": "ok",
  "tbl_version": {
    "dbVersion": "25",
    "apiVersion": "4.7",
    "guiVersion": "",
    "picVersion": "2.7.8",
    "everestVersion": "2023.5.0",
    "linuxVersion": "2.10.0",
    "otiVersion": "2.10.0",
    "otiInfo": "<HTML with the release notes>"
  }
}
```

`linuxVersion` is the installed firmware, `otiVersion` the latest one the Wallbox knows of.

**Selecting the Wallbox:** Many commands have a parameter `client`. Without a mesh, the web
interface sends `-1`, the Wallbox it is connected to. In a mesh it sends the `id` from
`client.php?action=get_clients`. `reboot`, `reset_client`, and `update_client` expect the
same number as `id`. In other commands, `id` has a different meaning.

### 4. Evaluate the response

Responses are JSON, but the login response was marked as `text/html`, so do not rely on the
content type. They usually contain `status` and an object or a list named `tbl_...`. Seen
values were strings, even for numbers. An empty table can be `""` instead of a list. Texts
can contain HTML entities.

| `status` | Meaning in the web interface |
|---|---|
| `ok` | Success |
| `token` | Back to the login page; the token is probably invalid or expired |
| `network` | Treated as success for the card synchronization and the update search |
| `pending` | Still running, for example while an RFID card is being learned |
| `parameter` | Ends the wait for an RFID card. Also returned for a command the account may not use (the server then adds `"command not allowed to user <level>"` to the debug field), and seen with a wrong password at login. |

A command the account may not use returns `parameter` when the token is valid but the level
is too low, and `token` when there is no valid session at all. So `token` means "sign in
again", while `parameter` on a command the account is not allowed to use will not change
after signing in again.

The server deletes a token once its last use is more than **30 minutes** ago, and every
accepted request refreshes that time. A token therefore stays valid as long as it is used at
least every 30 minutes. If `status` is `token`, sign in again. Signing in again did not end a
session that was open in a browser.

### 5. Sign out

```text
GET /wallbox/login.php?action=logout&user=<TOKEN>
```

The web interface does this by itself after 15 minutes without input plus a 60-second
warning. This timer runs only in the browser.

### Example with curl

Signs in, reads the firmware versions, and signs out. The example itself was not run on a
Wallbox. `read` keeps the password out of the shell history, but other users of the
computer may see it in the process list. `jq` is required.

```bash
WALLBOX=192.0.2.10
read -rsp 'Password: ' PASSWORD; echo

TOKEN=$(curl -sk --get "https://$WALLBOX/wallbox/login.php" \
  -d action=login -d account=operator \
  --data-urlencode "pass=$PASSWORD" | jq -r '.login.token // empty')

if [ -n "$TOKEN" ]; then
  curl -sk --get "https://$WALLBOX/wallbox/info.php" \
    -d action=get_version -d client=-1 --data-urlencode "user=$TOKEN" | jq .
  curl -sk --get "https://$WALLBOX/wallbox/login.php" \
    -d action=logout --data-urlencode "user=$TOKEN"
else
  echo "Sign-in rejected. Do not repeat it in a loop."
fi
```

### Differences between the accounts

The login response does not contain a role, but **the Wallbox itself checks the account** on
every command, for reading and for writing. The server stores a level with each account and
checks it in its `checkAccess` logic. The levels, from low to high, are `user`, `keyaccount`,
`operator`, `admin`, `supplier`, and a `reset` level used only when resetting passwords. The
two accounts of the login page map to `operator` (the default "User") and `admin` (the
"Installer"); `user` is the level of an RFID or phone login, and `supplier`/`reset` are
factory levels not reachable with a normal password.

The eight reading commands that were refused for `admin` in the test
(`get_schedule`, `get_price`, `get_puplic_access`, `get_mail_settings`, `get_reports`,
`get_backup_config`, `get_checkin_settings`, `user_reload`) match the source exactly. The
tables below list every command whose access differs between the two login accounts, read
from the server source. A command the account may not use returns `parameter`, not `token`.

**Only `operator` (not `admin`):**

| File | Commands |
|---|---|
| `charging.php` | `schedule_charging`, `abort_charging`, `change_mode_charging` |
| `info.php` | `get_price`, `get_statistic`, `load_remote_statistic`, `get_remote_statistic`, `get_remote_statistic_csv`, `get_statistic_calibration`, `get_schedule`, `get_wifi_pass`, `get_puplic_access`, `get_reload_status`, `get_calibration_key`, `get_backup_config`, `get_mail_settings`, `get_reports` |
| `settings.php` | `sync_max_current`, `sync_deauth`, `enable_public_access`, `sync_public_access`, `sync_public_access_delete`, `sync_public_file`, `sync_sound_file`, `test_mail`, `sync_mail_settings`, `sync_report`, `send_report`, `delete_report` |
| `login.php` | `add_account` |
| `pairing.php` | `pair_smart` |
| `user.php` | all (`list_user`, `user_export`, `user_reload`, `user_reload_async`, `user_update`, `user_delete`, `user_update_clients`) |
| `checkin.php` | all |

**Only `admin` (not `operator`):**

| File | Commands |
|---|---|
| `settings.php` | `sync_electrical`, `sync_setup`, `sync_p14`, `sync_protocol`, `sync_tor` |

**Neither `operator` nor `admin` (factory levels `supplier`/`reset` only):**

| File | Commands |
|---|---|
| `info.php` | `get_temperature_settings` |
| `settings.php` | `sync_temperature_settings` |
| `pairing.php` | `update_pairing_key` |
| `test.php` | all (`led`, `audio`, `usb`, `system`, `reset`, `pairing`, `config`, `command_return`, `modbus`, `backup`, `account`) |
| `reset.php` | `reset_passwords` |

Every other command is allowed for both `operator` and `admin`. `get_serial`, `login`,
`logout`, `login_rfid`, and `login_smart` need no account at all. `public.php` uses the
public-page token.

Note where the server is more permissive than the web interface: `reset_client` (factory
reset) and `sync_io_ports` are allowed for **both** accounts in the source, even though the
menus below show them only to the installer. Do not rely on the menu to keep an account away
from a command.

The menus of the web interface also differ. This was read only from the JavaScript; no
command was found that is missing in [commands.md](commands.md):

| Page | User (`operator`) | Installer (`admin`) | Commands |
|---|---|---|---|
| `/SetGeneral`: electricity price | yes | no | `sync_price` |
| `/SetGeneral`: charging current | limit of the user, up to `maxCurrentInstall` | limit of the installation, up to `maxCurrent` | `sync_max_current` / `sync_electrical` |
| `/SetGeneral`: factory reset | no | yes | `reset_client` |
| `/SetCountry`: country settings for Austria (OVE R37) | no | yes | `sync_tor` |
| `/SetPara14`: section 14a EnWG through relays | no | yes | `sync_io_ports`, `sync_p14` |
| `/SetPara14eebus`: section 14a EnWG through EEBUS | no | yes | `sync_eebus`, `scan_eebus_devices`, `get_eebus_settings`, `get_eebus_devices` |
| `/Statistic`: charging statistics | yes | no | `load_remote_statistic`, `get_remote_statistic`, and others |
| `/SetPublic`: public overview page | yes | no | `sync_public_access` and others |
| `/SetEasycheck`: central card reader | yes | no | [checkin.php](commands.md#checkinphp) |
| `/SetService`: mail and reports | yes | no | `sync_mail_settings`, `sync_report`, and others |

Both accounts see the cards, the event log, and the settings for solar charging, Modbus,
network, mesh, load management, OCPP, and firmware updates, some of them only if the
Wallbox supports them. The page `/SetBackup` exists but is not linked in any menu.

### What the web interface does after signing in

1. `client.php?action=update_clients_async`
2. At the same time `pairing.php?action=refresh_pairings_async`,
   `client.php?action=client_info`, and `update.php?action=search_update_online_async`
3. `client.php?action=sync_client_time_async`, which **sets the clock** of the Wallbox

None of this was necessary for `get_version`, `search_update_online_async`, and `reboot`.

## Not found or unknown

- `login.php?action=update_pass` changes a password, but the server hardcodes it to the
  `keyaccount` and notes "by now only key-user account can change pass", so it cannot change
  the `operator` or `admin` password. `add_account` adds a `keyaccount`. No command to change
  the `operator`/`admin` password was found.
- Restoring a database backup exists as `update.php?action=load_backup`; the web interface
  does not use it, and it was not tested.
- No WebSocket or other push channel was found; the web interface polls.
- Token lifetime, attempts until `locked`, and the per-account permissions are now read from
  the source (see above): 30 minutes of inactivity, five failed sign-ins, and the access
  tables.
- Unknown: which Wallbox of a mesh `-1` addresses (not resolvable from the local source).
