"""The advert formats the lights use, and what discovery makes of them.

Issue #86: a Koopower MT-xxxxxx tree, sold with the older "Magical LED" app,
advertises on the same company id as the rest but with the data starting
00 56 rather than 00 61.  Before this the advert said nothing, the firmware
string could not be read either, and the command set fell back to TYPE2,
where the light ignores everything.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.ideal_led.idealled import (  # noqa: E402
    IDEALLEDInstance,
    advert_command_type,
    discovery_verdict,
    parse_advert,
)

_label = lambda advert: IDEALLEDInstance.advert_device_type.fget(  # noqa: E731
    SimpleNamespace(_advert=advert)
)

# Exactly what issue #86 reported in its diagnostics
MT_ADVERT = {0x5254: bytes.fromhex("005603")}
# An ISP- tree, for comparison: the TR format, device type 0x0d
TR_ADVERT = {0x5254: bytes.fromhex("00610d")}


def test_mt_advert_is_read_as_type1():
    info = parse_advert(MT_ADVERT)
    assert info["matched"]
    assert info["format"] == "MT"
    assert info["device_type"] == 0x03
    assert advert_command_type(info) == "TYPE1"
    # No LED count is decoded for this format
    assert "led_count" not in info


def test_tr_advert_is_unchanged():
    info = parse_advert(TR_ADVERT)
    assert info["format"] == "TR"
    assert info["device_type"] == 0x0D
    assert advert_command_type(info) == "TYPE1"


def test_device_types_are_not_read_across_formats():
    """0x0d means a tree in the TR format and nothing known in the MT one."""
    mt = parse_advert({0x5254: bytes.fromhex("00560d")})
    assert mt["format"] == "MT"
    assert advert_command_type(mt) is None


def test_mt_light_is_offered_by_discovery():
    supported, reason = discovery_verdict("MT-FF42A5", MT_ADVERT)
    assert supported
    assert "MT" in reason


def test_unknown_mt_type_with_a_known_name_is_still_offered():
    supported, _ = discovery_verdict("MT-FF42A5", {0x5254: bytes.fromhex("005699")})
    assert supported


def test_unknown_mt_type_with_an_unknown_name_is_turned_down():
    """And says so without raising: the message used to format a None type."""
    supported, reason = discovery_verdict("Somebody else's light", {0x5254: bytes.fromhex("005699")})
    assert not supported
    assert "0x99" in reason


def test_the_tr_unsupported_list_does_not_reach_the_mt_format():
    """0x0f is the app's 25 lamp strip in the TR format only."""
    assert not discovery_verdict("Lamp strip", {0x5254: bytes.fromhex("00610f")})[0]
    # The same byte in an MT advert is simply unknown, not a refused product
    supported, reason = discovery_verdict("MT-FF42A5", {0x5254: bytes.fromhex("00560f")})
    assert supported
    assert "doesn't support" not in reason


def test_an_advert_from_another_company_says_nothing():
    info = parse_advert({0x004C: b"\x02\x15"})
    assert not info["matched"]
    assert info["format"] is None
    assert advert_command_type(info) is None
    assert not discovery_verdict("Some iPhone", {0x004C: b"\x02\x15"})[0]


def test_the_label_names_the_format():
    """So a recalled type is never read against the wrong table."""
    assert _label({"device_type": 0x03, "format": "MT"}) == "Advert type MT 0x03"
    assert _label({"device_type": 0x0D, "format": "TR"}) == "Advert type 0x0d"


@pytest.mark.parametrize(
    ("hw_version", "format_", "command_type"),
    [
        ("Advert type MT 0x03", "MT", "TYPE1"),
        ("Advert type 0x0d", "TR", "TYPE1"),  # written before formats were named
        ("Advert type 0x10", "TR", "TYPE2"),
    ],
)
async def test_the_type_survives_a_restart(hass, hw_version, format_, command_type):
    """The device page keeps the type while the light has not advertised."""
    device = SimpleNamespace(hw_version=hw_version)
    instance = SimpleNamespace(
        _hass=hass, _advert=None, _registry_device=lambda registry: device
    )
    IDEALLEDInstance._recall_advert(instance)
    assert instance._advert["format"] == format_
    assert advert_command_type(instance._advert) == command_type


def test_the_mt_name_prefix_alone_does_not_discover():
    """"MT-" is short enough to match other vendors' devices, so it is not a
    manifest matcher: a device has to advertise the manufacturer data first."""
    import json
    from pathlib import Path

    manifest = json.loads(
        (Path(__file__).parent.parent / "custom_components" / "ideal_led" / "manifest.json").read_text()
    )
    names = [m.get("local_name") for m in manifest["bluetooth"]]
    assert "MT-*" not in names
    assert {"manufacturer_id": 0x5254, "manufacturer_data_start": [0, 0x56]} in manifest["bluetooth"]
