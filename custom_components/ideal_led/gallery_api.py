"""Gallery support: storage, actions, and the websocket commands of the gallery card.

ideal_led/gallery/subscribe {entity_id}: the state now and after every change.
ideal_led/gallery/library {entity_id}: the effects with their thumbnails.
ideal_led/gallery/play {entity_id, mode, items, interval, preset, brightness},
.../stop, .../preset_save, .../preset_delete, .../gif_add, .../own_delete.

Presets are shared by all lights.  What a light plays is stored per address,
so it goes on after a restart: the light can't tell what it is showing.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store

from . import gallery, gallery_effects, paint_api
from .const import DOMAIN
from .gallery import GALLERY_EFFECT, NIGHT_EFFECT, GalleryError, GalleryShow
from .gallery_effects import MAX_GIF_BYTES, NIGHT_KEYS
from .gallery_library import MAX_NAME, GalleryLibrary
from .gallery_patterns import PALETTES
from .idealled import IDEALLEDInstance
from .vol_compat import vol

_LOGGER = logging.getLogger(__name__)

CARD_FILE = Path(__file__).parent / "frontend" / "ideal-led-gallery-card.js"
CARD_URL = f"/{DOMAIN}/ideal-led-gallery-card.js"
FOLDER = "ideal_led_gallery"
STORAGE_KEY = f"{DOMAIN}.gallery"
STORAGE_VERSION = 1
SAVE_DELAY_SECONDS = 5
DATA_GALLERY = f"{DOMAIN}_gallery"
MAX_PRESETS = 50
MODES = {"gallery": GALLERY_EFFECT, "night": NIGHT_EFFECT}
# Until something is chosen on the card, so the effects in the list always work
DEFAULT_SHOWS = {
    gallery.CURTAIN: GalleryShow(("57", "14", "25", "50", "10", "29")),
    gallery.TREE: GalleryShow(("my:spiral", "my:snowfall", "my:baubles", "my:rise"), 300),
}


def default_shows(kind: str | None) -> dict[str, GalleryShow]:
    night = tuple(gallery.OWN_PREFIX + key for key, kinds in NIGHT_KEYS.items() if kind in kinds)
    return {
        GALLERY_EFFECT: DEFAULT_SHOWS.get(kind, DEFAULT_SHOWS[gallery.CURTAIN]),
        NIGHT_EFFECT: GalleryShow(night, 600),
    }


ITEMS = vol.All([str], vol.Length(min=1, max=gallery.MAX_ITEMS))
INTERVAL = vol.Any(None, vol.All(int, vol.Range(min=0, max=gallery.MAX_INTERVAL)))


class _GalleryData:
    """The library, the presets, what every light plays, and the open cards."""

    def __init__(self, store: Store, stored: dict[str, Any], library: GalleryLibrary) -> None:
        self.store = store
        self.library = library
        self.presets: dict[str, dict[str, Any]] = {
            name: show.to_dict() for name, data in (stored.get("presets") or {}).items()
            if (show := GalleryShow.from_dict(data))
        }
        self.lights: dict[str, dict[str, Any]] = dict(stored.get("lights") or {})
        self.devices: dict[str, IDEALLEDInstance] = {}
        self.subscribers: dict[str, list[Callable[[IDEALLEDInstance], None]]] = {}
        # Tells the cards to read the library again
        self.library_version = 0
        self.card_registered = False
        self._loaded = False
        self._load_lock = asyncio.Lock()

    async def load(self, hass: HomeAssistant) -> None:
        """Draw and read the effects when they are first asked for."""
        async with self._load_lock:
            if self._loaded:
                return
            await hass.async_add_executor_job(self.library.load)
            self._loaded = True
        for device in self.devices.values():
            device.own_effects = self.library.own

    def save(self) -> None:
        self.store.async_delay_save(
            lambda: {"presets": dict(self.presets), "lights": dict(self.lights)}, SAVE_DELAY_SECONDS
        )

    @callback
    def changed(self, device: IDEALLEDInstance) -> None:
        night = device.gallery_mode == NIGHT_EFFECT
        state = {
            "mode": device.gallery_mode,
            "was_on": device.gallery_active,
            "shows": {mode: show.to_dict() for mode, show in device.gallery_shows.items()},
            "night_brightness": device.night_brightness,
            "day_brightness": device.day_brightness if night else device.brightness,
        }
        if self.lights.get(device.mac) != state:
            self.lights[device.mac] = state
            self.save()
        self.publish(device)

    @callback
    def publish(self, device: IDEALLEDInstance) -> None:
        for subscriber in list(self.subscribers.get(device.mac, ())):
            subscriber(device)

    @callback
    def publish_all(self) -> None:
        for device in self.devices.values():
            device.own_effects = self.library.own
            self.publish(device)

    def state(self, device: IDEALLEDInstance) -> dict[str, Any]:
        shows = device.gallery_shows
        return {
            "supported": device.supports_gallery,
            "active": device.gallery_active,
            "mode": next((name for name, effect in MODES.items() if effect == device.gallery_mode), None),
            "item": device.gallery_item,
            "progress": device.gallery_progress,
            "shows": {name: shows[effect].to_dict() for name, effect in MODES.items() if effect in shows},
            "night_brightness": device.night_brightness,
            "presets": self.presets,
            "library_version": self.library_version,
            "min_interval": gallery.MIN_INTERVAL,
            "min_interval_own": gallery.MIN_INTERVAL_OWN,
        }


async def async_setup_gallery(hass: HomeAssistant) -> None:
    """Load the presets and register the commands.

    The effects are drawn when first needed (_GalleryData.load), and the card
    is loaded on dashboards once there is a light for it (async_attach_device).
    """
    if not gallery_effects.HAS_PILLOW:
        _LOGGER.warning("Pillow is not installed, so there is no gallery; the lights work without it")
        return
    store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    try:
        stored = await store.async_load()
    except Exception:  # noqa: BLE001 - the lights must load without it
        _LOGGER.exception("Could not load the stored gallery; starting empty")
        stored = None
    library = GalleryLibrary(Path(hass.config.path(FOLDER)))
    hass.data[DATA_GALLERY] = _GalleryData(store, stored if isinstance(stored, dict) else {}, library)
    for command in (
        ws_subscribe, ws_library, ws_patterns, ws_play, ws_stop, ws_preset_save, ws_preset_delete, ws_gif_add,
        ws_own_delete,
    ):
        websocket_api.async_register_command(hass, command)


async def _async_register_card(hass: HomeAssistant) -> None:
    try:
        await paint_api.async_register_card(hass, CARD_FILE, CARD_URL)
    except Exception:  # noqa: BLE001 - the lights must work without the card
        _LOGGER.exception("Could not register the gallery card")


@callback
def async_attach_device(hass: HomeAssistant, device: IDEALLEDInstance) -> Callable[[], None]:
    """Give a light its effects and what it played, and store its changes.

    Call it once the entities are set up.  Returns the detach function.
    """
    data: _GalleryData | None = hass.data.get(DATA_GALLERY)
    if data is None:
        return lambda: None
    data.devices[device.mac] = device
    device.own_effects = data.library.own
    device.load_own_effects = lambda: data.load(hass)
    stored = data.lights.get(device.mac)
    if not isinstance(stored, dict):  # damaged or from another version
        stored = {}
    device.gallery_shows = {
        mode: show for mode, value in (stored.get("shows") or {}).items()
        if mode in gallery.GALLERY_EFFECTS and (show := GalleryShow.from_dict(value))
    }
    device.night_brightness = stored.get("night_brightness") or device.night_brightness
    waiting = stored.get("mode") is not None

    @callback
    def restore() -> None:
        # The kind of light is known once it was heard, maybe only after this
        nonlocal waiting
        if device.supports_gallery:
            if not data.card_registered:
                data.card_registered = True
                hass.async_create_task(_async_register_card(hass))
            for mode, show in default_shows(device.gallery_kind).items():
                device.gallery_shows.setdefault(mode, show)
        if waiting and device.supports_gallery:
            waiting = False
            if device.gallery_mode is None and device.state_source != "command":
                device._brightness = stored.get("day_brightness") or device.brightness
                device.restore_gallery(stored["mode"], bool(stored.get("was_on")))

    @callback
    def updated() -> None:
        restore()
        data.publish(device)

    restore()
    removers = [
        device.add_gallery_listener(lambda: data.changed(device)),
        device.register_callback(updated),
        # Also runs when the first advert tells the kind of light
        device.add_paint_listener(updated),
    ]

    @callback
    def detach() -> None:
        for remove in removers:
            remove()
        if data.devices.get(device.mac) is device:
            del data.devices[device.mac]

    return detach


@callback
def async_forget_device(hass: HomeAssistant, address: str) -> None:
    """Drop what a deleted light played."""
    data: _GalleryData | None = hass.data.get(DATA_GALLERY)
    if data is not None and data.lights.pop(address, None) is not None:
        data.save()


# -- actions ------------------------------------------------------------------

SERVICE_PLAY = "play_gallery"
SERVICE_STOP = "stop_gallery"
PLAY_FIELDS = {
    vol.Exclusive("items", "what"): vol.All(
        cv.ensure_list, [vol.Coerce(str)], vol.Length(min=1, max=gallery.MAX_ITEMS)
    ),
    vol.Exclusive("preset", "what"): cv.string,
    vol.Optional("interval"): vol.All(vol.Coerce(int), vol.Range(min=0, max=gallery.MAX_INTERVAL)),
}


@callback
def async_register_actions(platform) -> None:
    platform.async_register_entity_service(SERVICE_PLAY, PLAY_FIELDS, _async_play)
    platform.async_register_entity_service(SERVICE_STOP, None, _async_stop)


def _device_of(entity) -> IDEALLEDInstance:
    device = getattr(entity, "_instance", None)
    if device is None or not device.supports_gallery or entity.unique_id != device.mac:
        raise ServiceValidationError(f"{entity.entity_id} has no gallery")
    return device


async def _async_play(entity, call: ServiceCall) -> None:
    device = _device_of(entity)
    show = None
    if "preset" in call.data:
        name = call.data["preset"]
        preset = entity.hass.data[DATA_GALLERY].presets.get(name)
        if preset is None:
            raise ServiceValidationError(f"There is no preset '{name}'")
        interval = call.data.get("interval", preset["interval"]) or None
        show = GalleryShow(tuple(preset["items"]), interval, name)
    elif "items" in call.data:
        show = GalleryShow(tuple(call.data["items"]), call.data.get("interval") or None)
    try:
        await device.gallery_play(GALLERY_EFFECT, show)
    except GalleryError as err:
        raise HomeAssistantError(str(err)) from err


async def _async_stop(entity, call: ServiceCall) -> None:
    await _device_of(entity).gallery_finish()


# -- websocket ----------------------------------------------------------------

def _lookup(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any], policy: str
) -> tuple[_GalleryData, IDEALLEDInstance] | None:
    """The light of a command, or None after sending the error."""
    if not paint_api.allowed(connection, msg, policy):
        return None
    device = paint_api.device_for_entity(hass, msg["entity_id"])
    data: _GalleryData | None = hass.data.get(DATA_GALLERY)
    if device is None or data is None:
        paint_api.send_lookup_error(hass, connection, msg)
        return None
    return data, device


async def _lookup_loaded(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any], policy: str
) -> tuple[_GalleryData, IDEALLEDInstance] | None:
    """_lookup for a command that needs the own effects."""
    if (found := _lookup(hass, connection, msg, policy)) is not None:
        await found[0].load(hass)
    return found


def _refuse(connection: websocket_api.ActiveConnection, msg: dict[str, Any], err: Exception) -> None:
    connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/gallery/subscribe", vol.Required("entity_id"): str}
)
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The subscription follows the address, so it survives a reload of the entry."""
    if (found := _lookup(hass, connection, msg, POLICY_READ)) is None:
        return
    data, device = found
    subscribers = data.subscribers.setdefault(device.mac, [])

    @callback
    def forward(current: IDEALLEDInstance) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], data.state(current)))

    @callback
    def unsubscribe() -> None:
        subscribers.remove(forward)

    subscribers.append(forward)
    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
    forward(device)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/gallery/library", vol.Required("entity_id"): str}
)
@websocket_api.async_response
async def ws_library(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := await _lookup_loaded(hass, connection, msg, POLICY_READ)) is None:
        return
    library = found[0].library
    kind = found[1].gallery_kind
    thumbnails = library.thumbnails
    connection.send_result(msg["id"], {
        "palettes": [
            {"key": key, "name": name, "colours": ["#%02x%02x%02x" % colour for colour in colours]}
            for key, (name, colours) in PALETTES.items()
        ],
        "builtin": [
            {"item": str(anim_id), "thumbnail": thumbnails.get(str(anim_id))}
            for anim_id in (gallery.TREE_BUILTIN_IDS if kind == gallery.TREE else gallery.BUILTIN_IDS)
        ],
        "own": [
            {
                "item": gallery.OWN_PREFIX + key,
                "thumbnail": thumbnails.get(gallery.OWN_PREFIX + key),
                "name": effect.name, "night": effect.night, "removable": effect.removable,
            }
            for key, effect in library.own.items() if kind in effect.kinds
        ],
    })


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/patterns",
    vol.Required("entity_id"): str,
    vol.Required("palette"): vol.In(list(PALETTES)),
})
@websocket_api.async_response
async def ws_patterns(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The patterns in one palette; drawn when first asked for."""
    if (found := _lookup(hass, connection, msg, POLICY_READ)) is None:
        return
    connection.send_result(
        msg["id"], await hass.async_add_executor_job(found[0].library.patterns, msg["palette"])
    )


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/play",
    vol.Required("entity_id"): str,
    vol.Optional("mode", default="gallery"): vol.In(list(MODES)),
    vol.Required("items"): ITEMS,
    vol.Optional("interval"): INTERVAL,
    vol.Optional("preset"): vol.Any(None, str),
    vol.Optional("brightness"): vol.All(int, vol.Range(min=1, max=255)),
})
@websocket_api.async_response
async def ws_play(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := _lookup(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    try:
        await found[1].gallery_play(MODES[msg["mode"]], gallery.show_from(msg), msg.get("brightness"))
    except GalleryError as err:
        _refuse(connection, msg, err)
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/gallery/stop", vol.Required("entity_id"): str}
)
@websocket_api.async_response
async def ws_stop(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := _lookup(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    await found[1].gallery_finish()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/preset_save",
    vol.Required("entity_id"): str,
    vol.Required("name"): vol.All(str, vol.Length(min=1, max=MAX_NAME)),
    vol.Required("items"): ITEMS,
    vol.Optional("interval"): INTERVAL,
})
@websocket_api.async_response
async def ws_preset_save(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := await _lookup_loaded(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    data = found[0]
    name = msg["name"].strip()
    show = GalleryShow(tuple(msg["items"]), msg.get("interval") or None)
    try:
        if not name:
            raise GalleryError("The preset needs a name")
        gallery.check_show(show, data.library.own)
        if name not in data.presets and len(data.presets) >= MAX_PRESETS:
            raise GalleryError(f"Too many presets: {MAX_PRESETS} at most")
    except GalleryError as err:
        _refuse(connection, msg, err)
        return
    data.presets = {**data.presets, name: show.to_dict()}
    data.save()
    data.publish_all()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/preset_delete",
    vol.Required("entity_id"): str,
    vol.Required("name"): str,
})
@callback
def ws_preset_delete(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := _lookup(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    data = found[0]
    data.presets = {name: show for name, show in data.presets.items() if name != msg["name"]}
    data.save()
    data.publish_all()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/gif_add",
    vol.Required("entity_id"): str,
    vol.Required("name"): vol.All(str, vol.Length(max=200)),
    vol.Required("data"): vol.All(str, vol.Length(max=MAX_GIF_BYTES * 4 // 3 + 8)),
})
@websocket_api.async_response
async def ws_gif_add(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := await _lookup_loaded(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    data = found[0]
    try:
        gif = base64.b64decode(msg["data"], validate=True)
        key = await hass.async_add_executor_job(data.library.add_gif, msg["name"], gif)
    except ValueError as err:
        _refuse(connection, msg, err)
        return
    data.library_version += 1
    data.publish_all()
    connection.send_result(msg["id"], {"item": gallery.OWN_PREFIX + key})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/gallery/own_delete",
    vol.Required("entity_id"): str,
    vol.Required("item"): str,
})
@websocket_api.async_response
async def ws_own_delete(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (found := await _lookup_loaded(hass, connection, msg, POLICY_CONTROL)) is None:
        return
    data = found[0]
    try:
        await hass.async_add_executor_job(
            data.library.delete, msg["item"].removeprefix(gallery.OWN_PREFIX)
        )
    except ValueError as err:
        _refuse(connection, msg, err)
        return
    # Presets keep only what still exists
    presets = {}
    for name, preset in data.presets.items():
        items = [item for item in preset["items"] if item != msg["item"]]
        if items:
            presets[name] = {**preset, "items": items}
    data.presets = presets
    data.save()
    data.library_version += 1
    data.publish_all()
    connection.send_result(msg["id"])
