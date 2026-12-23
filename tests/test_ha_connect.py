"""Connecting: resolving characteristics and recovering from a stale service cache.

Issue #75: the fallback called client.get_services(), which bleak 1.0 removed,
so a connection whose characteristics didn't resolve raised AttributeError
instead of rediscovering the device's services.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402

MAC = "45:FD:E2:AB:E0:9B"
NOTIFY = idealled.NOTIFY_CHARACTERISTIC_UUIDS[0]
WRITE_CMD = idealled.WRITE_CMD_CHARACTERISTIC_UUIDS[0]
WRITE_COL = idealled.WRITE_COL_CHARACTERISTIC_UUIDS[0]


class FakeServices:
    """A GATT service collection holding the given characteristic UUIDs."""

    def __init__(self, uuids: list[str]) -> None:
        self._chars = {uuid: SimpleNamespace(uuid=uuid) for uuid in uuids}

    def get_characteristic(self, uuid: str):
        return self._chars.get(uuid)


class FakeClient:
    """Enough of BleakClientWithServiceCache for _ensure_connected."""

    def __init__(self, uuids: list[str]) -> None:
        self.services = FakeServices(uuids)
        self.is_connected = True
        self.mtu_size = 23
        self.cache_cleared = False
        self.disconnected = False
        self.notified: list = []

    async def clear_cache(self) -> bool:
        self.cache_cleared = True
        return True

    async def disconnect(self) -> None:
        self.disconnected = True
        self.is_connected = False

    async def start_notify(self, uuid, callback) -> None:
        self.notified.append(uuid)


def _instance(hass: HomeAssistant) -> idealled.IDEALLEDInstance:
    ble_device = SimpleNamespace(name="ISP-ABE09B", address=MAC)
    with patch.object(
        idealled.bluetooth, "async_ble_device_from_address", return_value=ble_device
    ):
        instance = idealled.IDEALLEDInstance(MAC, 120, "TR2309R012-01", hass, settle=0)
    # Nothing here should go near the real radio or the clock
    instance._reset_disconnect_timer = lambda: None
    instance.refresh_advert = lambda: None
    instance._firmware_unknown = lambda: False
    return instance


async def test_connect_resolves_characteristics(hass: HomeAssistant) -> None:
    """The happy path: the characteristics resolve and the services are cached."""
    instance = _instance(hass)
    client = FakeClient([NOTIFY, WRITE_CMD, WRITE_COL])

    async def _establish(*args, **kwargs):
        return client

    with patch.object(idealled, "establish_connection", _establish):
        await instance._ensure_connected()

    assert instance._read_uuid.uuid == NOTIFY
    assert instance._write_uuid.uuid == WRITE_CMD
    assert instance._write_colour_uuid.uuid == WRITE_COL
    assert instance._cached_services is client.services
    assert client.notified == [instance._read_uuid]
    assert not client.cache_cleared


async def test_stale_service_cache_is_cleared_and_rediscovered(hass: HomeAssistant) -> None:
    """Issue #75: missing characteristics clear the cache and reconnect, no get_services()."""
    instance = _instance(hass)
    instance._cached_services = FakeServices([])
    stale = FakeClient([])  # the device's services came back empty
    fresh = FakeClient([NOTIFY, WRITE_CMD, WRITE_COL])
    clients = [stale, fresh]
    calls: list[dict] = []

    async def _establish(*args, **kwargs):
        calls.append(kwargs)
        return clients.pop(0)

    with patch.object(idealled, "establish_connection", _establish):
        await instance._ensure_connected()

    assert stale.cache_cleared and stale.disconnected
    # The second attempt must not hand the stale services back to the client
    assert len(calls) == 2 and calls[1].get("cached_services") is None
    assert instance._read_uuid.uuid == NOTIFY
    assert instance._cached_services is fresh.services
    assert instance._client is fresh


async def test_characteristics_still_missing_raises(hass: HomeAssistant) -> None:
    """A device that really is missing the characteristics fails with a clear error."""
    instance = _instance(hass)
    clients = [FakeClient([]), FakeClient([NOTIFY])]

    async def _establish(*args, **kwargs):
        return clients.pop(0)

    with patch.object(idealled, "establish_connection", _establish), pytest.raises(
        Exception, match="missing the characteristics"
    ):
        await instance._ensure_connected()

    assert instance._cached_services is None
    assert instance._client is None

