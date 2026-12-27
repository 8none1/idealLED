"""What survives a restart of Home Assistant: on, brightness, colours, effect, speed."""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import State  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import mock_restore_cache_with_extra_data  # noqa: E402

from test_ha_paint import DOMAIN, MAC, TYPE2_ADVERT, FakeLight, _setup, _stop, auto_enable_custom_integrations  # noqa: E402, F401

LIGHT = "light.curtain"
SPEED = "number.curtain_isp_abe09b_effect_speed"
SECOND = "light.curtain_second_colour"


def _before(hass, state, second=None, **attributes):
    # Registered before the restart, so its ID does not depend on which platform is set up first
    er.async_get(hass).async_get_or_create(
        "number", DOMAIN, f"{MAC}_effect_speed", suggested_object_id=SPEED.split(".")[1]
    )
    mock_restore_cache_with_extra_data(hass, [
        (State(LIGHT, state, attributes), {}),
        *([(State(SECOND, "unavailable"), second)] if second else []),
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
    """An automation turns off what was not commanded: not a light that got a theme or a picture."""
    _before(hass, "on", brightness=120, effect="Effect 09")
    _entry, _instance, patches = await _setup(hass, TYPE2_ADVERT, FakeLight())
    try:
        await hass.services.async_call("ideal_led", service, {"entity_id": LIGHT, **data}, blocking=True)
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"
    finally:
        _stop(patches)


async def test_a_restored_light_is_turned_on_with_an_effect(hass):
    """It may have been turned off meanwhile, so an effect alone is not enough."""
    _before(hass, "on", brightness=120, effect="Effect 09")
    fake = FakeLight()
    _entry, _instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": LIGHT, "effect": "Effect 02"}, blocking=True
        )
        assert fake.names()[0] == "TURN"
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"
    finally:
        _stop(patches)


async def test_colour_is_kept_when_only_the_brightness_changes(hass):
    """Not white: a brightness alone sends the colour again (#79)."""
    _before(hass, "on", brightness=255, effect="off", color_mode="hs", hs_color=(120, 100))
    fake = FakeLight()
    _entry, _instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert hass.states.get(LIGHT).attributes["hs_color"] == (120, 100)
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": LIGHT, "brightness": 128}, blocking=True
        )
        after = hass.states.get(LIGHT).attributes
        assert after["hs_color"] == (120, 100) and after["brightness"] == 128
        assert fake.names() == ["TURN", "SGLS"]
    finally:
        _stop(patches)


@pytest.mark.parametrize("damaged", [
    {},                                  # written by a version that saved nothing
    {"on": True},                        # half of it
    {"hs_color": None, "on": True},      # the wrong type
    {"hs_color": [240], "on": True},     # the wrong length
    {"hs_color": "240,100", "on": True},
])
async def test_damaged_second_colour_storage_still_loads_the_light(hass, damaged):
    """A store from another version must not cost somebody their lights."""
    _before(hass, "on", second=damaged, brightness=200, effect="Style 03")
    fake = FakeLight()
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert hass.states.get(LIGHT).state == "on"
        assert hass.states.get(SECOND) is not None
        assert instance.second_hs_color == (0, 0)  # the default, not what was stored
        assert fake.writes == []
    finally:
        _stop(patches)


@pytest.mark.parametrize("second_on", [True, False])
async def test_a_style_keeps_both_colours(hass, second_on):
    _before(
        hass, "on", second={"hs_color": [240, 100], "on": second_on},
        brightness=200, effect="Style 03", color_mode="hs", hs_color=(120, 100),
    )
    fake = FakeLight()
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        main, second = hass.states.get(LIGHT), hass.states.get(SECOND)
        assert main.attributes["effect"] == "Style 03" and main.attributes["hs_color"] == (120, 100)
        assert second.state == ("on" if second_on else "off")
        assert instance.second_hs_color == (240, 100)
        assert fake.writes == []
        # Saved for the next restart, whatever the state shows
        entity = hass.data["light"].get_entity(SECOND)
        assert entity.extra_restore_state_data.as_dict() == {"hs_color": (240, 100), "on": second_on}
    finally:
        _stop(patches)
