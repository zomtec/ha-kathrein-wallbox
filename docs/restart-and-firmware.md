# Restart and firmware updates

Functions that use the web interface of the Wallbox. Back to the [README](../README.md).

## Restarting the Wallbox

The `Restart` button restarts the Wallbox through its web interface, for example when Modbus no longer answers. It exists once a [web interface password](setup.md#web-interface-password) is stored.

- The restart takes about 2 to 2.5 minutes. Until then the other entities are unavailable; they return on their own.
- The button also works while charging. A restart can interrupt the charging session, so pause charging first if that matters.
- While starting up, the Wallbox can charge for a few seconds even if the charging current is set to 0 A. A test on a KWB-AC35 showed about 3 seconds with up to 3.5 kW.
- The integration signs in for every restart and sends the request only once. It reports an error if the login fails, a different Wallbox answers at the configured host or the Wallbox does not accept the request. If the connection drops after the request, that counts as a restart.
- For Wallboxes connected in a mesh, it has not been tested which one restarts.
- A running phase switch is finished first.
- The button stays available while Modbus fails. If Home Assistant itself is started or the integration is reloaded during such a failure, the button is missing until Modbus answers again.

## Firmware updates

The `Firmware` update entity shows the installed firmware, the latest version the Wallbox knows of, and the changes since the installed version. It exists once a [web interface password](setup.md#web-interface-password) is stored. You can start the update from the entity.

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
