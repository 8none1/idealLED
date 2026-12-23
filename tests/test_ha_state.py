"""State the light cannot report: power seen through adverts, and TURN acks.

The controllers have no "are you lit?" command and their adverts are the same
on and off.  Two things can still be known: a light that was silent and is
heard again got its power back (and lights up by itself), and a TYPE2 light
acks TURN with TURNOK.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402

from test_ha_paint import (  # noqa: E402, F401
    TYPE1_ADVERT,
    TYPE2_ADVERT,
    FakeLight,
    _setup,
    _stop,
    auto_enable_custom_integrations,
)

LIGHT = "light.curtain"


class TurnLight(FakeLight):
    """Acks TURN as the ISP- strips do, except the first `lost` ones."""

    def __init__(self, lost: int = 0, acks_turn: bool = True) -> None:
        super().__init__()
        self.lost = lost
        self.acks_turn = acks_turn

    async def write(self, data) -> None:
        await super().write(data)
        if self.writes[-1][1][1:5] == b"TURN" and self.acks_turn:
            if self.lost:
                self.lost -= 1
            else:
                self._ack(b"TURNOK")


@pytest.fixture(autouse=True)
def short_ack_timeout(monkeypatch):
    monkeypatch.setattr(idealled, "ACK_TIMEOUT", 0.01)


@pytest.fixture
def heard():
    """Drives the clock and the time the light was last heard."""
    clock = SimpleNamespace(now=1000.0, last=1000.0)

    def _info(*_args, **_kwargs):
        if clock.last is None:
            return None
        return SimpleNamespace(manufacturer_data=TYPE2_ADVERT, name="ISP-ABE09B", time=clock.last)

    with patch.object(idealled, "monotonic_time_coarse", lambda: clock.now):
        clock.info = _info
        yield clock


async def _call(hass, service, **data):
    await hass.services.async_call("light", service, {"entity_id": LIGHT, **data}, blocking=True)


def _check(instance, clock, now, last):
    clock.now, clock.last = now, last
    with patch.object(idealled.bluetooth, "async_last_service_info", clock.info):
        instance.check_presence()


async def test_silent_then_heard_again_means_on(hass, heard):
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    try:
        await _call(hass, "turn_off")
        _check(instance, heard, 1000, 1000)
        assert hass.states.get(LIGHT).state == "off"

        # Not silent for long enough: nothing is known to have changed
        _check(instance, heard, 1000 + idealled.POWER_LOST_AFTER - 1, 1000)
        assert hass.states.get(LIGHT).state == "off"

        # Silent: no power, or out of range
        _check(instance, heard, 1000 + idealled.POWER_LOST_AFTER + 1, 1000)
        assert hass.states.get(LIGHT).state == "unknown"

        # Heard again: it lit up when the power came back
        now = 1000 + idealled.POWER_LOST_AFTER + 60
        _check(instance, heard, now, now - 1)
        state = hass.states.get(LIGHT)
        assert state.state == "on"
        assert state.attributes["state_source"] == "power"

        await _call(hass, "turn_on")
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"
    finally:
        _stop(patches)


async def test_connected_light_is_not_silent(hass, heard):
    """A connected light stops advertising."""
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    try:
        await _call(hass, "turn_on")
        _check(instance, heard, 1000, 1000)
        instance._client = SimpleNamespace(is_connected=True)
        _check(instance, heard, 5000, 1000)
        instance._client = None
        _check(instance, heard, 5030, 1000)
        assert hass.states.get(LIGHT).state == "on"
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"
    finally:
        _stop(patches)


async def test_first_advert_after_start_is_not_a_power_cut(hass, heard):
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    try:
        before = hass.states.get(LIGHT).state
        _check(instance, heard, 1000, None)
        _check(instance, heard, 9000, 8999)
        assert hass.states.get(LIGHT).state == before
    finally:
        _stop(patches)


async def test_lost_turn_is_sent_again(hass):
    fake = TurnLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await _call(hass, "turn_on")  # shows that this light acks TURN
        fake.clear()
        fake.lost = 1
        await _call(hass, "turn_off")
        assert fake.names() == ["TURN", "TURN"]
        assert hass.states.get(LIGHT).state == "off"
    finally:
        _stop(patches)


async def test_unconfirmed_turn_fails_and_state_is_unknown(hass):
    fake = TurnLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await _call(hass, "turn_on")
        fake.clear()
        fake.lost = 99
        with pytest.raises(HomeAssistantError):
            await _call(hass, "turn_off")
        assert len(fake.names()) == idealled.TURN_ATTEMPTS
        assert hass.states.get(LIGHT).state == "unknown"
    finally:
        _stop(patches)


async def test_light_that_never_acks_turn_works_as_before(hass):
    fake = TurnLight(acks_turn=False)
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await _call(hass, "turn_on")
        assert fake.names() == ["TURN"]
        assert hass.states.get(LIGHT).state == "on"
    finally:
        _stop(patches)


@pytest.mark.parametrize(("advert", "assumed"), [(TYPE1_ADVERT, True), (TYPE2_ADVERT, None)])
async def test_type1_state_is_assumed(hass, advert, assumed):
    """TYPE1 never answers, so HA shows on and off buttons for it."""
    entry, instance, patches = await _setup(hass, advert, TurnLight())
    try:
        await _call(hass, "turn_on")
        assert hass.states.get(LIGHT).attributes.get("assumed_state") is assumed
    finally:
        _stop(patches)


async def test_plain_turn_on_is_always_sent(hass):
    """HA can be wrong about a light being on, so its on button must do something."""
    fake = TurnLight()
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        await _call(hass, "turn_on")
        fake.clear()
        await _call(hass, "turn_on")
        assert fake.names() == ["LEDON"]
        fake.clear()
        await _call(hass, "turn_on", brightness=100)
        assert "LEDON" not in fake.names()
    finally:
        _stop(patches)
