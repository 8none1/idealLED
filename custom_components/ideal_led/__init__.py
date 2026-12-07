from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, Event, callback
from homeassistant.const import CONF_MAC, EVENT_HOMEASSISTANT_STOP

from .const import DOMAIN, CONF_DELAY, CONF_SETTLE, DEFAULT_SETTLE, CONF_GAMMA, DEFAULT_GAMMA, CONF_COMMAND_SET, COMMAND_SET_AUTO
from .idealled import IDEALLEDInstance
import logging

LOGGER = logging.getLogger(__name__)
PLATFORMS = ["light", "number"]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up from a config entry."""
    LOGGER.debug(f"Config data: {entry.data}")
    LOGGER.debug(f"Config options: {entry.options}")
    # Not `or`: 0 means "never disconnect" and must not fall back to the default.
    delay = entry.options.get(CONF_DELAY, entry.data.get(CONF_DELAY, 60))
    settle = entry.options.get(CONF_SETTLE, DEFAULT_SETTLE)
    gamma = entry.options.get(CONF_GAMMA, DEFAULT_GAMMA)
    command_set = entry.options.get(CONF_COMMAND_SET, COMMAND_SET_AUTO)
    fw_version = entry.data.get("fw_version", "0.0.1")
    LOGGER.debug(f"Config: delay data: {delay}")

    instance = IDEALLEDInstance(
        entry.data[CONF_MAC], delay, fw_version, hass, settle, gamma, entry_id=entry.entry_id,
        command_set=command_set,
    )
    #hass.data.setdefault(DOMAIN, {})[entry.entry_id] = instance
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = instance
    # Options are only read here, so the update listener reloads when they change
    instance.options_snapshot = dict(entry.options)

    @callback
    def _store_firmware(firmware: str, model: str | None) -> None:
        """Keep a firmware string that could only be read after setup."""
        if entry.data.get("fw_version") != firmware:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "fw_version": firmware}
            )

    instance.firmware_callback = _store_firmware

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    async def _async_stop(event: Event) -> None:
        """Close the connection."""
        await instance.stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop)
    )
    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        instance = hass.data[DOMAIN][entry.entry_id]
        await instance.stop()
    hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok

async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when the options change.

    This listener also fires for data-only updates, such as the firmware stored
    by _store_firmware.  Those need no reload: the running instance already
    switched command type.  (It used to compare the entry title with the device
    name, which almost always differ, so it reloaded on every update.)
    """
    instance = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if instance is None or dict(entry.options) != getattr(instance, "options_snapshot", None):
        await hass.config_entries.async_reload(entry.entry_id)
