"""bigrobot-guard components.

The command / event-listener modules import the plugin-root ``bigrobot_guard_core``
package. At runtime the SDK imports them as ``components.*`` with the plugin
directory on ``sys.path``; this package initializer makes that explicit and holds
the single guarded path insertion for the whole plugin.
"""
from __future__ import annotations

import os
import sys

_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)