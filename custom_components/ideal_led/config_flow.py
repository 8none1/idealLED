import asyncio
from .idealled import IDEALLEDInstance, discovery_verdict
from typing import Any

from bluetooth_data_tools import human_readable_name
from homeassistant import config_entries
from homeassistant.const import CONF_MAC
from .vol_compat import vol
from homeassistant.helpers.device_registry import format_mac
from homeassistant.data_entry_flow import FlowResult
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from bluetooth_sensor_state_data import BluetoothData
from home_assistant_bluetooth import BluetoothServiceInfo

from .const import DOMAIN, NAME_PREFIXES, CONF_DELAY, CONF_SETTLE, DEFAULT_SETTLE, CONF_GAMMA, DEFAULT_GAMMA, CONF_COMMAND_SET, COMMAND_SET_AUTO, COMMAND_SET_CHOICES, CONF_PAINT_LED_COUNT, CONF_DETECT_POWER, DEFAULT_DETECT_POWER
import logging

LOGGER = logging.getLogger(__name__)
DATA_SCHEMA = vol.Schema({("host"): str})

class DeviceData(BluetoothData):
    def __init__(self, discovery_info) -> None:
        self._discovery = discovery_info
        manu_data = next(iter(self._discovery.manufacturer_data.values()), None)
        # LOGGER.debug(f"Manu data keys: {self._discovery.manufacturer_data.keys()}")
        # LOGGER.debug(f"Manufacturer Data: {manu_data}")
        if self.supported():
            try:
                if manu_data:
                    LOGGER.debug(f"DeviceData: {discovery_info}")
                    LOGGER.debug(f"Name: {discovery_info.name}")
                    LOGGER.debug(f"Manufacturer Data: {manu_data}")
                    LOGGER.debug(f"Manufacturer Data (hex): {[f'0x{byte:02x}' for byte in manu_data]}")
            except:
                raise Exception("Error parsing manufacturer data")
        
        LOGGER.debug("Discovered bluetooth devices, DeviceData, : %s , %s", self._discovery.address, self._discovery.name)

    def supported(self):
        """The app's rule: the advert manufacturer data, with the name prefixes
        as a backstop.  See discovery_verdict in idealled.py."""
        supported, reason = discovery_verdict(self._discovery.name, self._discovery.manufacturer_data)
        LOGGER.debug("%s (%s): %s, %s", self._discovery.name, self._discovery.address,
                     "supported" if supported else "not supported", reason)
        return supported

    def address(self):
        return self._discovery.address

    def get_device_name(self):
        return human_readable_name(None, self._discovery.name, self._discovery.address)

    def name(self):
        return human_readable_name(None, self._discovery.name, self._discovery.address)

    def rssi(self):
        return self._discovery.rssi

    def _start_update(self, service_info: BluetoothServiceInfo) -> None:
        """Update from BLE advertisement data."""
        LOGGER.debug("Parsing BLE advertisement data: %s", service_info)
        
class iDealLedFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self.mac = None
        self._device = None
        self._instance = None
        self.name = None
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_device: DeviceData | None = None
        self._discovered_devices = []
        self.firmware_version = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle the bluetooth discovery step."""
        LOGGER.debug("Discovered bluetooth devices, step bluetooth, : %s , %s", discovery_info.address, discovery_info.name)
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        # Lights added by hand before 0.0.15 have a lower-case unique ID, which
        # HA compares exactly, so the light was offered again (issue #62).
        if self._mac_configured(discovery_info.address):
            return self.async_abort(reason="already_configured")
        device = DeviceData(discovery_info)
        self.context["title_placeholders"] = {"name": device.name()}
        if device.supported():
            self._discovered_devices.append(device)
            return await self.async_step_bluetooth_confirm()
        else:
            return self.async_abort(reason="not_supported")

    def _mac_configured(self, address: str) -> bool:
        """True if a config entry already has this light, whatever the case."""
        address = format_mac(address)
        for entry in self._async_current_entries(include_ignore=False):
            for value in (entry.unique_id, entry.data.get(CONF_MAC)):
                if value and format_mac(value) == address:
                    return True
        return False

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm discovery."""
        LOGGER.debug("Discovered bluetooth devices, step bluetooth confirm, : %s", user_input)
        self._set_confirm_only()
        return await self.async_step_user()
    
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the user step to pick discovered device."""
        if user_input is not None:
            self.mac = user_input[CONF_MAC]
            if "title_placeholders" in self.context:
                self.name = self.context["title_placeholders"]["name"]
            if 'source' in self.context.keys() and self.context['source'] == "user":
                LOGGER.debug(f"User context.  discovered devices: {self._discovered_devices}")
                for each in self._discovered_devices:
                    LOGGER.debug(f"Address: {each.address()}")
                    if each.address() == self.mac:
                        self.name = each.get_device_name()
            if self.name is None: self.name = self.mac
            await self.async_set_unique_id(self.mac, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return await self.async_step_validate()            

        for discovery_info in async_discovered_service_info(self.hass):
            self.mac = discovery_info.address
            if self._mac_configured(self.mac):
                LOGGER.debug("Device %s in current_addresses", (self.mac))
                continue
            if any(device.address() == self.mac for device in self._discovered_devices):
                LOGGER.debug("Device %s already in discovered_devices", self.mac)
                continue
            device = DeviceData(discovery_info)
            if device.supported():
                self._discovered_devices.append(device)
        
        if not self._discovered_devices:
            return await self.async_step_manual()

        LOGGER.debug("Discovered supported devices: %s - %s", self._discovered_devices[0].name(), self._discovered_devices[0].address())

        mac_dict = { dev.address(): dev.name() for dev in self._discovered_devices }
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(
                {
                    vol.Required(CONF_MAC): vol.In(mac_dict),
                }
            ),
            errors={})

    async def async_step_validate(self, user_input: "dict[str, Any] | None" = None):
        if user_input is not None:
            if "flicker" in user_input:
                if user_input["flicker"]:
                    return self.async_create_entry(title=self.name, data={CONF_MAC: self.mac, "name": self.name, "fw_version": self.firmware_version.decode('utf-8', errors='ignore').strip('\x00')})
                return self.async_abort(reason="cannot_validate")
            
            if "retry" in user_input and not user_input["retry"]:
                return self.async_abort(reason="cannot_connect")

        error = await self.toggle_light()

        if error:
            return self.async_show_form(
                step_id="validate", data_schema=vol.Schema(
                    {
                        vol.Required("retry"): bool
                    }
                ), errors={"base": "connect"})
        
        return self.async_show_form(
            step_id="validate", data_schema=vol.Schema(
                {
                    vol.Required("flicker"): bool
                }
            ), errors={})

    async def async_step_manual(self, user_input: "dict[str, Any] | None" = None):
        if user_input is not None:            
            self.mac = user_input[CONF_MAC]
            self.name = user_input["name"]
            # Upper case, as Bluetooth discovery gives it, so a later discovery
            # of the same light sees it is already set up.
            self.mac = format_mac(self.mac).upper()
            await self.async_set_unique_id(self.mac)
            self._abort_if_unique_id_configured()
            return await self.async_step_validate()

        return self.async_show_form(
            step_id="manual", data_schema=vol.Schema(
                {
                    vol.Required(CONF_MAC): str,
                    vol.Required("name"): str
                }
            ), errors={})

    async def toggle_light(self):
        if not self._instance:
            self._instance = IDEALLEDInstance(self.mac, 10, None, self.hass)
        try:
            await self._instance.update()
            self.firmware_version = await self._instance._read_descr()
            self._instance._firmware_version = self.firmware_version
            # Pick up the advert if it arrived after the instance was made,
            # then choose the command type now the firmware is known too
            self._instance._read_advert()
            self._instance._detect_model()
            LOGGER.info("%s: %s", self._instance.name, self._instance.advert_comparison)
            await self._instance.turn_on()
            await asyncio.sleep(1)
            await self._instance.turn_off()
            await asyncio.sleep(1)
            await self._instance.turn_on()
            await asyncio.sleep(1)
            await self._instance.turn_off()
        except Exception as error:  # noqa: BLE001  the light can fail in many ways
            # Return the error rather than raise it, so async_step_validate can
            # show the retry form and the user can move the light closer.
            LOGGER.warning("%s: validation failed: %s", self.mac, error)
            return error
        finally:
            # A dropped link can make the disconnect itself fail; that must not
            # escape either, or the retry form is skipped again.
            try:
                await self._instance.stop()
            except Exception as error:  # noqa: BLE001
                LOGGER.debug("%s: disconnect after validation failed: %s", self.mac, error)

    @staticmethod
    @callback
    def async_get_options_flow(entry: config_entries.ConfigEntry):
        return OptionsFlowHandler(entry)

class OptionsFlowHandler(config_entries.OptionsFlow):

    def __init__(self, config_entry):
        """Initialize options flow."""
        self._config_entry = config_entry
        LOGGER.debug(f"OptionsFlowHandler config entry: {self._config_entry}")

    async def async_step_init(self, _user_input=None):
        """Manage the options."""
        return await self.async_step_user()
    
    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        errors = {}
        LOGGER.debug(f"OptionsFlowHandler: {self._config_entry.options}")
        options = self._config_entry.options or {CONF_DELAY: 60}
        if user_input is not None:
            return self.async_create_entry(title="", data={
                CONF_DELAY: user_input[CONF_DELAY],
                CONF_SETTLE: user_input[CONF_SETTLE],
                CONF_GAMMA: user_input[CONF_GAMMA],
                CONF_COMMAND_SET: user_input.get(CONF_COMMAND_SET, COMMAND_SET_AUTO),
                CONF_PAINT_LED_COUNT: user_input.get(CONF_PAINT_LED_COUNT, 0),
                CONF_DETECT_POWER: user_input.get(CONF_DETECT_POWER, DEFAULT_DETECT_POWER),
            })

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_DELAY, default=options.get(CONF_DELAY, 60)): int,
                    vol.Optional(CONF_SETTLE, default=options.get(CONF_SETTLE, DEFAULT_SETTLE)): vol.All(
                        vol.Coerce(float), vol.Range(min=0, max=10)
                    ),
                    vol.Optional(CONF_GAMMA, default=options.get(CONF_GAMMA, DEFAULT_GAMMA)): vol.All(
                        vol.Coerce(float), vol.Range(min=1, max=3)
                    ),
                    # Testing only (#62): force TYPE1 or TYPE2 instead of
                    # detecting it from the firmware string
                    vol.Optional(
                        CONF_COMMAND_SET,
                        default=options.get(CONF_COMMAND_SET, COMMAND_SET_AUTO),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=COMMAND_SET_CHOICES,
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key=CONF_COMMAND_SET,
                        )
                    ),
                    # Pixel painting: LEDs on a TYPE2 strip, 0 = from the
                    # light's advert (or 100 when it has none)
                    vol.Optional(
                        CONF_PAINT_LED_COUNT, default=options.get(CONF_PAINT_LED_COUNT, 0)
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=400)),
                    vol.Optional(
                        CONF_DETECT_POWER,
                        default=options.get(CONF_DETECT_POWER, DEFAULT_DETECT_POWER),
                    ): bool,
                }
            ), errors=errors
        )
