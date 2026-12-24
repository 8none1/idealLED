"""Number platform for ideal_led integration."""
import logging
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import device_registry

from .const import DOMAIN
from .idealled import IDEALLEDInstance

LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the number platform."""
    instance = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        [IDEALLEDSpeedSlider(instance, "Effect Speed", config_entry.entry_id)]
    )


class IDEALLEDSpeedSlider(RestoreNumber):
    """Representation of an IDEAL LED effect speed slider."""

    def __init__(
        self, instance: IDEALLEDInstance, name: str, entry_id: str
    ) -> None:
        """Initialize the speed slider."""
        self._instance = instance
        self._entry_id = entry_id
        self._attr_name = f"{instance.name} {name}"
        self._attr_unique_id = f"{instance.mac}_effect_speed"
        self._attr_native_min_value = 1
        self._attr_native_max_value = 100
        self._attr_native_step = 1
        self._attr_mode = NumberMode.SLIDER
        self._attr_icon = "mdi:speedometer"

        # Register callback for updates from the device
        self._instance.speed_local_callback = self.speed_local_callback

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        # No name here: the light entity names the device after the config
        # entry.  instance.name falls back to "IDL-xxxx" when the device was not
        # seen at startup, which renamed the device in the registry (from
        # shruxx's fork, issue #51).
        info = DeviceInfo(
            identifiers={
                (DOMAIN, self._instance.mac)
            },
            connections={
                (device_registry.CONNECTION_NETWORK_MAC, self._instance.mac),
                # Lets HA's Bluetooth map show which adapter or proxy hears the
                # light.  HA matches this case-sensitively, so uppercase it.
                (device_registry.CONNECTION_BLUETOOTH, self._instance.mac.upper()),
            },
            model=self._instance._model,
            sw_version=self._instance.firmware_version,
            # Only set when known, so a missing advert never blanks the device
            # page.  Passed to the constructor: HA warns about setting keys on a
            # DeviceInfo afterwards (seen in issue #62's log).
            **({"hw_version": self._instance.advert_device_type}
               if self._instance.advert_device_type else {}),
        )
        return info

    async def async_added_to_hass(self) -> None:
        """The light can't tell its speed, so take the last one set."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value:
            self._instance._effect_speed = max(1, min(100, int(last.native_value)))

    @property
    def native_value(self) -> float:
        """Return the current effect speed."""
        return self._instance._effect_speed

    async def async_set_native_value(self, value: float) -> None:
        """Set the effect speed."""
        LOGGER.debug(f"Setting effect speed to {int(value)}")
        async with self._instance.command_lock:
            await self._instance.set_effect_speed(int(value))
        self._instance.gallery_speed_changed()
        self.async_write_ha_state()

    @callback
    def speed_local_callback(self) -> None:
        """Handle updates from the device."""
        self.async_write_ha_state()
