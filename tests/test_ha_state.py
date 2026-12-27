"""State the light cannot report: power seen through adverts, and TURN acks.

The controllers have no "are you lit?" command and their adverts are the same
on and off.  Two things can still be known: a light that was silent and is
heard again got its power back (and lights up by itself), and a TYPE2 light
acks TURN with TURNOK.
"""
from __future__ import annotations

import time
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
PROXY = "AA:BB:CC:00:00:01"
REAL_ACK_TIMEOUT = idealled.ACK_TIMEOUT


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
    """Drives the clock, the time the light was last heard, and the scanner.

    `quiet` is how long ago the scanner last heard anything; None: it is gone.
    """
    clock = SimpleNamespace(now=1000.0, last=1000.0, quiet=1.0)

    def _info(*_args, **_kwargs):
        if clock.last is None:
            return None
        return SimpleNamespace(manufacturer_data=TYPE2_ADVERT, name="ISP-ABE09B", time=clock.last, source=PROXY)

    def _scanner(_hass, source):
        if source != PROXY or clock.quiet is None:
            return None
        return SimpleNamespace(time_since_last_detection=lambda: clock.quiet)

    with patch.object(idealled, "monotonic_time_coarse", lambda: clock.now), patch.object(
        idealled.bluetooth, "async_scanner_by_source", _scanner
    ):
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


@pytest.mark.parametrize("quiet", [None, 300.0])
async def test_dead_scanner_is_not_a_power_cut(hass, heard, quiet):
    """The proxy that heard the light restarted (gone) or hangs (hears nothing)."""
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    try:
        await _call(hass, "turn_off")
        _check(instance, heard, 1000, 1000)
        heard.quiet = quiet
        for now in range(1030, 1301, 30):
            _check(instance, heard, now, 1000)
        assert hass.states.get(LIGHT).state == "off"

        # The scanner is back, and hears the light a little later
        heard.quiet = 1.0
        _check(instance, heard, 1330, 1000)
        _check(instance, heard, 1360, 1359)
        assert hass.states.get(LIGHT).state == "off"
        assert hass.states.get(LIGHT).attributes["state_source"] == "command"

        # A power cut after that is still seen
        _check(instance, heard, 1360 + idealled.POWER_LOST_AFTER + 1, 1359)
        assert hass.states.get(LIGHT).state == "unknown"
    finally:
        _stop(patches)


async def test_older_home_assistant_scanner(hass, heard):
    """Before time_since_last_detection() only the last detection time was there."""
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    scanner = SimpleNamespace(_last_detection=1199.0)
    try:
        await _call(hass, "turn_off")
        _check(instance, heard, 1000, 1000)
        with patch.object(idealled.bluetooth, "async_scanner_by_source", return_value=scanner):
            _check(instance, heard, 1200, 1000)
        assert hass.states.get(LIGHT).state == "unknown"
    finally:
        _stop(patches)


async def test_command_just_after_power_came_back_counts(hass, heard):
    """Off, sent before the next check, is not undone by "it lit up"."""
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight())
    try:
        await _call(hass, "turn_on")
        _check(instance, heard, 1000, 1000)
        _check(instance, heard, 1200, 1000)
        assert hass.states.get(LIGHT).state == "unknown"
        heard.now = 1210
        await _call(hass, "turn_off")
        _check(instance, heard, 1230, 1229)
        assert hass.states.get(LIGHT).state == "off"
    finally:
        _stop(patches)


@pytest.mark.parametrize(("options", "tracked"), [({}, True), ({"detect_power": False}, False)])
async def test_power_detection_is_an_option(hass, options, tracked):
    with patch.object(idealled, "async_track_time_interval", return_value=lambda: None) as track:
        entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight(), options)
        _stop(patches)
    assert track.called is tracked


async def test_options_form_keeps_power_detection(hass):
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight(), {"detect_power": False})
    try:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        defaults = flow["data_schema"]({})
        assert defaults["detect_power"] is False
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"detect_power": True}
        )
        assert result["data"]["detect_power"] is True
        await hass.async_block_till_done()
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


async def test_light_that_never_acks_turn_is_waited_for_once(hass, monkeypatch):
    """With the real timeout: only the first command may cost a second."""
    monkeypatch.setattr(idealled, "ACK_TIMEOUT", REAL_ACK_TIMEOUT)
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, TurnLight(acks_turn=False))
    try:
        await _call(hass, "turn_on")
        start = time.monotonic()
        for service in ("turn_off", "turn_on", "turn_off"):
            await _call(hass, service)
        assert time.monotonic() - start < REAL_ACK_TIMEOUT / 2
        assert hass.states.get(LIGHT).state == "off"
    finally:
        _stop(patches)


async def test_one_lost_first_ack_does_not_end_the_checks(hass):
    """The first ack got lost, a later one shows that this light does ack."""
    fake = TurnLight(lost=1)
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await _call(hass, "turn_on")
        await _call(hass, "turn_on")  # acked, though nothing waits for it
        fake.clear()
        fake.lost = 1
        await _call(hass, "turn_off")
        assert fake.names() == ["TURN", "TURN"]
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
