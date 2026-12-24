"""Patterns in palettes, and the speed setting."""
from __future__ import annotations

import pytest

try:
    from custom_components.ideal_led import gallery, gallery_patterns
except ImportError:
    from ideal_led import gallery, gallery_patterns


@pytest.mark.parametrize("pattern", gallery_patterns.PATTERNS)
@pytest.mark.parametrize("palette", ["ice", "rainbow", "ukraine"])
def test_pattern_loops_and_fills_the_top(pattern, palette) -> None:
    effect = gallery_patterns.make(f"{pattern}.{palette}")
    frames = effect.frames
    assert len(frames) == gallery.MAX_FRAMES and {len(frame) for frame in frames} == {gallery.FRAME_BYTES}
    steps = [sum(abs(a - b) for a, b in zip(frames[i - 1], frames[i])) for i in range(len(frames))]
    assert min(steps) > 0
    # The seam, last frame to first, is a step like the others
    assert steps[0] <= 1.6 * max(steps[1:])
    # The top five rows are lit in every frame (a tree looked bald)
    assert min(sum(frame[:300]) / 300 for frame in frames) > 8


def test_keys() -> None:
    own = gallery_patterns.OwnEffects({"snow": "x"})
    assert "snow" in own and "spiral.ice" in own
    assert not {"spiral", "spiral.x", "x.ice", "spiral.ice.y", ""} & {k for k in ("spiral", "spiral.x", "x.ice", "spiral.ice.y", "") if k in own}
    assert own.get("snow") == "x" and own.get("x.ice") is None
    gallery.check_show(gallery.GalleryShow(("my:spiral.ice", "50"), 60), own)
    with pytest.raises(gallery.GalleryError):
        gallery.check_show(gallery.GalleryShow(("my:spiral.x",)), own)


@pytest.mark.parametrize(("speed", "frames", "step"), [(1, 20, 8), (25, 20, 4), (50, 20, 2), (75, 20, 1), (100, 10, 1)])
def test_speed(speed, frames, step) -> None:
    effect = gallery.paced(gallery.OwnEffect("x", (b"",) * 20, 2), speed)
    assert (len(effect.frames), effect.step) == (frames, step)


def test_speed_keeps_enough_frames_and_the_night() -> None:
    assert len(gallery.paced(gallery.OwnEffect("x", (b"",) * 8, 1), 100).frames) == gallery.MIN_FRAMES
    assert len(gallery.paced(gallery.OwnEffect("x", (b"",) * 2, 1), 100).frames) == 2
    night = gallery.OwnEffect("x", (b"",) * 20, 4, night=True)
    assert gallery.paced(night, 100) is night
