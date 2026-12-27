"""Moving effects of the TYPE1 20 x 20 lights: the app's gallery, own animations, night light.

Pure protocol and rules, no Home Assistant.  From the app's code
(ledlight AnimAgreement, DiyAnimAgreement, GalleryActivity), checked on an
IDL- curtain (advert type 0x0e):

- one built-in animation: 05 'ANIM' id, no answer
- a playlist the light runs by itself: 05 'PLAY' n -> PLAYOK, the ids in frames
  on ...960a -> PLAREOK, 05 'PLACP' -> PLACPOK
- an own animation: 08 'MANY' frames step len_hi len_lo -> MANYOK, the pixels in
  frames on ...960a, each acked REOK, 05 'MANCP' -> MANCPOK.  step is the time
  per frame in 0.1 s.  The light keeps one such animation, also without power.

An item of a show is the id of a built-in animation ("50") or "my:" + the key
of an own effect.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from typing import Any

GALLERY_EFFECT = "Gallery"
NIGHT_EFFECT = "Night light"
GALLERY_EFFECTS = (GALLERY_EFFECT, NIGHT_EFFECT)

OWN_PREFIX = "my:"
SIZE = 20
FRAME_BYTES = SIZE * SIZE * 3
MAX_FRAMES = 20
MIN_FRAMES = 6
MAX_ITEMS = 57
MIN_INTERVAL = 15
MIN_INTERVAL_OWN = 60
MAX_INTERVAL = 86400

# Advert device type -> the kind of light, for effects that suit only one of them
CURTAIN, TREE = "curtain", "tree"
GALLERY_TYPES = {0x0E: CURTAIN, 0x0D: TREE}
# The built-in animations in the app's order: the gallery shows 30-57 first
BUILTIN_IDS = (*range(30, 58), *range(1, 30))
# Those that read on a cone: patterns without a front, no faces, hearts or figures
TREE_BUILTIN_IDS = (
    31, 35, 36, 37, 38, 44, 48, 52, 53, 54, 55, 56, 57, 1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 15, 17, 18, 19, 22, 23, 24,
    26, 27, 28,
)

# LEDs are linear, pictures are not: without this pale colours wash out
OWN_GAMMA = 1.6


class GalleryError(Exception):
    """A show that can't be played, explained to the user."""


@dataclass(frozen=True)
class GalleryShow:
    """What to show: items in order, and the seconds per item (None: the light runs them itself)."""

    items: tuple[str, ...]
    interval: int | None = None
    preset: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"items": list(self.items), "interval": self.interval, "preset": self.preset}

    @classmethod
    def from_dict(cls, data: Any) -> GalleryShow | None:
        """A stored show, or None when it is damaged."""
        try:
            return cls(
                tuple(str(item) for item in data["items"]),
                int(data["interval"]) if data.get("interval") else None,
                data.get("preset"),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            return None


@dataclass(frozen=True)
class OwnEffect:
    """An own animation: 20 x 20 RGB frames, row by row, step x 0.1 s each."""

    name: str
    frames: tuple[bytes, ...]
    step: int = 2
    night: bool = False
    removable: bool = False
    # The kinds of light it suits
    kinds: tuple[str, ...] = (CURTAIN, TREE)


def is_own(item: str) -> bool:
    return item.startswith(OWN_PREFIX)


def check_show(show: GalleryShow, own: Collection[str]) -> None:
    """GalleryError unless the light can play the show.  own: the keys of the own effects."""
    if not show.items:
        raise GalleryError("No effect chosen")
    if len(show.items) > MAX_ITEMS:
        raise GalleryError(f"Too many effects: {MAX_ITEMS} at most")
    for item in show.items:
        if is_own(item):
            if item[len(OWN_PREFIX):] not in own:
                raise GalleryError(f"There is no own effect {item}")
        elif not item.isdecimal() or int(item) not in BUILTIN_IDS:
            raise GalleryError(f"There is no effect {item}")
    if len(show.items) == 1:
        return
    has_own = any(is_own(item) for item in show.items)
    if show.interval is None:
        if has_own:
            raise GalleryError("Auto does not work with own effects: set an interval")
        return
    minimum = MIN_INTERVAL_OWN if has_own else MIN_INTERVAL
    if not minimum <= show.interval <= MAX_INTERVAL:
        raise GalleryError(f"These effects need an interval of at least {minimum} s")


def _named(name: bytes, *values: int) -> bytearray:
    """[length] name values, zero padded to 16 bytes."""
    body = name + bytes(values)
    return bytearray([len(body)]) + body + bytes(15 - len(body))


def anim_packet(anim_id: int) -> bytearray:
    return _named(b"ANIM", anim_id)


def play_start_packet(count: int) -> bytearray:
    return _named(b"PLAY", count)


def play_end_packet() -> bytearray:
    return _named(b"PLACP")


def many_start_packet(frames: int, step: int, length: int) -> bytearray:
    return _named(b"MANY", frames, step, length >> 8, length & 0xFF)


def many_end_packet() -> bytearray:
    return _named(b"MANCP")


def paced(effect: OwnEffect, speed: int) -> OwnEffect:
    """The effect at the light's speed setting: 50 as drawn, 25 more is twice as fast.

    The light shows a frame for 0.1 s at least, so beyond that frames are left
    out: less smooth, and uploaded sooner.  The night light keeps its pace.
    """
    if effect.night:
        return effect
    tenths = len(effect.frames) * effect.step / 2 ** ((speed - 50) / 25)
    count = len(effect.frames)
    if tenths >= count:
        return replace(effect, step=min(10, round(tenths / count)))
    keep = min(count, max(MIN_FRAMES, round(tenths)))
    return replace(effect, step=1, frames=tuple(effect.frames[i * count // keep] for i in range(keep)))


def device_data(effect: OwnEffect, mirror: bool = False) -> bytes:
    """The frames as the light takes them: G, R, B per LED, column by column."""
    curve = [round(255 * (v / 255) ** OWN_GAMMA) for v in range(256)]
    columns = range(SIZE - 1, -1, -1) if mirror else range(SIZE)
    out = bytearray()
    for frame in effect.frames:
        for column in columns:
            for row in range(SIZE):
                at = (row * SIZE + column) * 3
                red, green, blue = frame[at:at + 3]
                out += bytes((curve[green], curve[red], curve[blue]))
    return bytes(out)


def show_from(data: Mapping[str, Any]) -> GalleryShow:
    """A show from an action or the card (already type checked)."""
    return GalleryShow(tuple(data["items"]), data.get("interval") or None, data.get("preset"))
