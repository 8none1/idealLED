"""The drawn effects and the GIF conversion."""
from __future__ import annotations

import io

import pytest

Image = pytest.importorskip("PIL.Image")

try:
    from custom_components.ideal_led import gallery, gallery_effects
except ImportError:
    from ideal_led import gallery, gallery_effects

EFFECTS = gallery_effects.generated_effects()


def _changes(effect):
    """The largest change of any channel between neighbours, also last to first."""
    frames = effect.frames
    return [max(abs(a - b) for a, b in zip(frames[i - 1], frames[i])) for i in range(len(frames))]


@pytest.mark.parametrize("key", EFFECTS)
def test_effect_fits_the_light_and_moves(key) -> None:
    effect = EFFECTS[key]
    assert len(effect.frames) == gallery.MAX_FRAMES
    assert {len(frame) for frame in effect.frames} == {gallery.FRAME_BYTES}
    assert 1 <= effect.step <= 10
    assert max(max(frame) for frame in effect.frames) > 120
    assert max(_changes(effect)) > 5


@pytest.mark.parametrize("key", gallery_effects.NIGHT_KEYS)
def test_night_effects_are_warm_and_soft(key) -> None:
    effect = EFFECTS[key]
    assert effect.night
    for frame in effect.frames:
        for at in range(0, len(frame), 3):
            red, green, blue = frame[at:at + 3]
            assert red >= green >= blue
    # A flash would jump by most of the range
    assert max(_changes(effect)) <= 48
    # No flicker of the whole curtain either
    means = [sum(frame) / len(frame) for frame in effect.frames]
    assert max(abs(means[i - 1] - means[i]) for i in range(len(means))) <= 8


def _gif(frames, **options) -> bytes:
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], **options)
    return out.getvalue()


def test_gif_is_cropped_and_thinned() -> None:
    frames = []
    for index in range(50):
        image = Image.new("RGB", (80, 40), (255, 0, 0))
        image.paste((0, index * 5, 0), (20, 0, 60, 40))
        frames.append(image)
    effect = gallery_effects.effect_from_gif(_gif(frames, duration=40), "x")
    assert len(effect.frames) == gallery.MAX_FRAMES and effect.removable
    # 50 x 40 ms over 20 frames is 100 ms each
    assert effect.step == 1
    assert all(max(frame[0::3]) == 0 for frame in effect.frames)  # the red sides are gone
    assert effect.frames[-1][1] > effect.frames[0][1]


def test_still_and_transparent_gif() -> None:
    image = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    image.paste((0, 200, 0, 255), (0, 0, 10, 20))
    effect = gallery_effects.effect_from_gif(_gif([image]), "x")
    assert len(effect.frames) == 2
    assert effect.frames[0][1] == 200 and effect.frames[0][19 * 3:20 * 3] == bytes(3)


@pytest.mark.parametrize("data", [b"", b"GIF89a", b"not a gif", b"\x89PNG\r\n\x1a\n", _gif([Image.new("P", (30, 30))] )[:40]])
def test_bad_gif(data) -> None:
    with pytest.raises(ValueError):
        gallery_effects.effect_from_gif(data, "x")


def test_big_gif() -> None:
    with pytest.raises(ValueError, match="too big"):
        gallery_effects.effect_from_gif(bytes(gallery_effects.MAX_GIF_BYTES + 1), "x")


def test_thumbnail_is_animated() -> None:
    with Image.open(io.BytesIO(gallery_effects.thumbnail(EFFECTS["snow"]))) as image:
        assert image.size == (20, 20) and image.n_frames == gallery.MAX_FRAMES


def test_gif_frames_times_pixels_are_limited(monkeypatch) -> None:
    """Each may be fine alone: 1000 frames of 4 megapixels fit into 2.5 MB."""
    gif = _gif([Image.new("RGB", (80, 40), (0, index * 5, 0)) for index in range(50)])
    monkeypatch.setattr(gallery_effects, "MAX_GIF_TOTAL", 50 * 80 * 40)
    assert gallery_effects.effect_from_gif(gif, "x")
    monkeypatch.setattr(gallery_effects, "MAX_GIF_TOTAL", 50 * 80 * 40 - 1)
    with pytest.raises(ValueError, match="too big"):
        gallery_effects.effect_from_gif(gif, "x")


def test_gif_is_read_only_as_far_as_needed(monkeypatch) -> None:
    gif = _gif([Image.new("RGB", (30, 30), (0, index * 5, 0)) for index in range(39)], duration=100)
    read = []
    real = gallery_effects.ImageSequence.Iterator

    def counting(image):
        for frame in real(image):
            read.append(1)
            yield frame

    monkeypatch.setattr(gallery_effects.ImageSequence, "Iterator", counting)
    effect = gallery_effects.effect_from_gif(gif, "x")
    assert len(read) == 38  # 19 * 39 // 20 is the last one wanted
    assert effect.step == 2  # 39 x 100 ms over 20 frames
