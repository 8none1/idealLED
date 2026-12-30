"""What the firmware string is turned into.

Issue #86: a light that reported no firmware string at all was recorded as
model "R012-01", which is a real model belonging to other lights, so the
diagnostics looked as though the device had named itself.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.ideal_led.idealled import IDEALLEDInstance  # noqa: E402


def _detect(firmware):
    instance = SimpleNamespace(_firmware_version=firmware, _command_type=None)
    model = IDEALLEDInstance._detect_model_from_firmware(instance)
    return model, instance._command_type


@pytest.mark.parametrize("firmware", ["unknown", "0.0.1", "", "nonsense"])
def test_an_unreadable_firmware_string_names_no_model(firmware):
    model, command_type = _detect(firmware)
    assert model is None
    assert command_type == "TYPE2"  # the app's default for an unknown device


def test_a_firmware_string_still_names_its_model():
    assert _detect("TR2309R012-01") == ("R012-01", "TYPE2")
    assert _detect("TR2312R002-11") == ("R002-11", "TYPE1")
    # The override table is checked first, and keeps the whole string
    assert _detect("TR2503R004-01") == ("TR2503R004-01", "TYPE2")
