"""Pure tests of the paint model and packet builders (paint.py, pattern.py)."""
from __future__ import annotations

import random

import pytest

try:
    from custom_components.ideal_led import paint, pattern
except ImportError:  # no Home Assistant: the bare package from conftest
    from ideal_led import paint, pattern


def test_type2_pixel_packet_matches_probe():
    # Sent to ISP-ABE09B by hand: LED index 0 red, steady, speed 100, light 100
    packet = paint.type2_pixel_packet(1, (0, 100, 100), paint.Motion())
    assert packet.hex(" ") == "0d 44 4f 4f 44 01 00 00 02 64 ff 00 00 64 00 00"


def test_type2_pixel_packet_position_is_16_bit_big_endian():
    packet = paint.type2_pixel_packet(300, (240, 100, 100), paint.Motion())
    assert packet[6:8] == bytes([0x01, 0x2B])  # index 299


def test_type2_off_is_black():
    packet = paint.type2_pixel_packet(5, None, paint.Motion())
    assert packet[10:13] == bytes(3)


def test_type2_brightness_scales_colour_and_light_byte():
    packet = paint.type2_pixel_packet(1, (0, 100, 50), paint.Motion())
    assert packet[10] == 127 and packet[13] == 50
    packet = paint.type2_pixel_packet(1, (0, 100, 100), paint.Motion(), scale=0.5)
    assert packet[10] == 127 and packet[13] == 50


def test_type2_motion_modes_and_speed():
    flash = paint.type2_pixel_packet(1, (0, 100, 100), paint.Motion(name="flash", speed=30))
    breathe = paint.type2_pixel_packet(1, (0, 100, 100), paint.Motion(name="breathe", speed=30))
    still = paint.type2_pixel_packet(1, (0, 100, 100), paint.Motion(name="still", speed=30))
    assert (flash[8], flash[9]) == (0, 30)
    assert (breathe[8], breathe[9]) == (1, 30)
    assert (still[8], still[9]) == (2, 100)


def test_type2_session_packets():
    assert paint.type2_enter_packet().hex(" ") == "04 44 45 4e 00" + " 00" * 11
    assert paint.type2_exit_packet().hex(" ") == "05 44 53 54 4f 50 01" + " 00" * 9
    assert paint.type2_exit_packet(keep=False)[6] == 0


def test_type2_leds_to_send():
    assert paint.type2_leds_to_send({1: (0, 0, 1)}, {3: None, 2: (0, 0, 1)}, 5, full=False) == [2, 3]
    assert paint.type2_leds_to_send({}, {}, 4, full=True) == [1, 2, 3, 4]
    # Changes past the LED count are dropped
    assert paint.type2_leds_to_send({}, {9: None}, 4, full=False) == []


def test_type1_frame_data_is_grb_column_major():
    columns, rows = 2, 3
    pixels = {1: (0, 100, 100), 4: (120, 100, 100)}  # LED 1 red, LED 4 (column 1, row 0) green
    data = paint.type1_frame_data(pixels, columns, rows)
    assert len(data) == columns * rows * 3
    assert data[0:3] == bytes([0, 255, 0])  # G R B of red
    assert data[9:12] == bytes([255, 0, 0])  # G R B of green
    assert data[3:9] == bytes(6)


def test_type1_packets():
    assert paint.type1_upload_start_packet(1200).hex(" ") == "07 44 41 54 53 01 04 b0" + " 00" * 8
    assert paint.type1_upload_end_packet().hex(" ") == "05 44 41 54 43 50" + " 00" * 10
    assert paint.type1_mode_packet(paint.Motion(name="move_up"))[5] == 5


def test_upload_frames_issue48_sizes():
    data = bytes(range(256)) * 4 + bytes(176)  # 1200 bytes
    large = paint.upload_frames(data, 247)
    assert len(large) == 13
    assert all(len(f) == 98 for f in large)
    assert large[-1][0] == 1200 - 12 * 96 + 1 == 0x31  # as issue #48 saw
    assert large[3][1] == 3
    small = paint.upload_frames(data, 23)
    assert len(small) == 67 and all(len(f) == 20 for f in small)
    assert b"".join(bytes(f[2:2 + f[0] - 1]) for f in small) == data


def test_type1_grids():
    assert paint.TYPE1_GRIDS[0x0D] == (20, 20)
    assert paint.TYPE1_GRIDS[0x1B] == (64, 16)
    assert max(c * r for c, r in paint.TYPE1_GRIDS.values()) <= paint.TYPE1_MAX_LEDS


def test_motion_validation():
    motion = paint.Motion()
    assert motion.updated({"name": "breathe"}, paint.TYPE2_DOOD).name == "breathe"
    with pytest.raises(ValueError):
        motion.updated({"name": "move_up"}, paint.TYPE2_DOOD)
    with pytest.raises(ValueError):
        motion.updated({"name": "breathe"}, paint.TYPE1_FRAME)
    assert motion.updated({"speed": 500}).speed == 100
    assert paint.Motion.from_dict({"name": "bogus", "speed": 20}, paint.TYPE1_FRAME) == paint.Motion(speed=20)


def test_apply_changes_and_lists():
    pixels = {1: (0, 100, 100)}
    new, effective = paint.apply_changes(pixels, {1: (0, 100, 100), 2: (10, 10, 10), 3: None})
    assert new == {1: (0, 100, 100), 2: (10, 10, 10)}
    assert effective == {2: (10, 10, 10)}  # LED 3 was already off
    assert paint.pixels_from_list(paint.pixels_to_list(new)) == new
    assert paint.pixels_from_list([[1, 2], "x", [0, 1, 1, 1], [5, 0, 0, 0]]) == {}
    with pytest.raises(ValueError):
        paint.changes_from_list([[31, 0, 0, 50]], 30)


def test_parse_leds():
    assert paint.parse_leds("1-3, 5", 10) == {1, 2, 3, 5}
    assert paint.parse_leds("", 3) == {1, 2, 3}
    with pytest.raises(ValueError):
        paint.parse_leds("0", 10)
    with pytest.raises(ValueError):
        paint.parse_leds("11", 10)


def test_pattern_round_trip():
    rng = random.Random(1)
    for _ in range(50):
        count = rng.randint(1, 60)
        pixels = {}
        for led in range(1, count + 1):
            if rng.random() < 0.7:
                pixels[led] = paint.colour_from_rgb([rng.randint(0, 255) for _ in range(3)])
        pixels = {k: v for k, v in pixels.items() if v is not None}
        text = pattern.format_pattern(pixels, count)
        parsed = pattern.parse_pattern(text, count)
        again = {led: c for led, c in parsed.items() if c is not None}
        assert set(again) == set(pixels)
