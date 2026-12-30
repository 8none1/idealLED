import asyncio
from datetime import timedelta

# from datetime import datetime
from homeassistant.components import bluetooth
from homeassistant.core import callback as hass_callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.components.light import EFFECT_OFF, ColorMode
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from bluetooth_data_tools import monotonic_time_coarse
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
import inspect
import logging
import re
import colorsys
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from .const import (
    COMMAND_BYTES,
    COMMAND_LOOKUP,
    FIRMWARE_OVERRIDE,
    NAME_PREFIXES,
    DOMAIN,
    ADVERT_COMPANY_ID,
    ADVERT_DATA_PREFIX,
    ADVERT_DEVICE_TYPE_INDEX,
    ADVERT_NEW_DEVICE_INDEX,
    ADVERT_LED_COUNT_INDEX,
    ADVERT_SEGMENT_LEDS_INDEX,
    ADVERT_TYPE_LOOKUP,
    ADVERT_MT_DATA_PREFIX,
    ADVERT_MT_TYPE_LOOKUP,
    ADVERT_AT_COMPANY_ID,
    ADVERT_AT_DATA_PREFIX,
    ADVERT_UNSUPPORTED_TYPES,
    UNKNOWN_FIRMWARE,
    FIRMWARE_READ_ATTEMPTS,
    COMMAND_SET_AUTO,
    EFFECTS_TYPE1,
    EFFECTS_MT,
    ANIMATIONS_MT,
    IMAGES_MT,
    EFFECTS_TYPE2,
    EFFECTS_TYPE2_LEGACY,
    STYLES_TYPE2,
)

from .paint import PAINT_EFFECT, type1_mode_packet
from .paint_device import PaintMixin
from .gallery import GALLERY_EFFECTS
from .gallery_device import RESTARTING_COMMANDS, GalleryMixin
from .strip_device import StripMixin

LOGGER = logging.getLogger(__name__)

# The default effect colours in both of the app's protocols: red, orange,
# yellow, green, cyan, blue, purple for TYPE1 (ledlight LightEffectsActivity)
# and red, orange, yellow, green, blue, magenta, white for TYPE2 (the #62
# capture, written at 50% brightness as 0x7f).  HA has no way to edit them.
EFFECT_PALETTE_TYPE1 = [
    (255, 0, 0), (255, 128, 0), (255, 255, 0), (0, 255, 0),
    (0, 255, 255), (0, 0, 255), (128, 0, 255),
]
EFFECT_PALETTE_TYPE2 = [
    (255, 0, 0), (255, 162, 0), (255, 255, 0), (0, 255, 0),
    (0, 0, 255), (255, 0, 255), (255, 255, 255),
]
# TYPE2 colour list frames (smartlights MutilColorAgreement.getSendData):
# [data bytes + 1][frame index][data], zero padded, 96 data bytes per frame
# when the MTU is 100 or more, otherwise 18 (20 byte frames).
TYPE2_FRAME_DATA_LARGE = 96
TYPE2_FRAME_DATA_SMALL = 18
# TYPE1 EFF frames carry 3 colours (9 bytes) each (ledlight EffectAgreement)
TYPE1_FRAME_COLOURS = 3
# How long to wait for an ack notification before carrying on regardless.
# Writes used to be blind, so a device that never acks still gets everything,
# just this much slower.
ACK_TIMEOUT = 1.0
# How many times TURN is sent to a light that acks it, until it does.
TURN_ATTEMPTS = 3
# A light neither heard nor connected for this many seconds has no power (or is
# out of range).  The lights advertise every few seconds.
POWER_LOST_AFTER = 120
PRESENCE_INTERVAL = timedelta(seconds=30)
# A scanner that heard nothing at all for this long may be the one that is down.
# Shorter than POWER_LOST_AFTER, so that it is noticed first.
SCANNER_QUIET_AFTER = 60
# How often to scan a light actively while its device type is unknown, and for
# how long: habluetooth's own floors (MIN_ACTIVE_SCAN_INTERVAL, and a window is
# clamped to at least AUTO_WINDOW_MIN_DURATION).  Only one scanner runs the
# window, the one that last heard the light, and it is skipped while that
# scanner is connecting, so the cost to other devices on a proxy is small.
ACTIVE_SCAN_INTERVAL = 60
ACTIVE_SCAN_DURATION = 10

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


def _mt_packet(name: bytes, value: int) -> bytearray:
    """[length] name value, zero padded to 16 bytes (issue #86).

    The length byte is the payload length, as everywhere else in this
    protocol: 05 'EFFE' n, 05 'ANIM' n.
    """
    body = name + bytes([value])
    return bytearray([len(body)]) + body + bytes(15 - len(body))


def parse_advert(manufacturer_data: dict) -> dict:
    """Describe the advert manufacturer data (issues #48, #62).

    `manufacturer_data` is bleak/HA style: {company_id: bytes after the id}.
    "format" is "TR" (company 0x5254, data 00 61 <device type> ...), "MT"
    (the same company, data 00 56 <device type>, issue #86), "AT"
    (company 0x05d6, data 'AT' ..., no device type) or None.

    Each format numbers its device types its own way, so "device_type" only
    means anything alongside "format".
    """
    info = {
        "raw": {
            f"0x{cid:04x}": bytes(data).hex(" ") for cid, data in manufacturer_data.items()
        },
        "matched": False,
        "format": None,
        "device_type": None,
    }
    data = manufacturer_data.get(ADVERT_COMPANY_ID)
    if data is not None:
        data = bytes(data)
        if data.startswith(ADVERT_DATA_PREFIX) and len(data) > ADVERT_DEVICE_TYPE_INDEX:
            info["matched"] = True
            info["format"] = "TR"
            info["device_type"] = data[ADVERT_DEVICE_TYPE_INDEX]
            # The LED count, when the light says it carries one (pixel painting)
            if (
                len(data) >= ADVERT_SEGMENT_LEDS_INDEX + 2
                and data[ADVERT_NEW_DEVICE_INDEX] >= 1
            ):
                info["led_count"] = int.from_bytes(
                    data[ADVERT_LED_COUNT_INDEX:ADVERT_LED_COUNT_INDEX + 2], "big"
                )
                info["segment_leds"] = int.from_bytes(
                    data[ADVERT_SEGMENT_LEDS_INDEX:ADVERT_SEGMENT_LEDS_INDEX + 2], "big"
                )
            return info
        if data.startswith(ADVERT_MT_DATA_PREFIX) and len(data) > ADVERT_DEVICE_TYPE_INDEX:
            info["matched"] = True
            info["format"] = "MT"
            info["device_type"] = data[ADVERT_DEVICE_TYPE_INDEX]
            return info
    data = manufacturer_data.get(ADVERT_AT_COMPANY_ID)
    if data is not None and bytes(data).startswith(ADVERT_AT_DATA_PREFIX):
        info["matched"] = True
        info["format"] = "AT"
    return info


def advert_command_type(info: dict | None) -> str | None:
    """The command type an advert maps to (as the app picks it), or None."""
    if not info:
        return None
    if info.get("format") == "AT":
        return "TYPE2"
    device_type = info.get("device_type")
    if device_type is None:
        return None
    if info.get("format") == "MT":
        return ADVERT_MT_TYPE_LOOKUP.get(device_type)
    return ADVERT_TYPE_LOOKUP.get(device_type)


def discovery_verdict(name: str | None, manufacturer_data: dict) -> tuple[bool, str]:
    """Should discovery offer this light?  (supported, reason for the log)

    Accepted: an advert type we drive (or the "AT" format), or a known name
    prefix (ISP-, IDL-, ULK-) unless the advert says it is one of the app's
    other products.  Turned down: those other products, and adverts that only
    matched the manufacturer data with an unknown type and no known name.
    """
    info = parse_advert(manufacturer_data or {})
    named = (name or "").lower().startswith(tuple(p.lower() for p in NAME_PREFIXES))
    device_type = info["device_type"]
    # Each format numbers its types its own way, so this list is the TR one
    if info["format"] == "TR" and device_type in ADVERT_UNSUPPORTED_TYPES:
        return False, f"advert type 0x{device_type:02x} is a product this integration doesn't support"
    if advert_command_type(info) is not None:
        return True, f"advert {info['format']} type {device_type} -> {advert_command_type(info)}"
    if named:
        return True, "name prefix"
    if info["matched"]:
        known = ", ".join(p.rstrip("-") for p in NAME_PREFIXES)
        if device_type is None:
            return False, f"advert {info['format']} carries no device type and the name is not {known}"
        return False, (
            f"advert {info['format']} type 0x{device_type:02x} is unknown "
            f"and the name is not {known}"
        )
    return False, "no matching name or advert"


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


class IDEALLEDInstance(PaintMixin, GalleryMixin, StripMixin):
    def __init__(self, address, delay: int, fw_version: str, hass, settle: float = 3, gamma: float = 1.0, entry_id: str | None = None, command_set: str = COMMAND_SET_AUTO, paint_led_count: int = 0) -> None:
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
        self._expected_disconnect = False
        self._is_on = None
        # How is_on is known: "command", "power" (see check_presence) or None
        self.state_source: str | None = None
        # Monotonic time the light was last heard or connected
        self._last_heard: float | None = None
        # The scanner (adapter or proxy) that heard it then
        self._heard_by: str | None = None
        # Silent for POWER_LOST_AFTER while that scanner worked
        self._power_lost = False
        # Whether this light answers TURN with TURNOK; None until the first try
        self._acks_turn: bool | None = None
        # self._rgb_color = (255,0,0)
        self._hs_color = (0, 0)
        self._brightness = 255
        self._effect = None
        self._effect_speed = 50
        # Acks being waited for: (label, test, event), see _expect_ack()
        self._ack_waiters: list = []
        # TYPE2 styles: the second colour, set from the "Second colour" light
        self._second_hs_color = (0, 0)  # white
        self._second_on = True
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
        # The option is stored lower case, because Home Assistant only
        # translates a selector option whose key matches [a-z0-9-_]+.
        # The command sets keep their upper case names, and an entry
        # saved before 0.2.0 still holds one, so accept either.
        forced = (command_set or "").upper()
        self._forced_command_type = forced if forced in COMMAND_BYTES else None
        self._auto_command_type = self._command_type
        self._firmware_version = fw_version
        # What the firmware string alone picks, for logs and diagnostics
        self._firmware_command_type = self._command_type
        self._on_update_callbacks = []
        # The advert device type picks the command type when it is known,
        # like the app does (see _detect_model and refresh_advert)
        self._advert: dict | None = None
        if not self._read_advert():
            self._recall_advert()
        self._model = self._detect_model()
        # Pixel painting (paint_device.py)
        self._init_paint(paint_led_count)
        # Moving effects (gallery_device.py)
        self._init_gallery()
        self._init_strip()

        LOGGER.debug(
            f"Model information for device {self.name} : ModelNo {self._model}. MAC: {self._mac}. Delay: {self._delay}"
        )

    def _detect_model(self):
        """Pick the command type, in this order:

        1. the command set forced in the options form, if any (#62)
        2. the advert device type, if ADVERT_TYPE_LOOKUP knows it.  This is
           how the app picks (it never looks at the firmware string), so it
           wins when the two disagree
        3. the firmware string (FIRMWARE_OVERRIDE, then COMMAND_LOOKUP)
        4. TYPE2, the app's default for an unknown device too
        Returns the model string from the firmware.
        """
        model = self._detect_model_from_firmware()
        self._firmware_command_type = self._command_type
        advert_type = self.advert_suggested_command_type
        if advert_type is not None:
            if advert_type != self._firmware_command_type and self._firmware_version not in (None, *UNKNOWN_FIRMWARE):
                LOGGER.warning(
                    "%s: %s says %s but firmware %s says %s; using %s, as the app would. "
                    "Please report this on GitHub with your diagnostics",
                    self.name, self.advert_device_type, advert_type,
                    self._firmware_version, self._firmware_command_type, advert_type,
                )
            self._command_type = advert_type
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
            # Return None, not a model string: a light that reported nothing
            # used to be recorded as "R012-01", which belongs to a different
            # light, and sent issue #86 looking for a TYPE2 fault that was
            # really an unread firmware string.
            LOGGER.error(
                "Could not detect model from firmware version: %s.  Defaulting to a TYPE2 device",
                self._firmware_version,
            )
            self._command_type = "TYPE2"
            return None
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
        layout = self.paint_layout
        self._firmware_version = firmware
        self._model = self._detect_model()
        self.paint_layout_changed(layout)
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
        if bytes(data[1:]).startswith(RESTARTING_COMMANDS):
            self._effect_restarted_at = monotonic_time_coarse()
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
        # Wake anything waiting for this ack, see _expect_ack()
        for label, test, event in list(self._ack_waiters):
            if test(clear_data):
                LOGGER.debug("%s: got %s", self.name, label)
                event.set()
        if self._is_ack(clear_data, b"TURNOK"):
            self._acks_turn = True
        if clear_data[1:6] == b"ERROR":
            LOGGER.warning("%s: the light replied ERROR to the last command", self.name)

    @staticmethod
    def _is_ack(data, name: bytes) -> bool:
        """True if a decrypted notification is the ack `name`.

        Acks are a length byte then ASCII, e.g. 06 'MULTOK'.  Only the start
        counts: the rest of the 16 bytes often holds an older ack (an SGLSOK
        notification can end in 'MULTOK').
        """
        return len(data) > len(name) and data[0] == len(name) and data[1:1 + len(name)] == name

    def _expect_ack(self, label: str, test) -> tuple:
        """Start listening for an ack.  Call before the write that causes it.

        `test` is the ack name (bytes) or a function of the decrypted data.
        """
        if isinstance(test, bytes):
            name = test
            test = lambda data: self._is_ack(data, name)
        waiter = (label, test, asyncio.Event())
        self._ack_waiters.append(waiter)
        return waiter

    async def _wait_ack(self, waiter: tuple) -> bool:
        """Wait for an ack from _expect_ack.  Logs and returns False on timeout."""
        label, _test, event = waiter
        try:
            await asyncio.wait_for(event.wait(), ACK_TIMEOUT)
            return True
        except asyncio.TimeoutError:
            LOGGER.debug("%s: no %s within %ss, carrying on", self.name, label, ACK_TIMEOUT)
            return False
        finally:
            if waiter in self._ack_waiters:
                self._ack_waiters.remove(waiter)

    def register_callback(self, callback) -> Callable[[], None]:
        """Call `callback` when the state changes.  Returns a remover."""
        self._on_update_callbacks.append(callback)
        return lambda: self._on_update_callbacks.remove(callback)

    def _notify_update(self) -> None:
        for callback in list(self._on_update_callbacks):
            callback()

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
        """Human readable advert device type, e.g. 'Advert type 0x0d'.

        A format other than TR names itself ('Advert type MT 0x03'), because
        each one numbers its device types its own way and this string is also
        what _recall_advert reads back from the device page.
        """
        if self._advert and self._advert["device_type"] is not None:
            fmt = self._advert.get("format")
            prefix = "" if fmt in (None, "TR") else f"{fmt} "
            return f"Advert type {prefix}0x{self._advert['device_type']:02x}"
        if self._advert and self._advert.get("format") == "AT":
            return "Advert format AT"
        return None

    @property
    def advert_suggested_command_type(self) -> str | None:
        """Command type the advert maps to (ADVERT_TYPE_LOOKUP or the AT format), if any."""
        return advert_command_type(self._advert)

    @property
    def advert_comparison(self) -> str:
        """One line comparing the advert and firmware string choices."""
        if self.advert_device_type is None:
            return f"Advert check: no advert device type seen yet, using the firmware string ({self._firmware_command_type})"
        suggested = self.advert_suggested_command_type
        if suggested is None:
            return (
                f"Advert check: {self.advert_device_type} is not in the lookup table, "
                f"using the firmware string ({self._firmware_command_type})"
            )
        if self._firmware_version in (None, *UNKNOWN_FIRMWARE):
            return f"Advert check: {self.advert_device_type} -> {suggested}, firmware string not read yet"
        verdict = "AGREE" if suggested == self._firmware_command_type else "DISAGREE"
        return (
            f"Advert check: {self.advert_device_type} -> {suggested}, "
            f"firmware string -> {self._firmware_command_type}: {verdict}, using {suggested}"
        )

    def _read_advert(self) -> bool:
        """Read the last advert HA saw for this device.  True if its type changed."""
        try:
            service_info = bluetooth.async_last_service_info(
                self._hass, self._mac, connectable=False
            )
        except Exception as error:  # never let reporting break setup
            LOGGER.debug("%s: Could not read advert: %s", self.name, error)
            return False
        if service_info is None or not service_info.manufacturer_data:
            return False
        previous = self.advert_device_type
        advert = parse_advert(service_info.manufacturer_data)
        if advert["device_type"] is None and advert["format"] is None and previous is not None:
            # This advert says nothing about the device type (a scan response,
            # or another company's data).  Lights advertise every few seconds
            # and async_track_adverts reads every one of them, so keep what the
            # light has already told us rather than letting the type flap.
            return False
        self._advert = advert
        return self.advert_device_type is not None and self.advert_device_type != previous

    def _recall_advert(self) -> None:
        """Take the device type from the device page, where the last advert left it.

        IDL- lights send their type only in answer to an active scan, and
        Bluetooth proxies mostly scan passively: after a restart the type may
        not be heard for a long time.
        """
        device = self._registry_device(dr.async_get(self._hass))
        match = re.fullmatch(
            r"Advert type (?:([A-Z]{2}) )?0x([0-9a-f]{2})", (device and device.hw_version) or ""
        )
        if match:
            self._advert = parse_advert({}) | {
                "format": match[1] or "TR",
                "device_type": int(match[2], 16),
            }

    def refresh_advert(self) -> None:
        """Read the last advert HA saw for this device and act on a new device type.

        The type picks the command type (see _detect_model), is shown as the
        hardware version on the device page and is included in diagnostics.
        """
        if not self._read_advert():
            return
        current = self.advert_device_type
        old_type = self._command_type
        self._model = self._detect_model()
        # The grid or LED count may come with the advert
        self._paint_changed()
        if self._command_type != old_type:
            LOGGER.info("%s: command type now %s (was %s)", self.name, self.command_type_description, old_type)
        LOGGER.info(
            "%s: %s (manufacturer data %s), firmware %s, using %s",
            self.name,
            current,
            self._advert["raw"],
            self._firmware_version,
            self.command_type_description,
        )
        LOGGER.info("%s: %s", self.name, self.advert_comparison)
        # Entities may already be registered, so update the device page directly
        registry = dr.async_get(self._hass)
        device = self._registry_device(registry)
        if device is not None and device.hw_version != current:
            registry.async_update_device(device.id, hw_version=current)

    def async_track_adverts(self) -> Callable[[], None]:
        """Follow this light's adverts, and return the unsubscribe callback.

        The advert carries the device type, which picks the command set (and
        for a TYPE1 light the paint grid), so learn it as soon as the light
        advertises rather than waiting for something to ask.  Before this, a
        light that had not advertised since Home Assistant started was set up
        from its firmware string alone, and the paint card drew the wrong
        layout until the light connected (issue #69).

        Registering replays the adverts Home Assistant has already seen, so a
        light in the cache is picked up at once.

        IDL- lights send their type only in answer to an active scan, and
        Bluetooth proxies mostly scan passively, so while the type is unknown
        ask Home Assistant for active scans too.
        """
        matcher = {"address": self._mac.upper(), "connectable": False}
        stop_active: Callable[[], None] | None = None

        @hass_callback
        def _stop_active() -> None:
            nonlocal stop_active
            if stop_active is not None:
                stop_active()
                stop_active = None

        @hass_callback
        def _advert_seen(service_info, change) -> None:
            self.refresh_advert()
            if stop_active is not None and self.advert_device_type is not None:
                # Not from inside Home Assistant's loop over its callbacks
                self._hass.loop.call_soon(_stop_active)

        if self.advert_device_type is None:
            stop_active = self._register_active_scan(matcher)
        stop_passive = bluetooth.async_register_callback(
            self._hass, _advert_seen, matcher, bluetooth.BluetoothScanningMode.PASSIVE
        )

        @hass_callback
        def _unsubscribe() -> None:
            stop_passive()
            _stop_active()

        return _unsubscribe

    def _register_active_scan(self, matcher: dict) -> Callable[[], None]:
        """Ask Home Assistant to scan this light actively, and return the cancel callback.

        Home Assistant runs one active window per request every
        ACTIVE_SCAN_INTERVAL, counted from the moment the light is first
        heard, so that cadence is also how long a light can keep the wrong
        command set.  Its own default is five minutes, which is a long time
        to paint the wrong grid, so ask for the minute habluetooth allows as
        its floor.

        The cadence arguments are newer than the HA version hacs.json still
        allows, so ask the signature rather than catching TypeError: the call
        replays the adverts already seen, and an error from inside would then
        leave a registration behind before the second call made another.
        Without them an older HA keeps its own cadence, which is slower than
        we would like but better than not scanning at all.
        """

        def _ignore(service_info, change) -> None:
            """The passive registration does the work; this one only asks to scan."""

        active = bluetooth.BluetoothScanningMode.ACTIVE
        if not self._takes_scan_cadence():
            LOGGER.debug(
                "%s: this Home Assistant has no active scan cadence, using its own", self.name
            )
            return bluetooth.async_register_callback(self._hass, _ignore, matcher, active)
        return bluetooth.async_register_callback(
            self._hass, _ignore, matcher, active,
            scan_interval=ACTIVE_SCAN_INTERVAL, scan_duration=ACTIVE_SCAN_DURATION,
        )

    @staticmethod
    def _takes_scan_cadence() -> bool:
        """Whether async_register_callback accepts scan_interval and scan_duration."""
        try:
            parameters = inspect.signature(bluetooth.async_register_callback).parameters
        except (TypeError, ValueError):  # not introspectable: assume the older call
            return False
        return "scan_interval" in parameters or any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )

    def refresh_command_type(self) -> None:
        """Pick up the advert device type before a command's bytes are built.

        The command set decides what bytes a command is made of, and those
        bytes are chosen before the light is connected, while the advert is
        re-read on connecting (see _ensure_connected).  So when Home Assistant
        starts with an empty advert cache, the first command would go out with
        the set the firmware string picked, even where the advert disagrees
        (issue #69; in issue #67 a tree took a TYPE2 turn on and blinked three
        times).  Reading the advert is a cache lookup, so do it here, before
        the bytes are built.
        """
        if self.advert_device_type is None:
            self.refresh_advert()

    @hass_callback
    def check_presence(self, _now=None) -> None:
        """Work out a power cut from the light's silence.

        The light cannot report whether it is lit: no command asks for it, and
        the advert is the same on and off.  But it lights up by itself when it
        gets power, so a light that was silent and is heard again is on.  While
        it is silent its state is unknown.  A connected light does not
        advertise, so a connection counts as hearing it.

        Silence only counts while the scanner that last heard the light works:
        a proxy that restarts or hangs must not look like a power cut.
        """
        now = monotonic_time_coarse()
        info = bluetooth.async_last_service_info(self._hass, self._mac, connectable=False)
        if info is not None:
            self._heard_by = info.source
        previous = self._last_heard
        if self._client is not None and self._client.is_connected:
            self._last_heard = now
        elif info is not None and (previous is None or info.time > previous):
            self._last_heard = info.time
        elif previous is None or self._power_lost:
            return
        elif not self._scanner_works():
            self._last_heard = now  # nothing is known about this time
            return
        elif now - previous > POWER_LOST_AFTER:
            LOGGER.info("%s: not heard for %.0f s, state unknown", self.name, now - previous)
            self._power_lost = True
            self._set_state(None, None)
            self._notify_update()
            return
        if self._power_lost:
            LOGGER.info("%s: heard again after a power cut, so it is on", self.name)
            self._power_lost = False
            self._set_state(True, "power")
            self._notify_update()

    def _scanner_works(self) -> bool:
        """Whether the scanner that last heard the light still hears anything."""
        if self._heard_by is None:
            return False
        scanner = bluetooth.async_scanner_by_source(self._hass, self._heard_by)
        if scanner is None:
            return False
        if hasattr(scanner, "time_since_last_detection"):
            quiet = scanner.time_since_last_detection()
        else:  # older Home Assistant
            quiet = monotonic_time_coarse() - scanner._last_detection
        return quiet < SCANNER_QUIET_AFTER

    def async_track_presence(self) -> Callable[[], None]:
        """Run check_presence regularly, and return the unsubscribe callback."""
        return async_track_time_interval(
            self._hass, self.check_presence, PRESENCE_INTERVAL, cancel_on_shutdown=True
        )

    def _set_state(self, is_on: bool | None, source: str | None) -> None:
        self._is_on = is_on
        self.state_source = source
        if source == "command":
            # The light took a command, so it has power
            self._last_heard = monotonic_time_coarse()
            self._power_lost = False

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
    def assumed_state(self) -> bool:
        """TYPE1 lights answer nothing, so HA can only assume their state."""
        return self._command_type == "TYPE1"

    @property
    def brightness(self):
        return self._brightness

    # @property
    # def brightness_pct(self):
    #     return int(self._brightness / 255 * 100)

    @property
    def hs_color(self):
        return self._hs_color

    # ------------------------------------------------------------------
    # Command families.  See app_protocol.md for where every byte comes from.
    #   TYPE1         ledlight protocol: LEDON/LEDOFF, COLO, LIGHT, SPEED, EFF
    #   TYPE2         smartlights protocol: TURN, SGLS, MULT + colour list
    #   TYPE2_LEGACY  TYPE2 as sent up to 0.0.13.2 (options form only)
    # ------------------------------------------------------------------

    @property
    def _legacy(self) -> bool:
        return self._command_type == "TYPE2_LEGACY"

    def _effect_ids(self) -> dict:
        """HA effect name -> device effect id, for the command type in use."""
        if self.uses_mt_commands:
            return EFFECTS_MT | ANIMATIONS_MT | IMAGES_MT
        if self._command_type == "TYPE1":
            return EFFECTS_TYPE1
        if self._legacy:
            return EFFECTS_TYPE2_LEGACY
        return EFFECTS_TYPE2

    @property
    def effect_list(self) -> list[str]:
        # "off" first: HA's own entry for "no effect", which goes back to the
        # plain colour (the only way out of a style now that a colour change
        # keeps the style, issue #62).
        effects = [EFFECT_OFF] + list(self._effect_ids())
        if self._command_type == "TYPE2":
            effects += list(STYLES_TYPE2)
        # "Picture" shows the painted picture again; listed once there is one
        if self.supports_paint and (self._paint_pixels or self.picture_showing):
            effects.append(PAINT_EFFECT)
        if self.supports_gallery:
            effects += GALLERY_EFFECTS
        return effects

    @property
    def effect(self):
        return self._effect

    @property
    def color_mode(self):
        return self._color_mode

    @property
    def supports_styles(self) -> bool:
        """TYPE2 two-colour styles (and so the "Second colour" light)."""
        return self._command_type == "TYPE2"

    @property
    def uses_mt_commands(self) -> bool:
        """An MT- tree (issue #86): TYPE1, but its own effects.

        The advert format says which hardware family this is, so a light
        forced to TYPE2 in the options still gets the TYPE2 effects.
        """
        return (
            self._command_type == "TYPE1"
            and (self._advert or {}).get("format") == "MT"
        )

    @property
    def showing_mt_image(self) -> bool:
        """An MT- tree showing one of its preset pictures (issue #86).

        Such a picture moves by MODE on its own, so the paint motion can be
        changed without pulling the painted picture back onto the light.
        """
        return self.uses_mt_commands and self._effect in IMAGES_MT

    @property
    def style_active(self) -> bool:
        return self.supports_styles and self._effect in STYLES_TYPE2

    @property
    def second_hs_color(self):
        return self._second_hs_color

    @property
    def second_is_on(self) -> bool:
        return self._second_on

    def _full_rgb(self, hs_col) -> list[int]:
        """HS -> 8-bit RGB at full value, with the optional gamma correction.

        Gamma (options form) makes mixed colours such as purple look right on
        strips that otherwise wash out towards blue.  1.0 changes nothing.
        """
        if hs_col is None or None in hs_col:
            hs_col = (0, 0)
        rgb = colorsys.hsv_to_rgb(hs_col[0] / 360, hs_col[1] / 100, 1)
        return [round(255 * (x ** self._gamma)) for x in rgb]

    @staticmethod
    def _light_pct(brightness: int) -> int:
        """HA brightness (0-255) -> the 1-100 value TYPE1 LIGHT takes."""
        return max(1, min(100, round(brightness * 100 / 255)))

    @staticmethod
    def _type2_pct(brightness: int) -> int:
        """HA brightness (0-255) -> TYPE2 brightness %, 5-100 like the app's slider."""
        return max(5, min(100, round(brightness * 100 / 255)))

    async def set_brightness(self, brightness: int):
        self.refresh_command_type()
        LOGGER.debug("Brightness only requested: %s (was %s)", brightness, self._brightness)
        # Always send, even when the brightness matches HA's cached value, so a
        # brightness-only turn_on repaints a light changed outside HA (#57).
        brightness = max(0, min(255, brightness))
        self._brightness = brightness
        self.gallery_brightness_changed(brightness)
        if self._command_type == "TYPE1":
            # TYPE1 brightness is its own LIGHT command, for colours and
            # effects alike, so there's no need to resend COLO or EFF.
            await self._write_light_type1(brightness)
        elif self._effect is not None:
            # TYPE2 has no brightness-only command in the app: brightness is a
            # field of SGLS and MULT, so resend whichever is showing.
            await self.set_effect(self._effect, brightness)
        else:
            await self.set_rgb_color(self._hs_color, brightness)

    @retry_bluetooth_connection_error
    async def set_rgb_color(
        self, hs_col: Tuple[int, int], brightness: int | None = None
    ):
        self.refresh_command_type()
        if None in hs_col and self._hs_color is not None:
            hs_col = self._hs_color
        else:
            self._hs_color = hs_col
        if brightness is None:
            brightness = self._brightness if self._brightness is not None else 255
        self._brightness = brightness
        if self.style_active and not self._legacy:
            # A two-colour style is showing: the colour is the style's colour 1
            # and the style keeps running, as on the app's style screen
            # (issue #62).  The "off" effect goes back to a plain colour.
            self._color_mode = ColorMode.HS
            self._paint_mark_stale()
            colour2 = self._full_rgb(self._second_hs_color) if self._second_on else [0, 0, 0]
            await self._write_sgls(STYLES_TYPE2[self._effect], self._full_rgb(hs_col), colour2, brightness)
            self._notify_update()
            return
        self._effect = None
        self._color_mode = ColorMode.HS
        self._paint_mark_stale()
        rgb_color = self._full_rgb(hs_col)
        LOGGER.debug("HS colour %s -> RGB %s (gamma %s), brightness %s", hs_col, rgb_color, self._gamma, brightness)

        if self._command_type == "TYPE1":
            # ledlight ColourActivity: COLO at the full 0-255 value (byte order
            # G, R, B), brightness separately with "06 LIGHT v" (issue #51).
            # Scaling the RGB and shifting it >> 3 left only a handful of dim levels.
            red, green, blue = rgb_color
            rgb_packet = bytearray(COMMAND_BYTES["TYPE1"]["rgb_bytes"])
            rgb_packet[COMMAND_BYTES["TYPE1"]["red_offset"]]   = red
            rgb_packet[COMMAND_BYTES["TYPE1"]["green_offset"]] = green
            rgb_packet[COMMAND_BYTES["TYPE1"]["blue_offset"]]  = blue
            await self._write(rgb_packet)
            await self._write_light_type1(brightness)
        elif self._legacy:
            await self._write_rgb_type2_legacy(rgb_color, brightness)
        else:
            # A plain colour is style 0 with both colours the same, as the app
            # sends it.
            await self._write_sgls(0, rgb_color, rgb_color, brightness)
        self._notify_update()

    async def _write_sgls(self, style: int, colour1, colour2, brightness: int):
        """TYPE2 SGLS, as built by the app (smartlights BleProtocol.sendSingleColor).

        0F 'SGLS' [5] style 0-9, [6] direction (!reverseState: 0 = the app's
        default), [7] always 100, [8] speed 0-100, [9-11] colour 1 and
        [12-14] colour 2, each channel * brightness / 100 (truncated, full
        8-bit range), [15] brightness % 5-100.

        Up to 0.0.13.2 HA sent 5-bit colours (>> 3, so at most 0x1F), a fixed
        speed 0x50, a fixed brightness 0x32 and 1F 00 00 (dim red) as colour 2
        even for a plain colour.  The app captures in bt_snoop/clear show the
        app's values: effects_custom (0x7F colours at 50%) and #62.
        """
        pct = self._type2_pct(brightness)
        packet = bytearray(COMMAND_BYTES["TYPE2"]["rgb_bytes"])
        packet[5] = style
        packet[6] = 0
        packet[7] = 100
        packet[8] = max(0, min(100, self._effect_speed))
        packet[9:12] = bytes(int(c * pct / 100) for c in colour1)
        packet[12:15] = bytes(int(c * pct / 100) for c in colour2)
        packet[15] = pct
        LOGGER.debug(
            "%s: SGLS style %s, colour %s / %s, speed %s, brightness %s%%: %s",
            self.name, style, tuple(colour1), tuple(colour2), packet[8], pct,
            bytearray_to_hex_format(packet),
        )
        await self._write(packet)

    async def _write_rgb_type2_legacy(self, rgb_color, brightness: int):
        """TYPE2_LEGACY: the SGLS packet exactly as sent up to 0.0.13.2."""
        red = int(rgb_color[0] * brightness / 255) >> 3
        green = int(rgb_color[1] * brightness / 255) >> 3
        blue = int(rgb_color[2] * brightness / 255) >> 3
        rgb_packet = bytearray(COMMAND_BYTES["TYPE2_LEGACY"]["rgb_bytes"])
        rgb_packet[COMMAND_BYTES["TYPE2_LEGACY"]["red_offset"]]   = red
        rgb_packet[COMMAND_BYTES["TYPE2_LEGACY"]["green_offset"]] = green
        rgb_packet[COMMAND_BYTES["TYPE2_LEGACY"]["blue_offset"]]  = blue
        await self._write(rgb_packet)

    @retry_bluetooth_connection_error
    async def set_effect(self, effect: str, brightness: int | None = NotImplemented):
        self.refresh_command_type()
        if brightness is NotImplemented or brightness is None:
            brightness = self._brightness if self._brightness is not None else 255
        self._brightness = brightness

        if effect == EFFECT_OFF:
            # HA's "no effect": the plain colour, at this brightness
            self._effect = None
            await self.set_rgb_color(self._hs_color or (0, 0), brightness)
            return

        if effect == PAINT_EFFECT and self.supports_paint:
            # The painted picture (paint_device.py), at this brightness
            await self.show_picture()
            return

        if self.supports_styles and effect in STYLES_TYPE2:
            # A two-colour style: colour 1 is the light's colour, colour 2 the
            # "Second colour" light (black when that is off).
            self._effect = effect
            self._color_mode = ColorMode.HS
            colour2 = self._full_rgb(self._second_hs_color) if self._second_on else [0, 0, 0]
            self._paint_mark_stale()
            await self._write_sgls(STYLES_TYPE2[effect], self._full_rgb(self._hs_color), colour2, brightness)
            self._notify_update()
            return

        effect_ids = self._effect_ids()
        if effect not in effect_ids:
            LOGGER.error("%s: effect %s is not supported by %s lights", self.name, effect, self._command_type)
            return
        self._effect = effect
        self._color_mode = ColorMode.BRIGHTNESS
        effect_id = effect_ids[effect]
        self._paint_mark_stale()

        if self.uses_mt_commands and effect in IMAGES_MT:
            # IMAG on its own shows nothing: the app follows it 40 ms later
            # with MODE, which is the same command, and the same six values,
            # that the painted picture moves by.  So a preset picture takes
            # the light's paint motion rather than a setting of its own.
            await self._write(_mt_packet(b"IMAG", effect_id))
            await asyncio.sleep(0.04)
            await self._write(type1_mode_packet(self._paint_motion))
            await asyncio.sleep(0.06)
            await self._write_light_type1(brightness)
            await asyncio.sleep(0.06)
            await self._write(self._speed_packet_type1(self._effect_speed))
        elif self.uses_mt_commands:
            # The MT- trees take one byte, not the EFF colour frames, and
            # their animations have brightness but no speed (#86).
            animation = effect in ANIMATIONS_MT
            await self._write(_mt_packet(b"ANIM" if animation else b"EFFE", effect_id))
            await asyncio.sleep(0.06)
            await self._write_light_type1(brightness)
            if not animation:
                await asyncio.sleep(0.06)
                await self._write(self._speed_packet_type1(self._effect_speed))
        elif self._command_type == "TYPE1":
            # ledlight LightEffectsActivity: the EFF frames, then 60 ms later
            # LIGHT, then 60 ms later SPEED.  Up to 0.0.13 HA sent a fixed
            # LIGHT 0x0C (12%) first and no SPEED.
            await self.write_colour_data_type1(effect_id)
            await asyncio.sleep(0.06)
            await self._write_light_type1(brightness)
            await asyncio.sleep(0.06)
            await self._write(self._speed_packet_type1(self._effect_speed))
        elif self._legacy:
            packet = bytearray(COMMAND_BYTES["TYPE2_LEGACY"]["effects_bytes"])
            packet[COMMAND_BYTES["TYPE2_LEGACY"]["effect_offset"]] = effect_id
            packet[6]  = 0
            packet[8]  = self._effect_speed
            packet[10] = int(brightness / 255 * 100)
            await self._write(packet)
            await self.write_colour_data_type2_legacy()
        else:
            await self._write_mult(effect_id, brightness)
        self._notify_update()

    async def _write_mult(self, effect_id: int, brightness: int):
        """TYPE2 MULT and its colour list, as the app sends them.

        smartlights MutilColorAgreement.sendMutilColor:
          0A 'MULT' [5] effect 0-9, [6] direction (0 = default), [7] 100,
          [8] speed 0-100, [9] number of colours, [10] brightness % 5-100.
        Then the app waits for MULTOK before writing the colour list.
        """
        pct = self._type2_pct(brightness)
        packet = bytearray(COMMAND_BYTES["TYPE2"]["effects_bytes"])
        packet[5] = effect_id
        packet[6] = 0
        packet[7] = 100
        packet[8] = max(0, min(100, self._effect_speed))
        packet[9] = len((self.effect_colours or EFFECT_PALETTE_TYPE2))
        packet[10] = pct
        LOGGER.debug(
            "%s: MULT effect %s, speed %s, brightness %s%%: %s",
            self.name, effect_id, packet[8], pct, bytearray_to_hex_format(packet),
        )
        ack = self._expect_ack("MULTOK", b"MULTOK")
        await self._write(packet)
        await self._wait_ack(ack)
        await self.write_colour_data_type2(pct)

    async def write_colour_data_type2(self, pct: int):
        """The TYPE2 effect colour list (smartlights MutilColorAgreement.getSendData).

        The colours, scaled by brightness, are split into frames of 96 data
        bytes (MTU >= 100) or 18.  Each frame is [data bytes + 1][frame index]
        [data], zero padded to 98 or 20 bytes, written unencrypted to ...960a.
        The light acks MULTREOK for the next frame and MULTCPOK at the end.

        Up to 0.0.13.2 HA wrote 15 00 + 21 bytes: a length one short (the
        index byte counts too), no padding and no waiting for acks (#62).
        """
        data = bytearray()
        for colour in (self.effect_colours or EFFECT_PALETTE_TYPE2):
            data += bytes(int(c * pct / 100) for c in colour)
        reported_mtu = getattr(self._client, "mtu_size", None)
        mtu = reported_mtu or 23
        chunk = TYPE2_FRAME_DATA_LARGE if mtu >= 100 else TYPE2_FRAME_DATA_SMALL
        frames = [data[i:i + chunk] for i in range(0, len(data), chunk)]
        for index, part in enumerate(frames):
            frame = bytearray([len(part) + 1, index]) + part
            frame += bytes(chunk + 2 - len(frame))
            # The app sends the next frame on MULTREOK and stops on MULTCPOK,
            # whichever frame it arrives after.  ISP-ABE09B (TR2309R012-01)
            # sends MULTCPOK after the first of two 20 byte frames.
            ack = self._expect_ack(
                "MULTREOK or MULTCPOK",
                lambda data: self._is_ack(data, b"MULTREOK") or self._is_ack(data, b"MULTCPOK"),
            )
            done = self._expect_ack("MULTCPOK", b"MULTCPOK")
            LOGGER.debug(
                "%s: colour list frame %s/%s (MTU %s, reported %r): %s",
                self.name, index + 1, len(frames), mtu, reported_mtu, bytearray_to_hex_format(frame),
            )
            await self._write_colour_data(frame)
            await self._wait_ack(ack)
            finished = done[2].is_set()
            if done in self._ack_waiters:
                self._ack_waiters.remove(done)
            if finished and index < len(frames) - 1:
                LOGGER.debug("%s: MULTCPOK after frame %s, not sending the rest, as the app does", self.name, index + 1)
                break

    @retry_bluetooth_connection_error
    async def write_colour_data_type2_legacy(self):
        """TYPE2_LEGACY: the colour list exactly as sent up to 0.0.13.2."""
        brightness_pct = (self._brightness / 255) * 100
        colour_data = [7 * 3, 0]
        for i in range(7):
            r, g, b = colorsys.hsv_to_rgb(i * int(360 / 7) / 360, 1, brightness_pct / 100.0)
            colour_data += [int(r * 255), int(g * 255), int(b * 255)]
        await self._write_colour_data(colour_data)

    @retry_bluetooth_connection_error
    async def _write_light_type1(self, brightness: int):
        """TYPE1 brightness: 06 LIGHT v, v = 1-100."""
        packet = bytearray(COMMAND_BYTES["TYPE1"]["light_bytes"])
        packet[COMMAND_BYTES["TYPE1"]["light_offset"]] = self._light_pct(brightness)
        await self._write(packet)

    @staticmethod
    def _speed_packet_type1(speed: int) -> bytearray:
        packet = bytearray(COMMAND_BYTES["TYPE1"]["speed_bytes"])
        packet[COMMAND_BYTES["TYPE1"]["speed_offset"]] = max(0, min(100, speed))
        return packet

    @retry_bluetooth_connection_error
    async def _write_speed_type1(self, speed: int):
        """TYPE1 effect speed: 06 SPEED v (v = 0-100), then LIGHT v 50 ms later.

        That pair is what the ideal LED+ app sends when its speed slider moves.
        """
        await self._write(self._speed_packet_type1(speed))
        await asyncio.sleep(0.05)
        await self._write_light_type1(self._brightness)

    @retry_bluetooth_connection_error
    async def write_colour_data_type1(self, effect_id: int):
        """TYPE1 effect: EFF frames (ledlight Agreement.getLedEffect / EffectAgreement).

        0E 'EFF' [4] mode, [5] number of colours, [6] frame index << 4 |
        colours in this frame, then up to 3 colours (9 bytes).  The app sends
        the next frame when the light acks the last one (06 'EFF' n 'OK').
        Up to 0.0.13 HA sent the same three frames without waiting.
        """
        palette = EFFECT_PALETTE_TYPE1
        frames = [palette[i:i + TYPE1_FRAME_COLOURS] for i in range(0, len(palette), TYPE1_FRAME_COLOURS)]
        for index, colours in enumerate(frames):
            packet = bytearray(16)
            packet[0:4] = b"\x0eEFF"
            packet[4] = effect_id
            packet[5] = len(palette)
            packet[6] = (index << 4) | len(colours)
            for n, colour in enumerate(colours):
                packet[7 + n * 3:10 + n * 3] = bytes(colour)
            ack = self._expect_ack(
                f"EFF frame {index} ack",
                lambda data: data[1:4] == b"EFF" and data[5:7] == b"OK",
            )
            LOGGER.debug("%s: EFF frame %s/%s: %s", self.name, index + 1, len(frames), bytearray_to_hex_format(packet))
            await self._write(packet)
            await self._wait_ack(ack)

    async def set_second_colour(self, hs_col=None, on: bool = True):
        """The "Second colour" light: colour 2 of the TYPE2 styles."""
        self.refresh_command_type()
        if hs_col is not None:
            self._second_hs_color = hs_col
        self._second_on = on
        if self.style_active and self._is_on:
            await self.set_effect(self._effect, self._brightness)
        else:
            self._notify_update()

    async def _write_turn(self, packet: bytearray) -> None:
        """Send on or off, again if a light that acks TURN did not ack it.

        A light that did not ack the first one is not waited for any more,
        until it does ack one (see _notification_handler).
        """
        if self._command_type == "TYPE1" or self._acks_turn is False:
            await self._write(packet)
            return
        for _attempt in range(TURN_ATTEMPTS):
            ack = self._expect_ack("TURNOK", b"TURNOK")
            try:
                await self._write(packet)
            except BaseException:
                self._ack_waiters.remove(ack)
                raise
            if await self._wait_ack(ack):
                return
            if self._acks_turn is None:
                self._acks_turn = False
                return
        self._set_state(None, None)
        self._notify_update()
        raise HomeAssistantError(f"{self.name} did not confirm the command")

    @retry_bluetooth_connection_error
    async def turn_on(self):
        self.refresh_command_type()
        # packet = bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00")
        # packet = bytearray.fromhex("06 4C 45 44 4F 4E 00 00 00 00 00 00 00 00 00 00")
        packet = COMMAND_BYTES[self._command_type]["turn_on_bytes"]
        await self._write_turn(packet)
        self._set_state(True, "command")

    @retry_bluetooth_connection_error
    async def turn_off(self):
        self.refresh_command_type()
        # packet = bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00")
        # packet = bytearray.fromhex("06 4C 45 44 4F 46 46 00 00 00 00 00 00 00 00 00")
        packet = COMMAND_BYTES[self._command_type]["turn_off_bytes"]
        await self._write_turn(packet)
        self._set_state(False, "command")

    @retry_bluetooth_connection_error
    async def update(self):
        LOGGER.debug("%s: Update in ideal led called", self.name)
        try:
            await self._ensure_connected()
            self._set_state(False, None)
        except Exception as error:
            self._set_state(None, None)  # failed to connect, this should mark it as unavailable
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
                ble_device_callback=lambda: self._device,
            )
            LOGGER.debug("%s: Connected", self.name)
            resolved = self._resolve_characteristics(client.services)
            if not resolved:
                # The characteristics are missing, so the services bleak and BlueZ
                # cached for this device are stale.  Bleak 1.0 dropped
                # get_services(), and client.services only hands back that same
                # stale collection, so throw the cache away and rediscover on a
                # fresh connection.  (Bleak has cached services itself since
                # 0.17, which is why there is no cache of our own to drop.)
                LOGGER.debug(
                    "%s: Characteristics missing, clearing the service cache and reconnecting",
                    self.name,
                )
                await client.clear_cache()
                await client.disconnect()
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    self._device,
                    self.name,
                    self._disconnected,
                    ble_device_callback=lambda: self._device,
                )
                resolved = self._resolve_characteristics(client.services)
            if not resolved:
                await client.disconnect()
                raise Exception(
                    f"{self.name}: Device is missing the characteristics this integration needs"
                )

            self._client = client
            self._effect_restarted_at = monotonic_time_coarse()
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
        self.refresh_command_type()
        speed = max(1, min(100, speed))
        self._effect_speed = speed
        LOGGER.debug(f"Effect speed set to {speed}")
        if self._effect is None:
            return  # stored, and sent with the next effect
        if self.picture_showing:
            # The picture's speed is the paint motion's: keep the card in step
            self._paint_motion = self._paint_motion.updated({"speed": speed})
            self._paint_changed()
            if self._command_type == "TYPE1":
                await self._write(self._speed_packet_type1(speed))
            else:
                await self.show_picture()  # TYPE2 speed is in every LED's command
            return
        if self._command_type == "TYPE1":
            # TYPE1 has its own SPEED command, no need to resend the effect
            await self._write_speed_type1(speed)
        else:
            # TYPE2 carries the speed inside the effect packet, so reapply it
            await self.set_effect(self._effect, self._brightness)
