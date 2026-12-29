"""The forced command set option: lower case values, and the old upper case ones.

The option is stored lower case so Home Assistant will translate the selector
(hassfest only allows [a-z0-9-_]+ as a translation key).  Config entries saved
before 0.2.0 hold the upper case name of the command set, so both have to pick
the same command set, and "auto" has to force nothing at all.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.ideal_led import idealled  # noqa: E402
from custom_components.ideal_led.const import (  # noqa: E402
    COMMAND_BYTES,
    COMMAND_SET_AUTO,
    COMMAND_SET_CHOICES,
)

MAC = "45:FD:E2:AB:E0:9B"
COMPONENT = Path(idealled.__file__).parent


def _instance(hass: HomeAssistant, command_set: str) -> idealled.IDEALLEDInstance:
    ble_device = SimpleNamespace(name="ISP-ABE09B", address=MAC)
    with patch.object(
        idealled.bluetooth, "async_ble_device_from_address", return_value=ble_device
    ):
        return idealled.IDEALLEDInstance(
            MAC, 120, "TR2309R012-01", hass, settle=0, command_set=command_set
        )


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("type1", "TYPE1"),
        ("type2", "TYPE2"),
        ("type2_legacy", "TYPE2_LEGACY"),
        # Entries saved before 0.2.0 kept the upper case name
        ("TYPE1", "TYPE1"),
        ("TYPE2", "TYPE2"),
        ("TYPE2_LEGACY", "TYPE2_LEGACY"),
    ],
)
async def test_forced_command_set(
    hass: HomeAssistant, stored: str, expected: str
) -> None:
    """Both spellings of a stored option force the same command set."""
    assert _instance(hass, stored)._forced_command_type == expected


@pytest.mark.parametrize("stored", [COMMAND_SET_AUTO, "", "nonsense"])
async def test_auto_forces_nothing(hass: HomeAssistant, stored: str) -> None:
    """"auto", and anything unrecognised, leave detection alone."""
    assert _instance(hass, stored)._forced_command_type is None


def test_choices_are_translated_and_known() -> None:
    """Every choice has a translation, and names a real command set."""
    options = json.loads((COMPONENT / "translations" / "en.json").read_text())
    options = options["selector"]["command_set"]["options"]
    assert list(options) == COMMAND_SET_CHOICES
    for choice in COMMAND_SET_CHOICES:
        # hassfest only accepts [a-z0-9-_]+ as a translation key
        assert choice == choice.lower()
        assert choice == COMMAND_SET_AUTO or choice.upper() in COMMAND_BYTES
