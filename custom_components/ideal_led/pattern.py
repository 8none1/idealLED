"""Paint patterns: a whole paint picture as one short string.

A pattern lists one colour per LED, starting at LED 1:

    #FF0000, #FF0000, off, #00FF00
    #FF0000*15, #0000FF*45
    ff8800 ff8800 - - 00ff00

- A colour is an HTML hex code, #RRGGBB. The # is optional and case does not
  matter.
- #000000, "off" and "-" turn the LED off.
- COLOUR*N repeats a colour N times (N at least 1), so long strips stay short.
  Spaces around the * are allowed.
- Commas, spaces and new lines all separate entries.
- LEDs after the end of the pattern are turned off. An empty pattern turns
  every LED off.
- Entries past the light's LED count are ignored, so one pattern works on
  lights of different lengths.

The integration stores each colour as HSV (hue 0-359, saturation and value
0-100), not RGB, so a hex code is rounded to the nearest such colour.
format_pattern picks, for each colour of the picture, a hex code that comes
back as the same colour where one exists. Every colour with saturation and
brightness of 50% or more comes back exactly. Some paler or dimmer colours
have no exact hex code: from 20% up they come back within 3 degrees of hue
and 1% of saturation or brightness. Below 20% they can move further, since
hex codes have few steps there, but such colours are too pale or dim for the
change to show.

No Home Assistant imports, so the tests can run without Home Assistant.
"""
from __future__ import annotations

import colorsys
import functools
import itertools
import re
from collections.abc import Mapping

from .paint import Colour, colour_from_rgb

# Words that turn an LED off, besides #000000
OFF_WORDS = frozenset({"off", "-"})
# Written for an LED that is off
OFF_TOKEN = "off"

_HEX = re.compile(r"#?([0-9a-fA-F]{6})")
_REPEAT = re.compile(r"\s*\*\s*")
_SEPARATORS = re.compile(r"[\s,]+")


def rgb_from_colour(colour: Colour) -> tuple[int, int, int]:
    """(hue, saturation, value) to (R, G, B) 0-255, as the card draws the colour."""
    hue, sat, val = colour
    red, green, blue = colorsys.hsv_to_rgb((hue % 360) / 360.0, sat / 100.0, val / 100.0)
    return tuple(int(c * 255 + 0.5) for c in (red, green, blue))  # type: ignore[return-value]


def _distance(a: Colour, b: Colour) -> tuple[int, int]:
    """How far apart two colours are: (value and saturation steps, hue degrees)."""
    hue = abs(a[0] - b[0]) % 360
    return abs(a[1] - b[1]) + abs(a[2] - b[2]), min(hue, 360 - hue)


# Longest pattern text accepted from the action and the card: room for the
# longest lamp the card supports with every LED its own colour (9 characters
# per LED: "#RRGGBB, ")
MAX_PATTERN_LENGTH = 200_000


@functools.lru_cache(maxsize=4096)
def hex_from_colour(colour: Colour) -> str:
    """The #RRGGBB code for colour, chosen so that parsing it gives colour back when possible.

    The plain conversion does not always come back as the same HSV colour, so
    this also tries the codes one step away on each channel and keeps the
    closest.
    """
    base = rgb_from_colour(colour)
    best: tuple[tuple[int, int], int, tuple[int, int, int]] | None = None
    for offset in itertools.product((0, -1, 1), repeat=3):
        rgb = tuple(max(0, min(255, c + o)) for c, o in zip(base, offset))
        back = colour_from_rgb(rgb)
        if back is None:
            continue
        score = (_distance(back, colour), sum(map(abs, offset)), rgb)
        if best is None or score[:2] < best[:2]:
            best = score
        if score[0] == (0, 0):
            break
    rgb = best[2] if best is not None else base
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _parse_colour(token: str) -> Colour | None:
    """One pattern colour to a paint colour; None is off. Raises ValueError."""
    if token.lower() in OFF_WORDS:
        return None
    match = _HEX.fullmatch(token)
    if match is None:
        raise ValueError("not a colour: use #RRGGBB, off or -")
    value = match[1]
    return colour_from_rgb((int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)))


def parse_pattern(text: str, led_count: int) -> dict[int, Colour | None]:
    """A pattern string to a change set for every LED 1 to led_count (colours only)."""
    return parse_pattern_with_motions(text, led_count)[0]


def parse_pattern_with_motions(
    text: str, led_count: int
) -> tuple[dict[int, Colour | None], dict[int, str]]:
    """A pattern string to a change set for every LED 1 to led_count, and LED motions.

    An entry may name a motion after a colon, "#FF0000:flash*3", for lights
    with a motion per LED.  The names are not checked here.

    LEDs the pattern does not reach map to None (off), so the result replaces
    the whole picture. Entries past led_count are ignored. Raises ValueError
    naming the entry (counted from 1) for a malformed one.
    """
    if not isinstance(text, str):
        raise ValueError("the pattern must be text")
    tokens = [t for t in _SEPARATORS.split(_REPEAT.sub("*", text.strip())) if t]
    changes: dict[int, Colour | None] = {}
    motions: dict[int, str] = {}
    led = 1
    for position, token in enumerate(tokens, start=1):
        colour_text, star, count_text = token.partition("*")
        colour_text, colon, motion = colour_text.partition(":")
        motion = motion.strip().lower()
        try:
            if colon and not motion:
                raise ValueError("a motion name is needed after :")
            colour = _parse_colour(colour_text)
            if star:
                if not count_text.isdigit() or int(count_text) < 1:
                    raise ValueError("the repeat count after * must be a whole number, 1 or more")
                count = int(count_text)
            else:
                count = 1
        except ValueError as err:
            raise ValueError(f"entry {position} ({token!r}): {err}") from None
        # Keep checking the rest of the pattern for errors, but stop filling
        # at the end of the lamp (and never expand a huge count).
        for _ in range(min(count, max(0, led_count - led + 1))):
            changes[led] = colour
            if motion and colour is not None:
                motions[led] = motion
            led += 1
    for rest in range(led, led_count + 1):
        changes[rest] = None
    return changes, motions


def format_pattern(
    pixels: Mapping[int, Colour], led_count: int, motions: Mapping[int, str] | None = None
) -> str:
    """The shortest pattern for a picture: runs of one colour become COLOUR*N.

    LEDs with a motion other than still get it after a colon: #FF0000:flash.

    LEDs not in pixels are off. Off LEDs at the end are left out, since the
    pattern turns them off anyway; an empty picture gives "off".
    """
    last = max((led for led in pixels if 1 <= led <= led_count), default=0)
    codes: dict[Colour, str] = {}
    runs: list[list] = []  # [token, count]
    for led in range(1, last + 1):
        colour = pixels.get(led)
        if colour is None:
            token = OFF_TOKEN
        else:
            if colour not in codes:
                codes[colour] = hex_from_colour(colour)
            token = codes[colour]
            motion = (motions or {}).get(led, "still")
            if motion != "still":
                token = f"{token}:{motion}"
        if runs and runs[-1][0] == token:
            runs[-1][1] += 1
        else:
            runs.append([token, 1])
    if not runs:
        return OFF_TOKEN
    return ", ".join(token if count == 1 else f"{token}*{count}" for token, count in runs)
