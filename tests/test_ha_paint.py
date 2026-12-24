"""End-to-end tests in a real Home Assistant (pytest-homeassistant-custom-component).

A fake light stands in for Bluetooth: every encrypted write is decrypted and
recorded, and the light's acks are fed back as the real lights send them.
Skipped when Home Assistant is not installed.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.const import CONF_MAC  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import ServiceValidationError  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402
from custom_components.ideal_led.const import DOMAIN  # noqa: E402

MAC = "45:FD:E2:AB:E0:9B"
# ISP-ABE09B's real advert: TYPE2 (0x10), 30 LEDs
TYPE2_ADVERT = {0x5254: bytes.fromhex("0061100006010227001e001e12")}
# The issue #48 tree: TYPE1 (0x0d), 20 x 20
TYPE1_ADVERT = {0x5254: bytes.fromhex("00610d0032000027")}


def _enc(data: bytes) -> bytes:
    return idealled._aes_ecb_encrypt(idealled.SECRET_ENCRYPTION_KEY, data.ljust(16, b"\0"))


def _dec(data: bytes) -> bytes:
    return idealled._aes_ecb_decrypt(idealled.SECRET_ENCRYPTION_KEY, bytes(data))


class FakeLight:
    """Records writes and answers like the light."""

    def __init__(self, mtu: int = 23, ack_dood: bool = True, bulk: bool = True) -> None:
        self.mtu = mtu
        self.ack_dood = ack_dood
        # Answers the TYPE2 bulk upload (DOOT), as ISP-ABE09B does
        self.bulk = bulk
        # Raise on the write after this many DOODs (a dropped connection)
        self.fail_after_dood: int | None = None
        self.writes: list[tuple[str, bytes]] = []
        self.instance: idealled.IDEALLEDInstance | None = None

    def names(self) -> list[str]:
        """The command names written to 9600, e.g. ['DEN', 'DOOD', ...]."""
        out = []
        for kind, data in self.writes:
            if kind == "cmd":
                name = bytearray()
                for byte in data[1:]:
                    if not 0x41 <= byte <= 0x5A:
                        break
                    name.append(byte)
                out.append(name.decode())
        return out

    def bulk_runs(self) -> list[bytes]:
        """The runs of the last bulk upload (cnt_hi cnt_lo R G B mode speed)."""
        frames = [d for k, d in self.writes if k == "col"]
        data = b"".join(f[2:2 + f[0] - 1] for f in frames)
        return [data[i:i + 7] for i in range(0, len(data), 7)]

    def cmd_packets(self, name: bytes) -> list[bytes]:
        return [d for k, d in self.writes if k == "cmd" and d[1:1 + len(name)] == name]

    def _ack(self, text: bytes) -> None:
        self.instance._notification_handler(None, _enc(bytes([len(text)]) + text))

    async def write(self, data) -> None:
        clear = _dec(data)
        if clear[1:5] == b"DOOD" and self.fail_after_dood is not None:
            if self.fail_after_dood == 0:
                raise OSError("connection lost")
            self.fail_after_dood -= 1
        self.writes.append(("cmd", clear))
        name = clear[1:]
        if name.startswith(b"DOOD") and self.ack_dood:
            self._ack(b"DOODOK")
        elif name.startswith(b"SGLS"):
            self._ack(b"SGLSOK")
        elif name.startswith(b"MULT"):
            self._ack(b"MULTOK")
        elif name.startswith(b"DOOTCP"):
            self._ack(b"DOOTCPOK")
        elif name.startswith(b"DOOT") and self.bulk:
            self._ack(b"DOOTOK")
        elif name.startswith(b"DATS"):
            self._ack(b"DATSOK")
        elif name.startswith(b"DATCP"):
            self._ack(b"DATCPOK")

    async def write_colour(self, data) -> None:
        data = bytes(data)
        self.writes.append(("col", data))
        labels = [label for label, _t, _e in self.instance._ack_waiters]
        if any(label.startswith("DOOTREOK") for label in labels):
            # 09 'DOOTREOK' index, as the curtain sends it
            self.instance._notification_handler(None, _enc(b"\x09DOOTREOK" + bytes([data[1]])))
        elif any(label.startswith("REOK") for label in labels):
            self._ack(b"REOK")
        else:
            self._ack(b"MULTCPOK")

    def clear(self) -> None:
        self.writes.clear()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _setup(hass: HomeAssistant, advert: dict | None, fake: FakeLight, options: dict | None = None):
    """Set up one light with a fake Bluetooth connection.

    advert None stands for an empty advert cache: Home Assistant has not seen
    the light advertise yet, so setup has only the firmware string to go on.
    """
    service_info = (
        SimpleNamespace(manufacturer_data=advert, name="ISP-ABE09B")
        if advert is not None
        else None
    )
    ble_device = SimpleNamespace(name="ISP-ABE09B", address=MAC)

    async def _connected(self) -> None:
        fake.instance = self
        self._client = SimpleNamespace(mtu_size=fake.mtu, is_connected=False)

    patches = [
        patch.object(idealled.bluetooth, "async_ble_device_from_address", return_value=ble_device),
        patch.object(idealled.bluetooth, "async_last_service_info", return_value=service_info),
        patch.object(idealled.IDEALLEDInstance, "_ensure_connected", _connected),
        patch.object(
            idealled.IDEALLEDInstance, "_write_while_connected",
            lambda self, data: fake.write(data),
        ),
        patch.object(
            idealled.IDEALLEDInstance, "_write_colour_while_connected",
            lambda self, data: fake.write_colour(data),
        ),
    ]
    for p in patches:
        p.start()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_MAC: MAC, "name": "Curtain", "fw_version": "TR2309R012-01"},
        options=options or {},
        unique_id=MAC,
    )
    entry.add_to_hass(hass)
    with patch("homeassistant.components.bluetooth.async_setup", return_value=True), patch(
        "homeassistant.components.bluetooth.async_setup_entry", return_value=True
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    instance = hass.data[DOMAIN][entry.entry_id]
    instance._joined = False  # see test_ha_strip.py
    fake.instance = instance
    return entry, instance, patches


def _stop(patches) -> None:
    for p in patches:
        p.stop()


async def _ws(hass, hass_ws_client, msg: dict, client=None):
    client = client or await hass_ws_client(hass)
    await client.send_json_auto_id(msg)
    return client, await client.receive_json()


@pytest.fixture
def light_entity() -> str:
    return "light.curtain"


async def test_type2_colour_is_unchanged(hass, light_entity):
    """Existing behaviour: a colour sends the same SGLS as 0.0.14, no paint commands."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert "Picture" not in hass.states.get(light_entity).attributes["effect_list"]
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [0, 100], "brightness": 255},
            blocking=True,
        )
        sgls = fake.cmd_packets(b"SGLS")
        assert sgls and sgls[-1].hex(" ") == "0f 53 47 4c 53 00 00 64 32 ff 00 00 ff 00 00 64"
        assert not fake.cmd_packets(b"DOOD") and not fake.cmd_packets(b"DEN")
    finally:
        _stop(patches)


async def test_type2_paint_via_websocket(hass, hass_ws_client, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        client, msg = await _ws(hass, hass_ws_client, {"type": "ideal_led/paint/subscribe", "entity_id": light_entity})
        assert msg["success"]
        picture = (await client.receive_json())["event"]
        assert picture["led_count"] == 30 and picture["grid"] is None
        assert picture["motions"] == ["still", "breathe", "flash"]
        assert picture["per_led_motion"] is True

        fake.clear()
        reply = await _paint_ws(client, light_entity, pixels=[[1, 0, 100, 100], [30, 240, 100, 100, "flash"]])
        assert reply["success"], reply
        # The light was off: turned on first.  The first paint is the whole
        # picture in one bulk upload: red, 28 off, blue flashing.
        assert fake.names() == ["TURN", "DOOT", "DOOTCP", "DTARTCY"]
        assert fake.cmd_packets(b"DOOT")[0][5] == 2  # two frames of two runs
        assert fake.bulk_runs() == [
            bytes([0, 1, 255, 0, 0, 2, 100]),
            bytes([0, 28, 0, 0, 0, 2, 100]),
            bytes([0, 1, 0, 0, 255, 0, 50]),
        ]
        state = hass.states.get(light_entity)
        assert state.attributes["effect"] == "Picture"
        assert "Picture" in state.attributes["effect_list"]
        assert instance.paint_led_motions == {30: "flash"}

        # A second change sends only that LED, per LED, keeping LED 30's motion
        fake.clear()
        assert (await _paint_ws(client, light_entity, pixels=[[5, 120, 100, 100]]))["success"]
        assert fake.names() == ["DOOD", "DSTOP"]
        assert fake.cmd_packets(b"DOOD")[0][6:8] == bytes([0, 4])
        # Repainting LED 30 in another colour keeps it flashing
        fake.clear()
        assert (await _paint_ws(client, light_entity, pixels=[[30, 0, 100, 100]]))["success"]
        assert fake.cmd_packets(b"DOOD")[0][8:10] == bytes([0, 50])
        # Only a motion change: that LED again, now breathing
        fake.clear()
        assert (await _paint_ws(client, light_entity, pixels=[[30, 0, 100, 100, "breathe"]]))["success"]
        assert fake.cmd_packets(b"DOOD")[0][8] == 1
        # A bad motion name is refused
        reply = await _paint_ws(client, light_entity, pixels=[[2, 0, 100, 100, "move_up"]])
        assert not reply["success"] and reply["error"]["code"] == "invalid_format"

        # A plain colour, then a paint: the whole picture again (bulk, no DEN)
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [120, 100]}, blocking=True,
        )
        assert hass.states.get(light_entity).attributes["effect"] == "off"
        fake.clear()
        assert (await _paint_ws(client, light_entity, pixels=[[6, 60, 100, 100]]))["success"]
        assert fake.names() == ["DOOT", "DOOTCP", "DTARTCY"]

        # Picking the "Picture" effect shows it again
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [120, 100]}, blocking=True,
        )
        fake.clear()
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "effect": "Picture"}, blocking=True,
        )
        assert fake.names() == ["DOOT", "DOOTCP", "DTARTCY"]
        assert hass.states.get(light_entity).attributes["effect"] == "Picture"

        # Brightness while the picture shows: the picture again, scaled
        fake.clear()
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "brightness": 128}, blocking=True,
        )
        assert fake.names() == ["DOOT", "DOOTCP", "DTARTCY"]
        assert fake.bulk_runs()[0] == bytes([0, 1, 128, 0, 0, 2, 100])
    finally:
        _stop(patches)


async def test_type2_without_bulk_or_acks_falls_back(hass, light_entity):
    """A light that answers neither DOOT nor DOOD: DEN and every LED, paced."""
    fake = FakeLight(ack_dood=False, bulk=False)
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#FF0000*3"},
            blocking=True,
        )
        names = [n for n in fake.names() if n != "TURN"]
        assert names[0] == "DOOT" and names[1] == "DEN" and names[-1] == "DSTOP"
        assert len(fake.cmd_packets(b"DOOD")) == 30
        # One miss could be a weak link: tried again, and after a second miss not any more
        fake.clear()
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#00FF00*30"},
            blocking=True,
        )
        assert "DOOT" in fake.names()
        fake.clear()
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#0000FF*30"},
            blocking=True,
        )
        assert "DOOT" not in fake.names() and len(fake.cmd_packets(b"DOOD")) == 30
    finally:
        _stop(patches)


async def test_services_and_motion(hass, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            DOMAIN, "paint_leds",
            {"entity_id": light_entity, "leds": "1-3", "rgb_color": [0, 255, 0], "motion": "breathe"},
            blocking=True,
        )
        assert instance.paint_pixels.keys() == {1, 2, 3}
        assert instance.paint_led_motions == {1: "breathe", 2: "breathe", 3: "breathe"}
        fake.clear()
        await hass.services.async_call(
            DOMAIN, "set_paint_motion", {"entity_id": light_entity, "motion": "flash", "speed": 30},
            blocking=True,
        )
        # Every lit LED flashes at speed 30, the rest stay off
        assert instance.paint_led_motions == {1: "flash", 2: "flash", 3: "flash"}
        assert fake.bulk_runs() == [bytes([0, 3, 0, 255, 0, 0, 30]), bytes([0, 27, 0, 0, 0, 2, 100])]
        # A pattern with motions
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern",
            {"entity_id": light_entity, "pattern": "#FF0000:breathe*2, #0000FF"}, blocking=True,
        )
        assert instance.paint_led_motions == {1: "breathe", 2: "breathe"}
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "set_paint_pattern",
                {"entity_id": light_entity, "pattern": "#FF0000:wobble"}, blocking=True,
            )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "set_paint_motion", {"entity_id": light_entity, "motion": "move_up"},
                blocking=True,
            )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "paint_leds", {"entity_id": light_entity, "leds": "31", "rgb_color": [1, 2, 3]},
                blocking=True,
            )
    finally:
        _stop(patches)


async def test_led_count_option(hass, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake, options={"paint_led_count": 50})
    try:
        assert instance.paint_led_count == 50
    finally:
        _stop(patches)


async def test_type1_upload(hass, hass_ws_client, light_entity):
    fake = FakeLight(mtu=247)
    entry, instance, patches = await _setup(hass, TYPE1_ADVERT, fake)
    try:
        assert instance._command_type == "TYPE1"
        client, msg = await _ws(hass, hass_ws_client, {"type": "ideal_led/paint/subscribe", "entity_id": light_entity})
        picture = (await client.receive_json())["event"]
        assert picture["led_count"] == 400
        assert picture["grid"] == {"columns": 20, "rows": 20, "column_major": True, "mirror": True}
        fake.clear()
        await client.send_json_auto_id({
            "type": "ideal_led/paint/update", "entity_id": light_entity,
            "pixels": [[1, 0, 100, 100]], "motion": {"name": "move_up", "speed": 70},
        })
        while (msg := await client.receive_json())["type"] != "result":
            pass
        assert msg["success"], msg
        cmds = [d for k, d in fake.writes if k == "cmd"]
        # The light was off: LEDON first
        assert cmds[0][1:6] == b"LEDON"
        cmds = cmds[1:]
        assert cmds[0][:8] == bytes.fromhex("0744415453 0104b0".replace(" ", ""))
        frames = [d for k, d in fake.writes if k == "col"]
        assert len(frames) == 13 and frames[0][2:5] == bytes([0, 255, 0])
        tail = [c[1:6] for c in cmds[1:]]
        assert tail[0] == b"DATCP"
        assert cmds[2][1:5] == b"MODE" and cmds[2][5] == 5
        assert cmds[3][1:6] == b"SPEED" and cmds[3][6] == 70
        assert cmds[4][1:6] == b"LIGHT"
        assert hass.states.get(light_entity).attributes["effect"] == "Picture"
    finally:
        _stop(patches)


async def test_permissions(hass, hass_ws_client, hass_read_only_access_token, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        client = await hass_ws_client(hass, hass_read_only_access_token)
        await client.send_json_auto_id({
            "type": "ideal_led/paint/update", "entity_id": light_entity, "pixels": [[1, 0, 100, 100]],
        })
        msg = await client.receive_json()
        assert not msg["success"] and msg["error"]["code"] == "unauthorized"
        assert not fake.cmd_packets(b"DOOD")
    finally:
        _stop(patches)


async def test_picture_survives_reload_and_card_is_served(hass, hass_client, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#00FF00*2"},
            blocking=True,
        )
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        new_instance = hass.data[DOMAIN][entry.entry_id]
        assert new_instance is not instance
        assert set(new_instance.paint_pixels) == {1, 2}
        client = await hass_client()
        resp = await client.get("/ideal_led/ideal-led-paint-card.js")
        assert resp.status == 200
        assert "ideal-led-paint-card" in await resp.text()
    finally:
        _stop(patches)


async def _paint_ws(client, entity_id, **msg):
    await client.send_json_auto_id({"type": "ideal_led/paint/update", "entity_id": entity_id, **msg})
    while (reply := await client.receive_json())["type"] != "result":
        pass
    return reply


async def test_picture_effect_and_failure(hass, hass_ws_client, light_entity):
    fake = FakeLight(bulk=False)  # per LED, to drop the link part way
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        client = await hass_ws_client(hass)
        assert (await _paint_ws(client, light_entity, pixels=[[1, 0, 100, 100]]))["success"]
        # Picking Picture while it already shows: every LED again, no DEN
        fake.clear()
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "effect": "Picture"}, blocking=True,
        )
        assert "DEN" not in fake.names() and len(fake.cmd_packets(b"DOOD")) == 30

        # The connection drops after 10 LEDs: send_failed, then a full repaint with DEN
        fake.clear()
        fake.fail_after_dood = 10
        with patch.object(idealled, "DEFAULT_ATTEMPTS", 1):
            reply = await _paint_ws(client, light_entity, pixels=[[2, 0, 100, 100]], full=True)
        assert not reply["success"] and reply["error"]["code"] == "send_failed"
        assert instance.paint_pixels[2] == (0, 100, 100)
        fake.fail_after_dood = None
        fake.clear()
        assert (await _paint_ws(client, light_entity, pixels=[[3, 0, 100, 100]]))["success"]
        assert fake.names()[0] == "DEN" and len(fake.cmd_packets(b"DOOD")) == 30
    finally:
        _stop(patches)


async def test_queued_paints_are_merged(hass, light_entity):
    import asyncio
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert await instance.paint_leds({1: (0, 100, 100)})
        fake.clear()
        async with instance.command_lock:
            # Three paints queue up behind a busy light
            tasks = [
                hass.async_create_task(instance.paint_leds({led: (120, 100, 100)}))
                for led in (5, 6, 7)
            ]
            await asyncio.sleep(0)
        assert all(await asyncio.gather(*tasks))
        # One send with all three LEDs
        assert fake.names() == ["DOOD", "DOOD", "DOOD", "DSTOP"]
    finally:
        _stop(patches)


async def test_speed_slider_while_picture_shows(hass, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#FF0000:breathe*30"},
            blocking=True,
        )
        fake.clear()
        number = next(s.entity_id for s in hass.states.async_all("number"))
        await hass.services.async_call(
            "number", "set_value", {"entity_id": number, "value": 20}, blocking=True,
        )
        assert instance.paint_motion.speed == 20
        assert fake.bulk_runs() == [bytes([0, 30, 255, 0, 0, 1, 20])]
    finally:
        _stop(patches)


async def test_subscribe_permission_and_other_entities(
    hass, hass_ws_client, hass_read_only_access_token, light_entity
):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        # Read-only users may watch the picture but not paint
        client = await hass_ws_client(hass, hass_read_only_access_token)
        await client.send_json_auto_id({"type": "ideal_led/paint/subscribe", "entity_id": light_entity})
        assert (await client.receive_json())["success"]
        # The speed slider is not a way in to the light
        admin = await hass_ws_client(hass)
        number = next(s.entity_id for s in hass.states.async_all("number"))
        reply = await _paint_ws(admin, number, pixels=[[1, 0, 100, 100]])
        assert not reply["success"] and reply["error"]["code"] == "not_found"
    finally:
        _stop(patches)


async def test_picture_restored_from_storage(hass, hass_storage, light_entity):
    hass_storage["ideal_led.paint"] = {
        "version": 1,
        "key": "ideal_led.paint",
        "data": {MAC: {"pixels": [[1, 0, 100, 100], [2, 0, 100, 50]], "motion": {"name": "flash", "speed": 40}}},
    }
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance.paint_pixels == {1: (0, 100, 100), 2: (0, 100, 50)}
        assert instance.paint_led_motions == {1: "flash", 2: "flash"}
        assert instance.paint_motion.speed == 40
        # Nothing is sent until asked
        assert not fake.cmd_packets(b"DOOD")
        assert "Picture" in hass.states.get(light_entity).attributes["effect_list"]
    finally:
        _stop(patches)


async def test_corrupt_storage_starts_empty(hass, hass_storage, light_entity):
    hass_storage["ideal_led.paint"] = {"version": 1, "key": "ideal_led.paint", "data": {MAC: "rubbish"}}
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance.paint_pixels == {}
        assert hass.states.get(light_entity) is not None
    finally:
        _stop(patches)


async def test_repeated_whole_picture_motion(hass, light_entity):
    """set_paint_motion with the same name again still reaches every LED."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        await hass.services.async_call(
            DOMAIN, "paint_leds",
            {"entity_id": light_entity, "leds": "1-3", "rgb_color": [0, 255, 0], "motion": "breathe"},
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN, "set_paint_motion", {"entity_id": light_entity, "motion": "still"}, blocking=True,
        )
        assert instance.paint_led_motions == {}
        await hass.services.async_call(
            DOMAIN, "set_paint_motion", {"entity_id": light_entity, "motion": "flash"}, blocking=True,
        )
        await hass.services.async_call(
            DOMAIN, "paint_leds",
            {"entity_id": light_entity, "leds": "2", "rgb_color": [0, 255, 0], "motion": "still"},
            blocking=True,
        )
        fake.clear()
        await hass.services.async_call(
            DOMAIN, "set_paint_motion", {"entity_id": light_entity, "motion": "flash"}, blocking=True,
        )
        assert instance.paint_led_motions == {1: "flash", 2: "flash", 3: "flash"}
        assert fake.bulk_runs()[0][5] == 0
        # The card's speed-only change leaves the motions alone
        instance_motions = instance.paint_led_motions
        assert await instance.paint_leds({}, motion=instance.updated_paint_motion({"speed": 10}))
        assert instance.paint_led_motions == instance_motions
    finally:
        _stop(patches)


async def test_bulk_failure_after_dootok_falls_back(hass, light_entity):
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    original = fake.write_colour

    async def broken(data):  # frames get no DOOTREOK
        fake.writes.append(("col", bytes(data)))

    fake.write_colour = broken
    try:
        for _ in range(2):
            with pytest.raises(Exception):
                await hass.services.async_call(
                    DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#FF0000*30"},
                    blocking=True,
                )
        fake.write_colour = original
        fake.clear()
        await hass.services.async_call(
            DOMAIN, "set_paint_pattern", {"entity_id": light_entity, "pattern": "#FF0000*30"},
            blocking=True,
        )
        assert "DOOT" not in fake.names() and fake.names()[0] == "DEN"
    finally:
        _stop(patches)


async def test_old_stored_whole_picture_motion_migrates(hass, hass_storage, light_entity):
    hass_storage["ideal_led.paint"] = {
        "version": 1,
        "key": "ideal_led.paint",
        "data": {MAC: {"pixels": [[1, 0, 100, 100], [3, 0, 100, 50]], "motion": {"name": "flash", "speed": 40}}},
    }
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    try:
        assert instance.paint_led_motions == {1: "flash", 3: "flash"}
        assert instance.paint_motion.name == "still" and instance.paint_motion.speed == 40
    finally:
        _stop(patches)


async def test_type2_colour_keeps_a_style(hass, light_entity):
    """Issue #62: a colour change while a style shows changes colour 1, the "off" effect ends it."""
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, TYPE2_ADVERT, fake)
    second = "light.curtain_second_colour"
    try:
        state = hass.states.get(light_entity)
        assert state.attributes["effect_list"][0] == "off"
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [0, 100], "brightness": 255},
            blocking=True,
        )
        assert hass.states.get(light_entity).attributes["effect"] == "off"
        assert hass.states.get(second).state == "unavailable"

        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "effect": "Style 02"}, blocking=True,
        )
        assert hass.states.get(second).state == "on"
        fake.clear()
        # A new main colour: still style 1 (Style 02), colour 1 now green, colour 2 white
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [120, 100]}, blocking=True,
        )
        sgls = fake.cmd_packets(b"SGLS")
        assert len(sgls) == 1 and sgls[0][5] == 1
        assert sgls[0][9:15] == bytes([0, 255, 0, 255, 255, 255])
        assert hass.states.get(light_entity).attributes["effect"] == "Style 02"
        assert hass.states.get(second).state == "on"

        # The second colour still works with the new colour 1
        fake.clear()
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": second, "hs_color": [240, 100]}, blocking=True,
        )
        sgls = fake.cmd_packets(b"SGLS")
        assert sgls[-1][5] == 1 and sgls[-1][9:15] == bytes([0, 255, 0, 0, 0, 255])

        # "off" goes back to a plain colour: style 0, both colours the same
        fake.clear()
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "effect": "off"}, blocking=True,
        )
        sgls = fake.cmd_packets(b"SGLS")
        assert len(sgls) == 1 and sgls[0][5] == 0
        assert sgls[0][9:15] == bytes([0, 255, 0, 0, 255, 0])
        assert hass.states.get(light_entity).attributes["effect"] == "off"
        assert hass.states.get(second).state == "unavailable"

        # A colour change during a MULT effect still ends the effect, as before
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "effect": "Effect 03"}, blocking=True,
        )
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light_entity, "hs_color": [0, 100]}, blocking=True,
        )
        assert hass.states.get(light_entity).attributes["effect"] == "off"
    finally:
        _stop(patches)


async def test_a_late_advert_picks_the_command_set_before_the_first_command(hass: HomeAssistant):
    """Issue #69: a command's bytes follow the advert, not a stale command set.

    With nothing in the advert cache at setup, the firmware string
    TR2309R012-01 picks TYPE2.  The tree's advert (0x0d) turns up before the
    first command, so turn on has to go out as the TYPE1 LEDON, not as TURN.
    """
    fake = FakeLight()
    entry, instance, patches = await _setup(hass, None, fake)
    try:
        assert instance.advert_device_type is None
        assert instance._command_type == "TYPE2"
        with patch.object(
            idealled.bluetooth,
            "async_last_service_info",
            return_value=SimpleNamespace(manufacturer_data=TYPE1_ADVERT, name="ISP-ABE09B"),
        ):
            await instance.turn_on()
        assert instance.advert_device_type == "Advert type 0x0d"
        assert instance._command_type == "TYPE1"
        assert fake.names() == ["LEDON"]
    finally:
        _stop(patches)



async def test_adverts_are_followed_from_setup(hass: HomeAssistant):
    """Issue #69: the device type is learnt from the advert, not on connecting.

    Setup registers for this light's adverts, so one arriving picks the
    command set without anything connecting, an advert that says nothing about
    the device type leaves it alone, and unloading drops the subscription.
    """
    fake = FakeLight()
    seen: dict = {}
    unsub = Mock()

    def _register(hass_, callback_, match_dict, mode):
        if mode is not idealled.bluetooth.BluetoothScanningMode.PASSIVE:
            return Mock()  # active scans for the type: test_ha_active_scan.py
        seen["callback"] = callback_
        seen["match"] = match_dict
        seen["mode"] = mode
        return unsub

    with patch.object(idealled.bluetooth, "async_register_callback", _register):
        entry, instance, patches = await _setup(hass, None, fake)
    try:
        assert seen["match"] == {"address": MAC.upper(), "connectable": False}
        assert seen["mode"] is idealled.bluetooth.BluetoothScanningMode.PASSIVE
        assert instance._command_type == "TYPE2"  # firmware TR2309R012-01

        # The tree advertises: TYPE1, and the 20 x 20 grid for the paint card
        with patch.object(
            idealled.bluetooth,
            "async_last_service_info",
            return_value=SimpleNamespace(manufacturer_data=TYPE1_ADVERT, name="ISP-ABE09B"),
        ):
            seen["callback"](None, None)
        assert instance._command_type == "TYPE1"
        assert instance.paint_grid["columns"] == 20
        assert fake.writes == []  # nothing connected

        # An advert with no device type in it keeps what the light has said
        with patch.object(
            idealled.bluetooth,
            "async_last_service_info",
            return_value=SimpleNamespace(manufacturer_data={0x004C: b"\x02\x15"}, name="ISP-ABE09B"),
        ):
            seen["callback"](None, None)
        assert instance._command_type == "TYPE1"
        assert instance.advert_device_type == "Advert type 0x0d"

        assert not unsub.called
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert unsub.called
    finally:
        _stop(patches)


def test_service_field_names_are_plain_strings() -> None:
    """The light service fields keep their names on either side of 2026.11.

    light.py takes the names from LightServiceArgument where Home Assistant has
    it, and from the deprecated ATTR_* constants where it does not.  Either way
    they must be plain strings: the paint services name their fields with them,
    and voluptuous refuses an enum as a schema key.
    """
    from custom_components.ideal_led import light

    for name, value in (
        ("ATTR_BRIGHTNESS", "brightness"),
        ("ATTR_EFFECT", "effect"),
        ("ATTR_HS_COLOR", "hs_color"),
        ("ATTR_RGB_COLOR", "rgb_color"),
    ):
        actual = getattr(light, name)
        assert actual == value
        assert type(actual) is str, f"{name} is {type(actual).__name__}, not a plain str"


def test_vol_compat_follows_config_validation() -> None:
    """The schemas here are built with the library Home Assistant validates with.

    Home Assistant moved from voluptuous to probatio, and no longer installs
    voluptuous, so the one to use is whichever config_validation imported.
    """
    import homeassistant.helpers.config_validation as cv

    from custom_components.ideal_led import vol_compat

    # cv.byte is built by the library Home Assistant uses, whichever that is.
    assert vol_compat.vol.__name__ == type(cv.byte).__module__.split(".")[0]


def test_vol_compat_picks_probatio_over_voluptuous(monkeypatch) -> None:
    """Both installed, as on Home Assistant 2026.10, means probatio."""
    from types import ModuleType

    from custom_components.ideal_led import vol_compat

    probatio = ModuleType("probatio")
    probatio.Schema = object
    voluptuous = ModuleType("voluptuous")
    voluptuous.Schema = object

    fake_cv = ModuleType("config_validation")
    fake_cv.vol = voluptuous
    fake_cv.probatio = probatio
    monkeypatch.setattr(vol_compat, "cv", fake_cv)
    assert vol_compat._library() is probatio

    # Home Assistant before the move exposes the module as cv.vol alone.
    del fake_cv.probatio
    assert vol_compat._library() is voluptuous

    # A name we do not know falls back to what is installed.
    fake_cv_empty = ModuleType("config_validation")
    monkeypatch.setattr(vol_compat, "cv", fake_cv_empty)
    assert vol_compat._library().__name__ in ("probatio", "voluptuous")
