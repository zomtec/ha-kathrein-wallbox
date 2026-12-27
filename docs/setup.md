# Proxy, password and discovery

Details on connecting the Wallbox. Back to the [README](../README.md).

## Modbus proxy

If another system, such as evcc, already holds the Modbus connection and offers a proxy, open the section **Modbus proxy (optional)**, during setup or in **Reconfigure**, and enter the host and port of that proxy. The unit ID there defaults to `0`; change it only if the proxy expects a different one, for example because it routes by unit ID. The integration then reads and controls the Wallbox only through the proxy. It does not switch to a direct connection if the proxy fails. **Wallbox host or IP address** stays the address of the Wallbox itself and is used for the link to the web interface and for discovery.

Entries that already have the proxy as host keep working. To get the correct link to the web interface, open **Reconfigure**, where an address with a port other than `502` is already shown under **Modbus proxy (optional)**, and replace the host with the one of the Wallbox. If your proxy uses port `502`, enter its host and port there yourself. To connect directly again, clear the host and port of the proxy.

## Web interface password

Some functions, such as restarting the Wallbox and showing firmware updates, are only available through its web interface and not through Modbus. To use them, enter the password you use for the web interface under **Password for the Wallbox web interface (optional)**, during setup or in **Reconfigure**. It is optional; everything else works without it.

- The integration tests the password when you save it. Before that, it compares the serial number at the configured host, so the password is not sent to a different Wallbox. If the host does not answer through Modbus, for example because the Wallbox accepts no second connection next to a proxy, this check is skipped.
- Home Assistant stores the password unencrypted in its configuration, which is also part of backups. It is never written to logs or diagnostics.
- The connection uses HTTPS. The Wallbox has a self-signed certificate, so the integration cannot verify that it is talking to the real device. Use the password only in a network you trust.
- The integration signs in when you save the password, for every restart, and twice a day for the [firmware check](restart-and-firmware.md#firmware-updates).
- If the Wallbox rejects the stored password later, Home Assistant asks for the new one. Modbus keeps working.
- To delete the password, turn on **Remove password** in **Reconfigure**.

## Discovery

Home Assistant discovers a Wallbox on the local network through DHCP, by its hostname `KWB<serial number>` and the Kathrein MAC address prefix `00:D0:55`. A discovered Wallbox shows up under **Settings > Devices & services** as **Discovered**. Confirm it, enter a Modbus proxy if you use one, and choose the polling interval and **Allow control by Home Assistant** as in a manual setup; the integration reads the Wallbox before adding it. Discovery relies on the Home Assistant DHCP integration, which is part of the default configuration. If the Wallbox is not discovered, add it manually as described above.

When a configured Wallbox gets a new IP address, discovery stores the new address in its entry and reloads the integration, but only if the Wallbox no longer answers at the configured host and does answer at the new IP address. A working host is never replaced. With a Modbus proxy, the integration checks the address of the Wallbox directly in the same way and never changes the proxy. This only works if the Wallbox accepts a short second Modbus connection next to the proxy. Otherwise the old host stays in the entry and has to be changed through **Reconfigure**.

On every start, the integration also compares the serial number with the one of its entry. If another Wallbox answers at the configured host or through the Modbus proxy, for example because two Wallboxes swapped their IP addresses, the entry is not set up and nothing is written to that device. Home Assistant keeps retrying while discovery or **Reconfigure** provides the correct address.

## Device page

The device page shows the device number as model ID and links to the Wallbox web interface at `http://<host>`.
