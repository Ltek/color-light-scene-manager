"""Zigbee2MQTT, talked to over MQTT: its groups, and one group command for Off, scene recall, store and remove.

Zigbee2MQTT publishes its groups (members and stored scenes) on `<base>/bridge/groups`, retained. A group
command (`<base>/<group>/set`) is one Zigbee broadcast: every light in the group changes at the same moment, where
Home Assistant (a light group, an HA scene, `light.turn_on` on several lights) sends a command per light, which
visibly ripples. A Z2M group needn't exist in Home Assistant as a light: its scenes are enough.

It also publishes its devices on `<base>/bridge/devices`, retained: each one's Zigbee model and manufacturer (what the
device says), and Zigbee2MQTT's definition (vendor, model number, description, and what the light exposes, such as
its white range). The Lights tab uses them to list the kinds of light found, so a Fixture Profile can be made for each.

Members are matched to Home Assistant lights through the device registry (Z2M devices are identified as
`zigbee2mqtt_<ieee address>`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import json
import logging
import re
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

_LOGGER = logging.getLogger(__name__)
DEFAULT_BASE = "zigbee2mqtt"


@dataclass
class Z2MGroup:
    id: int
    name: str  # Z2M friendly name: the topic
    members: list[tuple[str, int | None]] = field(default_factory=list)  # (ieee, endpoint)
    lights: list[str] = field(default_factory=list)  # Home Assistant light entities
    unmatched: list[str] = field(default_factory=list)  # members with no HA light found
    scenes: dict[int, str] = field(default_factory=dict)  # Z2M scene id -> name

    def info(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "lights": self.lights, "unmatched": self.unmatched,
                "scenes": [{"id": k, "name": v} for k, v in sorted(self.scenes.items())]}


def _light_exposes(exposes: Any) -> list[dict[str, Any]]:
    out = []
    for e in exposes or []:
        if isinstance(e, dict) and e.get("type") == "light":
            out.append(e)
    return out


def device_summary(d: Any) -> dict[str, Any] | None:
    """One device from `bridge/devices`, kept only if it's a light: who made it, its model, its white range."""
    if not isinstance(d, dict) or not d.get("ieee_address"):
        return None
    df = d.get("definition") if isinstance(d.get("definition"), dict) else {}
    lights = _light_exposes(df.get("exposes"))
    if not lights:
        return None
    feats: set[str] = set()
    mired = []
    for lt in lights:
        for f in lt.get("features") or []:
            if not isinstance(f, dict):
                continue
            feats.add(str(f.get("name") or f.get("property") or ""))
            if f.get("name") == "color_temp" and isinstance(f.get("value_min"), (int, float)) and isinstance(f.get("value_max"), (int, float)):
                mired.append((f["value_min"], f["value_max"]))
    kelvin = None
    if mired:
        lo, hi = min(m[0] for m in mired), max(m[1] for m in mired)
        if lo > 0 and hi > 0:
            kelvin = [round(1_000_000 / hi), round(1_000_000 / lo)]
    return {"ieee": str(d["ieee_address"]).lower(), "friendly_name": str(d.get("friendly_name") or ""),
            "zigbee_model": str(d.get("model_id") or ""), "zigbee_manufacturer": str(d.get("manufacturer") or ""),
            "model": str(df.get("model") or ""), "vendor": str(df.get("vendor") or ""), "description": str(df.get("description") or ""),
            "endpoints": len(lights), "features": sorted(x for x in feats if x), "kelvin": kelvin,
            "software": str(d.get("software_build_id") or ""), "supported": bool(d.get("supported", True))}


class Z2M:
    def __init__(self, hass: HomeAssistant, base: str = DEFAULT_BASE) -> None:
        self.hass = hass
        self.base = (base or DEFAULT_BASE).strip("/")
        self.groups: dict[str, Z2MGroup] = {}
        self.available = False
        self._raw: list[dict[str, Any]] = []
        self.devices: dict[str, dict[str, Any]] = {}  # ieee (lower case) -> what Zigbee2MQTT knows of it
        self._unsub: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []

    # ---- connection
    async def async_start(self) -> None:
        if "mqtt" not in self.hass.config.components:
            _LOGGER.debug("MQTT isn't set up: no Zigbee2MQTT groups")
            return
        from homeassistant.components import mqtt  # noqa: PLC0415

        try:
            self._unsub = await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/groups", self._on_groups)
        except HomeAssistantError as err:
            _LOGGER.warning("Zigbee2MQTT groups not read: %s", err)
            return
        try:
            self._unsubs = [await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/devices", self._on_devices)]
        except HomeAssistantError as err:
            _LOGGER.debug("Zigbee2MQTT devices not read: %s", err)
            self._unsubs = []
        self.available = True

    @callback
    def _on_devices(self, msg: Any) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        if isinstance(data, list):
            self.devices = {d["ieee"]: d for d in (device_summary(x) for x in data) if d}
            for cb in list(self._listeners):
                cb()

    @callback
    def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        for u in getattr(self, "_unsubs", []):
            u()
        self._unsubs = []
        self.available = False

    def on_change(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb) if cb in self._listeners else None

    @callback
    def _on_groups(self, msg: Any) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            _LOGGER.warning("Zigbee2MQTT groups: not JSON")
            return
        if isinstance(data, list):
            self._raw = data
            self.rematch()

    @callback
    def rematch(self) -> None:
        """Match every group's members to HA lights again (also after the device registry changes)."""
        lights_by_ieee = self._lights_by_ieee()
        groups: dict[str, Z2MGroup] = {}
        for g in self._raw:
            if not isinstance(g, dict) or "friendly_name" not in g:
                continue
            grp = Z2MGroup(int(g.get("id", 0)), str(g["friendly_name"]))
            for m in g.get("members") or []:
                ieee = str(m.get("ieee_address", ""))
                ep = m.get("endpoint")
                grp.members.append((ieee, ep))
                found = lights_by_ieee.get(ieee.lower(), [])
                if len(found) > 1 and ep is not None:
                    # A device with several lights (a multi-channel controller): pick the one for this endpoint
                    by_ep = [e for e in found if re.search(rf"(_l|_ep|_){ep}(_|$)", e.split(".", 1)[1])]
                    found = by_ep or found
                if not found:
                    grp.unmatched.append(ieee)
                for e in found:
                    if e not in grp.lights:
                        grp.lights.append(e)
            for s in g.get("scenes") or []:
                try:
                    grp.scenes[int(s["id"])] = str(s.get("name") or f"Scene {s['id']}")
                except (KeyError, TypeError, ValueError):
                    continue
            groups[grp.name] = grp
        self.groups = groups
        for cb in list(self._listeners):
            cb()

    def _lights_by_ieee(self) -> dict[str, list[str]]:
        dreg, ereg = dr.async_get(self.hass), er.async_get(self.hass)
        out: dict[str, list[str]] = {}
        for dev in dreg.devices.values():
            ieee = next((i[1].removeprefix("zigbee2mqtt_").lower() for i in dev.identifiers
                         if i[0] == "mqtt" and str(i[1]).startswith("zigbee2mqtt_0x")), None)
            if ieee is None:
                continue
            ents = [e.entity_id for e in er.async_entries_for_device(ereg, dev.id) if e.domain == "light"]
            if ents:
                out[ieee] = sorted(ents)
        return out

    # ---- lookups
    def group_of_scene(self, scene_entity: str) -> tuple[Z2MGroup, int] | None:
        """The Z2M group and scene id behind a Z2M scene entity (`scene.<group>_<id>_<name>`)."""
        st = self.hass.states.get(scene_entity)
        name = str(st.attributes.get("friendly_name", "")) if st else ""
        obj = scene_entity.split(".", 1)[1]
        for grp in self.groups.values():
            slug = re.sub(r"[^a-z0-9]+", "_", grp.name.lower()).strip("_")
            for sid, sname in grp.scenes.items():
                if name and name.replace("_", " ").lower() == f"{grp.name} {sname}".replace("_", " ").lower():
                    return grp, sid
                if obj.startswith(f"{slug}_{sid}_"):
                    return grp, sid
        return None

    def cover(self, lights: list[str]) -> tuple[list[Z2MGroup], list[str]]:
        """Split lights into Z2M groups they fill completely (biggest first) and the lights left over.

        A group is used only when every one of its lights is in the set (a group command reaches all of them).
        """
        left = list(dict.fromkeys(lights))
        used: list[Z2MGroup] = []
        for grp in sorted(self.groups.values(), key=lambda g: -len(g.lights)):
            if grp.lights and not grp.unmatched and all(e in left for e in grp.lights):
                used.append(grp)
                left = [e for e in left if e not in grp.lights]
        return used, left

    # ---- commands
    async def _send(self, group: str, payload: dict[str, Any]) -> None:
        from homeassistant.components import mqtt  # noqa: PLC0415

        from . import activity  # noqa: PLC0415

        try:
            await mqtt.async_publish(self.hass, f"{self.base}/{group}/set", json.dumps(payload))
        except Exception as err:
            activity.error(self.hass, f"Zigbee2MQTT {group}: not sent", f"{payload}: {err}")
            raise
        activity.trace(self.hass, f"Zigbee2MQTT {group}: sent", json.dumps(payload))

    async def async_off(self, group: str, transition: float | None = None) -> None:
        payload: dict[str, Any] = {"state": "OFF"}
        if transition is not None:
            payload["transition"] = transition
        await self._send(group, payload)

    async def async_recall(self, group: str, scene_id: int, transition: float | None = None) -> None:
        payload: dict[str, Any] = {"scene_recall": scene_id}
        if transition is not None:
            payload["transition"] = transition
        await self._send(group, payload)

    async def async_store(self, group: str, scene_id: int, name: str) -> None:
        """Save what the group's lights are doing now as scene `scene_id` (stored in the bulbs)."""
        await self._send(group, {"scene_store": {"ID": scene_id, "name": name}})

    async def async_remove(self, group: str, scene_id: int) -> None:
        await self._send(group, {"scene_remove": scene_id})

    def free_scene_id(self, group: str) -> int:
        used = set(self.groups[group].scenes) if group in self.groups else set()
        n = 1
        while n in used:
            n += 1
        return n
