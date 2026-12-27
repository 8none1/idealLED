"""ideal_led.play_strip: a multicolour effect in chosen colours, on one strip or on several as one."""
from __future__ import annotations

import logging

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv

from . import paint_api
from .const import DOMAIN
from .strip_device import MAX_CHAIN, MAX_COLOURS, play_together
from .vol_compat import vol

_LOGGER = logging.getLogger(__name__)

SERVICE_PLAY_STRIP = "play_strip"
COLOUR = vol.All([cv.byte], vol.Length(min=3, max=3), vol.Coerce(tuple))
FIELDS = vol.Schema({
    # Plain data and not a target: the order is the order of the strips
    vol.Required("entity_id"): vol.All(cv.entity_ids, vol.Length(min=1, max=MAX_CHAIN)),
    vol.Required("effect"): cv.string,
    vol.Optional("colors"): vol.All([COLOUR], vol.Length(min=1, max=MAX_COLOURS)),
    vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
    vol.Optional("brightness"): vol.All(vol.Coerce(int), vol.Range(min=1, max=255)),
})


async def _check_permission(hass: HomeAssistant, call: ServiceCall) -> None:
    """Home Assistant does this by itself only for entity services, which have no order of entities."""
    if call.context.user_id is None:
        return  # an automation or a script
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context, permission=POLICY_CONTROL)
    for entity_id in call.data["entity_id"]:
        if not user.permissions.check_entity(entity_id, POLICY_CONTROL):
            raise Unauthorized(context=call.context, entity_id=entity_id, permission=POLICY_CONTROL)


def async_setup_strip(hass: HomeAssistant) -> None:
    async def _play(call: ServiceCall) -> None:
        await _check_permission(hass, call)
        strips = []
        for entity_id in call.data["entity_id"]:
            device = paint_api.device_for_entity(hass, entity_id)
            if device is None or not device.supports_strip:
                raise ServiceValidationError(f"{entity_id} is not an iDeal LED strip")
            strips.append(device)
        effect = call.data["effect"]
        if effect not in strips[0]._effect_ids() or len(set(map(id, strips))) != len(strips):
            raise ServiceValidationError("Unknown effect, or the same strip twice")
        if len(strips) > 1:
            for entity_id, strip in zip(call.data["entity_id"], strips):
                if strip.known_led_count is None:
                    raise ServiceValidationError(
                        f"The LED count of {entity_id} is not known. Set the number of LEDs in its options: "
                        "the strips keep it, so a guess could leave them wrong in the app as well"
                    )
        colours = call.data.get("colors")
        try:
            await play_together(
                strips, effect, tuple(colours) if colours else None,
                call.data.get("speed"), call.data.get("brightness"),
            )
        except Exception as err:
            _LOGGER.debug("play_strip failed", exc_info=True)
            raise HomeAssistantError(f"Could not reach every strip: {err}") from err

    hass.services.async_register(DOMAIN, SERVICE_PLAY_STRIP, _play, schema=FIELDS)
