"""Own moving effects made on demand: any pattern in any palette.

An own effect key "pattern.palette", such as "spiral.ice", needs no storage.
Every pattern loops without a seam, fills the light from top to bottom, and
closes around a tree (column 20 meets column 1).
"""
from __future__ import annotations

import functools
import math
import random
from collections.abc import Callable

from .gallery import SIZE, OwnEffect
from .gallery_effects import Rgb, Shade, render

TAU = math.tau

# key: (name, colours)
PALETTES: dict[str, tuple[str, tuple[tuple[int, int, int], ...]]] = {
    "ice": ("Winter night", ((10, 40, 200), (60, 150, 255), (200, 230, 255))),
    "aurora": ("Northern lights", ((0, 220, 80), (0, 170, 160), (110, 30, 220))),
    "xmas": ("Christmas", ((230, 0, 0), (0, 170, 20), (255, 170, 40))),
    "rainbow": ("Rainbow", ((255, 0, 0), (255, 110, 0), (255, 210, 0), (0, 220, 0), (0, 200, 220), (0, 50, 255), (160, 0, 255))),
    "fire": ("Fireplace", ((255, 40, 0), (255, 110, 0), (255, 190, 40))),
    "party": ("Fireworks", ((255, 190, 40), (255, 0, 120), (40, 90, 255))),
    "candy": ("Candy cane", ((255, 0, 20), (255, 220, 210), (255, 60, 110))),
    "ukraine": ("Ukraine", ((0, 90, 255), (255, 200, 0))),
    "ocean": ("Ocean", ((0, 60, 220), (0, 180, 200), (40, 255, 200))),
    "forest": ("Forest", ((0, 130, 10), (90, 200, 0), (220, 220, 40))),
    "sunset": ("Sunset", ((255, 60, 0), (255, 0, 90), (120, 0, 200))),
    "neon": ("Neon", ((0, 220, 255), (255, 0, 200), (120, 0, 255))),
    "lavender": ("Lavender", ((150, 60, 255), (230, 120, 255), (80, 60, 220))),
    "gold": ("Gold", ((255, 150, 10), (255, 210, 90), (255, 235, 180))),
    "ruby": ("Ruby", ((255, 0, 30), (150, 0, 40), (255, 80, 60))),
    "emerald": ("Emerald", ((0, 200, 60), (0, 120, 90), (200, 220, 60))),
    "flamingo": ("Flamingo", ((255, 40, 150), (255, 140, 60), (255, 220, 80))),
    "sweets": ("Sweets", ((255, 80, 160), (80, 220, 255), (255, 230, 80), (120, 255, 120))),
    "silver": ("Frost", ((170, 200, 255), (255, 255, 255), (90, 120, 200))),
}


class _Palette:
    def __init__(self, colours: tuple[tuple[int, int, int], ...]) -> None:
        self.colours: list[Rgb] = [tuple(v / 255 for v in colour) for colour in colours]

    def at(self, place: float, level: float = 1.0) -> Rgb:
        """The colour at a place on the ring of colours, 0..1."""
        place = (place % 1.0) * len(self.colours)
        index = int(place) % len(self.colours)
        part = place - int(place)
        a, b = self.colours[index], self.colours[(index + 1) % len(self.colours)]
        return tuple((p + (q - p) * part) * level for p, q in zip(a, b))

    def pick(self, index: int, level: float = 1.0) -> Rgb:
        return tuple(v * level for v in self.colours[index % len(self.colours)])


def _wave(turn: float) -> float:
    return 0.5 + 0.5 * math.sin(TAU * turn)


def _ring(a: float, b: float) -> float:
    d = abs(a - b) % SIZE
    return min(d, SIZE - d)


def _lighter(a: Rgb, b: Rgb) -> Rgb:
    return tuple(max(p, q) for p, q in zip(a, b))


def _spiral(pal: _Palette) -> Shade:
    def shade(t, x, y):
        turn = (x / SIZE + y / 10 - t) % 1.0 * 2
        near = min(turn % 1.0, 1 - turn % 1.0)
        band = int(turn + 0.5) % 2
        return _lighter(pal.pick(band, math.exp(-(near / 0.17) ** 2)), pal.pick(2, 0.16))
    return shade


def _rise(pal: _Palette) -> Shade:
    def shade(t, x, y):
        return pal.at(y / 22 + t + 0.04 * math.sin(TAU * x / SIZE), 0.55 + 0.45 * _wave(2 * (y / SIZE + t)))
    return shade


def _drops(pal: _Palette) -> Shade:
    rng = random.Random(8)
    drops = [(x, rng.random() * SIZE, rng.randrange(7)) for x in range(SIZE) for _ in range(2)]

    def shade(t, x, y):
        out = pal.pick(0, 0.10)
        for column, start, colour in drops:
            if column == x:
                behind = (start + SIZE * t - y) % SIZE
                if behind < 6:
                    out = _lighter(out, pal.pick(colour, (1 - behind / 6) ** 1.5))
        return out
    return shade


def _twinkle(pal: _Palette) -> Shade:
    rng = random.Random(12)
    lamps = {(x, y): (rng.random(), rng.randrange(7), rng.choice((1, 1, 2)))
             for x in range(SIZE) for y in range(SIZE) if rng.random() < 0.45}

    def shade(t, x, y):
        base = pal.pick(0, 0.12)
        if (x, y) not in lamps:
            return base
        phase, colour, turns = lamps[(x, y)]
        return _lighter(base, pal.pick(colour, _wave(turns * t + phase) ** 2))
    return shade


def _plasma(pal: _Palette) -> Shade:
    def shade(t, x, y):
        a = TAU * x / SIZE
        value = math.sin(a + TAU * t) + math.sin(TAU * y / 14 - TAU * t) + math.sin(2 * a - TAU * y / 25 + TAU * t)
        return pal.at(value / 5, 0.60 + 0.40 * math.sin(value * 2.2))
    return shade


def _rings(pal: _Palette) -> Shade:
    def shade(t, x, y):
        down = y / SIZE - t
        return pal.at(down, 0.10 + 0.90 * _wave(3 * down) ** 2)
    return shade


def _diamonds(pal: _Palette) -> Shade:
    def shade(t, x, y):
        d = abs(x % 10 - 4.5) + abs((y + SIZE * t) % 10 - 5)
        return pal.at(d / 10 + t, 0.15 + 0.85 * max(0.0, math.cos(d / 10 * TAU)))
    return shade


def _candy(pal: _Palette) -> Shade:
    count = len(pal.colours)

    def shade(t, x, y):
        place = (2 * x / SIZE + y / 12 - t) % 1.0 * count
        edge = min(place % 1.0, 1 - place % 1.0)
        return pal.pick(int(place), 0.45 + 0.55 * min(1.0, edge * 5))
    return shade


def _comets(pal: _Palette) -> Shade:
    def shade(t, x, y):
        out = pal.pick(2, 0.22)
        for comet in range(4):
            head = (t + comet / 4) % 1.0
            # Winding down the tree: how far behind the head this LED is on the thread
            for lap in range(-1, 3):
                along = (x / SIZE + lap) / 2
                behind = (head - along) % 1.0
                if behind < 0.35 and abs(y - along * SIZE) < 1.6:
                    out = _lighter(out, pal.pick(comet, (1 - behind / 0.35) ** 2 * (1 - abs(y - along * SIZE) / 2)))
        return out
    return shade


def _sparks(pal: _Palette) -> Shade:
    rng = random.Random(77)
    sparks = {(rng.randrange(SIZE), rng.randrange(SIZE)): rng.random() for _ in range(85)}

    def shade(t, x, y):
        base = pal.at(y / 40 + x / SIZE + t, 0.45)
        if (x, y) in sparks:
            age = (t - sparks[(x, y)]) % 1.0
            if age < 0.3:
                white = 1 - age / 0.3
                return tuple(b + (1 - b) * white for b in base)
        return base
    return shade


def _flames(pal: _Palette) -> Shade:
    def shade(t, x, y):
        a = TAU * x / SIZE
        up = (SIZE - y) / SIZE
        tongue = 0.78 + 0.14 * math.sin(2 * a + TAU * t) + 0.12 * math.sin(3 * a - TAU * 2 * t)
        flicker = 0.10 * math.sin(TAU * (3 * t + y / 6) + 4 * a)
        heat = max(0.0, min(1.0, (tongue - up) * 1.5 + flicker + 0.15))
        colours = pal.colours
        place = heat * (len(colours) - 1)
        index = min(int(place), len(colours) - 2)
        part = place - index
        level = 0.32 + 0.68 * min(1.0, heat * 2)
        return tuple((p + (q - p) * part) * level for p, q in zip(colours[index], colours[index + 1]))
    return shade


def _sky(pal: _Palette) -> Shade:
    def shade(t, x, y):
        a = TAU * x / SIZE
        fold = math.sin(a + TAU * t) + 0.6 * math.sin(3 * a - TAU * t)
        level = 0.38 + 0.62 * _wave(0.45 * fold + y / 34)
        return pal.at(y / 30 + 0.16 * fold, level)
    return shade


def _bursts(pal: _Palette) -> Shade:
    centres = [(3, 5, 0.0), (10, 11, 0.25), (16, 6, 0.5), (6, 15, 0.75)]

    def shade(t, x, y):
        out = pal.pick(2, 0.22)
        for index, (cx, cy, start) in enumerate(centres):
            age = (t - start) % 1.0
            if age < 0.7:
                life = age / 0.7
                radius = math.hypot(_ring(x, cx), y - cy)
                level = math.exp(-((radius - 8 * math.sqrt(life)) / 1.4) ** 2) * (1 - life)
                level = max(level, (1 - life * 4) * math.exp(-(radius / 1.5) ** 2) if life < 0.25 else 0.0)
                out = _lighter(out, pal.pick(index, min(1.0, 1.4 * level)))
        return out
    return shade


def _bars(pal: _Palette) -> Shade:
    rng = random.Random(3)
    bars = [(rng.random(), rng.random()) for _ in range(SIZE // 2)]

    def shade(t, x, y):
        a, b = bars[x // 2]
        height = SIZE * (0.35 + 0.35 * _wave(2 * t + a) + 0.30 * _wave(3 * t + b))
        up = SIZE - y
        return pal.at(up / 26 + x / SIZE, 1.0 if up <= height else 0.30)
    return shade


def _zigzag(pal: _Palette) -> Shade:
    def shade(t, x, y):
        tooth = abs(x % 10 - 5) * 0.8
        place = (y + tooth) / SIZE + t
        return pal.at(place, 0.20 + 0.80 * _wave(3 * place) ** 1.5)
    return shade


PATTERNS: dict[str, tuple[str, Callable[[_Palette], Shade]]] = {
    "spiral": ("Spiral", _spiral),
    "rise": ("Rising wave", _rise),
    "drops": ("Drops", _drops),
    "twinkle": ("Lights", _twinkle),
    "plasma": ("Plasma", _plasma),
    "rings": ("Rings", _rings),
    "diamonds": ("Diamonds", _diamonds),
    "candy": ("Stripes", _candy),
    "comets": ("Comets", _comets),
    "sparks": ("Sparks", _sparks),
    "flames": ("Flames", _flames),
    "sky": ("Aurora", _sky),
    "bursts": ("Bursts", _bursts),
    "bars": ("Equalizer", _bars),
    "zigzag": ("Zigzag", _zigzag),
}


def split(key: str) -> tuple[str, str] | None:
    pattern, dot, palette = key.partition(".")
    return (pattern, palette) if dot and pattern in PATTERNS and palette in PALETTES else None


@functools.lru_cache(maxsize=60)
def make(key: str) -> OwnEffect:
    """Draw "pattern.palette".  Takes a moment: run it in the executor."""
    pattern, palette = split(key)
    name, draw = PATTERNS[pattern]
    label, colours = PALETTES[palette]
    return OwnEffect(f"{name} · {label}", render(draw(_Palette(colours))), step=2)


class OwnEffects(dict):
    """The stored and drawn effects by key, and the patterns, which are made when asked for."""

    def __contains__(self, key: object) -> bool:
        return super().__contains__(key) or (isinstance(key, str) and split(key) is not None)

    def get(self, key, default=None):
        if super().__contains__(key):
            return self[key]
        return make(key) if key in self else default
