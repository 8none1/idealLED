"""Gallery storage, actions and websocket commands."""
from __future__ import annotations

import base64
import io
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError  # noqa: E402
from PIL import Image  # noqa: E402

from custom_components.ideal_led import gallery_api, gallery_device, idealled  # noqa: E402
from custom_components.ideal_led.gallery import GALLERY_EFFECT, NIGHT_EFFECT  # noqa: E402

from test_ha_gallery import CURTAIN_ADVERT, LIGHT, Curtain, _anims, _light, _until, fast  # noqa: E402, F401
from test_ha_paint import MAC, TYPE1_ADVERT, _setup, _stop, auto_enable_custom_integrations  # noqa: E402, F401


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    # An absolute folder replaces the config folder
    monkeypatch.setattr(gallery_api, "FOLDER", str(tmp_path))
    (tmp_path / "builtin").mkdir()
    (tmp_path / "builtin" / "50.webp").write_bytes(b"heart")
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "broken.json").write_text("{")
    return tmp_path


@pytest.fixture
async def curtain(hass):
    fake = Curtain()
    entry, instance, patches = await _setup(hass, CURTAIN_ADVERT, fake)
    fake.clear()
    fake.entry = entry
    yield fake
    instance.gallery_halt()
    await hass.async_block_till_done()
    _stop(patches)


async def _ask(client, kind, **msg):
    """The result; events that come first are returned with it."""
    await client.send_json_auto_id({"type": f"ideal_led/gallery/{kind}", "entity_id": LIGHT, **msg})
    events = []
    while (answer := await client.receive_json())["type"] != "result":
        events.append(answer["event"])
    return answer, events


def _gif() -> str:
    frames = [Image.new("RGB", (30, 30), (i * 60, 0, 0)) for i in range(4)]
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=200)
    return base64.b64encode(out.getvalue()).decode()


async def test_library(hass, hass_ws_client, curtain):
    client = await hass_ws_client(hass)
    answer, _ = await _ask(client, "library")
    builtin = answer["result"]["builtin"]
    assert len(builtin) == 57
    assert builtin[20] == {"item": "50", "thumbnail": "data:image/webp;base64," + base64.b64encode(b"heart").decode()}
    assert builtin[0]["thumbnail"] is None
    own = {effect["item"]: effect for effect in answer["result"]["own"]}
    assert own["my:embers"]["night"] and not own["my:snow"]["night"]
    assert own["my:snow"]["thumbnail"].startswith("data:image/webp")
    assert "my:broken" not in own


async def test_play_from_the_card(hass, hass_ws_client, curtain):
    client = await hass_ws_client(hass)
    _, _ = await _ask(client, "subscribe")
    state = (await client.receive_json())["event"]
    assert state["supported"] and state["mode"] is None and "night" in state["shows"]
    answer, events = await _ask(client, "play", items=["my:snow"])
    assert answer["success"], answer
    assert any(event["progress"] for event in events)
    assert events[-1]["item"] == "my:snow" and events[-1]["progress"] is None
    answer, _ = await _ask(client, "play", items=["50", "my:snow"])
    assert not answer["success"] and "Auto" in answer["error"]["message"]
    answer, _ = await _ask(client, "stop")
    assert answer["success"] and curtain.instance.gallery_mode is None


async def test_night_from_the_card(hass, hass_ws_client, curtain):
    client = await hass_ws_client(hass)
    answer, _ = await _ask(client, "play", mode="night", items=["my:embers"], brightness=25)
    assert answer["success"], answer
    state = hass.states.get(LIGHT)
    assert state.attributes["effect"] == NIGHT_EFFECT and state.attributes["brightness"] == 25


async def test_presets_and_actions(hass, hass_ws_client, curtain):
    client = await hass_ws_client(hass)
    answer, _ = await _ask(client, "preset_save", name=" Party ", items=["49", "50"], interval=None)
    assert answer["success"], answer
    await hass.services.async_call(
        "ideal_led", "play_gallery", {"entity_id": LIGHT, "preset": "Party"}, blocking=True)
    assert "PLAY" in curtain.names()
    assert hass.states.get(LIGHT).attributes["gallery_preset"] == "Party"
    await hass.services.async_call(
        "ideal_led", "play_gallery", {"entity_id": LIGHT, "items": ["7", 8], "interval": 30}, blocking=True)
    assert _anims(curtain) == [7]
    with pytest.raises(ServiceValidationError, match="no preset"):
        await hass.services.async_call(
            "ideal_led", "play_gallery", {"entity_id": LIGHT, "preset": "x"}, blocking=True)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "ideal_led", "play_gallery", {"entity_id": LIGHT, "items": ["99"]}, blocking=True)
    await hass.services.async_call("ideal_led", "stop_gallery", {"entity_id": LIGHT}, blocking=True)
    assert hass.states.get(LIGHT).attributes["gallery_active"] is False
    answer, _ = await _ask(client, "preset_delete", name="Party")
    assert answer["success"] and hass.data[gallery_api.DATA_GALLERY].presets == {}


async def test_gif_is_added_and_deleted(hass, hass_ws_client, curtain, folder):
    client = await hass_ws_client(hass)
    answer, _ = await _ask(client, "gif_add", name="Cat", data=_gif())
    item = answer["result"]["item"]
    assert len(list((folder / "own").glob("gif_*.json"))) == 1
    await _ask(client, "preset_save", name="a", items=[item, "50"], interval=60)
    await _ask(client, "preset_save", name="b", items=[item])
    answer, _ = await _ask(client, "play", items=[item])
    assert answer["success"], answer

    answer, _ = await _ask(client, "own_delete", item=item)
    assert answer["success"]
    assert list((folder / "own").glob("gif_*.json")) == []
    presets = hass.data[gallery_api.DATA_GALLERY].presets
    assert list(presets) == ["a"] and presets["a"]["items"] == ["50"]
    # It was showing: a plain turn_on still works
    await _light(hass, "turn_on")

    for bad in ({"name": "x", "data": "????"}, {"name": "x", "data": base64.b64encode(b"no").decode()}, {"name": " ", "data": _gif()}):
        answer, _ = await _ask(client, "gif_add", **bad)
        assert not answer["success"]
    for item in ("my:snow", "my:../../x", "50"):
        answer, _ = await _ask(client, "own_delete", item=item)
        assert not answer["success"]


async def test_restart_goes_on(hass, hass_storage):
    hass_storage[gallery_api.STORAGE_KEY] = {
        "version": 1, "minor_version": 1, "key": gallery_api.STORAGE_KEY,
        "data": {"presets": {"bad": 5}, "lights": {MAC: {
            "mode": GALLERY_EFFECT, "was_on": True, "day_brightness": 90,
            "shows": {GALLERY_EFFECT: {"items": ["49", "50"], "interval": 60, "preset": "a"}},
        }}},
    }
    fake = Curtain()
    entry, instance, patches = await _setup(hass, CURTAIN_ADVERT, fake)
    try:
        state = hass.states.get(LIGHT)
        assert state.state == "on"
        assert state.attributes["state_source"] == "restored"
        assert state.attributes["effect"] == GALLERY_EFFECT
        assert state.attributes["brightness"] == 90
        assert fake.writes == []
        # Turned off, as after a power cut: it stays off, and a reload keeps that
        await _light(hass, "turn_off")
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(LIGHT).state == "off"
        fake.clear()
        await _light(hass, "turn_on")
        assert _anims(fake) == [49]
    finally:
        hass.data["ideal_led"][entry.entry_id].gallery_halt()
        await hass.async_block_till_done()
        _stop(patches)


async def test_kind_of_light_learned_later(hass, hass_storage):
    hass_storage[gallery_api.STORAGE_KEY] = {
        "version": 1, "minor_version": 1, "key": gallery_api.STORAGE_KEY,
        "data": {"lights": {MAC: {"mode": GALLERY_EFFECT, "was_on": True,
                                  "shows": {GALLERY_EFFECT: {"items": ["50"]}}}}},
    }
    _entry, instance, patches = await _setup(hass, None, Curtain())
    try:
        assert instance.gallery_mode is None
        instance._advert = {"device_type": 0x0E}
        instance._command_type = "TYPE1"
        instance._paint_changed()
        assert hass.states.get(LIGHT).attributes["effect"] == GALLERY_EFFECT
    finally:
        _stop(patches)


async def test_read_only_user(hass, hass_ws_client, hass_read_only_access_token, curtain):
    client = await hass_ws_client(hass, hass_read_only_access_token)
    answer, _ = await _ask(client, "library")
    assert answer["success"]
    answer, _ = await _ask(client, "play", items=["50"])
    assert answer["error"]["code"] == "unauthorized"


async def test_card_is_served(hass, hass_client, curtain):
    client = await hass_client()
    assert (await client.get(gallery_api.CARD_URL)).status == 200


async def test_the_effects_work_before_anything_is_chosen(hass, curtain):
    await _light(hass, "turn_on", effect=GALLERY_EFFECT)
    assert "PLAY" in curtain.names()
    await _light(hass, "turn_on", effect=NIGHT_EFFECT)
    assert "MANY" in curtain.names()


async def test_kind_of_light_is_remembered(hass, hass_storage):
    """Passive proxies do not hear the type again after a restart."""
    entry, instance, patches = await _setup(hass, CURTAIN_ADVERT, Curtain())
    try:
        with patch.object(idealled.bluetooth, "async_last_service_info", return_value=None):
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        again = hass.data["ideal_led"][entry.entry_id]
        assert again is not instance
        assert again.supports_gallery and again.advert_device_type == "Advert type 0x0e"
    finally:
        _stop(patches)


async def test_the_tree_gets_effects_for_a_cone(hass, hass_ws_client):
    fake = Curtain()
    _entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        client = await hass_ws_client(hass)
        answer, _ = await _ask(client, "library")
        items = {effect["item"] for effect in answer["result"]["builtin"] + answer["result"]["own"]}
        assert {"my:spiral", "my:warm_wave", "my:embers", "57"} <= items
        assert not {"my:snow", "my:candle", "49", "20"} & items
        assert instance.gallery_shows[GALLERY_EFFECT].items[0] == "my:spiral"
        assert "my:warm_spiral" in instance.gallery_shows[NIGHT_EFFECT].items
    finally:
        _stop(patches)


async def test_patterns_and_speed(hass, hass_ws_client, curtain, monkeypatch):
    monkeypatch.setattr(gallery_device, "SPEED_REST", 0)
    client = await hass_ws_client(hass)
    answer, _ = await _ask(client, "patterns", palette="ice")
    assert {"item", "name", "thumbnail"} <= set(answer["result"][0]) and len(answer["result"]) >= 15
    answer, _ = await _ask(client, "patterns", palette="nope")
    assert not answer["success"]
    curtain.instance._effect_speed = 50
    answer, _ = await _ask(client, "play", items=["my:spiral.ice"])
    assert answer["success"], answer
    assert curtain.cmd_packets(b"MANY")[-1][5:7] == bytes([20, 2])
    # The slider sends the effect again, faster
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.curtain_isp_abe09b_effect_speed", "value": 100}, blocking=True)
    await _until(lambda: len(curtain.cmd_packets(b"MANCP")) == 2)
    assert curtain.cmd_packets(b"MANY")[-1][5:7] == bytes([10, 1])
