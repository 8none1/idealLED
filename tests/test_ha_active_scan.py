"""An IDL- light names its type only in answer to an active scan.

Bluetooth proxies mostly scan passively, so ask Home Assistant for active
scans while the type is unknown, and stop asking once it is known.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.ideal_led import idealled  # noqa: E402

from test_ha_paint import (  # noqa: E402, F401
    TYPE1_ADVERT,
    FakeLight,
    _setup,
    _stop,
    auto_enable_custom_integrations,
)

ACTIVE = idealled.bluetooth.BluetoothScanningMode.ACTIVE
PASSIVE = idealled.bluetooth.BluetoothScanningMode.PASSIVE


@pytest.fixture
def subscriptions():
    """The live advert subscriptions: [mode, callback]."""
    live = []

    def _register(_hass, callback, _matcher, mode, **_kwargs):
        item = [mode, callback]
        live.append(item)
        return lambda: live.remove(item)

    with patch.object(idealled.bluetooth, "async_register_callback", _register):
        yield live


async def test_active_scans_until_the_type_is_known(hass, subscriptions):
    entry, instance, patches = await _setup(hass, None, FakeLight())
    try:
        assert [mode for mode, _ in subscriptions] == [ACTIVE, PASSIVE]

        info = SimpleNamespace(manufacturer_data=TYPE1_ADVERT, name="IDL-ABE09B")
        with patch.object(idealled.bluetooth, "async_last_service_info", return_value=info):
            subscriptions[-1][1](info, None)
            await hass.async_block_till_done()
        assert instance.advert_device_type is not None
        assert [mode for mode, _ in subscriptions] == [PASSIVE]

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert subscriptions == []
    finally:
        _stop(patches)


async def test_no_active_scans_when_the_type_is_known(hass, subscriptions):
    _entry, _instance, patches = await _setup(hass, TYPE1_ADVERT, FakeLight())
    try:
        assert [mode for mode, _ in subscriptions] == [PASSIVE]
    finally:
        _stop(patches)


async def test_unload_stops_the_active_scans(hass, subscriptions):
    entry, _instance, patches = await _setup(hass, None, FakeLight())
    try:
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert subscriptions == []
    finally:
        _stop(patches)


async def test_type_is_remembered_over_a_restart(hass, subscriptions):
    """The device page keeps the type, so a restart needs no active scans."""
    entry, _instance, patches = await _setup(hass, TYPE1_ADVERT, FakeLight())
    try:
        with patch.object(idealled.bluetooth, "async_last_service_info", return_value=None):
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        instance = hass.data[idealled.DOMAIN][entry.entry_id]
        assert instance.advert_device_type == "Advert type 0x0d"
        assert instance._command_type == "TYPE1"
        assert [mode for mode, _ in subscriptions] == [PASSIVE]
    finally:
        _stop(patches)
