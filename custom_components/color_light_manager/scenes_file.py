"""Read and write scenes.yaml, the way Home Assistant's own scene editor does."""

from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump, load_yaml

_LOCK = asyncio.Lock()


def _read(path: str) -> list[dict[str, Any]]:
    if not os.path.isfile(path):
        return []
    data = load_yaml(path)
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError(f"{path} doesn't hold a list of scenes")
    return data


def _upsert(path: str, entry: dict[str, Any]) -> bool:
    """Add or replace the scene with entry's id. A one-time backup is kept beside the file.

    Returns True when an existing scene was replaced.
    """
    data = _read(path)
    backup = f"{path}.bak-color-light-manager"
    if os.path.isfile(path) and not os.path.isfile(backup):
        shutil.copy2(path, backup)
    replaced = False
    for i, cur in enumerate(data):
        if isinstance(cur, dict) and cur.get("id") == entry["id"]:
            data[i] = entry
            replaced = True
            break
    else:
        data.append(entry)
    write_utf8_file_atomic(path, dump(data))  # dump first: a dump error leaves the file alone
    return replaced


def _remove_prefixed(path: str, prefix: str) -> list[str]:
    data = _read(path)
    keep = [e for e in data if not (isinstance(e, dict) and str(e.get("id", "")).startswith(prefix))]
    removed = [str(e["id"]) for e in data if e not in keep]
    if removed:
        backup = f"{path}.bak-color-light-manager"
        if not os.path.isfile(backup):
            shutil.copy2(path, backup)
        write_utf8_file_atomic(path, dump(keep))
    return removed


async def async_remove_scenes(hass: HomeAssistant, path: str, prefix: str) -> list[str]:
    async with _LOCK:
        return await hass.async_add_executor_job(_remove_prefixed, path, prefix)


async def async_read_scenes(hass: HomeAssistant, path: str) -> list[dict[str, Any]]:
    async with _LOCK:
        return await hass.async_add_executor_job(_read, path)


async def async_upsert_scene(hass: HomeAssistant, path: str, entry: dict[str, Any]) -> bool:
    async with _LOCK:
        return await hass.async_add_executor_job(_upsert, path, entry)
