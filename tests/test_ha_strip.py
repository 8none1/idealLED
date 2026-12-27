"""Strip effects in chosen colours, and strips running as one."""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import Context, State  # noqa: E402
from homeassistant.exceptions import ServiceValidationError, Unauthorized  # noqa: E402
from pytest_homeassistant_custom_component.common import mock_restore_cache_with_extra_data  # noqa: E402

from custom_components.ideal_led import idealled, strip_device  # noqa: E402

import test_ha_paint  # noqa: E402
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


@pytest.mark.parametrize(("joined", "first"), [(True, ["CT"]), (False, [])])
async def test_a_picture_parts_only_a_joined_strip(hass, joined, first):
    """Joined strips count LEDs along the whole chain: only one of them lit up.

    The controller keeps CT over a power cycle, so a strip that Home Assistant
    did not join never gets it.
    """
    fake = FakeLight(mtu=247)
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance._joined is False
        instance._joined = joined
        for expected in (first, []):
            fake.clear()
            await hass.services.async_call(
                "ideal_led", "set_paint_pattern", {"entity_id": LIGHT, "pattern": "#FF0000*30"}, blocking=True)
            assert [name for name in fake.names() if name.startswith("CT")] == expected
        assert instance._joined is False
        assert fake.cmd_packets(b"CT") == []
    finally:
        _stop(patches)


async def test_joined_is_remembered_over_a_restart(hass):
    """The controller keeps it, so Home Assistant has to know it as well."""
    mock_restore_cache_with_extra_data(hass, [(State(LIGHT, "off"), {"joined": True})])
    fake = FakeLight(mtu=247)
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance._joined is True
        entity = hass.data["light"].get_entity(LIGHT)
        assert entity.extra_restore_state_data.as_dict() == {"joined": True}
        await _play(hass, effect="Effect 01")
        assert len(fake.cmd_packets(b"CT")) == 1
        assert entity.extra_restore_state_data.as_dict() == {"joined": False}
    finally:
        _stop(patches)


# The advert of a strip that does not tell its LED count
NO_COUNT = {0x5254: bytes.fromhex("0061100000000000")}


async def _two(hass, monkeypatch, second_advert, options=None):
    """Two strips; both write to the second fake light."""
    _e, first, patches = await _setup(hass, TYPE2_ADVERT, FakeLight(mtu=247))
    monkeypatch.setattr(test_ha_paint, "MAC", "AA:BB:CC:DD:EE:02")
    fake = FakeLight(mtu=247)
    _e, second, more = await _setup(hass, second_advert, fake, options)
    fake.clear()
    return first, second, fake, patches + more


async def test_an_unknown_led_count_is_not_guessed(hass, monkeypatch):
    """The controller keeps the counts, so a wrong one stays wrong in the app too."""
    first, second, fake, patches = await _two(hass, monkeypatch, NO_COUNT)
    try:
        with pytest.raises(ServiceValidationError, match="LED"):
            await _play(hass, entity_id=[LIGHT, "light.curtain_2"], effect="Effect 01")
        assert fake.writes == [] and not first._joined and not second._joined
    finally:
        _stop(patches)


async def test_the_led_count_can_be_set_in_the_options(hass, monkeypatch):
    first, second, fake, patches = await _two(hass, monkeypatch, NO_COUNT, {"paint_led_count": 60})
    try:
        await _play(hass, entity_id=[LIGHT, "light.curtain_2"], effect="Effect 01")
        counts = [int.from_bytes(packet[6:8], "big") for packet in fake.cmd_packets(b"CT")]
        assert counts == [first.known_led_count, 60]
        assert first._joined and second._joined
    finally:
        _stop(patches)


async def test_a_user_needs_permission_for_every_strip(hass, hass_read_only_user, hass_admin_user):
    fake = FakeLight(mtu=247)
    _entry, _instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        fake.clear()
        data = {"entity_id": LIGHT, "effect": "Effect 01"}
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "ideal_led", "play_strip", data, blocking=True, context=Context(user_id=hass_read_only_user.id))
        assert fake.writes == []
        await hass.services.async_call(
            "ideal_led", "play_strip", data, blocking=True, context=Context(user_id=hass_admin_user.id))
        assert fake.cmd_packets(b"MULT")
    finally:
        _stop(patches)
