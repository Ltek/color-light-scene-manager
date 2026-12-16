"""A `scene.*` entity for each scene made in the Scene Builder. Turning it on applies all its parts at once."""

from __future__ import annotations

from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .builder import SIGNAL_SCENES, BuiltScenes
from .const import DOMAIN

DATA_BUILT = f"{DOMAIN}_built"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    built: BuiltScenes = hass.data[DATA_BUILT]
    known: dict[str, BuiltScene] = {}

    @callback
    def _sync() -> None:
        new = [BuiltScene(built, sid) for sid in built.scenes if sid not in known]
        for e in new:
            known[e.sid] = e
        if new:
            add(new)
        reg = er.async_get(hass)
        for sid in [s for s in known if s not in built.scenes]:
            ent = known.pop(sid)
            if ent.entity_id and reg.async_get(ent.entity_id):
                reg.async_remove(ent.entity_id)
        for e in known.values():
            if e.hass is not None:
                e.async_write_ha_state()

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_SCENES, _sync))
    _sync()


class BuiltScene(Scene):
    _attr_should_poll = False

    def __init__(self, built: BuiltScenes, sid: str) -> None:
        self.built = built
        self.sid = sid
        self._attr_unique_id = f"built_{sid}"
        self._attr_name = built.scenes[sid]["name"]

    @property
    def name(self) -> str:
        sc = self.built.scenes.get(self.sid)
        return sc["name"] if sc else self.sid

    @property
    def icon(self) -> str | None:
        sc = self.built.scenes.get(self.sid) or {}
        return sc.get("icon") or "mdi:palette"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sc = self.built.scenes.get(self.sid) or {}
        return {
            "entity_id": list(sc.get("lights") or {}),  # as HA's own scenes: the entities it sets
            "parts": [{"kind": p["kind"], **({"group": p["group"]} if p["kind"] == "z2m" else {}),
                       "lights": len(p.get("lights") or [])} for p in sc.get("parts") or []],
        }

    async def async_activate(self, **kwargs: Any) -> None:
        await self.built.async_apply(self.sid, kwargs.get("transition"))
