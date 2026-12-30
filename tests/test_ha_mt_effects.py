"""The MT- trees' own effects (issue #86).

These lights use the TYPE1 framing, key and characteristic, and the same
on/off, colour and brightness commands, but one byte for an effect
(05 'EFFE' n) instead of TYPE1's EFF colour frames.  Their animated gallery
(05 'ANIM' n) has brightness but no speed.  Both come from the "Magical LED"
APK as decompiled in #86, and were confirmed on the tree itself.
"""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402

from test_ha_paint import (  # noqa: E402, F401
    TYPE1_ADVERT,
    FakeLight,
    _setup,
    _stop,
    auto_enable_custom_integrations,
)

MT_ADVERT = {0x5254: bytes.fromhex("005603")}


def _bodies(fake, name: bytes):
    """The payload byte of each packet with this command name."""
    return [p[1 + len(name)] for p in fake.cmd_packets(name)]


async def test_an_mt_tree_is_type1_with_its_own_effects(hass: HomeAssistant):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        assert instance._command_type == "TYPE1"
        assert instance.uses_mt_commands
        effects = instance.effect_list
        assert "Hot Wheels" in effects
        assert "Animation 25" in effects
        # TYPE1's own effect names are not offered on these lights
        assert "Effect 01" not in effects
    finally:
        _stop(patches)


async def test_an_effect_sends_effe_then_light_and_speed(hass: HomeAssistant):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        await instance.set_effect("Meteor", 255)
        assert fake.names() == ["EFFE", "LIGHT", "SPEED"]
        assert _bodies(fake, b"EFFE") == [3]
        assert fake.cmd_packets(b"EFFE")[0][0] == 5  # the length byte
        assert instance.effect == "Meteor"
    finally:
        _stop(patches)


async def test_an_animation_sends_anim_and_no_speed(hass: HomeAssistant):
    """The app has no speed slider for the animations either."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        await instance.set_effect("Animation 07", 128)
        assert fake.names() == ["ANIM", "LIGHT"]
        assert _bodies(fake, b"ANIM") == [7]
    finally:
        _stop(patches)


async def test_the_usual_type1_lights_are_untouched(hass: HomeAssistant):
    """A tree on the usual advert still gets the EFF colour frames."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        assert not instance.uses_mt_commands
        assert "Effect 01" in instance.effect_list
        assert "Hot Wheels" not in instance.effect_list
        await instance.set_effect("Effect 01", 255)
        assert "EFF" in fake.names()
        assert fake.cmd_packets(b"EFFE") == []
    finally:
        _stop(patches)


async def test_a_forced_command_set_wins(hass: HomeAssistant):
    """Forcing TYPE2 on an MT light gives the TYPE2 effects, not these."""
    fake = FakeLight()
    entry, instance, patches = await _setup(
        hass, MT_ADVERT, fake, options={"command_set": "type2"}
    )
    try:
        assert instance._command_type == "TYPE2"
        assert not instance.uses_mt_commands
        assert "Hot Wheels" not in instance.effect_list
    finally:
        _stop(patches)


async def test_an_image_sends_imag_then_mode(hass: HomeAssistant):
    """IMAG shows nothing on its own: the app follows it with MODE 40 ms later."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        await instance.paint_leds({}, motion=instance.updated_paint_motion({"name": "move_left"}))
        fake.writes.clear()
        await instance.set_effect("Image 02", 255)
        assert fake.names() == ["IMAG", "MODE", "LIGHT", "SPEED"]
        assert _bodies(fake, b"IMAG") == [2]
        # The picture's own motion, not a second setting: move_left is MODE 3
        assert _bodies(fake, b"MODE") == [3]
        assert instance.effect == "Image 02"
    finally:
        _stop(patches)


async def test_changing_the_motion_under_a_picture_sends_mode_alone(hass: HomeAssistant):
    """And does not pull the painted picture back onto the light."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        await instance.set_effect("Image 02", 255)
        assert instance.showing_mt_image
        fake.writes.clear()
        await instance.paint_leds({}, motion=instance.updated_paint_motion({"name": "move_up"}))
        assert fake.names() == ["MODE"]
        assert _bodies(fake, b"MODE") == [5]
        # The painted picture is still waiting to be sent, not on the light
        assert instance.paint_motion.name == "move_up"
    finally:
        _stop(patches)


async def test_the_motion_still_repaints_an_ordinary_tree(hass: HomeAssistant):
    """The MODE-only path is for a preset picture, nothing else."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        await instance.paint_leds({1: (255, 0, 0)})
        fake.writes.clear()
        await instance.paint_leds({}, motion=instance.updated_paint_motion({"name": "move_up"}))
        assert "DATS" in fake.names()  # the whole picture, as before
    finally:
        _stop(patches)


async def test_an_mt_tree_paints_on_20_by_26(hass: HomeAssistant):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        assert instance.paint_led_count == 520
        assert (instance.paint_grid["columns"], instance.paint_grid["rows"]) == (20, 26)
        # 0x0d is the mirrored tree of the usual format, not of this one
        assert instance.paint_grid["mirror"] is False
    finally:
        _stop(patches)


async def test_an_unknown_mt_tree_keeps_the_default_grid(hass: HomeAssistant):
    """Nothing reports the grid, so an MT light we don't know gets the default.

    0x04 is not in the MT lookup, so such a light only reaches TYPE1 by the
    option, which is what somebody with a new MT light would do to get it
    going.  It must not inherit the 0x03 tree's 20 x 26.
    """
    fake = FakeLight()
    entry, instance, patches = await _setup(
        hass, {0x5254: bytes.fromhex("005604")}, fake, options={"command_set": "type1"}
    )
    try:
        assert instance.uses_mt_commands
        assert (instance.paint_grid["columns"], instance.paint_grid["rows"]) == (20, 20)
        assert instance.paint_led_count == 400
    finally:
        _stop(patches)
