"""Import the integration's pure modules (paint.py, pattern.py) without Home Assistant.

The package __init__.py imports Home Assistant, so register a bare package
pointing at the source directory instead (as lednetwf_ble's tests do).
When Home Assistant is installed (pytest-homeassistant-custom-component),
test_ha_*.py files use the real package instead.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "ideal_led"

try:
    import homeassistant  # noqa: F401
    HAVE_HA = True
except ImportError:
    HAVE_HA = False

if HAVE_HA:
    sys.path.insert(0, str(ROOT))
    pytest_plugins = ["pytest_homeassistant_custom_component"]
elif "ideal_led" not in sys.modules:
    pkg = types.ModuleType("ideal_led")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules["ideal_led"] = pkg
