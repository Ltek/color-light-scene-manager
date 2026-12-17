"""Scene sources: where a scene's targets (what each entity should be) come from.

v1 has one source, `scenes_yaml`: Home Assistant's own scenes, read from scenes.yaml by the scene's config
id. A scene HA can't read (a Zigbee2MQTT scene on the bulbs) gets the targets of its HA copy when it has one
(made by Play & record), so it can be matched too. Without either it's *opaque*: the room falls back to
"last activated, and nothing changed past the tolerances since".

Later sources (Z-Wave JS, Zigbee2MQTT) implement the same protocol.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

from homeassistant.core import HomeAssistant

from .scenes_file import async_read_scenes

_LOGGER = logging.getLogger(__name__)

Targets = dict[str, dict[str, Any]]


class SceneSource(Protocol):
    key: str

    def targets(self, scene: str) -> Targets | None:
        """entity -> wanted state/attributes; None = can't be read (opaque)."""

    async def async_refresh(self) -> None:
        """Read the scenes again (after a reload)."""

    async def async_apply(self, scene: str, transition: float | None = None) -> None:
        """Activate the scene."""


def _norm(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {"state": str(value)}


class ScenesYamlSource:
    key = "scenes_yaml"

    def __init__(self, hass: HomeAssistant, path_fn, recordings_fn, built_fn=None) -> None:
        self.hass = hass
        self._built_fn = built_fn  # -> BuiltScenes | None (the Scene Builder's scenes)
        self._path_fn = path_fn  # -> scenes.yaml path
        self._recordings_fn = recordings_fn  # -> {source scene: recording}
        self._by_id: dict[str, Targets] = {}

    async def async_refresh(self) -> None:
        try:
            entries = await async_read_scenes(self.hass, self._path_fn())
        except Exception as err:  # noqa: BLE001 - a broken file reads as no scenes, with a log line
            _LOGGER.warning("scenes file not read: %s", err)
            entries = []
        self._by_id = {
            str(e["id"]): {eid: _norm(v) for eid, v in (e.get("entities") or {}).items()}
            for e in entries
            if isinstance(e, dict) and e.get("id") is not None
        }

    def targets(self, scene: str) -> Targets | None:
        built = self._built_fn() if self._built_fn else None
        if built is not None and (t := built.targets(scene)) is not None:
            return t
        rec = self._recordings_fn().get(scene)
        if rec and rec.get("targets"):
            return {eid: _norm(v) for eid, v in rec["targets"].items()}
        state = self.hass.states.get(scene)
        cid = state.attributes.get("id") if state else None
        if cid is not None and str(cid) in self._by_id:
            return self._by_id[str(cid)]
        return None

    def observed(self, scene: str) -> bool:
        """True when the targets are what the lights reported (learned), not what the scene asks for."""
        built = self._built_fn() if self._built_fn else None
        if built is not None and built.targets(scene) is not None:
            return False
        rec = self._recordings_fn().get(scene)
        return bool(rec and rec.get("targets"))

    async def async_apply(self, scene: str, transition: float | None = None) -> None:
        data: dict[str, Any] = {"entity_id": scene}
        if transition is not None:
            data["transition"] = transition
        await self.hass.services.async_call("scene", "turn_on", data, blocking=True)
