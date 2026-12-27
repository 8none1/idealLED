"""The gallery on a fake curtain in a real Home Assistant."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.ideal_led import gallery, gallery_device, idealled  # noqa: E402
from custom_components.ideal_led.gallery import GALLERY_EFFECT, NIGHT_EFFECT, GalleryShow, OwnEffect  # noqa: E402

from test_ha_paint import (  # noqa: E402, F401
    TYPE1_ADVERT,
    TYPE2_ADVERT,
    FakeLight,
    _setup,
    _stop,
    auto_enable_custom_integrations,
)

LIGHT = "light.curtain"
CURTAIN_ADVERT = {0x5254: bytes.fromhex("00610e0000000006")}
OWN = {
    "snow": OwnEffect("Snow", (bytes(1200),) * 2),
    "ember": OwnEffect("Embers", (bytes(1200),) * 2, night=True),
}


class Curtain(FakeLight):
    """Answers the gallery commands as the 0x0e curtain does."""

    def __init__(self) -> None:
        super().__init__(mtu=247)
        self.errors = 0  # answer ERROR to this many announcements
        self.on_frame = None

    async def write(self, data) -> None:
        await super().write(data)
        name = self.writes[-1][1][1:]
        for start, answer in ((b"PLAY", b"PLAYOK"), (b"PLACP", b"PLACPOK"), (b"MANY", b"MANYOK"), (b"MANCP", b"MANCPOK")):
            if name.startswith(start):
                if start in (b"PLAY", b"MANY") and self.errors:
                    self.errors -= 1
                    answer = b"ERROR"
                self._ack(answer)

    async def write_colour(self, data) -> None:
        if self.on_frame:
            self.on_frame()
        if any(label.startswith("PLAREOK") for label, _t, _e in self.instance._ack_waiters):
            self.writes.append(("col", bytes(data)))
            self._ack(b"PLAREOK")
        else:
            await super().write_colour(data)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(idealled, "ACK_TIMEOUT", 0.05)
    monkeypatch.setattr(gallery_device, "RETRY_PAUSE", 0)
    monkeypatch.setattr(gallery, "MIN_INTERVAL", 0)
    monkeypatch.setattr(gallery_device, "UPLOAD_SETTLE", 0)


@pytest.fixture
async def curtain(hass):
    fake = Curtain()
    entry, instance, patches = await _setup(hass, CURTAIN_ADVERT, fake)
    instance.own_effects = OWN
    instance.load_own_effects = None  # test_ha_gallery_api.py
    fake.clear()
    fake.entry = entry
    yield fake
    instance.gallery_halt()
    await asyncio.sleep(0)
    _stop(patches)


async def _light(hass, service, **data):
    await hass.services.async_call("light", service, {"entity_id": LIGHT, **data}, blocking=True)


def _anims(fake) -> list[int]:
    return [p[5] for p in fake.cmd_packets(b"ANIM")]


async def _until(check):
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


async def test_auto_sends_a_playlist(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20", "29")))
    assert curtain.names() == ["LEDON", "LIGHT", "PLAY", "PLACP"]
    assert [d for k, d in curtain.writes if k == "col"][0][:5] == bytes([4, 0, 49, 20, 29])
    state = hass.states.get(LIGHT)
    assert state.attributes["gallery_active"] is True
    assert state.attributes["effect"] == GALLERY_EFFECT
    assert state.attributes["gallery_item"] is None


async def test_single_builtin_and_own(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("50",)))
    assert _anims(curtain) == [50]
    curtain.clear()
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    assert curtain.names() == ["LIGHT", "MANY", "MANCP", "MODE"]  # it is on already
    assert len([d for k, d in curtain.writes if k == "col"]) == 25  # 2400 bytes by 96
    assert hass.states.get(LIGHT).attributes["gallery_item"] == "my:snow"


async def test_interval_switches_in_order(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    await _until(lambda: len(_anims(curtain)) >= 3)
    assert _anims(curtain)[:3] == [49, 20, 49]
    assert curtain.names().count("LEDON") == 1


async def test_a_second_show_replaces_the_first(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("7", "8"), 0.02))
    curtain.clear()
    await _until(lambda: len(_anims(curtain)) >= 4)
    assert set(_anims(curtain)) == {7, 8}


async def test_off_ends_an_upload_and_on_continues(hass, curtain):
    instance = curtain.instance
    off = []

    def turn_off_on_third_frame():
        if len([1 for k, _d in curtain.writes if k == "col"]) == 3 and not off:
            off.append(hass.async_create_task(_light(hass, "turn_off")))

    curtain.on_frame = turn_off_on_third_frame
    await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    await off[0]
    assert "MANCP" not in curtain.names() and curtain.names()[-1] == "LEDOFF"
    assert hass.states.get(LIGHT).state == "off"
    assert instance.gallery_progress is None

    curtain.clear()
    await _light(hass, "turn_on")
    assert curtain.names()[:3] == ["LEDON", "LIGHT", "MANY"]
    assert hass.states.get(LIGHT).attributes["effect"] == GALLERY_EFFECT


async def test_brightness_turns_on_and_keeps_switching(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    await _light(hass, "turn_off")
    curtain.clear()
    await asyncio.sleep(0.1)
    assert _anims(curtain) == []
    await _light(hass, "turn_on", brightness=100)
    await _until(lambda: len(_anims(curtain)) >= 2)


@pytest.mark.parametrize("data", [{"effect": "Effect 01"}, {"hs_color": (10, 100)}, {"effect": "off"}])
async def test_something_else_ends_the_gallery(hass, curtain, data):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    await _light(hass, "turn_on", **data)
    curtain.clear()
    await asyncio.sleep(0.1)
    assert _anims(curtain) == []
    assert hass.states.get(LIGHT).attributes["gallery_active"] is False
    await _light(hass, "turn_on")
    assert curtain.names() == ["LEDON"]


async def test_painting_ends_the_gallery(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    assert await curtain.instance.paint_leds({1: (0, 100, 100)})
    curtain.clear()
    await asyncio.sleep(0.1)
    assert _anims(curtain) == []
    assert hass.states.get(LIGHT).attributes["effect"] == "Picture"


async def test_error_is_tried_once_more(hass, curtain):
    curtain.errors = 1
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    assert curtain.names().count("MANY") == 2
    curtain.errors = 2
    with pytest.raises(gallery.GalleryError):
        await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    assert curtain.instance.gallery_mode is None


async def test_stops_after_three_failures(hass, curtain, caplog):
    curtain.instance.gallery_shows[GALLERY_EFFECT] = GalleryShow(("49", "20"), 0.02)
    await curtain.instance.gallery_play(GALLERY_EFFECT)

    async def broken(*_args):
        raise OSError("gone")

    curtain.instance._write = broken
    await _until(lambda: curtain.instance.gallery_mode is None)
    assert caplog.text.count("gallery stopped after 3 failures") == 1


async def test_speed_and_brightness_do_not_end_it(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20")))
    curtain.clear()
    await curtain.instance.set_effect_speed(10)
    await _light(hass, "turn_on", brightness=128)
    assert curtain.names() == ["SPEED", "LIGHT", "LIGHT"]
    assert curtain.instance.gallery_active


async def test_night_light_has_its_own_brightness(hass, curtain):
    instance = curtain.instance
    await _light(hass, "turn_on", hs_color=(10, 100), brightness=200)
    instance.gallery_shows[NIGHT_EFFECT] = GalleryShow(("my:ember",))
    curtain.clear()
    await _light(hass, "turn_on", effect=NIGHT_EFFECT)
    assert curtain.cmd_packets(b"LIGHT")[0][6] == 15
    assert hass.states.get(LIGHT).attributes["brightness"] == 38
    await _light(hass, "turn_on", brightness=60)
    assert instance.night_brightness == 60
    await _light(hass, "turn_on", effect="Effect 01")
    assert hass.states.get(LIGHT).attributes["brightness"] == 200
    await _light(hass, "turn_on", effect=NIGHT_EFFECT)
    assert hass.states.get(LIGHT).attributes["brightness"] == 60


async def test_gallery_effect_without_a_show_explains(hass, curtain):
    curtain.instance.gallery_shows = {}
    with pytest.raises(HomeAssistantError, match="Choose effects"):
        await _light(hass, "turn_on", effect=GALLERY_EFFECT)


async def test_deleted_effect_does_not_block_turning_on(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    curtain.instance.own_effects = {}
    curtain.clear()
    await _light(hass, "turn_on")
    assert curtain.names() == ["LEDON"]


async def test_finish_keeps_one_effect(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20")))
    curtain.clear()
    await curtain.instance.gallery_finish()
    assert _anims(curtain) == [49]
    assert curtain.instance.gallery_mode is None


async def test_restored_show_goes_on_without_a_command(hass, curtain):
    instance = curtain.instance
    instance.gallery_shows[GALLERY_EFFECT] = GalleryShow(("49", "20"), 0.05)
    instance.restore_gallery(GALLERY_EFFECT, True)
    state = hass.states.get(LIGHT)
    assert state.state == "on" and state.attributes["state_source"] == "restored"
    assert curtain.writes == []
    await _until(lambda: _anims(curtain) == [20])
    assert hass.states.get(LIGHT).attributes["state_source"] == "restored"


async def test_unload_ends_the_loop(hass, curtain):
    await curtain.instance.gallery_play(GALLERY_EFFECT, GalleryShow(("49", "20"), 0.02))
    assert await hass.config_entries.async_unload(curtain.entry.entry_id)
    curtain.clear()
    await asyncio.sleep(0.1)
    assert curtain.writes == []


async def test_unload_cancels_a_waiting_speed_change(hass, curtain, monkeypatch):
    """It would send the effect again from the instance that was just unloaded."""
    monkeypatch.setattr(gallery_device, "SPEED_REST", 0.01)
    instance = curtain.instance
    await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    instance.gallery_speed_changed()
    assert instance._gallery_speed_timer is not None
    assert await hass.config_entries.async_unload(curtain.entry.entry_id)
    assert instance._gallery_speed_timer is None
    curtain.clear()
    await asyncio.sleep(0.1)
    assert curtain.writes == []


@pytest.mark.parametrize("before", ["on", "anim", "connected", None])
async def test_own_effect_waits_until_the_last_one_runs(hass, curtain, monkeypatch, before):
    """Sent earlier it would be stored mixed with the frames of that effect."""
    instance = curtain.instance
    await _light(hass, "turn_on", hs_color=(1, 1))
    if before == "on":
        await _light(hass, "turn_off")
    elif before == "anim":
        await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("50",)))
    now = gallery_device.monotonic_time_coarse()  # stands still, however slow the test runs
    monkeypatch.setattr(gallery_device, "monotonic_time_coarse", lambda: now)
    monkeypatch.setattr(idealled, "monotonic_time_coarse", lambda: now)
    instance._effect_restarted_at = now - (0 if before in ("anim", "connected") else 60)
    waits = []
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        waits.append((seconds, curtain.names().count("MANY")))
        await real_sleep(0)

    curtain.clear()
    monkeypatch.setattr(gallery_device, "UPLOAD_SETTLE", 3)
    monkeypatch.setattr(gallery_device.asyncio, "sleep", sleep)
    await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    settled = [announced for seconds, announced in waits if 2.5 < seconds <= 3]
    assert settled == ([0] if before else [])
    assert ("LEDON" in curtain.names()) == (before == "on")


async def test_a_strip_has_no_gallery(hass):
    fake = Curtain()
    _entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert GALLERY_EFFECT not in hass.states.get(LIGHT).attributes["effect_list"]
        with pytest.raises(gallery.GalleryError):
            await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("50",)))
    finally:
        _stop(patches)


async def test_the_tree_mirrors_own_effects(hass):
    fake = Curtain()
    _entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        assert instance.gallery_kind == gallery.TREE
        frame = bytearray(1200)
        frame[0:3] = b"\xff\xff\xff"  # the top left LED
        instance.load_own_effects = None
        instance.own_effects = {"dot": OwnEffect("x", (bytes(frame),) * 2)}
        fake.clear()
        await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:dot",)))
        data = b"".join(d[2:1 + d[0]] for k, d in fake.writes if k == "col")
        assert data[19 * 60:19 * 60 + 3] == b"\xff\xff\xff" and not any(data[:60])
    finally:
        _stop(patches)


@pytest.mark.parametrize("errors", [0, 2])
async def test_the_connection_interval_is_put_back(hass, curtain, monkeypatch, errors):
    """A proxy shares its radio, so the shortest interval is only for the upload."""
    asked = []

    async def set_connection_params(*params):
        asked.append((params, curtain.names().count("MANCP")))

    instance = curtain.instance
    client = SimpleNamespace(mtu_size=247, is_connected=True, set_connection_params=set_connection_params)

    async def connected():
        instance._client = client

    monkeypatch.setattr(instance, "_ensure_connected", connected)
    curtain.errors = errors
    try:
        await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("my:snow",)))
    except gallery.GalleryError:
        assert errors
    assert asked[0] == ((6, 6, 0, 800), 0)
    assert asked[-1] == ((7, 9, 0, 800), 0 if errors else 1)
    asked.clear()
    await instance.gallery_play(GALLERY_EFFECT, GalleryShow(("50",)))
    assert asked == []
    instance._client = None
