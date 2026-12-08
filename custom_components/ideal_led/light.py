import logging
import voluptuous as vol
from typing import Any, Optional, Tuple

from .idealled import IDEALLEDInstance
from .const import DOMAIN

from homeassistant.const import CONF_MAC
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.components.light import (
    PLATFORM_SCHEMA,
    ATTR_BRIGHTNESS,
    ATTR_HS_COLOR,
    ATTR_EFFECT,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.util.color import match_max_scale
from homeassistant.helpers import device_registry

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


class IDEALLEDLight(LightEntity):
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
    def effect_list(self):
        return self._instance.effect_list

    @property
    def effect(self):
        return self._instance._effect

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
            sw_version=self.firmware_version
        )
        # Only set when known, so a missing advert never blanks the device page
        if self._instance.advert_device_type:
            info["hw_version"] = self._instance.advert_device_type
        return info

    @property
    def should_poll(self):
        return False

    async def async_turn_on(self, **kwargs: Any) -> None:
        LOGGER.info("Turn on called.  kwargs: "+str(kwargs))
        if not self.is_on:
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
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._instance.turn_off()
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

    async def update_ha_state(self) -> None:
        await self._instance.update()
        self.async_write_ha_state()


class IDEALLEDSecondColourLight(LightEntity):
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
        await self._instance.set_second_colour(kwargs.get(ATTR_HS_COLOR), on=True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._instance.set_second_colour(on=False)
        self.async_write_ha_state()
