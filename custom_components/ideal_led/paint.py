"""Paint pictures LED by LED: the picture model and the two paint protocols.

The light cannot report what its LEDs show, so the integration keeps the
picture: a map from LED number (1-based) to a colour.  A colour is
(hue 0-359, saturation 0-100, value 1-100); an LED that is not in the map is
off.  The vendor app keeps its canvas the same way.

Two protocols, one per command family (see app_protocol.md, "DIY pictures"):

- TYPE2 (smartlights module, ISP- strips, garlands, curtains): one encrypted
  DOOD command per LED, acked DOODOK.  DEN 00 enters drawing mode and blanks
  the light; DSTOP 01 leaves it with the drawing kept.  Each LED carries its
  own animation (steady, breathe, flash), speed and brightness.
- TYPE1 (ledlight module, trees and IDL-/ULK- matrix curtains): the whole
  picture is uploaded at once (DATS, data frames on ...960a, DATCP), then
  MODE picks the animation.  The light is a fixed grid of W x H LEDs, picked
  by the advert device type; the data is G, R, B per LED, column by column.

No Home Assistant imports, so the tests can run without Home Assistant.
"""
from __future__ import annotations

import colorsys
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

Colour = tuple[int, int, int]

# The light's effect list gets this entry while it can paint: picking it shows
# the stored picture again.
PAINT_EFFECT = "Picture"


@dataclass(frozen=True, eq=False)
class PaintProtocol:
    """How one kind of light is painted.

    motions: motion name -> wire value.  whole_frame: the light takes the
    whole picture in one upload (TYPE1) rather than one command per LED.
    """

    name: str
    motions: Mapping[str, int]
    whole_frame: bool
    default_motion: str = "still"
    # The card hides direction and density when these are empty / False
    directional: frozenset[str] = frozenset()
    uses_density: bool = False

    @property
    def motion_names(self) -> list[str]:
        return list(self.motions)


# TYPE2 DOOD byte 9, per LED (smartlights DrawFragment: steady 2, breathe 1,
# flash 0; checked by eye on ISP-ABE09B).
TYPE2_MOTIONS: dict[str, int] = {"still": 2, "breathe": 1, "flash": 0}

# TYPE1 MODE n after a picture upload (ledlight ModeLayout; issue #48 checked
# 1-6 on a tree).  The app also has 7 ("snow"), which its DIY screen never
# offers, so it is left out.  The issue #48 tree showed left and right
# swapped as seen from the front; the names follow the app.
TYPE1_MOTIONS: dict[str, int] = {
    "still": 1,
    "blink": 2,
    "move_left": 3,
    "move_right": 4,
    "move_up": 5,
    "move_down": 6,
}

TYPE2_DOOD = PaintProtocol("type2_dood", TYPE2_MOTIONS, whole_frame=False)
TYPE1_FRAME = PaintProtocol("type1_frame", TYPE1_MOTIONS, whole_frame=True)
PAINT_PROTOCOLS = (TYPE2_DOOD, TYPE1_FRAME)

# Every motion name of every protocol, for the action schema.  A light accepts
# only its own protocol's names.
ALL_MOTION_NAMES: list[str] = list(
    dict.fromkeys(name for proto in PAINT_PROTOCOLS for name in proto.motions)
)

# The app's grid tops out at 400 LEDs for these lights (smartlights
# DiyActivity); the position field is 16 bits.
TYPE2_MAX_LEDS = 400
# The largest TYPE1 grid, 64 x 16
TYPE1_MAX_LEDS = 1024
PAINT_MAX_LEDS = max(TYPE2_MAX_LEDS, TYPE1_MAX_LEDS)

# The LED count the app assumes for TYPE2 lights whose advert carries none
# (an "old device", smartlights DataManager default)
TYPE2_DEFAULT_LED_COUNT = 100

# TYPE1 advert device type -> grid (columns, rows) (ledlight DiyActivity and
# ScreenData; 0x18 is 16 x 16 for both of its product numbers)
TYPE1_GRIDS: dict[int, tuple[int, int]] = {
    0x0D: (20, 20),  # tree
    0x0E: (20, 20),  # curtain
    0x18: (16, 16),
    0x19: (32, 16),
    0x1A: (48, 16),
    0x1B: (64, 16),
    0x1C: (20, 20),
}
# MT- trees (issue #86).  Their device type numbering is their own, so these
# are a table of their own rather than rows in TYPE1_GRIDS: 0x03 in an MT
# advert is not the light that 0x03 would be in the usual one.  Only the 0x03
# tree is known, 20 strips of 26 LEDs, measured by its owner.  An MT light of
# any other type falls back to TYPE1_DEFAULT_GRID, because nothing in the
# advert or the protocol reports the grid and a wrong guess paints nonsense.
TYPE1_MT_GRIDS: dict[int, tuple[int, int]] = {
    0x03: (20, 26),
}
# TYPE1 lights with no known advert type: the only grid older apps knew
TYPE1_DEFAULT_GRID = (20, 20)
# Advert types whose picture shows mirrored left to right (issue #48 tree)
TYPE1_MIRRORED_TYPES = frozenset({0x0D})

# Frame data sizes for uploads on ...960a: 96 bytes when the MTU allows it,
# else 18 (the same split as the effect colour lists)
FRAME_DATA_LARGE = 96
FRAME_DATA_SMALL = 18


@dataclass(frozen=True)
class Motion:
    """How the picture animates.  The card's shape: name, reverse, density, speed.

    reverse and density are kept for the card's message shape; neither
    protocol uses them.
    """

    name: str = "still"
    reverse: bool = False
    density: int = 80
    speed: int = 50  # 1-100

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def updated(
        self, settings: Mapping[str, Any], protocol: PaintProtocol | None = None
    ) -> Motion:
        """A copy with the given settings changed.  Raises ValueError for a bad one.

        A name must be one of protocol's motions; without a protocol, any name
        in ALL_MOTION_NAMES (the device then checks it against the light).
        """
        names = protocol.motions if protocol is not None else ALL_MOTION_NAMES
        changes: dict[str, Any] = {}
        for key, value in settings.items():
            if value is None:
                continue
            if key == "name":
                if value not in names:
                    raise ValueError(f"unknown motion {value!r}")
                changes[key] = value
            elif key == "reverse":
                changes[key] = bool(value)
            elif key in ("density", "speed"):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{key} must be a number, not {value!r}")
                changes[key] = max(1, min(100, int(round(value))))
            else:
                raise ValueError(f"unknown motion setting {key!r}")
        return replace(self, **changes)

    @classmethod
    def from_dict(cls, data: Any, protocol: PaintProtocol | None = None) -> Motion:
        """From storage.  Falls back to the defaults for anything unreadable."""
        motion = cls()
        if not isinstance(data, Mapping):
            return motion
        for key in ("name", "reverse", "density", "speed"):
            try:
                motion = motion.updated({key: data.get(key)}, protocol)
            except ValueError:
                continue
        return motion


_RANGE = re.compile(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?")


def normalise_colour(colour: Iterable[float]) -> Colour | None:
    """Clamp (hue, saturation, value) to the ranges.  Value 0 is off: None."""
    hue, sat, val = (int(round(float(x))) for x in colour)
    val = max(0, min(100, val))
    if val == 0:
        return None
    return hue % 360, max(0, min(100, sat)), val


def colour_from_rgb(rgb: Iterable[int], brightness: int = 255) -> Colour | None:
    """[R, G, B] 0-255 and brightness 0-255 to a paint colour."""
    red, green, blue = (max(0, min(255, int(c))) / 255.0 for c in rgb)
    hue, sat, val = colorsys.rgb_to_hsv(red, green, blue)
    value = int(val * max(0, min(255, brightness)) * 100 / 255 + 0.5)
    return normalise_colour((int(hue * 360 + 0.5) % 360, int(sat * 100 + 0.5), value))


def colour_from_hs(hs_color: Iterable[float], brightness: int = 255) -> Colour | None:
    """Home Assistant hs_color [hue 0-360, saturation 0-100] and brightness 0-255."""
    hue, sat = (float(x) for x in hs_color)
    return normalise_colour((hue, sat, max(0, min(255, brightness)) * 100 / 255))


def parse_leds(spec: Any, led_count: int) -> set[int]:
    """LED numbers from a number, a string such as "1-10, 15" or "all", or a list of those.

    None, an empty string and an empty list mean every LED.  Raises
    ValueError for anything else, and for an LED outside 1 to led_count.
    """
    if spec is None or (isinstance(spec, str) and not spec.strip()) or (
        isinstance(spec, (list, tuple, set)) and not spec
    ):
        return set(range(1, led_count + 1))
    items = spec if isinstance(spec, (list, tuple, set)) else [spec]
    leds: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            raise ValueError(f"not an LED number: {item!r}")
        if isinstance(item, int):
            spans = [(item, item)]
        elif isinstance(item, str):
            if item.strip().lower() == "all":
                leds.update(range(1, led_count + 1))
                continue
            spans = []
            for part in item.split(","):
                if not part.strip():
                    continue
                match = _RANGE.fullmatch(part)
                if match is None:
                    raise ValueError(f"not an LED number or range: {part.strip()!r}")
                first, last = int(match[1]), int(match[2] or match[1])
                spans.append((min(first, last), max(first, last)))
        else:
            raise ValueError(f"not an LED number or range: {item!r}")
        for first, last in spans:
            if first < 1 or last > led_count:
                bad = first if first < 1 else last
                raise ValueError(f"LED {bad} is outside 1-{led_count}")
            leds.update(range(first, last + 1))
    return leds


def full_rgb(hue: float, sat: float, gamma: float = 1.0) -> tuple[int, int, int]:
    """Hue and saturation at full value as 8-bit RGB, with the light's gamma option.

    The same conversion the light entity uses (IDEALLEDInstance._full_rgb).
    """
    rgb = colorsys.hsv_to_rgb((hue % 360) / 360.0, max(0, min(100, sat)) / 100.0, 1)
    return tuple(round(255 * (x ** gamma)) for x in rgb)  # type: ignore[return-value]


def colour_to_rgb(colour: Colour | None, scale: float = 1.0, gamma: float = 1.0) -> tuple[int, int, int]:
    """A paint colour to (R, G, B) 0-255, value (times scale) setting the brightness.

    None is off.  Scaled like the app scales a colour by its brightness slider
    (each channel times the fraction, truncated).
    """
    if colour is None:
        return 0, 0, 0
    hue, sat, val = colour
    fraction = max(0.0, min(1.0, val / 100.0 * scale))
    return tuple(int(c * fraction) for c in full_rgb(hue, sat, gamma))  # type: ignore[return-value]


def apply_changes(
    pixels: Mapping[int, Colour], changes: Mapping[int, Colour | None]
) -> tuple[dict[int, Colour], dict[int, Colour | None]]:
    """Return the new picture and the changes that differ from the old one."""
    new = dict(pixels)
    effective: dict[int, Colour | None] = {}
    for led, colour in changes.items():
        if new.get(led) == colour:
            continue
        effective[led] = colour
        if colour is None:
            new.pop(led, None)
        else:
            new[led] = colour
    return new, effective


def pixels_to_list(
    pixels: Mapping[int, Colour], motions: Mapping[int, str] | None = None
) -> list[list]:
    """[[led, hue, saturation, value], ...] sorted by LED, for storage and the card.

    An LED with its own motion other than still gets it as a fifth entry.
    """
    out: list[list] = []
    for led in sorted(pixels):
        entry: list = [led, *pixels[led]]
        motion = (motions or {}).get(led, "still")
        if motion != "still":
            entry.append(motion)
        out.append(entry)
    return out


def pattern_led_motions(
    changes: Mapping[int, "Colour | None"], motions: Mapping[int, str], per_led: bool
) -> dict[int, str]:
    """A pattern replaces the whole picture: lit LEDs it gives no motion are still.

    Empty for lights with one motion for the picture (their pattern may name
    no motions; check_led_motions refuses any).
    """
    if not per_led:
        return dict(motions)
    return {led: motions.get(led, "still") for led, colour in changes.items() if colour is not None}


def motions_from_list(entries: Iterable[Iterable[Any]]) -> dict[int, str]:
    """The fifth entries of a pixel list: LED -> motion name (unchecked)."""
    motions: dict[int, str] = {}
    for entry in entries:
        try:
            items = list(entry)
            if len(items) >= 5 and isinstance(items[4], str):
                motions[int(items[0])] = items[4]
        except (TypeError, ValueError):
            continue
    return motions


def pixels_from_list(entries: Iterable[Iterable[Any]], led_count: int | None = None) -> dict[int, Colour]:
    """Inverse of pixels_to_list.  Skips malformed entries and LEDs past led_count."""
    pixels: dict[int, Colour] = {}
    for entry in entries:
        try:
            led, hue, sat, val = (int(x) for x in list(entry)[:4])
        except (TypeError, ValueError):
            continue
        colour = normalise_colour((hue, sat, val))
        if led >= 1 and (led_count is None or led <= led_count) and colour is not None:
            pixels[led] = colour
    return pixels


def changes_from_list(entries: Iterable[Iterable[Any]], led_count: int) -> dict[int, Colour | None]:
    """[[led, hue, saturation, value], ...] from the card; value 0 turns the LED off.

    Raises ValueError for a malformed entry or an LED outside 1 to led_count.
    """
    changes: dict[int, Colour | None] = {}
    for entry in entries:
        try:
            items = list(entry)
            if len(items) == 5 and isinstance(items[4], str):
                items = items[:4]
            led, hue, sat, val = (int(x) for x in items)
        except (TypeError, ValueError) as err:
            raise ValueError(f"not an [led, hue, saturation, value] entry: {entry!r}") from err
        if not 1 <= led <= led_count:
            raise ValueError(f"LED {led} is outside 1-{led_count}")
        changes[led] = normalise_colour((hue, sat, val))
    return changes


# ---------------------------------------------------------------------------
# TYPE2: DEN / DOOD / DSTOP (smartlights BleProtocol, DrawFragment)
# ---------------------------------------------------------------------------

def _named(name: bytes, *args: int, length: int | None = None) -> bytearray:
    """A 16 byte command: length byte, ASCII name, arguments, zero padded."""
    body = bytes(name) + bytes(args)
    packet = bytearray([len(body) if length is None else length]) + body
    return packet + bytearray(16 - len(packet))


def type2_enter_packet() -> bytearray:
    """04 'DEN' 00: enter drawing mode.  Blanks the light (seen on ISP-ABE09B)."""
    return _named(b"DEN", 0)


def type2_exit_packet(keep: bool = True) -> bytearray:
    """05 'DSTOP' n: leave drawing mode, 01 keeping the drawing, 00 dropping it.

    The length byte says 5 for 6 bytes, as the app sends it.
    """
    return _named(b"DSTOP", 1 if keep else 0, length=5)


def _type2_mode_speed(motion_name: str, speed: int) -> tuple[int, int]:
    """DOOD / bulk mode and speed bytes: a still LED goes at speed 100, as the app sends it."""
    mode = TYPE2_MOTIONS.get(motion_name, TYPE2_MOTIONS["still"])
    if mode == TYPE2_MOTIONS["still"]:
        return mode, 100
    return mode, max(1, min(100, speed))


def type2_pixel_packet(
    led: int, colour: Colour | None, motion: Motion, scale: float = 1.0, gamma: float = 1.0,
    led_motion: str | None = None,
) -> bytearray:
    """0D 'DOOD' 01 pos_hi pos_lo mode speed R G B light 00 00 for one LED (1-based).

    As the app sends it: the colour scaled by the brightness, and the
    brightness (1-100) repeated in byte 13.  Off is black.  A still LED is
    sent at speed 100, as the app sends steady LEDs.  led_motion is this LED's
    own motion, still when None (TYPE2 lights animate each LED on its own);
    the speed is motion.speed for every LED.
    """
    position = led - 1
    red, green, blue = colour_to_rgb(colour, scale, gamma)
    if colour is None:
        light = 100
    else:
        light = max(1, min(100, int(colour[2] * scale + 0.5)))
    name = (led_motion or "still") if colour is not None else "still"
    mode, speed = _type2_mode_speed(name, motion.speed)
    return _named(
        b"DOOD", 1, (position >> 8) & 0xFF, position & 0xFF, mode, speed,
        red, green, blue, light,
    )


def type2_leds_to_send(
    pixels: Mapping[int, Colour],
    changes: Mapping[int, Colour | None],
    led_count: int,
    full: bool,
) -> list[int]:
    """The LEDs (1-based, in order) to send DOOD for.

    full: every LED, so LEDs outside the picture are painted black.  A light
    that was showing something else keeps its old drawing underneath and
    shows the plain colour through LEDs never painted, so a full send paints
    them all.  Otherwise only the changed LEDs.
    """
    if full:
        return list(range(1, led_count + 1))
    return sorted(led for led in changes if 1 <= led <= led_count)


# TYPE2 bulk upload (the app's "collections", smartlights DiyAgreement):
# DOOT n, frames of whole 7 byte runs on ...960a, DOOTCP, DTARTCY 01.
# Checked on ISP-ABE09B through an MTU of 23 with 2 runs per frame; a run
# split across two frames is lost.
TYPE2_RUN_BYTES = 7
TYPE2_BULK_RUNS_LARGE = 14  # 98 data bytes, as the app sends when the MTU is 100 or more
TYPE2_BULK_RUNS_SMALL = 2   # 14 data bytes: fits a 20 byte write


def type2_bulk_runs(
    pixels: Mapping[int, Colour],
    led_motions: Mapping[int, str],
    led_count: int,
    motion: Motion,
    scale: float = 1.0,
    gamma: float = 1.0,
) -> list[bytes]:
    """The whole picture as runs: cnt_hi cnt_lo R G B mode speed, LED 1 first.

    Off LEDs are black.  Neighbouring LEDs with the same bytes share a run.
    """
    runs: list[list] = []  # [count, (r, g, b, mode, speed)]
    for led in range(1, led_count + 1):
        colour = pixels.get(led)
        rgb = colour_to_rgb(colour, scale, gamma)
        name = led_motions.get(led, "still") if colour is not None else "still"
        key = (*rgb, *_type2_mode_speed(name, motion.speed))
        if runs and runs[-1][1] == key and runs[-1][0] < 0xFFFF:
            runs[-1][0] += 1
        else:
            runs.append([1, key])
    return [bytes([(count >> 8) & 0xFF, count & 0xFF, *key]) for count, key in runs]


def type2_bulk_frames(runs: list[bytes], mtu: int | None) -> list[bytearray]:
    """Frames for ...960a: [data bytes + 1][index][whole runs], zero padded."""
    # A write carries at most MTU - 3 bytes; the large frame is 100
    per_frame = TYPE2_BULK_RUNS_LARGE if (mtu or 23) - 3 >= 100 else TYPE2_BULK_RUNS_SMALL
    size = per_frame * TYPE2_RUN_BYTES
    frames = []
    for index, start in enumerate(range(0, len(runs), per_frame)):
        data = b"".join(runs[start:start + per_frame])
        frame = bytearray([len(data) + 1, index & 0xFF]) + data
        frames.append(frame + bytearray(size + 2 - len(frame)))
    return frames


def type2_bulk_start_packet(frames: int) -> bytearray:
    """04 'DOOT' n: n frames follow.  Acked DOOTOK.  (Length byte 4, as the app sends it.)"""
    return _named(b"DOOT", frames & 0xFF, length=4)


def type2_bulk_end_packet() -> bytearray:
    """06 'DOOTCP'.  Acked DOOTCPOK."""
    return _named(b"DOOTCP")


def type2_bulk_show_packet() -> bytearray:
    """08 'DTARTCY' 01: show the uploaded picture."""
    return _named(b"DTARTCY", 1)


# ---------------------------------------------------------------------------
# TYPE1: DATS upload + MODE (ledlight DiyAgreement, issue #48)
# ---------------------------------------------------------------------------

def type1_frame_data(
    pixels: Mapping[int, Colour], columns: int, rows: int, scale: float = 1.0, gamma: float = 1.0
) -> bytes:
    """The picture as the light takes it: G, R, B per LED, LED 1 first.

    LED n is device index n - 1, which the app fills column by column (column
    = index // rows, row = index % rows, row 0 at the top).
    """
    data = bytearray()
    for led in range(1, columns * rows + 1):
        red, green, blue = colour_to_rgb(pixels.get(led), scale, gamma)
        data += bytes((green, red, blue))
    return bytes(data)


def type1_upload_start_packet(length: int) -> bytearray:
    """07 'DATS' 01 len_hi len_lo.  The light acks DATSOK."""
    return _named(b"DATS", 1, (length >> 8) & 0xFF, length & 0xFF)


def type1_upload_end_packet() -> bytearray:
    """05 'DATCP'.  The light acks DATCPOK."""
    return _named(b"DATCP")


def type1_mode_packet(motion: Motion) -> bytearray:
    """05 'MODE' n: how the uploaded picture animates."""
    return _named(b"MODE", TYPE1_MOTIONS.get(motion.name, TYPE1_MOTIONS["still"]))


def upload_frames(data: bytes, mtu: int | None) -> list[bytearray]:
    """Split upload data into frames for ...960a.

    [data bytes + 1][frame index][data], zero padded: 96 data bytes per frame
    when the MTU is 100 or more, else 18 (98 or 20 byte writes).
    """
    chunk = FRAME_DATA_LARGE if (mtu or 23) >= 100 else FRAME_DATA_SMALL
    frames = []
    for index, start in enumerate(range(0, len(data), chunk)):
        part = data[start:start + chunk]
        frame = bytearray([len(part) + 1, index & 0xFF]) + part
        frames.append(frame + bytearray(chunk + 2 - len(frame)))
    return frames
