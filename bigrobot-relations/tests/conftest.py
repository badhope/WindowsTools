from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from bigrobot_relations_core.store import RelationsStore, sanitize_note
from main import BigRobotRelationsPlugin, STATE_KEY


@pytest.fixture
def store():
    return RelationsStore()


@pytest.fixture
def plugin():
    p = BigRobotRelationsPlugin()
    p._state_loaded = True
    storage = {}

    async def get_plugin_storage(key):
        return storage.get(key)

    async def set_plugin_storage(key, value):
        storage[key] = value

    p.get_plugin_storage = get_plugin_storage
    p.set_plugin_storage = set_plugin_storage
    p._test_storage = storage
    return p