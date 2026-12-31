"""The picture motion select (issue #86).

Trees and matrix lights have one motion for the whole picture, sent as MODE.
It has only ever been reachable from the paint card and the set_paint_motion
action, which is not obvious to somebody who is not painting, so these lights
get a select for it.  Strips and curtains give every LED its own motion and
get no entity.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402

from test_ha_paint import (  # noqa: E402, F401
    MAC,
    TYPE1_ADVERT,
    TYPE2_ADVERT,
    FakeLight,
    _setup,
    _stop,
    auto_enable_custom_integrations,
)

MT_ADVERT = {0x5254: bytes.fromhex("005603")}
SELECT = "select.curtain_picture_motion"

TYPE1_MOTIONS = [
    "still", "blink", "move_left", "move_right", "move_up", "move_down",
]


async def _choose(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": option}, blocking=True
    )


async def test_a_tree_gets_the_motion_select(hass: HomeAssistant):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        state = hass.states.get(SELECT)
        assert state is not None
        assert state.state == "still"
        assert state.attributes["options"] == TYPE1_MOTIONS
    finally:
        _stop(patches)


async def test_choosing_a_motion_sends_it_with_the_picture(hass: HomeAssistant):
    """The picture goes up and MODE follows it, as painting has always done."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        await instance.turn_on()
        assert await instance.paint_leds({1: (0, 100, 100)})
        fake.clear()
        await _choose(hass, "move_left")
        assert "DATS" in fake.names() and "MODE" in fake.names()
        # 05 'MODE' n, with move_left as 3 (TYPE1_MOTIONS)
        assert fake.cmd_packets(b"MODE")[-1][:6] == b"\x05MODE\x03"
        assert hass.states.get(SELECT).state == "move_left"
    finally:
        _stop(patches)


async def test_a_motion_chosen_with_nothing_painted_sends_nothing(hass: HomeAssistant):
    """There is no picture to carry it, and an empty upload would blank the tree.

    The light is left alone (not even turned on) and the motion waits for the
    next picture, which then goes up with it.
    """
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        assert instance.paint_pixels == {}
        await _choose(hass, "move_right")
        assert fake.names() == []
        assert not instance.is_on
        assert hass.states.get(SELECT).state == "move_right"

        # The next picture carries it
        assert await instance.paint_leds({1: (0, 100, 100)})
        assert fake.cmd_packets(b"MODE")[-1][:6] == b"\x05MODE\x04"
    finally:
        _stop(patches)


async def test_a_curtain_has_no_motion_select(hass: HomeAssistant):
    """TYPE2 lights have a motion per LED, which one dropdown cannot say."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance.per_led_motion
        assert hass.states.get(SELECT) is None
    finally:
        _stop(patches)


async def test_the_select_follows_the_paint_action(hass: HomeAssistant):
    """The card and the action set the same motion, so the select follows."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        await instance.turn_on()
        await hass.services.async_call(
            "ideal_led", "set_paint_motion",
            {"entity_id": "light.curtain", "motion": "move_up"}, blocking=True,
        )
        assert hass.states.get(SELECT).state == "move_up"
    finally:
        _stop(patches)


async def test_a_late_advert_still_brings_the_select(hass: HomeAssistant):
    """Issue #69's case: no advert at start-up, so the light looks TYPE2.

    The contributor's first patch created the entity only at start-up, which
    left such a tree without it until the entry was reloaded.
    """
    fake = FakeLight()
    seen: dict = {}

    def _register(hass_, callback_, match_dict, mode):
        if mode is not idealled.bluetooth.BluetoothScanningMode.PASSIVE:
            return Mock()
        seen["callback"] = callback_
        return Mock()

    with patch.object(idealled.bluetooth, "async_register_callback", _register):
        entry, instance, patches = await _setup(hass, None, fake)
    try:
        assert instance._command_type == "TYPE2"
        assert hass.states.get(SELECT) is None

        with patch.object(
            idealled.bluetooth,
            "async_last_service_info",
            return_value=SimpleNamespace(manufacturer_data=TYPE1_ADVERT, name="ISP-ABE09B"),
        ):
            seen["callback"](None, None)
        await hass.async_block_till_done()
        assert instance._command_type == "TYPE1"
        state = hass.states.get(SELECT)
        assert state is not None and state.state == "still"
    finally:
        _stop(patches)


async def test_a_preset_picture_keeps_showing_when_the_motion_changes(hass: HomeAssistant):
    """An MT- tree showing a preset picture moves by MODE on its own."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, MT_ADVERT, fake)
    try:
        await instance.set_effect("Image 07", 255)
        fake.clear()
        await _choose(hass, "move_down")
        assert fake.names() == ["MODE"]
        assert hass.states.get(SELECT).state == "move_down"
        # The picture was not uploaded over it
        assert not fake.cmd_packets(b"DATS")
    finally:
        _stop(patches)
