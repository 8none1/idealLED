import asyncio

# from datetime import datetime
from homeassistant.components import bluetooth
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.components.light import ColorMode
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTCharacteristic, BleakGATTServiceCollection
from bleak.exc import BleakDBusError
from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS as BLEAK_EXCEPTIONS
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakError,
    BleakNotFoundError,
    ble_device_has_changed,
    establish_connection,
)
from typing import Any, TypeVar, cast, Tuple
from collections.abc import Callable
import traceback
import logging
import colorsys
from homeassistant.helpers import device_registry as dr
from .const import (
    COMMAND_BYTES,
    COMMAND_LOOKUP,
    FIRMWARE_OVERRIDE,
    NAME_PREFIXES,
    DOMAIN,
    ADVERT_COMPANY_ID,
    ADVERT_DATA_PREFIX,
    ADVERT_DEVICE_TYPE_INDEX,
    ADVERT_TYPE_LOOKUP,
    UNKNOWN_FIRMWARE,
    FIRMWARE_READ_ATTEMPTS,
    COMMAND_SET_AUTO,
)

LOGGER = logging.getLogger(__name__)

# EFFECT_01 = "Effect 01"
# EFFECT_02 = "Effect 02"
# EFFECT_03 = "Effect 03"
# EFFECT_04 = "Effect 04"
# EFFECT_05 = "Effect 05"
# EFFECT_06 = "Effect 06"
# EFFECT_07 = "Effect 07"
# EFFECT_08 = "Effect 08"
# EFFECT_09 = "Effect 09"
# EFFECT_10 = "Effect 10"

# EFFECT_MAP = {
#     EFFECT_01: 1,
#     EFFECT_02: 2,
#     EFFECT_03: 3,
#     EFFECT_04: 4,
#     EFFECT_05: 5,
#     EFFECT_06: 6,
#     EFFECT_07: 7,
#     EFFECT_08: 8,
#     EFFECT_09: 9,
#     EFFECT_10: 10,
# }

EFFECT_MAP = {}
for i in range(1, 11):
    EFFECT_MAP[f"Effect {i:02d}"] = i

EFFECT_LIST = sorted(EFFECT_MAP)

# TYPE2_APP only (#62, testing): the app's "styles" for a static colour.  The
# app sends these as SGLS with byte 5 = style index (0 = plain colour,
# 1 = the two-colour style seen in the capture).  The second colour is fixed to
# white for now because HA has no way to pick a second colour.
STYLE_MAP = {f"Style {i:02d}": i - 1 for i in range(1, 11)}
STYLE_SECOND_COLOUR = (255, 255, 255)

# The app's 7-colour effect palette (decrypted from the #62 capture, written at
# 50% brightness as 0x7f).  Used instead of our HSV rainbow in TYPE2_APP so the
# only difference from the app is the data HA can't know.
APP_EFFECT_PALETTE = [
    (255, 0, 0), (255, 162, 0), (255, 255, 0), (0, 255, 0),
    (0, 0, 255), (255, 0, 255), (255, 255, 255),
]
# Colour list frames, from the app (MutilColorAgreement.getSendData): each frame
# is [data bytes + 1][frame index][data], zero padded.  96 data bytes per frame
# when the MTU is 100 or more, otherwise 18 (20 byte frames).
APP_FRAME_DATA_LARGE = 96
APP_FRAME_DATA_SMALL = 18
# How long to wait for an ack notification (MULTOK etc.) before carrying on.
APP_ACK_TIMEOUT = 1.5
EFFECT_ID_NAME = {v: k for k, v in EFFECT_MAP.items()}

NAME_ARRAY = list(NAME_PREFIXES)
WRITE_CMD_CHARACTERISTIC_UUIDS = ["d44bc439-abfd-45a2-b575-925416129600"]
WRITE_COL_CHARACTERISTIC_UUIDS = ["d44bc439-abfd-45a2-b575-92541612960a"]
NOTIFY_CHARACTERISTIC_UUIDS    = ["d44bc439-abfd-45a2-b575-925416129601"]
DESCRIPTOR_UUIDS               = ["00002901-0000-1000-8000-00805f9b34fb"]

SECRET_ENCRYPTION_KEY = bytes(
    [
        0x34,
        0x52,
        0x2A,
        0x5B,
        0x7A,
        0x6E,
        0x49,
        0x2C,
        0x08,
        0x09,
        0x0A,
        0x9D,
        0x8D,
        0x2A,
        0x23,
        0xF8,
    ]
)


DEFAULT_ATTEMPTS = 3
BLEAK_BACKOFF_TIME = 0.25
RETRY_BACKOFF_EXCEPTIONS = BleakDBusError

WrapFuncType = TypeVar("WrapFuncType", bound=Callable[..., Any])


def bytearray_to_hex_format(byte_array):
    hex_strings = ["0x{:02x}".format(byte) for byte in byte_array]
    return hex_strings


def parse_advert(manufacturer_data: dict) -> dict:
    """Describe the advert manufacturer data (issue #48).

    Report only: nothing uses the result to choose the command type yet.
    `manufacturer_data` is bleak/HA style: {company_id: bytes after the id}.
    """
    info = {
        "raw": {
            f"0x{cid:04x}": bytes(data).hex(" ") for cid, data in manufacturer_data.items()
        },
        "matched": False,
        "device_type": None,
    }
    data = manufacturer_data.get(ADVERT_COMPANY_ID)
    if data is None:
        return info
    data = bytes(data)
    if data.startswith(ADVERT_DATA_PREFIX) and len(data) > ADVERT_DEVICE_TYPE_INDEX:
        info["matched"] = True
        info["device_type"] = data[ADVERT_DEVICE_TYPE_INDEX]
    return info


def _aes_ecb_encrypt(key: bytes, data) -> bytes:
    """AES-128 ECB encrypt. Input must be a multiple of the 16 byte block size."""
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(bytes(data)) + encryptor.finalize()


def _aes_ecb_decrypt(key: bytes, data) -> bytes:
    """AES-128 ECB decrypt. Input must be a multiple of the 16 byte block size."""
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    return decryptor.update(bytes(data)) + decryptor.finalize()


def retry_bluetooth_connection_error(func: WrapFuncType) -> WrapFuncType:
    async def _async_wrap_retry_bluetooth_connection_error(
        self: "IDEALLEDInstance", *args: Any, **kwargs: Any
    ) -> Any:
        attempts = DEFAULT_ATTEMPTS
        max_attempts = attempts - 1

        for attempt in range(attempts):
            try:
                return await func(self, *args, **kwargs)
            except BleakNotFoundError:
                # The lock cannot be found so there is no
                # point in retrying.
                raise
            except RETRY_BACKOFF_EXCEPTIONS as err:
                if attempt >= max_attempts:
                    LOGGER.debug(
                        "%s: %s error calling %s, reach max attempts (%s/%s)",
                        self.name,
                        type(err),
                        func,
                        attempt,
                        max_attempts,
                        exc_info=True,
                    )
                    raise
                LOGGER.debug(
                    "%s: %s error calling %s, backing off %ss, retrying (%s/%s)...",
                    self.name,
                    type(err),
                    func,
                    BLEAK_BACKOFF_TIME,
                    attempt,
                    max_attempts,
                    exc_info=True,
                )
                await asyncio.sleep(BLEAK_BACKOFF_TIME)
            except BLEAK_EXCEPTIONS as err:
                if attempt >= max_attempts:
                    LOGGER.debug(
                        "%s: %s error calling %s, reach max attempts (%s/%s): %s",
                        self.name,
                        type(err),
                        func,
                        attempt,
                        max_attempts,
                        err,
                        exc_info=True,
                    )
                    raise
                LOGGER.debug(
                    "%s: %s error calling %s, retrying  (%s/%s)...: %s",
                    self.name,
                    type(err),
                    func,
                    attempt,
                    max_attempts,
                    err,
                    exc_info=True,
                )

    return cast(WrapFuncType, _async_wrap_retry_bluetooth_connection_error)


class IDEALLEDInstance:
    def __init__(self, address, delay: int, fw_version: str, hass, settle: float = 3, gamma: float = 1.0, entry_id: str | None = None, command_set: str = COMMAND_SET_AUTO) -> None:
        # Config entry that owns the device; None for the config flow's instance
        self._entry_id = entry_id
        self.loop = asyncio.get_running_loop()
        self._mac = address
        self._delay = delay
        self._settle = settle
        self._gamma = gamma
        self._hass = hass
        self._device: BLEDevice | None = None
        self._device = bluetooth.async_ble_device_from_address(self._hass, address)
        # Don't fail if device isn't found at startup - Bluetooth may not be ready yet.
        # We'll try to get the device again when a connection is needed.
        if not self._device:
            LOGGER.warning(
                "Bluetooth device %s not found at startup, will retry on first command",
                address
            )
        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._client: BleakClientWithServiceCache | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._cached_services: BleakGATTServiceCollection | None = None
        self._expected_disconnect = False
        self._is_on = None
        # self._rgb_color = (255,0,0)
        self._hs_color = (0, 0)
        self._brightness = 255
        self._effect = None
        self._effect_speed = 50
        # TYPE2_APP (#62): acks we are waiting for, by name (b"MULTOK", ...)
        self._ack_events: dict[bytes, asyncio.Event] = {}
        self._color_mode = ColorMode.HS
        self._write_uuid = None
        self._write_colour_uuid = None
        self._read_uuid = None
        self._turn_on_cmd = None
        self._turn_off_cmd = None
        self._command_type = "TYPE2"
        # Command set forced in the options form (#62), or None for "auto".
        # _auto_command_type is what detection picked, kept for logs,
        # diagnostics and the advert check.
        self._forced_command_type = command_set if command_set in COMMAND_BYTES else None
        self._auto_command_type = self._command_type
        self._firmware_version = fw_version
        self._model = self._detect_model()
        self._on_update_callbacks = []
        # Advert info is report-only (issue #48), see refresh_advert()
        self._advert: dict | None = None
        self.refresh_advert()

        LOGGER.debug(
            f"Model information for device {self.name} : ModelNo {self._model}. MAC: {self._mac}. Delay: {self._delay}"
        )

    def _detect_model(self):
        """Pick the command type from the firmware string, then apply the
        command set forced in the options form, if any (#62)."""
        model = self._detect_model_from_firmware()
        self._auto_command_type = self._command_type
        if self._forced_command_type is not None:
            self._command_type = self._forced_command_type
            LOGGER.warning(
                "%s: command set forced to %s in the options (detection picked %s)",
                self.name, self._command_type, self._auto_command_type,
            )
        return model

    @property
    def command_type_description(self) -> str:
        """The command type in use, saying so if it was forced."""
        if self._forced_command_type is None:
            return self._command_type
        return (
            f"{self._command_type} (forced in options, "
            f"detection picked {self._auto_command_type})"
        )

    def _detect_model_from_firmware(self):
        LOGGER.debug("Trying to detect model")
        LOGGER.debug(f"FW version: {self._firmware_version}")
        if self._firmware_version is None:
            return None
        if isinstance(self._firmware_version, bytearray):
            self._firmware_version = self._firmware_version.decode('utf-8').strip('\x00')
        # Some newer batches report the same short model string as older devices
        # but use a different protocol.  Check the full firmware string against
        # the override table before falling back to the model->type lookup.
        override = next(
            (t for fw, t in FIRMWARE_OVERRIDE.items() if self._firmware_version.startswith(fw)),
            None,
        )
        if override is not None:
            self._command_type = override
            LOGGER.debug(
                f"Firmware {self._firmware_version} matched override -> {override}"
            )
            return self._firmware_version
        model = self._firmware_version
        first_r_index = model.find('R')
        second_r_index = model.find('R', first_r_index + 1)
        model = model[second_r_index:] if second_r_index != -1 else None
        LOGGER.debug(f"Model: {model}")
        if model is None:
            LOGGER.error(f"Could not detect model from firmware version: {self._firmware_version}.  Defaulting to a TYPE2 device")
            self._command_type = "TYPE2"
            return "R012-01"
        else:
            LOGGER.debug(f"{COMMAND_LOOKUP.items()}")
            self._command_type = next((k for k, v in COMMAND_LOOKUP.items() if model in v), "TYPE2")
            LOGGER.debug(f"Command type: {self._command_type}")
            return model

    async def _read_descr(self):
        """Read the firmware version descriptor of the device.

        Handle 7 is known to hold the firmware string on older controllers, so
        try that first to keep their behaviour unchanged.  Handles are assigned
        by the device firmware though, so for others (e.g. IDL-xxxxxx and
        ISP-xxxxxx, issue #42) fall back to looking for a Characteristic User
        Description (0x2901) descriptor on the characteristics we use.  If
        nothing can be read, return an unknown version so setup can complete
        (the model then defaults to TYPE2).

        A weak link (e.g. through a Bluetooth proxy) can drop in the middle of
        the read, so reconnect and try again a few times before giving up
        (from shruxx's fork, issue #51).
        """
        for attempt in range(1, FIRMWARE_READ_ATTEMPTS + 1):
            await self._ensure_connected()
            descr = await self._read_descr_once(self._client)
            if descr is not None:
                return descr
            if self._client and self._client.is_connected:
                # Still connected, so the descriptor really isn't there
                break
            LOGGER.debug(
                "%s: connection dropped while reading firmware (attempt %s of %s)",
                self.name, attempt, FIRMWARE_READ_ATTEMPTS,
            )

        LOGGER.warning(
            f"Could not read firmware version from {self.name}. "
            "Defaulting to unknown firmware"
        )
        return bytearray(b"unknown")

    async def _read_descr_once(self, client) -> bytearray | None:
        """One attempt at reading the firmware string.  None if not found."""
        try:
            descr = await client.read_gatt_descriptor(7)
            LOGGER.debug(f"Descriptor (handle 7): {descr}")
            return descr
        except Exception as ex:
            LOGGER.debug(f"{self.name}: no descriptor at handle 7: {ex}")

        chars = (self._read_uuid, self._write_uuid, self._write_colour_uuid)
        for char in chars:
            for desc in getattr(char, "descriptors", None) or []:
                if desc.uuid.lower() not in DESCRIPTOR_UUIDS:
                    continue
                try:
                    descr = await client.read_gatt_descriptor(desc.handle)
                except Exception as ex:
                    LOGGER.debug(f"{self.name}: could not read descriptor {desc.handle}: {ex}")
                    continue
                if descr:
                    LOGGER.debug(f"Descriptor (handle {desc.handle}, {desc.uuid}): {descr}")
                    return descr
        return None

    def _firmware_unknown(self) -> bool:
        """True when setup stored no usable firmware string.

        None is left out on purpose: that is the config flow's own instance,
        which reads the firmware itself straight after connecting.
        """
        return self._firmware_version in UNKNOWN_FIRMWARE

    def firmware_callback(self, firmware: str, model: str | None) -> None:
        """Called after a late firmware read.  __init__.py replaces this to
        keep the firmware in the config entry."""
        return

    async def _refresh_firmware(self, client) -> None:
        """The firmware was not readable at setup, so read it now and switch
        to the command type it maps to."""
        descr = await self._read_descr_once(client)
        if not descr:
            return
        firmware = bytes(descr).decode("utf-8", errors="ignore").strip("\x00").strip()
        if not firmware or firmware in UNKNOWN_FIRMWARE:
            return
        old_type = self._command_type
        self._firmware_version = firmware
        self._model = self._detect_model()
        LOGGER.info(
            "%s: firmware %s read after setup, command type %s (was %s)",
            self.name, firmware, self.command_type_description, old_type,
        )
        registry = dr.async_get(self._hass)
        device = self._registry_device(registry)
        if device is not None:
            registry.async_update_device(device.id, sw_version=firmware, model=self._model)
        self.firmware_callback(firmware, self._model)

    async def _write(self, data: bytearray):
        """Send command to device and read response."""
        await self._ensure_connected()
        ciphered_data = _aes_ecb_encrypt(SECRET_ENCRYPTION_KEY, data)
        await self._write_while_connected(ciphered_data)

    async def _write_colour_data(self, data: bytearray):
        """Send command to device and read response."""
        await self._ensure_connected()
        await self._write_colour_while_connected(data)

    async def _write_while_connected(self, data: bytearray):
        LOGGER.debug(f"Writing data to {self.name}: {data}")
        await self._client.write_gatt_char(self._write_uuid, data, False)

    async def _write_colour_while_connected(self, data: bytearray):
        LOGGER.debug(f"Writing colour data to {self.name}: {data}")
        await self._client.write_gatt_char(self._write_colour_uuid, data, False)

    def _notification_handler(
        self, _sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        # This doesn't work.  I can't get the controller to send notifications.
        # Updated:  Looks like newer controllers do send notifications.
        """Handle BLE notifications from the device.  Update internal state to reflect the device state."""
        clear_data = _aes_ecb_decrypt(SECRET_ENCRYPTION_KEY, data)
        LOGGER.debug(
            f"BLE Notification raw: {self.name}: {bytearray_to_hex_format(data)}"
        )
        LOGGER.debug(
            f"BLE Notification decrypted: {self.name}: {bytearray_to_hex_format(clear_data)}"
        )
        # TYPE2_APP (#62): wake anything waiting for this ack.  Acks are a length
        # byte then ASCII (06 'MULTOK'), sometimes followed by older bytes.
        for name, event in self._ack_events.items():
            if name in clear_data:
                LOGGER.debug("%s: ack %s", self.name, name.decode())
                event.set()
        # self.local_callback()

    def _expect_ack(self, name: bytes) -> asyncio.Event:
        """Start listening for an ack.  Call before the write that causes it."""
        event = asyncio.Event()
        self._ack_events[name] = event
        return event

    async def _wait_ack(self, name: bytes, event: asyncio.Event) -> bool:
        """Wait for an ack from _expect_ack.  Logs and returns False on timeout."""
        try:
            await asyncio.wait_for(event.wait(), APP_ACK_TIMEOUT)
            return True
        except asyncio.TimeoutError:
            LOGGER.debug("%s: no %s ack within %ss, carrying on", self.name, name.decode(), APP_ACK_TIMEOUT)
            return False
        finally:
            self._ack_events.pop(name, None)

    @property
    def mac(self):
        return self._mac

    # @property
    # def reset(self):
    #     return self._reset

    @property
    def name(self):
        if self._device:
            return self._device.name
        return f"IDL-{self._mac[-8:].replace(':', '')}"

    @property
    def firmware_version(self):
        return self._firmware_version

    @property
    def advert(self) -> dict | None:
        return self._advert

    @property
    def advert_device_type(self) -> str | None:
        """Human readable advert device type, e.g. 'Advert type 0x0d'."""
        if self._advert and self._advert["device_type"] is not None:
            return f"Advert type 0x{self._advert['device_type']:02x}"
        return None

    @property
    def advert_suggested_command_type(self) -> str | None:
        """Command type the candidate advert mapping would pick, if any.

        Shadow mode only (ADVERT_TYPE_LOOKUP in const.py): nothing acts on this.
        """
        if self._advert and self._advert["device_type"] is not None:
            return ADVERT_TYPE_LOOKUP.get(self._advert["device_type"])
        return None

    @property
    def advert_comparison(self) -> str:
        """One line comparing the advert based suggestion with the type in use."""
        if self.advert_device_type is None:
            return "Advert check: no advert device type seen yet"
        suggested = self.advert_suggested_command_type
        if self._firmware_version is None:
            # e.g. during the config flow, before the firmware string is read.
            # _command_type is only the default here, so don't compare yet.
            return (
                f"Advert check: {self.advert_device_type} suggests {suggested}, "
                "firmware string not read yet"
            )
        if suggested is None:
            return (
                f"Advert check: no candidate mapping for {self.advert_device_type} yet, "
                f"firmware lookup chose {self._auto_command_type}"
            )
        verdict = "AGREE" if suggested == self._auto_command_type else "DISAGREE"
        return (
            f"Advert check: {self.advert_device_type} suggests {suggested}, "
            f"firmware lookup chose {self._auto_command_type}: {verdict} (report only)"
        )

    def refresh_advert(self) -> None:
        """Read the last advert HA saw for this device and note its device type.

        Report only for now (issue #48): the type is logged, shown as the
        hardware version on the device page and included in diagnostics, so
        we can collect data from more devices.  It does NOT change TYPE1/TYPE2.
        """
        try:
            service_info = bluetooth.async_last_service_info(
                self._hass, self._mac, connectable=False
            )
        except Exception as error:  # never let reporting break setup
            LOGGER.debug("%s: Could not read advert: %s", self.name, error)
            return
        if service_info is None or not service_info.manufacturer_data:
            return
        previous = self.advert_device_type
        self._advert = parse_advert(service_info.manufacturer_data)
        current = self.advert_device_type
        if current is None or current == previous:
            return
        LOGGER.info(
            "%s: %s (manufacturer data %s), firmware %s, using %s",
            self.name,
            current,
            self._advert["raw"],
            self._firmware_version,
            self.command_type_description,
        )
        # Shadow mode: say what an advert based choice would have been, without
        # acting on the answer
        LOGGER.info("%s: %s", self.name, self.advert_comparison)
        # Entities may already be registered, so update the device page directly
        registry = dr.async_get(self._hass)
        device = self._registry_device(registry)
        if device is not None and device.hw_version != current:
            registry.async_update_device(device.id, hw_version=current)

    def _registry_device(self, registry):
        """This light's device registry entry, or None.

        `async_get_device` is deprecated (stops working in HA 2027.8), but its
        replacement `async_get_device_by_identifier` only exists in newer HA
        releases, and hacs.json still allows 2023.11.  Use whichever is there.
        """
        if self._entry_id is None:
            # Config flow: no device has been registered yet
            return None
        identifier = (DOMAIN, self._mac)
        by_identifier = getattr(registry, "async_get_device_by_identifier", None)
        if by_identifier is not None:
            return by_identifier(identifier, self._entry_id)
        return registry.async_get_device(identifiers={identifier})
    
    @property
    def rssi(self):
        if self._device:
            return self._device.rssi
        return None

    @property
    def is_on(self):
        return self._is_on

    @property
    def brightness(self):
        return self._brightness

    # @property
    # def brightness_pct(self):
    #     return int(self._brightness / 255 * 100)

    @property
    def hs_color(self):
        return self._hs_color

    def _is_app_style(self) -> bool:
        """TYPE2_APP: TYPE2 commands, filled in the way the app does (#62)."""
        return self._command_type == "TYPE2_APP"

    @property
    def effect_list(self) -> list[str]:
        if self._is_app_style():
            return EFFECT_LIST + sorted(STYLE_MAP)
        return EFFECT_LIST

    @property
    def effect(self):
        return self._effect

    @property
    def color_mode(self):
        return self._color_mode

    async def set_brightness(self, brightness: int):
        LOGGER.debug("Brightness only requested: " + str(brightness))
        LOGGER.debug("Current brightness: " + str(self._brightness))
        # Always send, even when the brightness matches HA's cached value, so a
        # brightness-only turn_on repaints a light changed outside HA (#57).
        brightness = max(0, min(255, brightness))
        self._brightness = brightness
        if self._command_type == "TYPE1":
            # TYPE1 brightness is its own LIGHT command, for colours and
            # effects alike, so there's no need to resend COLO or EFF.
            await self._write_light_type1(brightness)
        elif self._effect is not None:
            await self.set_effect(self._effect, brightness)
        else:
            await self.set_rgb_color(self._hs_color, brightness)

    @retry_bluetooth_connection_error
    async def set_rgb_color(
        self, hs_col: Tuple[int, int], brightness: int | None = None
    ):
        LOGGER.debug(f"X Current brightness: {self._brightness}")
        if None in hs_col and self._hs_color is not None:
            hs_col = self._hs_color
        else:
            self._hs_color = hs_col

        LOGGER.debug("HS colour requested: %s", hs_col)
        rgb_color = colorsys.hsv_to_rgb(hs_col[0] / 360, hs_col[1] / 100, 1)
        # Optional gamma correction on the hue/saturation colour (before brightness
        # scaling) so mixed colours such as purple look right on strips that otherwise
        # wash out towards blue. gamma 1.0 leaves the values untouched.
        rgb_color = [round(255 * (x ** self._gamma)) for x in rgb_color]
        LOGGER.debug("Calculated RGB colour (gamma %s): %s", self._gamma, rgb_color)
        self._effect = None
        self._color_mode = ColorMode.HS
        if brightness is None:
            LOGGER.debug(
                "Brightness not specified, using current value: %s", self._brightness
            )
            if self._brightness is None:
                self._brightness = 255
            else:
                brightness = self._brightness
        else:
            self._brightness = brightness
        brightness_percent = int(brightness * 100 / 255)

        if self._command_type == "TYPE1":
            # TYPE1 (issue #51): the app sends COLO at the full 0-255 value and sets
            # brightness separately with "06 LIGHT v", so do the same.  Scaling the
            # RGB and shifting it >> 3 left only a handful of dim levels.
            red, green, blue = rgb_color
            LOGGER.debug("TYPE1 RGB colour %s, LIGHT %s%%", (red, green, blue), self._light_pct(brightness))
            rgb_packet = bytearray(COMMAND_BYTES["TYPE1"]["rgb_bytes"])
            rgb_packet[COMMAND_BYTES["TYPE1"]["red_offset"]]   = red
            rgb_packet[COMMAND_BYTES["TYPE1"]["green_offset"]] = green
            rgb_packet[COMMAND_BYTES["TYPE1"]["blue_offset"]]  = blue
            await self._write(rgb_packet)
            await self._write_light_type1(brightness)
            return

        # Now adjust the RBG values to match the brightness
        red = int(rgb_color[0] * brightness / 255)
        green = int(rgb_color[1] * brightness / 255)
        blue = int(rgb_color[2] * brightness / 255)
        LOGGER.debug("RGB colour adjusted for brightness: %s", (red, green, blue))
        if self._is_app_style():
            await self._write_sgls_app_style(0, (red, green, blue), (red, green, blue), brightness_percent)
            return
        red   = int(red   >> 3) # You CAN send 8 bit colours to this thing, but you probably shouldn't for power reasons.  Thanks to the good folks at Hacker News for that insight.
        green = int(green >> 3)
        blue  = int(blue  >> 3)

        rgb_packet = COMMAND_BYTES[self._command_type]["rgb_bytes"]
        rgb_packet[COMMAND_BYTES[self._command_type]["red_offset"]]   = red
        rgb_packet[COMMAND_BYTES[self._command_type]["green_offset"]] = green
        rgb_packet[COMMAND_BYTES[self._command_type]["blue_offset"]]  = blue

        # Background colours for type 2 - do we need them?
        # rgb_packet[12] = red
        # rgb_packet[13] = green
        # rgb_packet[14] = blue
        await self._write(rgb_packet)

    async def _write_sgls_app_style(self, style: int, colour1, colour2, brightness_percent: int):
        """SGLS as the app sends it (#62 capture), TYPE2_APP only.

        App packets: 0F 53 47 4C 53 00 01 64 21 00 07 55 00 07 55 22 (plain)
                     0F 53 47 4C 53 01 01 64 12 32 35 35 00 00 35 15 (style 2)
        Layout from the app (smartlights BleProtocol.sendSingleColor):
          [5] style 0-9, [6] direction (0 = the app's default, 1 = reversed;
          the capture had 1 because the reverse button was on), [7] always
          100, [8] speed 0-100, [9-11] colour 1 and [12-14] colour 2 as full
          8-bit RGB already scaled by brightness (no >>3), [15] brightness %
          5-100.  For a plain colour the app repeats colour 1 in [12-14]; our
          TYPE2 packet left 1F 00 00 (dim red) there.
        """
        brightness_percent = max(5, min(100, brightness_percent))
        packet = COMMAND_BYTES[self._command_type]["rgb_bytes"]
        packet[5] = style
        packet[6] = 0x00
        packet[7] = 0x64
        packet[8] = self._effect_speed
        packet[9:12] = bytes(max(0, min(255, int(c))) for c in colour1)
        packet[12:15] = bytes(max(0, min(255, int(c))) for c in colour2)
        packet[15] = brightness_percent
        LOGGER.debug(
            "TYPE2_APP SGLS: style %s, colour1 %s, colour2 %s, speed %s, brightness %s%%: %s",
            style, tuple(colour1), tuple(colour2), self._effect_speed,
            brightness_percent, bytearray_to_hex_format(packet),
        )
        await self._write(packet)

    async def _set_style(self, effect: str, brightness: int):
        """TYPE2_APP only: a static colour style (#62), see STYLE_MAP."""
        style = STYLE_MAP[effect]
        self._effect = effect
        self._color_mode = ColorMode.HS
        brightness_percent = int(brightness * 100 / 255)
        h, s = self._hs_color if None not in self._hs_color else (0, 0)
        rgb = colorsys.hsv_to_rgb(h / 360, s / 100, 1)
        colour1 = [round(255 * (x ** self._gamma)) * brightness / 255 for x in rgb]
        colour2 = [c * brightness / 255 for c in STYLE_SECOND_COLOUR]
        await self._write_sgls_app_style(style, colour1, colour2, brightness_percent)

    @retry_bluetooth_connection_error
    # effect, reverse=0, speed=50, saturation=50, colour_data=COLOUR_DATA
    async def set_effect(self, effect: str, brightness: int | None = NotImplemented):
        if brightness is NotImplemented or brightness is None:
            brightness = self._brightness if self._brightness is not None else 255
        if self._is_app_style() and effect in STYLE_MAP:
            await self._set_style(effect, brightness)
            return
        if effect not in EFFECT_LIST:
            LOGGER.error("Effect %s not supported", effect)
            return
        self._effect = effect
        self._color_mode = ColorMode.BRIGHTNESS
        effect_id = EFFECT_MAP.get(effect)
        if effect_id > 11: effect_id = 11  # was "effect = 11", which never capped the id
        if brightness is None or brightness is NotImplemented:
            brightness = self._brightness
        brightness_pct = int(brightness /255 * 100)
        if self._is_app_style():
            await self._set_effect_app_style(effect_id - 1, brightness_pct)
            return
        # packet = bytearray.fromhex("0A 4D 55 4C 54 08 00 64 50 07 32 00 00 00 00 00")
        # packet = bytearray.fromhex("06 4C 49 47 48 54 0C 00 00 00 00 00 00 00 00 00")
        packet = COMMAND_BYTES[self._command_type]["effects_bytes"]
        if self._command_type == "TYPE1":
            # LIGHT at the HA brightness (was a fixed 12%), the EFF packets, then
            # SPEED so the speed slider value is applied to the new effect.
            await self._write_light_type1(brightness)
            await self.write_colour_data_type1(effect_id)
            await self._write_speed_type1(self._effect_speed)

        elif self._command_type == "TYPE2":
            packet[COMMAND_BYTES[self._command_type]["effect_offset"]]  = effect_id
            packet[6]  = 0 # reverse
            packet[8]  = self._effect_speed # speed (1-100)
            packet[10] = brightness_pct # 2024-11-16 Was: 100 # This was here before: brightness_pct # 50 # saturation (brightness?)
            await self._write(packet)
            await self.write_colour_data_type2()
        
    @staticmethod
    def _light_pct(brightness: int) -> int:
        """HA brightness (0-255) -> the 1-100 value LIGHT takes."""
        return max(1, min(100, round(brightness * 100 / 255)))

    @retry_bluetooth_connection_error
    async def _write_light_type1(self, brightness: int):
        """TYPE1 brightness: 06 LIGHT v, v = 1-100."""
        packet = bytearray(COMMAND_BYTES["TYPE1"]["light_bytes"])
        packet[COMMAND_BYTES["TYPE1"]["light_offset"]] = self._light_pct(brightness)
        await self._write(packet)

    @retry_bluetooth_connection_error
    async def _write_speed_type1(self, speed: int):
        """TYPE1 effect speed: 06 SPEED v (v = 0-100), then LIGHT v 50 ms later.

        That pair is what the ideal LED+ app sends when its speed slider moves.
        """
        packet = bytearray(COMMAND_BYTES["TYPE1"]["speed_bytes"])
        packet[COMMAND_BYTES["TYPE1"]["speed_offset"]] = max(0, min(100, speed))
        await self._write(packet)
        await asyncio.sleep(0.05)
        await self._write_light_type1(self._brightness)

    @retry_bluetooth_connection_error
    async def write_colour_data_type1(self, effect_id: int):
        packet1 = bytearray.fromhex("0E 45 46 46 01 07 03 FF 00 00 FF 80 00 FF FF 00")
        packet2 = bytearray.fromhex("0E 45 46 46 01 07 13 00 FF 00 00 FF FF 00 00 FF")
        packet3 = bytearray.fromhex("0E 45 46 46 01 07 21 80 00 FF 00 00 00 00 00 00")
        packet1[4] = effect_id
        packet2[4] = effect_id
        packet3[4] = effect_id
        await self._write(packet1)
        await self._write(packet2)
        await self._write(packet3)
    
    @retry_bluetooth_connection_error
    async def write_colour_data_type2(self):
        # This is sent after switching to an effect to tell the device what sort of pattern to show.
        # In the app you can edit this yourself, but HA doesn't have the UI for such a thing
        # so for now I'm just going to hardcode it to a rainbow pattern.  You could change this to
        # whatever you want, but for an effect the maximum length is 7 colours.
        brightness_pct = (self._brightness / 255) * 100
        colour_list = []
        colour_divisions = int(360 / 7)
        for i in range(7):
            h = i * colour_divisions
            r, g, b = colorsys.hsv_to_rgb(h / 360, 1, brightness_pct / 100.0)
            r = int(r * 255)
            g = int(g * 255)
            b = int(b * 255)
            colour_list.append((r, g, b))
        #print(f"Colour list: {colour_list}")
        length = len(colour_list)
        colour_data = []
        colour_data.append(length*3) # 3 bytes per colour
        colour_data.append(0) # Don't know what this is, perhaps just a separator
        for colour in colour_list:
            colour_data.append(colour[0])
            colour_data.append(colour[1])
            colour_data.append(colour[2])
        await self._write_colour_data(colour_data)
    
    async def _set_effect_app_style(self, mult_id: int, brightness_pct: int):
        """MULT and its colour list as the app sends them (#62), TYPE2_APP only.

        Layout from the app (smartlights MutilColorAgreement.sendMutilColor):
          0A 'MULT' [5] effect 0-9, [6] direction (0 = default), [7] 100,
          [8] speed 0-100, [9] number of colours, [10] brightness % 5-100.
        HA's "Effect 01" to "Effect 10" become MULT 0 to 9.  TYPE2 sends 1 to
        10, and 10 is outside anything the app sends, a likely cause of the
        strip freezing on some effects.

        The app then waits for MULTOK before writing the colour list.
        """
        brightness_pct = max(5, min(100, brightness_pct))
        packet = COMMAND_BYTES[self._command_type]["effects_bytes"]
        packet[5] = mult_id
        packet[6] = 0x00
        packet[7] = 0x64
        packet[8] = self._effect_speed
        packet[9] = len(APP_EFFECT_PALETTE)
        packet[10] = brightness_pct
        LOGGER.debug(
            "TYPE2_APP MULT: effect %s, speed %s, brightness %s%%: %s",
            mult_id, self._effect_speed, brightness_pct, bytearray_to_hex_format(packet),
        )
        ack = self._expect_ack(b"MULTOK")
        await self._write(packet)
        await self._wait_ack(b"MULTOK", ack)
        await self.write_colour_data_app_style(brightness_pct)

    async def write_colour_data_app_style(self, brightness_pct: int):
        """The effect colour list as the app writes it (#62), TYPE2_APP only.

        From the app (MutilColorAgreement.getSendData): the colours, scaled by
        brightness, are split into frames of 96 data bytes (MTU >= 100) or 18.
        Each frame is [data bytes + 1][frame index][data], zero padded to 98 or
        20 bytes, written unencrypted.  The device acks MULTREOK for the next
        frame, MULTCPOK when done, or ERROR.  The capture's 7 colours were one
        frame: 16 00 7f 00 00 ... then zeros to 98 bytes (TYPE2 sends 15 00 ...,
        23 bytes, no index).
        """
        data = bytearray()
        for colour in APP_EFFECT_PALETTE:
            data += bytes(int(c * brightness_pct / 100) for c in colour)
        mtu = getattr(self._client, "mtu_size", None) or 23
        chunk = APP_FRAME_DATA_LARGE if mtu >= 100 else APP_FRAME_DATA_SMALL
        frames = [data[i:i + chunk] for i in range(0, len(data), chunk)]
        for index, part in enumerate(frames):
            frame = bytearray([len(part) + 1, index]) + part
            frame += bytes(chunk + 2 - len(frame))
            last = index == len(frames) - 1
            ack_name = b"MULTCPOK" if last else b"MULTREOK"
            ack = self._expect_ack(ack_name)
            LOGGER.debug(
                "TYPE2_APP colour frame %s/%s (MTU %s): %s",
                index + 1, len(frames), mtu, bytearray_to_hex_format(frame),
            )
            await self._write_colour_data(frame)
            await self._wait_ack(ack_name, ack)

    @retry_bluetooth_connection_error
    async def write_colour_data(self, effect_id: int):
        # This is sent after switching to an effect to tell the device what sort of pattern to show.
        # In the app you can edit this yourself, but HA doesn't have the UI for such a thing
        # so for now I'm just going to hardcode it to a rainbow pattern.  You could change this to
        # whatever you want, but for an effect the maximum length is 7 colours.
        # brightness_pct = (self._brightness / 255) * 100
        # colour_list = []
        # colour_divisions = int(360 / 7)
        # for i in range(7):
        #     h = i * colour_divisions
        #     r, g, b = colorsys.hsv_to_rgb(h / 360, 1, brightness_pct / 100.0)
        #     r = int(r * 255)
        #     g = int(g * 255)
        #     b = int(b * 255)
        #     colour_list.append((r, g, b))
        # #print(f"Colour list: {colour_list}")
        # length = len(colour_list)
        # colour_data = []
        # colour_data.append(length*3) # 3 bytes per colour
        # colour_data.append(0) # Don't know what this is, perhaps just a separator
        # for colour in colour_list:
        #     colour_data.append(colour[0])
        #     colour_data.append(colour[1])
        #     colour_data.append(colour[2])
        packet1 = bytearray.fromhex("0E 45 46 46 01 07 03 FF 00 00 FF 80 00 FF FF 00")
        packet2 = bytearray.fromhex("0E 45 46 46 01 07 13 00 FF 00 00 FF FF 00 00 FF")
        packet3 = bytearray.fromhex("0E 45 46 46 01 07 21 80 00 FF 00 00 00 00 00 00")
        packet1[4] = effect_id
        packet2[4] = effect_id
        packet3[4] = effect_id
        await self._write(packet1)
        await self._write(packet2)
        await self._write(packet3)
        # await self._write_colour_data(colour_data)

    @retry_bluetooth_connection_error
    async def turn_on(self):
        # packet = bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00")
        # packet = bytearray.fromhex("06 4C 45 44 4F 4E 00 00 00 00 00 00 00 00 00 00")
        packet = COMMAND_BYTES[self._command_type]["turn_on_bytes"]
        await self._write(packet)
        self._is_on = True

    @retry_bluetooth_connection_error
    async def turn_off(self):
        # packet = bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00")
        # packet = bytearray.fromhex("06 4C 45 44 4F 46 46 00 00 00 00 00 00 00 00 00")
        packet = COMMAND_BYTES[self._command_type]["turn_off_bytes"]
        await self._write(packet)
        self._is_on = False

    @retry_bluetooth_connection_error
    async def update(self):
        LOGGER.debug("%s: Update in ideal led called", self.name)
        try:
            await self._ensure_connected()
            self._is_on = False
        except Exception as error:
            self._is_on = None  # failed to connect, this should mark it as unavailable
            LOGGER.error("Error getting status: %s", error)
            track = traceback.format_exc()
            LOGGER.debug(track)

    async def _ensure_connected(self) -> None:
        """Ensure connection to device is established."""
        LOGGER.debug(f"{self.name}: Ensure connected")
        if self._connect_lock.locked():
            LOGGER.debug(
                "%s: Connection already in progress, waiting for it to complete",
                self.name,
            )
        if self._client and self._client.is_connected:
            self._reset_disconnect_timer()
            return
        async with self._connect_lock:
            # Check again while holding the lock
            if self._client and self._client.is_connected:
                self._reset_disconnect_timer()
                return
            # If device wasn't available at startup, try to get it now
            if not self._device:
                self._device = bluetooth.async_ble_device_from_address(self._hass, self._mac)
                if not self._device:
                    raise Exception(
                        f"Bluetooth device {self._mac} not found. Ensure the device is powered on and in range."
                    )
            LOGGER.debug("%s: Connecting", self.name)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._device,
                self.name,
                self._disconnected,
                cached_services=self._cached_services,
                ble_device_callback=lambda: self._device,
            )
            LOGGER.debug("%s: Connected", self.name)
            resolved = self._resolve_characteristics(client.services)
            if not resolved:
                # Try to handle services failing to load
                resolved = self._resolve_characteristics(await client.get_services())
            self._cached_services = client.services if resolved else None

            self._client = client
            self._reset_disconnect_timer()
            # The device has definitely advertised by now, so pick up its type
            # if it wasn't known at startup
            if self.advert_device_type is None:
                self.refresh_advert()

            # Subscribe to notification is needed for LEDnetWF devices to accept commands
            self._notification_callback = self._notification_handler
            await client.start_notify(self._read_uuid, self._notification_callback)
            LOGGER.debug("%s: Subscribed to notifications", self.name)
            # About 1.5-2 s after a new connection the controller re-applies its own last state, which
            # undoes a command written straight after connecting (an off came back on). Write after that.
            if self._settle:
                await asyncio.sleep(self._settle)
            if self._firmware_unknown():
                await self._refresh_firmware(client)

    def _resolve_characteristics(self, services: BleakGATTServiceCollection) -> bool:
        """Resolve characteristics."""
        for characteristic in NOTIFY_CHARACTERISTIC_UUIDS:
            if char := services.get_characteristic(characteristic):
                self._read_uuid = char
                LOGGER.debug("%s: Read UUID: %s", self.name, self._read_uuid)
                break
        for characteristic in WRITE_CMD_CHARACTERISTIC_UUIDS:
            if char := services.get_characteristic(characteristic):
                self._write_uuid = char
                LOGGER.debug("%s: Write UUID: %s", self.name, self._write_uuid)
                break
        for characteristic in WRITE_COL_CHARACTERISTIC_UUIDS:
            if char := services.get_characteristic(characteristic):
                self._write_colour_uuid = char
                LOGGER.debug(
                    "%s: Write colour UUID: %s", self.name, self._write_colour_uuid
                )
                break

        return bool(self._read_uuid and self._write_uuid and self._write_colour_uuid)

    def _reset_disconnect_timer(self) -> None:
        """Reset disconnect timer."""
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
        self._expected_disconnect = False
        if self._delay is not None and self._delay != 0:
            LOGGER.debug(
                "%s: Configured disconnect from device in %s seconds",
                self.name,
                self._delay,
            )
            self._disconnect_timer = self.loop.call_later(self._delay, self._disconnect)

    def _disconnected(self, client: BleakClientWithServiceCache) -> None:
        """Disconnected callback."""
        if self._expected_disconnect:
            LOGGER.debug("%s: Disconnected from device", self.name)
            return
        LOGGER.warning("%s: Device unexpectedly disconnected", self.name)

    def _disconnect(self) -> None:
        """Disconnect from device."""
        self._disconnect_timer = None
        asyncio.create_task(self._execute_timed_disconnect())

    async def stop(self) -> None:
        """Stop the LEDBLE."""
        LOGGER.debug("%s: Stop", self.name)
        await self._execute_disconnect()

    async def _execute_timed_disconnect(self) -> None:
        """Execute timed disconnection."""
        LOGGER.debug("%s: Disconnecting after timeout of %s", self.name, self._delay)
        await self._execute_disconnect()

    async def _execute_disconnect(self) -> None:
        """Execute disconnection."""
        async with self._connect_lock:
            read_char = self._read_uuid
            client = self._client
            self._expected_disconnect = True
            self._client = None
            self._write_uuid = None
            self._read_uuid = None
            if client and client.is_connected:
                await client.stop_notify(
                    read_char
                )  #  TODO:  I don't think this is needed.  Bleak docs say it isnt.
                await client.disconnect()
            LOGGER.debug("%s: Disconnected", self.name)

    def local_callback(self):
        # Placeholder to be replaced by a call from light.py
        # I can't work out how to plumb a callback from here to light.py
        return

    def speed_local_callback(self):
        # Placeholder to be replaced by a call from number.py
        return

    async def set_effect_speed(self, speed: int):
        """Set the effect speed (1-100)."""
        speed = max(1, min(100, speed))
        self._effect_speed = speed
        LOGGER.debug(f"Effect speed set to {speed}")
        if self._effect is None:
            return  # stored, and sent with the next effect
        if self._command_type == "TYPE1":
            # TYPE1 has its own SPEED command, no need to resend the effect
            await self._write_speed_type1(speed)
        else:
            # TYPE2 carries the speed inside the effect packet, so reapply it
            await self.set_effect(self._effect, self._brightness)
