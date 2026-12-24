"""Strip effects in chosen colours, and strips running as one."""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.exceptions import ServiceValidationError  # noqa: E402

from custom_components.ideal_led import idealled, strip_device  # noqa: E402

from test_ha_gallery import CURTAIN_ADVERT, LIGHT, Curtain  # noqa: E402
from test_ha_paint import TYPE2_ADVERT, FakeLight, _setup, _stop, auto_enable_custom_integrations  # noqa: E402, F401

ICE = [[0, 40, 255], [120, 200, 255], [255, 255, 255]]


def test_chain_packet_is_the_apps() -> None:
    # Two strips of 100 LEDs: the second one
    assert strip_device.chain_packet(True, 1, (100, 100)) == bytes.fromhex("0e4354 00 02 01 0064 0064 0064 0000 0000")
    assert strip_device.chain_packet(False, 0, (300,)) == bytes.fromhex("0e4354 01 01 00 012c 012c 0000 0000 0000")


async def _play(hass, **data):
    await hass.services.async_call("ideal_led", "play_strip", {"entity_id": LIGHT, **data}, blocking=True)


async def test_effect_in_chosen_colours(hass):
    fake = FakeLight(mtu=247)
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        fake.clear()
        await _play(hass, effect="Effect 03", colors=ICE, speed=20, brightness=255)
        mult = fake.cmd_packets(b"MULT")[0]
        assert (mult[5], mult[8], mult[9], mult[10]) == (instance._effect_ids()["Effect 03"], 20, 3, 100)
        frame = [data for kind, data in fake.writes if kind == "col"][0]
        assert frame[:11] == bytes([10, 0, 0, 40, 255, 120, 200, 255, 255, 255, 255])
        assert hass.states.get(LIGHT).attributes["effect"] == "Effect 03"

        # A brightness change keeps the colours, choosing an effect does not
        fake.clear()
        await hass.services.async_call("light", "turn_on", {"entity_id": LIGHT, "brightness": 128}, blocking=True)
        assert fake.cmd_packets(b"MULT")[0][9] == 3
        fake.clear()
        await hass.services.async_call("light", "turn_on", {"entity_id": LIGHT, "effect": "Effect 01"}, blocking=True)
        assert fake.cmd_packets(b"MULT")[0][9] == len(idealled.EFFECT_PALETTE_TYPE2)
        assert not instance.command_lock.locked()
    finally:
        _stop(patches)


async def test_refused(hass):
    _entry, _instance, patches = await _setup(hass, CURTAIN_ADVERT, Curtain())
    try:
        with pytest.raises(ServiceValidationError):
            await _play(hass, effect="Effect 01")
    finally:
        _stop(patches)


@pytest.mark.parametrize("joined", [True, None])
async def test_a_picture_parts_the_strip_first(hass, joined):
    """Joined strips count LEDs along the whole chain: only one of them lit up."""
    fake = FakeLight(mtu=247)
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        instance._joined = joined
        for expected in (["CT"], []):
            fake.clear()
            await hass.services.async_call(
                "ideal_led", "set_paint_pattern", {"entity_id": LIGHT, "pattern": "#FF0000*30"}, blocking=True)
            assert [name for name in fake.names() if name.startswith("CT")] == expected
        assert instance._joined is False
        assert fake.cmd_packets(b"CT") == []
    finally:
        _stop(patches)
