"""What survives a restart of Home Assistant: on, brightness, effect, speed."""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import State  # noqa: E402
from pytest_homeassistant_custom_component.common import mock_restore_cache_with_extra_data  # noqa: E402

from test_ha_paint import TYPE2_ADVERT, FakeLight, _setup, _stop, auto_enable_custom_integrations  # noqa: E402, F401

LIGHT = "light.curtain"
SPEED = "number.curtain_isp_abe09b_effect_speed"


def _before(hass, state, **attributes):
    mock_restore_cache_with_extra_data(hass, [
        (State(LIGHT, state, attributes), {}),
        (State(SPEED, "90"), {
            "native_max_value": 100, "native_min_value": 1, "native_step": 1,
            "native_unit_of_measurement": None, "native_value": 90,
        }),
    ])


async def test_a_lit_light_stays_on(hass):
    _before(hass, "on", brightness=120, effect="Effect 09")
    fake = FakeLight()
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        state = hass.states.get(LIGHT)
        assert state.state == "on" and state.attributes["state_source"] == "restored"
        assert state.attributes["brightness"] == 120 and state.attributes["effect"] == "Effect 09"
        assert float(hass.states.get(SPEED).state) == 90 and instance._effect_speed == 90
        assert fake.writes == []
    finally:
        _stop(patches)


@pytest.mark.parametrize("before", ["off", "unknown", "unavailable"])
async def test_others_start_off_as_before(hass, before):
    _before(hass, before)
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, FakeLight())
    try:
        assert hass.states.get(LIGHT).state == "off"
        assert hass.states.get(LIGHT).attributes["state_source"] is None
    finally:
        _stop(patches)


@pytest.mark.parametrize(("service", "data"), [
    ("play_strip", {"effect": "Effect 09"}), ("set_paint_pattern", {"pattern": "#FF0000*5"}),
])
async def test_a_command_counts_after_a_restart(hass, service, data):
    """An automation turns off what was not commanded: not a light that got a theme."""
    _before(hass, "on", brightness=120, effect="Effect 09")
    _entry, _instance, patches = await _setup(hass, TYPE2_ADVERT, FakeLight())
    try:
        await hass.services.async_call("ideal_led", service, {"entity_id": LIGHT, **data}, blocking=True)
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"
    finally:
        _stop(patches)
