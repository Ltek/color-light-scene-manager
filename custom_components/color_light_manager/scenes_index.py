"""Every scene in Home Assistant in one list, with where it comes from, and editing it where it lives.

Sources:
- ``builder``: made on this page (Scene Builder); kept by this integration.
- ``z2m``: a Zigbee2MQTT group scene, stored in the bulbs (found from Zigbee2MQTT's groups over MQTT, with its
  ``scene.*`` entity when Home Assistant has one).
- ``yaml``: Home Assistant's own scenes (``scenes.yaml``, its scene editor).
- ``copy``: an HA copy this integration wrote of a Zigbee2MQTT scene (earlier builds); not editable.
- ``other``: any other integration's scenes (Hue, a scene controller, …); listed, started, not edited.

Editing in place:
- a ``yaml`` scene is written back to ``scenes.yaml`` (lights replaced, other entities kept) and the scenes reloaded;
- a ``z2m`` scene: its lights are set to the values, left to settle, then stored again under the same scene id
  (``scene_store``), so its entity, Scene Groups and automations keep working; the values are kept as the scene's
  learned values, so its Scene Group matches it;
- a ``builder`` scene is saved by builder.py.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, RECORDED_ID_PREFIX

_LOGGER = logging.getLogger(__name__)
SOURCES = ("builder", "z2m", "yaml", "copy", "other")


def _parts(hass: HomeAssistant):
    from .recorder import get_copies  # noqa: PLC0415
    from .scene import DATA_BUILT  # noqa: PLC0415
    from .select import DATA_GROUPS  # noqa: PLC0415

    groups = hass.data.get(DATA_GROUPS)
    return get_copies(hass), hass.data.get(DATA_BUILT), groups, (groups.z2m if groups else None)


def _key_z2m(group: str, sid: int) -> str:
    return f"z2m:{group}:{sid}"


def all_scenes(hass: HomeAssistant) -> list[dict[str, Any]]:
    copies, built, groups, z2m = _parts(hass)
    reg = er.async_get(hass)
    out: list[dict[str, Any]] = []
    seen_z2m: set[tuple[str, int]] = set()
    src = groups.source if groups else None
    # Z2M scenes a Scene Builder scene stored (its parts): shown as part of it, edited there
    part_of = {(p["group"], int(p["scene_id"])): sc["name"] for sc in (built.scenes.values() if built else [])
               for p in sc.get("parts") or [] if p.get("kind") == "z2m"}
    for st in hass.states.async_all("scene"):
        eid = st.entity_id
        ent = reg.async_get(eid)
        platform = ent.platform if ent else ""
        name = str(st.attributes.get("friendly_name") or eid)
        item: dict[str, Any] = {"entity_id": eid, "name": name, "icon": st.attributes.get("icon"), "platform": platform}
        cid = st.attributes.get("id")
        if built is not None and (sc := built.by_entity(eid)) is not None:
            item.update(source="builder", key=f"builder:{sc['id']}", built_id=sc["id"], lights=len(sc["lights"]), editable=True,
                        parts=[p["kind"] for p in sc.get("parts") or []])
        elif cid is not None and str(cid).startswith(RECORDED_ID_PREFIX):
            item.update(source="copy", key=f"copy:{eid}", lights=len(st.attributes.get("entity_id") or []), editable=False)
        elif cid is not None:
            t = (src.targets(eid) if src else None) or {}
            item.update(source="yaml", key=f"yaml:{cid}", config_id=str(cid), lights=sum(1 for e in t if e.startswith("light.")),
                        others=sum(1 for e in t if not e.startswith("light.")), editable=True)
        elif z2m is not None and (hit := z2m.group_of_scene(eid)) is not None:
            grp, sid = hit
            seen_z2m.add((grp.name, sid))
            rec = copies.recordings.get(eid) or {}
            item.update(source="z2m", key=_key_z2m(grp.name, sid), group=grp.name, scene_id=sid, lights=len(grp.lights),
                        learned=bool(rec.get("targets")), editable=bool(grp.lights) and (grp.name, sid) not in part_of,
                        part_of=part_of.get((grp.name, sid)))
        else:
            item.update(source="other", key=f"other:{eid}", lights=len(st.attributes.get("entity_id") or []), editable=False)
        out.append(item)
    # Z2M scenes Home Assistant has no entity for (discovery off for them)
    if z2m is not None:
        for grp in z2m.groups.values():
            for sid, sname in grp.scenes.items():
                if (grp.name, sid) in seen_z2m or (grp.name, sid) in part_of:
                    continue
                out.append({"entity_id": None, "name": f"{grp.name} {sname}", "source": "z2m", "key": _key_z2m(grp.name, sid),
                            "group": grp.name, "scene_id": sid, "lights": len(grp.lights), "learned": False,
                            "editable": bool(grp.lights), "platform": "mqtt"})
    return sorted(out, key=lambda x: (SOURCES.index(x["source"]), x["name"].lower()))


def _find(hass: HomeAssistant, key: str) -> dict[str, Any]:
    for s in all_scenes(hass):
        if s["key"] == key:
            return s
    raise HomeAssistantError("That scene is gone: reload the page")


async def async_load(hass: HomeAssistant, key: str) -> dict[str, Any]:
    """A draft for the scene editor: name, icon, lights (values), and where saving writes."""
    from .play import capture_light  # noqa: PLC0415
    from .scenes_file import async_read_scenes  # noqa: PLC0415

    s = _find(hass, key)
    copies, built, _groups, z2m = _parts(hass)
    if s["source"] == "builder":
        sc = built.scenes[s["built_id"]]
        return {"target": {"kind": "builder"}, "id": sc["id"], "name": sc["name"], "icon": sc.get("icon") or "",
                "lights": sc["lights"]}
    if s["source"] == "yaml":
        entry = next((e for e in await async_read_scenes(hass, copies.scenes_path)
                      if isinstance(e, dict) and str(e.get("id")) == s["config_id"]), None)
        if entry is None:
            raise HomeAssistantError(f"{s['entity_id']} isn't in {copies.scenes_path}")
        ents = entry.get("entities") or {}
        lights = {e: (dict(v) if isinstance(v, dict) else {"state": str(v)}) for e, v in ents.items() if e.startswith("light.")}
        return {"target": {"kind": "yaml", "config_id": s["config_id"], "entity_id": s["entity_id"],
                           "others": sorted(e for e in ents if not e.startswith("light."))},
                "name": str(entry.get("name") or s["name"]), "icon": entry.get("icon") or "", "lights": lights}
    if s["source"] == "z2m":
        grp = z2m.groups.get(s["group"]) if z2m else None
        if grp is None or not grp.lights:
            raise HomeAssistantError(f"Zigbee2MQTT group {s['group']} has no lights Home Assistant knows")
        rec = copies.recordings.get(s["entity_id"] or "") or {}
        targets = rec.get("targets") or {}
        if targets:
            lights, came = {e: dict(targets[e]) for e in grp.lights if e in targets}, "learned"
            for e in grp.lights:
                lights.setdefault(e, {"state": "off"})
        else:
            lights = {e: c for e in grp.lights if (c := capture_light(hass, e))}
            came = "now"
        return {"target": {"kind": "z2m", "group": grp.name, "scene_id": s["scene_id"], "entity_id": s["entity_id"],
                           "lights_fixed": list(grp.lights), "values": came},
                "name": grp.scenes.get(s["scene_id"], s["name"]), "icon": "", "lights": lights}
    raise HomeAssistantError("This scene can't be edited here")


async def async_save(hass: HomeAssistant, target: Mapping[str, Any], name: str, icon: str | None,
                     lights: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Write a yaml or Zigbee2MQTT scene back where it lives (builder scenes go through builder.py)."""
    from .builder import clean_target  # noqa: PLC0415
    from .scenes_file import async_read_scenes, async_upsert_scene  # noqa: PLC0415

    copies, _built, groups, z2m = _parts(hass)
    name = (name or "").strip()
    if not name:
        raise HomeAssistantError("A scene needs a name")
    vals = {str(e): clean_target(t) for e, t in lights.items() if str(e).startswith("light.") and isinstance(t, Mapping)}
    if not vals:
        raise HomeAssistantError("A scene needs at least one light")
    kind = target.get("kind")
    if kind == "yaml":
        cid = str(target.get("config_id") or "")
        entry = next((e for e in await async_read_scenes(hass, copies.scenes_path)
                      if isinstance(e, dict) and str(e.get("id")) == cid), None)
        if entry is None:
            raise HomeAssistantError(f"Scene {cid} isn't in {copies.scenes_path} any more")
        others = {e: v for e, v in (entry.get("entities") or {}).items() if not str(e).startswith("light.")}
        new = {**{k: v for k, v in entry.items() if k not in ("name", "icon", "entities")}, "id": entry["id"], "name": name,
               **({"icon": icon} if icon else {}), "entities": {**vals, **others}}
        await async_upsert_scene(hass, copies.scenes_path, new)
        await hass.services.async_call("scene", "reload", {}, blocking=True)
        if groups:
            await groups.async_scenes_reloaded()
        return {"kind": "yaml", "config_id": cid}
    if kind == "z2m":
        from .apply import async_apply_targets  # noqa: PLC0415
        from .play import async_wait_quiet  # noqa: PLC0415
        from homeassistant.util import dt as dt_util  # noqa: PLC0415

        gname, sid = str(target.get("group")), int(target.get("scene_id"))
        grp = z2m.groups.get(gname) if z2m else None
        if grp is None:
            raise HomeAssistantError(f"Zigbee2MQTT group {gname} isn't there")
        if stray := sorted(set(vals) - set(grp.lights)):
            raise HomeAssistantError(f"Not in the Zigbee2MQTT group {gname}: {', '.join(stray)}. A Zigbee2MQTT scene can only "
                                     "hold the group's lights: make a Scene Builder scene to mix them.")
        methods = hass.data[f"{DOMAIN}_lights"].effective() if hass.data.get(f"{DOMAIN}_lights") else {}
        await async_apply_targets(hass, vals, methods=methods)
        await async_wait_quiet(hass, list(vals), quiet=1.5, timeout=20)
        await z2m.async_store(gname, sid, name)
        grp.scenes[sid] = name
        if eid := target.get("entity_id"):
            rec = dict(copies.recordings.get(eid) or {})
            rec.update(source=eid, name=name, recorded_at=dt_util.utcnow().isoformat(), lights=sorted(vals),
                       lights_considered=list(grp.lights), targets=vals, edited=True)
            copies.recordings[eid] = rec
            await copies._async_save()  # noqa: SLF001
            if groups:
                for g in groups.groups.values():
                    g.evaluate()
        return {"kind": "z2m", "group": gname, "scene_id": sid}
    raise HomeAssistantError("Unknown scene")


async def async_delete(hass: HomeAssistant, key: str) -> None:
    from .scenes_file import _LOCK, _read  # noqa: PLC0415

    s = _find(hass, key)
    copies, built, groups, z2m = _parts(hass)
    if s["source"] == "builder":
        await built.async_delete(s["built_id"])
        return
    if s["source"] == "yaml":
        path, cid = copies.scenes_path, s["config_id"]

        def _drop() -> None:
            from homeassistant.util.file import write_utf8_file_atomic  # noqa: PLC0415
            from homeassistant.util.yaml import dump  # noqa: PLC0415
            import os, shutil  # noqa: E401, PLC0415

            data = _read(path)
            backup = f"{path}.bak-color-light-manager"
            if os.path.isfile(path) and not os.path.isfile(backup):
                shutil.copy2(path, backup)
            write_utf8_file_atomic(path, dump([e for e in data if not (isinstance(e, dict) and str(e.get("id")) == cid)]))

        async with _LOCK:
            await hass.async_add_executor_job(_drop)
        await hass.services.async_call("scene", "reload", {}, blocking=True)
        return
    if s["source"] == "z2m":
        await z2m.async_remove(s["group"], int(s["scene_id"]))
        z2m.groups[s["group"]].scenes.pop(int(s["scene_id"]), None)
        return
    raise HomeAssistantError("This scene can't be deleted here")


async def async_play(hass: HomeAssistant, key: str) -> None:
    s = _find(hass, key)
    if s.get("entity_id"):
        await hass.services.async_call("scene", "turn_on", {"entity_id": s["entity_id"]}, blocking=True)
        return
    _c, _b, _g, z2m = _parts(hass)
    if s["source"] == "z2m" and z2m:
        await z2m.async_recall(s["group"], int(s["scene_id"]))
        return
    raise HomeAssistantError("This scene can't be started")
