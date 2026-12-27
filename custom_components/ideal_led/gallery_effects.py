"""Own moving effects for the 20 x 20 lights, drawn by code, and GIF conversion.

Every effect is a loop of MAX_FRAMES frames without a seam: whatever moves,
comes back to its start in a whole number of turns.  The night effects use only
warm colours and change slowly (tests/test_gallery_effects.py checks both).
"""
from __future__ import annotations

import colorsys
import io
import math
import random
from collections.abc import Callable

try:
    from PIL import Image, ImageSequence, UnidentifiedImageError
except ImportError:
    # Home Assistant ships it.  Not a requirement in the manifest: one that
    # can't be installed would stop every light, and only the gallery needs it
    HAS_PILLOW = False
else:
    HAS_PILLOW = True

from .gallery import CURTAIN, MAX_FRAMES, SIZE, TREE, OwnEffect

Rgb = tuple[float, float, float]
Shade = Callable[[float, int, int], Rgb]

MAX_GIF_BYTES = 2_500_000
MAX_GIF_FRAMES = 1000
MAX_GIF_PIXELS = 4_000_000
MAX_GIF_TOTAL = 100_000_000  # frames x pixels: every frame has to be decoded
TAU = math.tau


def _wave(t: float, turns: int, phase: float = 0.0) -> float:
    """0..1, `turns` whole swings per loop."""
    return 0.5 + 0.5 * math.sin(TAU * (turns * t + phase))


def _mix(colour: Rgb, level: float, other: Rgb = (0.0, 0.0, 0.0)) -> Rgb:
    return tuple(o + c * level for c, o in zip(colour, other))


def render(shade: Shade) -> tuple[bytes, ...]:
    frames = []
    for index in range(MAX_FRAMES):
        frame = bytearray()
        for y in range(SIZE):
            for x in range(SIZE):
                frame += bytes(max(0, min(255, round(v * 255))) for v in shade(index / MAX_FRAMES, x, y))
        frames.append(bytes(frame))
    return tuple(frames)


def _near(a: float, b: float) -> float:
    """Distance on a ring of SIZE rows."""
    d = abs(a - b) % SIZE
    return min(d, SIZE - d)


def _snow() -> Shade:
    rng = random.Random(7)
    flakes = [(x, rng.random() * SIZE, rng.choice((1, 1, 2)), rng.uniform(0.5, 1.0))
              for x in range(SIZE) for _ in range(rng.choice((1, 1, 2)))]

    def shade(t: float, x: int, y: int) -> Rgb:
        light = 0.0
        for column, start, turns, bright in flakes:
            sway = column + 0.7 * math.sin(TAU * (t + start / SIZE))
            level = max(0.0, 1 - abs(x - sway)) * max(0.0, 1 - _near(y, start + turns * SIZE * t))
            light = max(light, level * bright)
        ground = 0.55 if y > 18 - math.sin(x / 3.0) else 0.0
        return _mix((0.9, 0.95, 1.0), max(light, ground), (0.0, 0.02, 0.10 * y / SIZE))

    return shade


def _aurora() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        crest = 6 + 2.5 * math.sin(TAU * (x / 20 + t)) + 1.5 * math.sin(TAU * (x / 10 - t))
        depth = y - crest
        level = math.exp(-depth / 5.5) if depth >= 0 else math.exp(depth / 1.2)
        level *= 0.55 + 0.45 * _wave(t, 1, x / 7)
        hue = 0.36 + 0.40 * min(1.0, max(0.0, depth) / 12) + 0.05 * math.sin(TAU * (t + x / 20))
        return tuple(v * level for v in colorsys.hsv_to_rgb(hue, 0.9, 1.0))

    return shade


def _garland() -> Shade:
    colours = [(1.0, 0.1, 0.05), (1.0, 0.65, 0.0), (0.1, 0.9, 0.15), (0.1, 0.35, 1.0), (0.9, 0.1, 0.8)]
    bulbs = [(x, round(top + 2.6 - 0.10 * ((x + shift) % 10 - 4.5) ** 2), colours[(i + row) % 5], (i * 2 + row) % 5)
             for row, (top, shift) in enumerate(((2, 0), (8, 5), (14, 0)))
             for i, x in enumerate(range(0, SIZE, 2))]

    def shade(t: float, x: int, y: int) -> Rgb:
        for bx, by, colour, phase in bulbs:
            if x == bx and by <= y <= by + 1:
                return _mix(colour, 0.25 + 0.75 * _wave(t, 1, phase / 5))
        wire = any(abs(y - (top + 1.6 - 0.10 * ((x + shift) % 10 - 4.5) ** 2)) < 0.5
                   for top, shift in ((2, 0), (8, 5), (14, 0)))
        return (0.0, 0.10, 0.02) if wire else (0.0, 0.0, 0.0)

    return shade


def _tree() -> Shade:
    balls = [(9, 6, 0), (11, 8, 1), (8, 9, 2), (10, 11, 3), (6, 13, 4), (13, 13, 0), (9, 14, 1), (5, 16, 2), (11, 16, 3), (14, 16, 4)]
    colours = [(1.0, 0.1, 0.05), (1.0, 0.75, 0.0), (0.2, 0.5, 1.0), (1.0, 0.2, 0.8), (1.0, 0.95, 0.8)]
    rng = random.Random(3)
    flakes = [(rng.randrange(SIZE), rng.random() * SIZE) for _ in range(14)]

    def shade(t: float, x: int, y: int) -> Rgb:
        if math.hypot(x - 9.5, y - 2) < 1.3:
            return _mix((1.0, 0.8, 0.1), 0.6 + 0.4 * _wave(t, 2))
        for bx, by, kind in balls:
            if x == bx and y == by:
                return _mix(colours[kind], 0.3 + 0.7 * _wave(t, 1, kind / 5))
        if 3 <= y <= 17:
            tier = (y - 3) % 5
            if abs(x - 9.5) <= 0.5 + (y - 3) // 5 * 1.6 + tier * 0.9:
                return (0.0, 0.30 + 0.05 * tier, 0.05)
        if y > 17:
            return (0.35, 0.16, 0.02) if abs(x - 9.5) < 1.5 else (0.45, 0.5, 0.6) if y == 19 else (0.0, 0.0, 0.0)
        light = max(max(0.0, 1 - _near(y, start + SIZE * t)) if x == column else 0.0 for column, start in flakes)
        return _mix((0.6, 0.7, 0.9), light)

    return shade


def _fireworks() -> Shade:
    bursts = [(6, 6, 0.00, 0.98), (14, 8, 0.33, 0.12), (9, 5, 0.66, 0.55)]

    def shade(t: float, x: int, y: int) -> Rgb:
        out = (0.0, 0.0, 0.0)
        for cx, cy, start, hue in bursts:
            age = (t - start) % 1.0
            if age < 0.2:  # the rocket
                level = max(0.0, 1 - math.hypot(x - cx, y - (19 - (19 - cy) * age / 0.2)))
                out = _mix((1.0, 0.7, 0.3), level, out)
            elif age < 0.75:
                life = (age - 0.2) / 0.55
                dx, dy = x - cx, y - cy - 3 * life * life
                radius = math.hypot(dx, dy)
                ray = 0.35 + 0.65 * max(0.0, math.cos(4 * math.atan2(dy, dx))) ** 2
                level = math.exp(-((radius - 7.5 * math.sqrt(life)) / 1.5) ** 2) * (1 - life) * ray
                out = _mix(colorsys.hsv_to_rgb((hue + 0.12 * life) % 1, 0.85, 1.0), level * 1.3, out)
        return out

    return shade


def _stars() -> Shade:
    rng = random.Random(11)
    stars = {(rng.randrange(SIZE), rng.randrange(SIZE)): (rng.random(), rng.choice(
        ((1.0, 1.0, 1.0), (0.7, 0.8, 1.0), (1.0, 0.85, 0.6)))) for _ in range(46)}

    def shade(t: float, x: int, y: int) -> Rgb:
        sky = (0.01, 0.01, 0.07 + 0.05 * y / SIZE)
        # A shooting star crosses in a third of the loop
        along = (x - y * 1.6 + 14) / 34
        trail = t * 3 - (x + 4) / 24
        if abs(y - 3 - x * 0.35) < 0.7 and 0 <= trail < 0.35 and along >= 0:
            return _mix((0.9, 0.95, 1.0), 1 - trail / 0.35, sky)
        if (x, y) in stars:
            phase, colour = stars[(x, y)]
            return _mix(colour, 0.12 + 0.88 * _wave(t, 1, phase) ** 3, sky)
        return sky

    return shade


# -- night light: warm and slow ---------------------------------------------

EMBER: Rgb = (1.0, 0.30, 0.02)
CANDLE: Rgb = (1.0, 0.52, 0.12)


def _warm(level: float, colour: Rgb = CANDLE) -> Rgb:
    return _mix(colour, max(0.0, min(1.0, level)))


def _embers() -> Shade:
    rng = random.Random(5)
    coals = [(rng.uniform(0, 19), rng.uniform(13, 20), rng.random(), rng.uniform(2.0, 3.6)) for _ in range(16)]

    def shade(t: float, x: int, y: int) -> Rgb:
        level = sum((0.35 + 0.65 * _wave(t, 1, phase)) * math.exp(-((x - cx) ** 2 + (y - cy) ** 2) / size ** 2)
                    for cx, cy, phase, size in coals)
        level = 0.85 * level / (1 + 0.5 * level)
        return _warm(level, _mix(EMBER, 1.0, (0.0, 0.18 * min(1.0, level), 0.0)))

    return shade


def _candle() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        lean = 0.4 * math.sin(TAU * t)
        height = 6.0 + 0.4 * math.sin(TAU * (t + 0.4))
        if y >= 14 and abs(x - 9.5) < 2:
            return _warm(0.42 - 0.04 * (y - 14), (1.0, 0.62, 0.25))
        up = (13.5 - y) / height
        centre = 9.5 + lean * max(0.0, up)
        flame = 0.0
        if up > -0.1:
            width = 2.3 * math.sqrt(max(0.05, up + 0.15)) * max(0.12, 1.25 - up)
            flame = math.exp(-((x - centre) / width) ** 2) / (1 + math.exp((up - 1.1) * 5))
        glow = (0.26 + 0.03 * math.sin(TAU * t)) * math.exp(-(math.hypot(x - 9.5, y - 11) / 7.5) ** 2)
        return _warm(max(glow, flame * 0.95), (1.0, 0.50 + 0.08 * flame, 0.08 + 0.10 * flame))

    return shade


def _breath() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        distance = math.hypot(x - 9.5, y - 9.5) / 13.5
        level = (0.30 + 0.45 * _wave(t, 1)) * (1.05 - 0.75 * distance)
        return _warm(level, (1.0, 0.46 - 0.12 * distance, 0.10 - 0.06 * distance))

    return shade


def _fireflies() -> Shade:
    rng = random.Random(23)
    flies = [(rng.uniform(1, 18), rng.uniform(1, 18), rng.random(), rng.random()) for _ in range(13)]

    def shade(t: float, x: int, y: int) -> Rgb:
        level = 0.05
        for cx, cy, phase, path in flies:
            fx = cx + 0.5 * math.sin(TAU * (t + path))
            fy = cy + 0.4 * math.cos(TAU * (t + phase))
            level += 0.56 * _wave(t, 1, phase) * math.exp(-((x - fx) ** 2 + (y - fy) ** 2) / 2.2)
        return _warm(level, (1.0, 0.60, 0.10))

    return shade


def _sunset() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        horizon = 13 + 0.8 * math.sin(TAU * (x / 20 + t))
        sky = math.exp(-((y - horizon) / 6.5) ** 2) * (0.62 + 0.12 * math.sin(TAU * (t + x / 20)))
        sun = 0.30 * math.exp(-(math.hypot(x - 9.5, y - 12.5) / 3.6) ** 2)
        level = min(1.0, sky + sun)
        return _warm(level, (1.0, 0.26 + 0.30 * level, 0.03 + 0.08 * level))

    return shade


# -- the tree: strands hanging from the top, so the columns form a ring ------

def _ring(a: float, b: float) -> float:
    """Distance around the tree, in columns."""
    d = abs(a - b) % SIZE
    return min(d, SIZE - d)


def _spiral() -> Shade:
    bulbs = [(1.0, 0.12, 0.05), (1.0, 0.7, 0.1), (0.1, 0.4, 1.0), (0.9, 0.15, 0.7)]

    def shade(t: float, x: int, y: int) -> Rgb:
        # Two garlands wound around the tree, turning once per loop
        turn = (x / SIZE + y / 10 - t) % 1.0
        band = min(_wrap(turn), _wrap(turn - 0.5))
        level = math.exp(-(band / 0.075) ** 2)
        colour = bulbs[(x + 2 * (y // 2)) % 4]
        return _mix(colour, level, (0.0, 0.10 + 0.05 * _wave(t, 1, y / 20), 0.02))

    return shade


def _wrap(turn: float) -> float:
    turn %= 1.0
    return min(turn, 1 - turn)


def _snowfall() -> Shade:
    rng = random.Random(19)
    flakes = [(x, rng.random() * SIZE, rng.uniform(0.5, 1.0)) for x in range(SIZE) for _ in range(2)]

    def shade(t: float, x: int, y: int) -> Rgb:
        light = 0.0
        for column, start, bright in flakes:
            if column == x:
                down = (y - start - SIZE * t) % SIZE  # 0 at the flake, a short tail above it
                level = max(0.0, 1 - down) if down < 1 else max(0.0, 1 - (SIZE - down) / 3)
                light = max(light, level * bright)
        return _mix((0.85, 0.93, 1.0), light, (0.0, 0.03, 0.12))

    return shade


def _baubles() -> Shade:
    rng = random.Random(4)
    colours = [(1.0, 0.08, 0.05), (1.0, 0.65, 0.05), (0.15, 0.4, 1.0), (1.0, 0.2, 0.75), (1.0, 0.9, 0.7)]
    balls = [((i * 7 + row * 3) % SIZE, 2 + row * 4, colours[(i + row) % 5], rng.random())
             for row in range(5) for i in range(1 + row)]

    def shade(t: float, x: int, y: int) -> Rgb:
        if y == 0:
            return _mix((1.0, 0.85, 0.3), 0.7 + 0.3 * _wave(t, 1))
        out = (0.0, 0.16 + 0.05 * math.sin(x * 2.1 + y * 1.3), 0.03)
        for cx, cy, colour, phase in balls:
            distance = math.hypot(_ring(x, cx), y - cy)
            if distance < 1.6:
                out = _mix(colour, (0.35 + 0.65 * _wave(t, 1, phase)) * math.exp(-(distance / 1.1) ** 2), out)
        return out

    return shade


def _rise() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        # A colour wave from the bottom to the top
        hue = (y / 24 + t + 0.03 * math.sin(TAU * x / SIZE)) % 1.0
        level = 0.45 + 0.55 * _wave(t, 1, y / 20)
        return tuple(v * level for v in colorsys.hsv_to_rgb(hue, 0.95, 1.0))

    return shade


def _twinkle() -> Shade:
    rng = random.Random(31)
    lamps = {(x, y): rng.random() for x in range(SIZE) for y in range(SIZE) if rng.random() < 0.3}

    def shade(t: float, x: int, y: int) -> Rgb:
        base = (0.0, 0.07, 0.02)
        if (x, y) not in lamps:
            return base
        return _mix((1.0, 0.68, 0.25), 0.10 + 0.90 * _wave(t, 1, lamps[(x, y)]) ** 2, base)

    return shade


def _warm_spiral() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        level = 0.16 + 0.55 * (0.5 + 0.5 * math.cos(TAU * (x / SIZE + y / 20 - t))) ** 2
        return _warm(level, (1.0, 0.45, 0.08))

    return shade


def _warm_wave() -> Shade:
    def shade(t: float, x: int, y: int) -> Rgb:
        level = 0.14 + 0.50 * _wave(t, 1, y / 20 + 0.05 * math.sin(TAU * x / SIZE))
        return _warm(level, (1.0, 0.34 + 0.012 * (SIZE - y), 0.05))

    return shade


BOTH = (CURTAIN, TREE)
# key: (name, step, night light, kinds of light, shade)
_EFFECTS: dict[str, tuple[str, int, bool, tuple[str, ...], Callable[[], Shade]]] = {
    "snow": ("Snow", 2, False, (CURTAIN,), _snow),
    "aurora": ("Northern lights", 3, False, BOTH, _aurora),
    "garland": ("Garland", 2, False, (CURTAIN,), _garland),
    "tree": ("Christmas tree", 2, False, (CURTAIN,), _tree),
    "fireworks": ("Fireworks", 2, False, (CURTAIN,), _fireworks),
    "stars": ("Starry sky", 3, False, (CURTAIN,), _stars),
    "spiral": ("Garland spiral", 2, False, (TREE,), _spiral),
    "snowfall": ("Snowfall", 2, False, (TREE,), _snowfall),
    "baubles": ("Baubles", 3, False, (TREE,), _baubles),
    "rise": ("Rising wave", 2, False, (TREE,), _rise),
    "twinkle": ("Warm lights", 3, False, BOTH, _twinkle),
    "embers": ("Embers", 4, True, BOTH, _embers),
    "candle": ("Candle", 3, True, (CURTAIN,), _candle),
    "breath": ("Warm breath", 4, True, BOTH, _breath),
    "fireflies": ("Fireflies", 5, True, BOTH, _fireflies),
    "sunset": ("Sunset", 5, True, (CURTAIN,), _sunset),
    "warm_spiral": ("Warm spiral", 5, True, (TREE,), _warm_spiral),
    "warm_wave": ("Warm wave", 5, True, (TREE,), _warm_wave),
}
NIGHT_KEYS = {key: effect[3] for key, effect in _EFFECTS.items() if effect[2]}


def generated_effects() -> dict[str, OwnEffect]:
    """Draw every effect.  Takes a moment: run it in the executor."""
    return {
        key: OwnEffect(name, render(make()), step, night, kinds=kinds)
        for key, (name, step, night, kinds, make) in _EFFECTS.items()
    }


# -- pictures ---------------------------------------------------------------

def effect_from_gif(data: bytes, name: str) -> OwnEffect:
    """A GIF as an own effect: its middle square, 20 x 20, at most MAX_FRAMES frames.

    ValueError when it is not a usable GIF.
    """
    if len(data) > MAX_GIF_BYTES:
        raise ValueError("the file is too big: 2.5 MB at most")
    try:
        with Image.open(io.BytesIO(data), formats=("GIF",)) as image:
            count = getattr(image, "n_frames", 1)
            pixels = image.width * image.height
            if count > MAX_GIF_FRAMES or pixels > MAX_GIF_PIXELS or count * pixels > MAX_GIF_TOTAL:
                raise ValueError("the GIF is too big: too many frames or pixels")
            keep = min(count, MAX_FRAMES)
            wanted = [index * count // keep for index in range(keep)]
            side = min(image.size)
            left, top = (image.width - side) // 2, (image.height - side) // 2
            frames, duration = [], 0
            for index, frame in enumerate(ImageSequence.Iterator(image)):
                duration += frame.info.get("duration", 0) or 100
                if index in wanted:
                    rgba = frame.convert("RGBA").crop((left, top, left + side, top + side))
                    black = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
                    small = Image.alpha_composite(black, rgba).convert("RGB")
                    frames.append(small.resize((SIZE, SIZE), Image.Resampling.BOX).tobytes())
                if index == wanted[-1]:
                    break
    except (UnidentifiedImageError, OSError, SyntaxError, EOFError, Image.DecompressionBombError) as err:
        raise ValueError("not a GIF, or a damaged one") from err
    if len(frames) == 1:
        frames *= 2  # a still picture: the light wants an animation
    step = max(1, min(10, round(duration * count / (wanted[-1] + 1) / keep / 100)))
    return OwnEffect(name, tuple(frames), step, removable=True)


def thumbnail(effect: OwnEffect) -> bytes:
    """The effect as an animated WebP, for the card."""
    images = [Image.frombytes("RGB", (SIZE, SIZE), frame) for frame in effect.frames]
    out = io.BytesIO()
    images[0].save(out, "WEBP", save_all=True, append_images=images[1:], lossless=True,
                   duration=effect.step * 100, loop=0)
    return out.getvalue()
