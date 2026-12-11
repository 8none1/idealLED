"""Diagnostics for iDeal LED.

Gives users a "Download diagnostics" button on the device page so they can
attach the advert manufacturer data and firmware string to an issue (#48).
"""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    instance = hass.data[DOMAIN][entry.entry_id]
    # Refresh in case the device was not advertising when HA started
    instance.refresh_advert()
    return {
        "name": instance.name,
        "firmware_version": instance.firmware_version,
        "model": instance._model,
        "command_type": instance._command_type,
        # Set when the options form forces a command set (#62)
        "command_type_forced": instance._forced_command_type is not None,
        "command_type_detected": instance._auto_command_type,
        # What the firmware string alone picks; the advert wins if it is known
        "command_type_firmware": instance._firmware_command_type,
        "advert": instance.advert,
        "advert_suggested_command_type": instance.advert_suggested_command_type,
        "advert_comparison": instance.advert_comparison,
        "options": dict(entry.options),
        # Pixel painting: what the paint card is told about this light
        "paint": {
            "supported": instance.supports_paint,
            "led_count": instance.paint_led_count,
            "grid": instance.paint_grid,
            "painted_leds": len(instance.paint_pixels),
            "motion": instance.paint_motion.to_dict(),
            "picture_showing": instance.picture_showing,
        },
    }
