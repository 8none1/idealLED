"""The gallery protocol and rules (pure, no Home Assistant)."""
from __future__ import annotations

import pytest

try:
    from custom_components.ideal_led import gallery
except ImportError:
    from ideal_led import gallery

GalleryShow = gallery.GalleryShow


def test_packets_are_the_apps() -> None:
    assert gallery.anim_packet(50) == bytes.fromhex("05 414e494d 32").ljust(16, b"\0")
    assert gallery.play_start_packet(3) == bytes.fromhex("05 504c4159 03").ljust(16, b"\0")
    assert gallery.play_end_packet() == b"\x05PLACP".ljust(16, b"\0")
    assert gallery.many_start_packet(10, 5, 12000) == bytes.fromhex("08 4d414e59 0a05 2ee0").ljust(16, b"\0")
    assert gallery.many_end_packet() == b"\x05MANCP".ljust(16, b"\0")


def test_builtin_ids_follow_the_apps_order() -> None:
    ids = gallery.BUILTIN_IDS
    assert len(ids) == 57 and set(ids) == set(range(1, 58))
    # The heart, the rainbow heart and the smiley, by their place in the app
    assert (ids[19], ids[20], ids[47]) == (49, 50, 20)


@pytest.mark.parametrize("show", [
    GalleryShow(("50",)),
    GalleryShow(("my:snow",)),
    GalleryShow(("50", "20")),
    GalleryShow(("50", "20"), 15),
    GalleryShow(("50", "my:snow"), 60),
])
def test_playable(show) -> None:
    gallery.check_show(show, {"snow"})


@pytest.mark.parametrize("show", [
    GalleryShow(()),
    GalleryShow(("58",)),
    GalleryShow(("0",)),
    GalleryShow(("x",)),
    GalleryShow(("my:gone",)),
    GalleryShow(("50", "20"), 14),
    GalleryShow(("50", "my:snow")),
    GalleryShow(("50", "my:snow"), 59),
    GalleryShow(("50",) * 58),
])
def test_not_playable(show) -> None:
    with pytest.raises(gallery.GalleryError):
        gallery.check_show(show, {"snow"})


def test_show_storage() -> None:
    show = GalleryShow(("50", "my:snow"), 60, "Party")
    assert GalleryShow.from_dict(show.to_dict()) == show
    for damaged in (None, {}, {"items": 5}, {"items": ["1"], "interval": "x"}, "x"):
        assert GalleryShow.from_dict(damaged) is None


def test_device_data_is_grb_by_column() -> None:
    frame = bytearray(gallery.FRAME_BYTES)
    frame[(3 * 20 + 1) * 3:(3 * 20 + 1) * 3 + 3] = bytes((255, 0, 128))  # row 3, column 1
    effect = gallery.OwnEffect("x", (bytes(frame),))
    data = gallery.device_data(effect)
    at = (1 * 20 + 3) * 3
    assert len(data) == 1200
    assert data[at] == 0 and data[at + 1] == 255 and 0 < data[at + 2] < 128
    mirrored = gallery.device_data(effect, mirror=True)
    assert mirrored[(18 * 20 + 3) * 3 + 1] == 255
