import logging
from typing import Any, Optional, Tuple

from .idealled import IDEALLEDInstance
from .const import DOMAIN, STYLES_TYPE2
from .vol_compat import vol

from homeassistant.const import CONF_MAC
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.components.light import (
    PLATFORM_SCHEMA,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)

# Home Assistant 2026.11 put the light service arguments in a StrEnum, and the
# old ATTR_* constants are deprecated from 2027.1 with removal in 2028.2.
# Importing a deprecated constant logs a warning naming this integration, so
# prefer the enum and keep the old names for Home Assistant before 2026.11.
# The values are the same strings either way ("brightness", "rgb_color", ...).
try:
    from homeassistant.components.light import LightServiceArgument
except ImportError:  # Home Assistant before 2026.11
    from homeassistant.components.light import (
        ATTR_BRIGHTNESS,
        ATTR_EFFECT,
        ATTR_HS_COLOR,
        ATTR_RGB_COLOR,
    )
else:
    # .value, not the enum member: these name the service fields below, and
    # voluptuous refuses an enum as a schema key ("unsupported schema data
    # type").  probatio takes one, but the names have to work with either.
    ATTR_BRIGHTNESS = LightServiceArgument.BRIGHTNESS.value
    ATTR_EFFECT = LightServiceArgument.EFFECT.value
    ATTR_HS_COLOR = LightServiceArgument.HS_COLOR.value
    ATTR_RGB_COLOR = LightServiceArgument.RGB_COLOR.value
from homeassistant.util.color import match_max_scale
from homeassistant.helpers import device_registry
from homeassistant.helpers import entity_platform
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import gallery, gallery_api, paint, pattern

LOGGER = logging.getLogger(__name__)
PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend({vol.Required(CONF_MAC): cv.string})

async def async_setup_entry(hass, config_entry, async_add_devices):
    instance = hass.data[DOMAIN][config_entry.entry_id]
    # Don't fail setup if initial update fails - this can happen at HA startup
    # when Bluetooth proxies aren't fully ready yet. The entity will always
    # report as available so users can attempt to control it, and the actual
    # BLE connection will be made on-demand when a command is issued.
    try:
        await instance.update()
    except Exception as err:
        LOGGER.warning(
            "Initial connection to %s failed (%s), will retry on first command",
            config_entry.data.get("name", "unknown"),
            err
        )
    entities = [IDEALLEDLight(instance, config_entry.data["name"], config_entry.entry_id)]
    # TYPE2 lights have two-colour styles (the "Style" effects); the second
    # colour gets its own light, available only while a style is showing.
    if instance.supports_styles:
        entities.append(
            IDEALLEDSecondColourLight(instance, config_entry.data["name"], config_entry.entry_id)
        )
    async_add_devices(entities)

    # Pixel painting actions (paint.py, paint_device.py).  The paint card uses
    # the websocket commands in paint_api.py instead.  Documented in README.md.
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(SERVICE_PAINT_LEDS, PAINT_LEDS_FIELDS, _async_paint_leds)
    platform.async_register_entity_service(
        SERVICE_SET_PAINT_MOTION, SET_PAINT_MOTION_FIELDS, _async_set_paint_motion
    )
    platform.async_register_entity_service(
        SERVICE_SET_PAINT_PATTERN, SET_PAINT_PATTERN_FIELDS, _async_set_paint_pattern
    )
    gallery_api.async_register_actions(platform)


SERVICE_PAINT_LEDS = "paint_leds"
SERVICE_SET_PAINT_MOTION = "set_paint_motion"
SERVICE_SET_PAINT_PATTERN = "set_paint_pattern"

PAINT_LEDS_FIELDS = {
    # Checked against the LED count in the handler (paint.parse_leds)
    vol.Optional("leds"): vol.Any(int, str, list),
    vol.Exclusive(ATTR_RGB_COLOR, "colour"): vol.All(
        cv.ensure_list, vol.Length(min=3, max=3), [cv.byte], vol.Coerce(tuple)
    ),
    vol.Exclusive(ATTR_HS_COLOR, "colour"): vol.All(
        cv.ensure_list,
        vol.ExactSequence((
            vol.All(vol.Coerce(float), vol.Range(min=0, max=360)),
            vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
        )),
        vol.Coerce(tuple),
    ),
    vol.Optional(ATTR_BRIGHTNESS, default=255): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
    vol.Optional("erase", default=False): cv.boolean,
    vol.Optional("replace", default=False): cv.boolean,
    # Strips and curtains: the motion of these LEDs (still, breathe, flash)
    vol.Optional("motion"): vol.In(list(paint.TYPE2_MOTIONS)),
}

SET_PAINT_MOTION_FIELDS = {
    vol.Optional("motion"): vol.In(paint.ALL_MOTION_NAMES),
    vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
}

SET_PAINT_PATTERN_FIELDS = {
    # Checked against the LED count in the handler.  Empty turns every LED off.
    vol.Required("pattern"): vol.Any(
        None, vol.All(cv.string, vol.Length(max=pattern.MAX_PATTERN_LENGTH))
    ),
}


def _paint_instance(entity: LightEntity, service: str) -> IDEALLEDInstance:
    instance = getattr(entity, "_instance", None)
    if not isinstance(entity, IDEALLEDLight) or instance is None or not instance.supports_paint:
        raise ServiceValidationError(f"{entity.entity_id} can't be painted ({service})")
    if not instance.paint_led_count:
        raise ServiceValidationError(f"The LED count of {entity.entity_id} is not known")
    return instance


async def _async_paint_leds(entity: LightEntity, call: ServiceCall) -> None:
    """ideal_led.paint_leds: one colour on chosen LEDs."""
    instance = _paint_instance(entity, SERVICE_PAINT_LEDS)
    data = call.data
    if data["erase"]:
        colour = None
    elif ATTR_RGB_COLOR in data:
        colour = paint.colour_from_rgb(data[ATTR_RGB_COLOR], data[ATTR_BRIGHTNESS])
    elif ATTR_HS_COLOR in data:
        colour = paint.colour_from_hs(data[ATTR_HS_COLOR], data[ATTR_BRIGHTNESS])
    else:
        raise ServiceValidationError("paint_leds needs rgb_color or hs_color, or erase: true")
    try:
        leds = paint.parse_leds(data.get("leds"), instance.paint_led_count)
    except ValueError as err:
        raise ServiceValidationError(f"leds: {err}") from err
    led_motions = {}
    if "motion" in data and colour is not None:
        led_motions = {led: data["motion"] for led in leds}
        try:
            instance.check_led_motions(led_motions)
        except ValueError as err:
            raise ServiceValidationError(f"{entity.entity_id}: {err}") from err
    ok = await instance.paint_leds(
        {led: colour for led in leds}, replace=data["replace"], led_motions=led_motions
    )
    # The picture changed even if the send failed
    entity.async_write_ha_state()
    if not ok:
        raise HomeAssistantError(f"Painting LEDs on {entity.entity_id} failed")


async def _async_set_paint_motion(entity: LightEntity, call: ServiceCall) -> None:
    """ideal_led.set_paint_motion: how the picture animates."""
    instance = _paint_instance(entity, SERVICE_SET_PAINT_MOTION)
    try:
        motion = instance.updated_paint_motion(
            {"name": call.data.get("motion"), "speed": call.data.get("speed")}
        )
    except ValueError as err:
        # For example a motion this kind of light does not have
        raise ServiceValidationError(f"{entity.entity_id}: {err}") from err
    ok = await instance.paint_leds({}, motion=motion, all_motion=call.data.get("motion"))
    # The picture changed even if the send failed
    entity.async_write_ha_state()
    if not ok:
        raise HomeAssistantError(f"Setting the paint motion on {entity.entity_id} failed")


async def _async_set_paint_pattern(entity: LightEntity, call: ServiceCall) -> None:
    """ideal_led.set_paint_pattern: a whole picture from a pattern string."""
    instance = _paint_instance(entity, SERVICE_SET_PAINT_PATTERN)
    try:
        changes, led_motions = pattern.parse_pattern_with_motions(
            call.data.get("pattern") or "", instance.paint_led_count
        )
        instance.check_led_motions(led_motions)
        led_motions = paint.pattern_led_motions(changes, led_motions, instance.per_led_motion)
    except ValueError as err:
        raise ServiceValidationError(f"pattern: {err}") from err
    ok = await instance.paint_leds(changes, replace=True, led_motions=led_motions)
    # The picture changed even if the send failed
    entity.async_write_ha_state()
    if not ok:
        raise HomeAssistantError(f"Painting the pattern on {entity.entity_id} failed")


class IDEALLEDLight(LightEntity, RestoreEntity):
    def __init__(
        self, idealledinstance: IDEALLEDInstance, name: str, entry_id: str
    ) -> None:
        self._instance = idealledinstance
        self._entry_id = entry_id
        self._attr_supported_color_modes = {ColorMode.HS}
        self._attr_supported_features = LightEntityFeature.EFFECT
        #self._attr_brightness_step_pct = 10
        self._attr_name = name
        self._attr_unique_id = self._instance.mac
        self._instance.local_callback = self.light_local_callback
        
    @property
    def available(self):
        # Always report as available so users can attempt to control the light.
        # The actual connection happens on command, which will succeed once
        # Bluetooth is ready. This avoids the chicken-and-egg problem where
        # an "unavailable" entity can't be controlled to trigger a connection.
        return True

    @property
    def brightness(self):
        return self._instance.brightness

    @property
    def brightness_pct(self):
        return (self._instance.brightness / 255) * 100
    
    @property
    def brightness_step_pct(self):
        return self._attr_brightness_step_pct
    
    @property
    def is_on(self) -> Optional[bool]:
        return self._instance.is_on

    @property
    def assumed_state(self) -> bool:
        return self._instance.assumed_state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # "command", "power" (lit up when power came back), "restored" or None
        attributes = {"state_source": self._instance.state_source}
        if self._instance.supports_gallery:
            show = self._instance.gallery_show
            attributes |= {
                "gallery_active": self._instance.gallery_active,
                "gallery_item": self._instance.gallery_item,
                "gallery_preset": show.preset if show else None,
            }
        return attributes

    @property
    def effect_list(self):
        return self._instance.effect_list

    @property
    def effect(self):
        # HA's "off" when no effect is showing, so the effect list can offer
        # it as the way back to a plain colour.
        return self._instance._effect or EFFECT_OFF

    @property
    def supported_features(self) -> int:
        """Flag supported features."""
        return self._attr_supported_features

    @property
    def supported_color_modes(self) -> int:
        """Flag supported color modes."""
        return self._attr_supported_color_modes

    # @property
    # def rgb_color(self):
    #     """Return the hs color value."""
    #     return self._instance.rgb_color
    
    @property
    def hs_color(self):
        """Return the hs color value."""
        return self._instance.hs_color
    
    @property
    def color_mode(self):
        """Return the color mode of the light."""
        return self._instance._color_mode

    @property
    def firmware_version(self):
        return self._instance.firmware_version
    
    @property
    def device_info(self):
        """Return device info."""
        info = DeviceInfo(
            identifiers={
                # Serial numbers are unique identifiers within a specific domain
                (DOMAIN, self._instance.mac)
            },
            name=self.name,
            connections={
                (device_registry.CONNECTION_NETWORK_MAC, self._instance.mac),
                # Lets HA's Bluetooth map show which adapter or proxy hears the
                # light.  HA matches this case-sensitively, so uppercase it.
                (device_registry.CONNECTION_BLUETOOTH, self._instance.mac.upper()),
            },
            model=self._instance._model,
            sw_version=self.firmware_version,
            # Only set when known, so a missing advert never blanks the device
            # page.  Passed to the constructor: HA warns about setting keys on a
            # DeviceInfo afterwards (seen in issue #62's log).
            **({"hw_version": self._instance.advert_device_type}
               if self._instance.advert_device_type else {}),
        )
        return info

    @property
    def should_poll(self):
        return False

    async def async_turn_on(self, **kwargs: Any) -> None:
        if await self._async_turn_on_gallery(kwargs):
            self.async_write_ha_state()
            return
        if ATTR_EFFECT in kwargs or ATTR_HS_COLOR in kwargs:
            self._instance.gallery_stop()
            self._instance.effect_colours = None
        # Serialised with pixel painting (paint_device.py), which takes the same lock
        async with self._instance.command_lock:
            LOGGER.info("Turn on called.  kwargs: "+str(kwargs))
            # Unless HA turned it on itself, the light may be off.  A plain
            # turn_on always sends, as HA may be wrong even then.
            if not self.is_on or not kwargs or self._instance.state_source != "command":
                await self._instance.turn_on()
                
            if ATTR_BRIGHTNESS in kwargs and len(kwargs) == 1:
                # Only brightness changed
                LOGGER.debug(f"Only setting brightness: {kwargs[ATTR_BRIGHTNESS]}")
                await self._instance.set_brightness(kwargs[ATTR_BRIGHTNESS])
               
            # if ATTR_RGB_COLOR in kwargs:
            #     if kwargs[ATTR_RGB_COLOR] != self.rgb_color:
            #         self._effect = None
            #         bri = kwargs[ATTR_BRIGHTNESS] if ATTR_BRIGHTNESS in kwargs else self._instance._brightness_pct
            #         await self._instance.set_rgb_color(kwargs[ATTR_RGB_COLOR], bri)
        
            # Always send the colour or effect, even when it matches what HA has
            # cached.  The light can change without HA knowing (the app, the
            # controller's own buttons or mic mode), and a same-colour turn_on is
            # how a user or automation repaints it (issue #57).
            if ATTR_HS_COLOR in kwargs:
                self._effect = None
                bri = kwargs[ATTR_BRIGHTNESS] if ATTR_BRIGHTNESS in kwargs else self._instance._brightness
                LOGGER.debug(f"Setting color: {kwargs[ATTR_HS_COLOR]}. Brightness: {bri}")
                await self._instance.set_rgb_color(kwargs[ATTR_HS_COLOR], bri)

            if ATTR_EFFECT in kwargs:
                self._effect = kwargs[ATTR_EFFECT]
                bri = kwargs[ATTR_BRIGHTNESS] if ATTR_BRIGHTNESS in kwargs else self._instance._brightness
                await self._instance.set_effect(kwargs[ATTR_EFFECT], bri)
        self._instance.gallery_continue()
        self.async_write_ha_state()

    async def _async_turn_on_gallery(self, kwargs: dict[str, Any]) -> bool:
        """The gallery and night light effects, and a plain turn_on that continues one."""
        instance = self._instance
        mode = kwargs.get(ATTR_EFFECT)
        if not kwargs and instance.gallery_mode:
            await instance.gallery_load(instance.gallery_show)
            try:
                gallery.check_show(instance.gallery_show, instance.own_effects)
            except gallery.GalleryError as err:
                # An own effect was deleted: still turn the light on
                LOGGER.info("%s: %s", self.entity_id, err)
                instance.gallery_stop()
                return False
            mode = instance.gallery_mode
        if mode not in gallery.GALLERY_EFFECTS:
            return False
        try:
            await instance.gallery_play(
                mode, brightness=kwargs.get(ATTR_BRIGHTNESS), force_on=not kwargs
            )
        except gallery.GalleryError as err:
            raise HomeAssistantError(str(err)) from err
        return True

    async def async_turn_off(self, **kwargs: Any) -> None:
        # Before taking the lock: ends an upload in progress
        self._instance.gallery_halt()
        async with self._instance.command_lock:
            await self._instance.turn_off()
        self._instance.gallery_state_changed()
        self.async_write_ha_state()

    async def async_update(self) -> None:
        LOGGER.debug("async update called")
        await self._instance.update()
        self.async_write_ha_state()
    
    def light_local_callback(self):
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        # Refresh when the second colour light changes the effect state
        self.async_on_remove(self._instance.register_callback(self.async_write_ha_state))
        extra = await self.async_get_last_extra_data()
        if extra is not None and extra.as_dict().get("joined"):
            self._instance._joined = True
        await self._async_restore()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        # The controller keeps being part of a longer strip (strip_device.py)
        return RestoredExtraData({"joined": self._instance._joined})

    async def _async_restore(self) -> None:
        """A restart of Home Assistant does not touch the light: it is on if it was.

        state_source tells this apart from a command, so an automation can still
        turn off what lit up by itself after a power cut.
        """
        instance = self._instance
        last = await self.async_get_last_state()
        if last is None or last.state != "on" or instance.state_source is not None:
            return
        instance._set_state(True, "restored")
        if last.attributes.get(ATTR_BRIGHTNESS):
            instance._brightness = last.attributes[ATTR_BRIGHTNESS]
        if last.attributes.get(ATTR_HS_COLOR):
            instance._hs_color = tuple(last.attributes[ATTR_HS_COLOR])
        effect = last.attributes.get(ATTR_EFFECT)
        if instance.supports_styles and effect in STYLES_TYPE2:
            instance._effect = effect
        elif effect in instance._effect_ids() or effect == paint.PAINT_EFFECT:
            instance._effect = effect
            instance._color_mode = ColorMode.BRIGHTNESS
            # Whether the light still shows the stored picture is not known
            instance._paint_mark_stale()

    async def update_ha_state(self) -> None:
        await self._instance.update()
        self.async_write_ha_state()


class IDEALLEDSecondColourLight(LightEntity, RestoreEntity):
    """Colour 2 of the TYPE2 two-colour styles ("Style 01" to "Style 10").

    The app gives every style two colours.  The main light's colour is colour
    1; this light sets colour 2.  It is only available while a style is
    showing, like the background colour light in lednetwf_ble.  Turning it
    off sends black as colour 2.  Brightness follows the main light, because
    the device takes one brightness for both colours.
    """

    _attr_icon = "mdi:palette-swatch-variant"
    _attr_supported_color_modes = {ColorMode.HS}
    _attr_color_mode = ColorMode.HS
    _attr_should_poll = False

    def __init__(self, instance: IDEALLEDInstance, name: str, entry_id: str) -> None:
        self._instance = instance
        self._entry_id = entry_id
        self._attr_name = f"{name} Second colour"
        self._attr_unique_id = f"{instance.mac}_second_colour"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._instance.register_callback(self.async_write_ha_state))
        last = await self.async_get_last_extra_data()
        if last is not None:
            # Stored by an older version, or damaged: the light still loads
            data = last.as_dict() or {}
            colour = data.get("hs_color")
            if isinstance(colour, (list, tuple)) and len(colour) == 2:
                self._instance._second_hs_color = tuple(colour)
            self._instance._second_on = bool(data.get("on"))

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        # The state does not have these while no style shows or the light is off
        return RestoredExtraData(
            {"hs_color": self._instance.second_hs_color, "on": self._instance.second_is_on}
        )

    @property
    def device_info(self) -> DeviceInfo:
        # No name: links to the device made by the main light
        return DeviceInfo(identifiers={(DOMAIN, self._instance.mac)})

    @property
    def available(self) -> bool:
        return self._instance.style_active

    @property
    def is_on(self) -> bool:
        return bool(self._instance.is_on) and self._instance.second_is_on

    @property
    def brightness(self):
        return self._instance.brightness

    @property
    def hs_color(self):
        return self._instance.second_hs_color

    async def async_turn_on(self, **kwargs: Any) -> None:
        async with self._instance.command_lock:
            await self._instance.set_second_colour(kwargs.get(ATTR_HS_COLOR), on=True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        async with self._instance.command_lock:
            await self._instance.set_second_colour(on=False)
        self.async_write_ha_state()
