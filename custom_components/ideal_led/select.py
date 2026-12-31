"""Select platform: the motion of the picture on trees and matrix lights.

TYPE1 lights take one MODE for the whole picture (still, blink, or moving
left, right, up or down).  It is sent after a paint upload, and on the MT-
trees it is also what moves a preset picture (issue #86), so the paint card
and `ideal_led.set_paint_motion` have always set it.  Neither is obvious to
somebody who is not painting, which is what this entity is for: the same one
setting, as a dropdown on the device page.

Strips and curtains (TYPE2) give every LED its own motion, so one dropdown
could not say what the picture is doing; they get no entity here, and their
motions stay on the paint card.
"""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .idealled import IDEALLEDInstance

LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the motion select once the light is known to have one motion.

    The command set can still change after setup: a light that has not
    advertised since Home Assistant started is set up from its firmware
    string alone, and becomes TYPE1 when its advert arrives (issue #69).
    Deciding only once here would leave such a tree without the entity until
    the entry was reloaded, so wait for the paint layout instead.
    """
    instance: IDEALLEDInstance = hass.data[DOMAIN][config_entry.entry_id]
    name = config_entry.data.get("name") or instance.name
    added = False

    @callback
    def _add_when_known() -> None:
        nonlocal added
        if added or not instance.supports_paint or instance.per_led_motion:
            return
        added = True
        async_add_entities([IDEALLEDPaintMotion(instance, name)])

    _add_when_known()
    if not added:
        config_entry.async_on_unload(instance.add_paint_listener(_add_when_known))


class IDEALLEDPaintMotion(SelectEntity):
    """The one motion of a TYPE1 light's picture."""

    _attr_should_poll = False
    # Gives the options their English names (translations/en.json)
    _attr_translation_key = "paint_motion"
    _attr_icon = "mdi:image-move"

    def __init__(self, instance: IDEALLEDInstance, name: str) -> None:
        self._instance = instance
        self._attr_name = f"{name} Picture Motion"
        self._attr_unique_id = f"{instance.mac}_paint_motion"
        # What was last written to Home Assistant, so a drag on the paint card
        # does not write a state per LED
        self._written: tuple | None = None

    @property
    def device_info(self) -> DeviceInfo:
        # No name: links to the device made by the main light entity
        return DeviceInfo(identifiers={(DOMAIN, self._instance.mac)})

    @property
    def available(self) -> bool:
        """Only while this light still has one motion for the whole picture.

        Forcing the command set in the options reloads the entry, so this
        covers the rarer case of an advert correcting the light's type.
        """
        return self._instance.supports_paint and not self._instance.per_led_motion

    @property
    def options(self) -> list[str]:
        return list(self._instance.paint_motion_names)

    @property
    def current_option(self) -> str | None:
        return self._instance.paint_motion.name

    async def async_select_option(self, option: str) -> None:
        """Send this motion, without painting over what the light is showing.

        With a picture stored, paint_leds re-sends it with the new motion, as
        the set_paint_motion action does; on an MT- tree showing one of its
        preset pictures it sends MODE on its own and leaves the picture up.

        With nothing painted there is no picture to carry the motion: sending
        would upload an empty one, which turns the light on and blanks it.  So
        the motion is kept for the next picture and nothing goes out, which is
        also what somebody who has never opened the paint card would expect
        from a dropdown.
        """
        try:
            motion = self._instance.updated_paint_motion({"name": option})
        except ValueError as err:
            # A motion this light does not have
            raise ServiceValidationError(f"{self.entity_id}: {err}") from err
        if not self._instance.paint_pixels and not self._instance.showing_mt_image:
            self._instance.set_paint_motion_only(motion)
            self._write_state()
            return
        ok = await self._instance.paint_leds({}, motion=motion)
        # The stored picture changed even if the send failed
        self._write_state()
        if not ok:
            raise HomeAssistantError(f"Setting the picture motion on {self.entity_id} failed")

    async def async_added_to_hass(self) -> None:
        """Follow the motion when the card, an action or an advert changes it."""
        await super().async_added_to_hass()
        self._written = self._state_tuple()
        self.async_on_remove(self._instance.add_paint_listener(self._write_state))

    @callback
    def _state_tuple(self) -> tuple:
        return (self.available, tuple(self.options), self.current_option)

    @callback
    def _write_state(self) -> None:
        """Write the state, but only when something about it changed."""
        current = self._state_tuple()
        if current == self._written:
            return
        self._written = current
        self.async_write_ha_state()
