"""The validation library Home Assistant itself is using.

Home Assistant used voluptuous for years.  The dev branch that becomes 2027.1
replaced it with probatio, dropped voluptuous from its requirements and its
constraints, and banned the import in core, so `import voluptuous as vol` will
fail on a Home Assistant that never installs voluptuous.

Both libraries are fine for what this integration builds: Schema, Required,
Optional, Exclusive, All, Any, Coerce, Range, Length, In and ExactSequence
behave the same way.  What matters is using the *same* library Home Assistant
uses, because the schemas here are handed to Home Assistant (entity services,
websocket commands, config and options flows), and its validators and ours have
to come from one library.  So take the one `config_validation` imported rather
than guessing from what happens to be installed.

Usage: `from .vol_compat import vol`.
"""
from __future__ import annotations

from types import ModuleType

import homeassistant.helpers.config_validation as cv


def _library() -> ModuleType:
    """The module config_validation builds its own validators with."""
    # Home Assistant 2027.1 and later: `import probatio`.  Before that:
    # `import voluptuous as vol`.
    for attribute in ("probatio", "vol", "voluptuous"):
        module = getattr(cv, attribute, None)
        if isinstance(module, ModuleType) and hasattr(module, "Schema"):
            return module
    # config_validation stopped exposing the module under a name we know.  Fall
    # back to whichever library is installed, newest first.
    try:
        import probatio
    except ImportError:
        import voluptuous

        return voluptuous
    return probatio


vol = _library()
