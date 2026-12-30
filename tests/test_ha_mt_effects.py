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
