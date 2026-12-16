"""The Scene Builder's scenes: kept by the integration, made of parts, each a `scene.*` entity.

A scene is a set of lights with the values each should take. It's applied in **parts**, all at the same moment:

- a **Zigbee2MQTT part** for each Z2M group whose lights are all in the scene: the values are stored in the bulbs
  (`scene_store`) and recalled with one group command, so those lights change together;
- an **HA part** for every other light: a command per light (with its Send Method).

Saving a scene with a Z2M part sets those lights to the scene's values first (Z2M stores what the bulbs are doing),
so the lights change while it saves. Deleting it removes the stored Z2M scene too.

A light's value can come from a **palette** colour (a Color Entity, such as `color.theater_golden`): the value is
copied in when chosen, and the link kept, so the page can say when the palette colour has changed since.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any
import uuid

from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .apply import async_apply_targets
from .const import DOMAIN, STORAGE_VERSION
from .play import async_wait_quiet, capture_light

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY_SCENES = f"{DOMAIN}.scenes"
SIGNAL_SCENES = f"{DOMAIN}_built_scenes"
TARGET_KEYS = ("state", "brightness", "color_mode", "color_temp_kelvin", "xy_color", "hs_color", "rgb_color",
               "rgbw_color", "rgbww_color", "effect", "color_entity")
PALETTE_DOMAINS = ("color", "input_color")


def palette_value(state: State | None) -> dict[str, Any] | None:
    """A Color Entity's colour as scene values (the card's inputColorStateToPresetValue, in Python)."""
    if state is None:
        return None
    a = state.attributes
    out: dict[str, Any] = {}
    cp = a.get("color_params")
    if isinstance(cp, Mapping):
        if cp.get("brightness") is not None:
            out["brightness"] = cp["brightness"]
        elif a.get("brightness") is not None:
            out["brightness"] = a["brightness"]
        if cp.get("color_temp_kelvin") is not None:
            return {**out, "color_mode": "color_temp", "color_temp_kelvin": cp["color_temp_kelvin"]}
        for key, mode in (("xy_color", "xy"), ("hs_color", "hs"), ("rgb_color", "rgb"), ("rgbw_color", "rgbw"),
                          ("rgbww_color", "rgbww")):
            if isinstance(cp.get(key), (list, tuple)):
                return {**out, "color_mode": mode, key: list(cp[key])}
    if a.get("brightness") is not None:
        out.setdefault("brightness", a["brightness"])
    if a.get("kind") == "white" and a.get("color_temp_kelvin"):
        return {**out, "color_mode": "color_temp", "color_temp_kelvin": a["color_temp_kelvin"]}
    if isinstance(a.get("rgb_color"), (list, tuple)) and len(a["rgb_color"]) == 3:
        return {**out, "color_mode": "rgb", "rgb_color": list(a["rgb_color"])}
    hexv = str(state.state or "")
    if len(hexv) == 7 and hexv.startswith("#"):
        try:
            return {**out, "color_mode": "rgb", "rgb_color": [int(hexv[i:i + 2], 16) for i in (1, 3, 5)]}
        except ValueError:
            pass
    return None


def clean_target(raw: Mapping[str, Any]) -> dict[str, Any]:
    t = {k: raw[k] for k in TARGET_KEYS if raw.get(k) is not None}
    t["state"] = "off" if str(t.get("state", "on")) == "off" else "on"
    if t["state"] == "off":
        return {"state": "off"}
    if "brightness" in t:
        t["brightness"] = max(1, min(255, int(t["brightness"])))
    return t


class BuiltScenes:
    def __init__(self, hass: HomeAssistant, z2m_fn, methods_fn) -> None:
        self.hass = hass
        self._z2m_fn = z2m_fn  # -> Z2M | None
        self._methods_fn = methods_fn  # -> {light: send method}
        self.scenes: dict[str, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_SCENES)
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.scenes = {s["id"]: s for s in data.get("scenes") or [] if isinstance(s, dict) and s.get("id")}

    async def _save(self) -> None:
        await self._store.async_save({"scenes": list(self.scenes.values())})

    @property
    def z2m(self):
        z = self._z2m_fn()
        return z if z is not None and z.available else None

    # ---- helpers for the page
    def capture(self, lights: list[str]) -> dict[str, dict[str, Any]]:
        out = {}
        for eid in lights:
            if (cap := capture_light(self.hass, eid)) is not None:
                out[eid] = cap
        return out

    def plan(self, lights: list[str]) -> dict[str, Any]:
        """Which lights go in one Zigbee2MQTT group command, and which one by one."""
        z = self.z2m
        used, left = z.cover(lights) if z else ([], list(lights))
        return {"z2m": [{"group": g.name, "lights": g.lights} for g in used], "ha": left}

    def palette(self) -> list[dict[str, Any]]:
        out = []
        for st in self.hass.states.async_all(PALETTE_DOMAINS):
            if (v := palette_value(st)) is not None:
                out.append({"entity_id": st.entity_id, "name": st.attributes.get("friendly_name", st.entity_id),
                            "value": v})
        return sorted(out, key=lambda p: str(p["name"]).lower())

    def palette_changed(self, scene: Mapping[str, Any]) -> list[str]:
        """Lights whose palette colour has changed since the scene was saved."""
        out = []
        for eid, t in (scene.get("lights") or {}).items():
            ce = t.get("color_entity")
            if not ce:
                continue
            now = palette_value(self.hass.states.get(ce))
            if now is not None and any(now.get(k) != t.get(k) for k in now if k != "brightness"):
                out.append(eid)
        return out

    def entity_id(self, sid: str) -> str | None:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

        return er.async_get(self.hass).async_get_entity_id("scene", DOMAIN, f"built_{sid}")

    def by_entity(self, entity_id: str) -> dict[str, Any] | None:
        for sid, sc in self.scenes.items():
            if self.entity_id(sid) == entity_id:
                return sc
        return None

    def targets(self, entity_id: str) -> dict[str, dict[str, Any]] | None:
        sc = self.by_entity(entity_id)
        if sc is None:
            return None
        return {e: {k: v for k, v in t.items() if k != "color_entity"} for e, t in sc["lights"].items()}

    # ---- apply
    async def async_apply(self, sid: str, transition: float | None = None) -> None:
        sc = self.scenes.get(sid)
        if sc is None:
            raise HomeAssistantError(f"No scene {sid}")
        z = self.z2m
        jobs = []
        ha_lights = set(sc["lights"])
        for part in sc.get("parts") or []:
            if part.get("kind") == "z2m":
                if z is None or part["group"] not in z.groups:
                    continue  # Zigbee2MQTT isn't reachable: these lights are sent one by one instead
                jobs.append(z.async_recall(part["group"], int(part["scene_id"]), transition))
                ha_lights -= set(part.get("lights") or [])
        targets = {e: {k: v for k, v in t.items() if k != "color_entity"}
                   for e, t in sc["lights"].items() if e in ha_lights}
        if targets:
            jobs.append(async_apply_targets(self.hass, targets, transition=transition, methods=self._methods_fn()))
        await asyncio.gather(*jobs)

    # ---- save / delete
    async def async_save(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ServiceValidationError("A scene needs a name")
        lights = {str(e): clean_target(t) for e, t in (raw.get("lights") or {}).items()
                  if isinstance(t, Mapping) and str(e).startswith("light.")}
        if not lights:
            raise ServiceValidationError("A scene needs at least one light")
        async with self._lock:
            sid = str(raw.get("id") or "") or slugify(name) or uuid.uuid4().hex[:8]
            if not raw.get("id"):
                base, n = sid, 2
                while sid in self.scenes:
                    sid, n = f"{base}_{n}", n + 1
            old = self.scenes.get(sid)
            old_z = {p["group"]: p for p in (old or {}).get("parts") or [] if p.get("kind") == "z2m"}
            plan = self.plan(list(lights))
            parts: list[dict[str, Any]] = []
            z = self.z2m
            for g in plan["z2m"]:
                grp = g["group"]
                prev = old_z.pop(grp, None)
                scene_id = int(prev["scene_id"]) if prev else z.free_scene_id(grp)
                group_targets = {e: lights[e] for e in g["lights"]}
                # Zigbee2MQTT stores what the bulbs are doing: set them first, let them settle, then store.
                await async_apply_targets(self.hass, group_targets, methods=self._methods_fn())
                await async_wait_quiet(self.hass, g["lights"], quiet=1.5, timeout=20)
                await z.async_store(grp, scene_id, name)
                z.groups[grp].scenes[scene_id] = name  # until Z2M publishes its groups again
                parts.append({"kind": "z2m", "group": grp, "scene_id": scene_id, "lights": g["lights"]})
            for grp, prev in old_z.items():  # a Z2M part the scene no longer has
                if z is not None and grp in z.groups:
                    await z.async_remove(grp, int(prev["scene_id"]))
            if plan["ha"]:
                parts.append({"kind": "ha", "lights": plan["ha"]})
            sc = {"id": sid, "name": name, "icon": raw.get("icon") or None, "lights": lights, "parts": parts,
                  "saved_at": dt_util.utcnow().isoformat()}
            self.scenes[sid] = sc
            await self._save()
        async_dispatcher_send(self.hass, SIGNAL_SCENES)
        return sc

    async def async_delete(self, sid: str) -> None:
        async with self._lock:
            sc = self.scenes.pop(sid, None)
            if sc is None:
                raise ServiceValidationError(f"No scene {sid}")
            z = self.z2m
            for p in sc.get("parts") or []:
                if p.get("kind") == "z2m" and z is not None and p["group"] in z.groups:
                    await z.async_remove(p["group"], int(p["scene_id"]))
            await self._save()
        async_dispatcher_send(self.hass, SIGNAL_SCENES)

    @callback
    def info(self, sc: Mapping[str, Any]) -> dict[str, Any]:
        return {**sc, "entity_id": self.entity_id(sc["id"]), "palette_changed": self.palette_changed(sc)}
