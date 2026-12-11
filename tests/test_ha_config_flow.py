"""Config flow: a light already set up is not offered again (issue #62).

Lights added by hand before 0.0.15 had a lower-case unique ID, while Bluetooth
discovery uses the upper-case address, and HA compares unique IDs exactly.
"""
from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.const import CONF_MAC  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.ideal_led.config_flow import iDealLedFlowHandler  # noqa: E402
from custom_components.ideal_led.const import DOMAIN  # noqa: E402


@pytest.mark.parametrize(
    ("unique_id", "mac"),
    [
        ("dd:b5:f7:a5:dd:d5", "dd:b5:f7:a5:dd:d5"),  # added by hand, old flow
        (None, "dd:b5:f7:a5:dd:d5"),                 # no unique ID at all
        ("DD:B5:F7:A5:DD:D5", "DD:B5:F7:A5:DD:D5"),  # added from discovery
    ],
)
async def test_mac_configured_ignores_case(hass, unique_id, mac):
    MockConfigEntry(domain=DOMAIN, unique_id=unique_id, data={CONF_MAC: mac, "name": "ISP-A5DDD5"}).add_to_hass(hass)
    flow = iDealLedFlowHandler()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.context = {"source": "bluetooth"}
    assert flow._mac_configured("DD:B5:F7:A5:DD:D5")
    assert flow._mac_configured("dd:b5:f7:a5:dd:d5")
    assert not flow._mac_configured("DD:B5:F7:42:0F:DD")
