from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, Event, callback
from homeassistant.const import CONF_MAC, EVENT_HOMEASSISTANT_STOP

from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, CONF_DELAY, CONF_SETTLE, DEFAULT_SETTLE, CONF_GAMMA, DEFAULT_GAMMA, CONF_COMMAND_SET, COMMAND_SET_AUTO, CONF_PAINT_LED_COUNT, CONF_DETECT_POWER, DEFAULT_DETECT_POWER
from .idealled import IDEALLEDInstance
from . import gallery_api, paint_api, strip_api
import logging

LOGGER = logging.getLogger(__name__)
PLATFORMS = ["light", "number", "select"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up what all lights share: the paint card and the stored pictures."""
    try:
        await paint_api.async_setup_paint(hass)
    except Exception:  # noqa: BLE001 - the lights must work without painting
        LOGGER.exception("Could not set up pixel painting")
    try:
        await gallery_api.async_setup_gallery(hass)
    except Exception:  # noqa: BLE001 - the lights must work without the gallery
        LOGGER.exception("Could not set up the gallery")
    strip_api.async_setup_strip(hass)
    return True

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
        paint_led_count=entry.options.get(CONF_PAINT_LED_COUNT, 0),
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

    # The stored paint picture (the light cannot report it)
    entry.async_on_unload(paint_api.async_attach_device(hass, instance))

    # The advert carries the device type, which picks the command set: follow
    # it from here, so a light that hasn't advertised since start-up is not
    # left on what its firmware string alone picked (issue #69)
    try:
        entry.async_on_unload(instance.async_track_adverts())
    except Exception:  # noqa: BLE001 - the lights must work without this
        LOGGER.exception("Could not follow the adverts of %s", instance.name)

    if entry.options.get(CONF_DETECT_POWER, DEFAULT_DETECT_POWER):
        entry.async_on_unload(instance.async_track_presence())

    # The light entity is what names the device, and Home Assistant builds the
    # other entities' ids from the device name, so set the light up first: a
    # device still unnamed when the speed slider or the motion select arrives
    # leaves them named after the config entry title instead.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS[:1])
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS[1:])
    # After the entities: setting them up resets the state
    entry.async_on_unload(gallery_api.async_attach_device(hass, instance))
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    async def _async_stop(event: Event) -> None:
        """Close the connection."""
        instance.gallery_halt()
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
        instance.gallery_halt()
        # After any paint in progress, so it can't reconnect behind the new instance
        async with instance.command_lock:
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


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the stored paint picture of a deleted light."""
    paint_api.async_forget_device(hass, entry.data[CONF_MAC])
    gallery_api.async_forget_device(hass, entry.data[CONF_MAC])
