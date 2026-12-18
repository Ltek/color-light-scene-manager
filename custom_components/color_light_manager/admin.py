"""The integration's page (sidebar + Configure on its integration card) and its websocket commands."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, NAME, VERSION
from .groups import SceneGroupManager
from .jobs import Jobs, short_name

_LOGGER = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).parent / "frontend"
PANEL_FILE = "color-light-manager-panel.js"
PANEL_URL = "color-light-manager"
STATIC_URL = f"/{DOMAIN}_static"
DATA_ADMIN = f"{DOMAIN}_admin"


def _jobs(hass: HomeAssistant) -> Jobs:
    jobs = hass.data.get(DATA_ADMIN, {}).get("jobs")
    if jobs is None:
        raise HomeAssistantError(f"{NAME} isn't set up")
    return jobs


def _groups(hass: HomeAssistant) -> SceneGroupManager:
    groups = hass.data.get(DATA_ADMIN, {}).get("groups")
    if groups is None:
        raise HomeAssistantError(f"{NAME} isn't set up")
    return groups


def group_state(hass: HomeAssistant) -> list[dict[str, Any]]:
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    reg = er.async_get(hass)
    out = []
    for g in _groups(hass).groups.values():
        out.append({
            **g.group,
            **g.info(),
            "options": g.options(),
            "entity_id": reg.async_get_entity_id("select", DOMAIN, f"group_{g.id}_scene"),
            "scene_names": {s["scene"]: g.scene_name(s["scene"]) for s in g.group["scenes"]},
        })
    return out


def builder_state(hass: HomeAssistant) -> dict[str, Any]:
    data = hass.data.get(DATA_ADMIN, {})
    built, lights = data.get("built"), data.get("lights")
    if built is None or lights is None:
        return {}
    return {
        "built": [built.info(sc) for sc in built.scenes.values()],
        "palette": built.palette(),
        "methods": lights.methods,
        "effective": lights.effective(),
        "light_info": lights.lights_state(),
        "fixture_profiles": lights.profiles_state(),
        "light_kinds": lights.light_kinds(),
        "last_colors": lights.last_colors,
        "favorites": lights.favorites,
    }


def _built(hass: HomeAssistant):
    b = hass.data.get(DATA_ADMIN, {}).get("built")
    if b is None:
        raise HomeAssistantError(f"{NAME} isn't set up")
    return b


def _lights(hass: HomeAssistant):
    lt = hass.data.get(DATA_ADMIN, {}).get("lights")
    if lt is None:
        raise HomeAssistantError(f"{NAME} isn't set up")
    return lt


def _run_ws(fn):
    """A websocket command that runs fn(hass, msg) -> extra result fields, then answers with the page's state."""

    async def handler(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
        from . import activity  # noqa: PLC0415

        try:
            extra = await fn(hass, msg) or {}
        except HomeAssistantError as err:
            activity.error(hass, f"{msg['type'].split('/', 1)[1].replace('/', ' ').replace('_', ' ')}: didn't work", str(err))
            connection.send_error(msg["id"], "failed", str(err))
            return
        if (what := _ACTIONS.get(msg["type"].split("/", 1)[1])) is not None:
            try:
                line, detail = what(hass, msg, extra)
                if line:
                    activity.action(hass, line, detail)
            except Exception:  # noqa: BLE001 - a log line never breaks a command
                pass
        connection.send_result(msg["id"], {**state(hass), **extra})

    return handler


def _name(v: Any) -> str:
    return str((v or {}).get("name") or "") if isinstance(v, dict) else str(v or "")


# Commands worth an Activity entry: (line, detail) from the message and the answer.
_ACTIONS = {
    "scenes/save": lambda h, m, r: (f"Scene saved: {_name(m['scene'])}", f"{len(m['scene'].get('lights') or {})} lights (Scene Builder)"),
    "scenes/delete": lambda h, m, r: (f"Scene deleted: {m['scene_id']}", "Scene Builder"),
    "scenes/save_in_place": lambda h, m, r: (f"Scene saved: {m['name']}", "stored again in Zigbee2MQTT group "
                                             f"{m['target'].get('group')}, scene {m['target'].get('scene_id')}" if m['target'].get('kind') == 'z2m'
                                             else "written to scenes.yaml"),
    "scenes/delete_any": lambda h, m, r: (f"Scene deleted: {m['key']}", ""),
    "designs/save": lambda h, m, r: (f"Card design saved: {_name(m['design'])}", ""),
    "designs/delete": lambda h, m, r: (f"Card design deleted: {m['design']}", ""),
    "designs/move": lambda h, m, r: (f"Card moved to the design {r['moved']['design']}", f"{m.get('url') or 'lovelace'}; backup {r['moved']['backup']}"),
    "designs/import": lambda h, m, r: ("Cards imported as designs", f"{len(r['imported_designs']['added'])} new"),
    "fixtures/save": lambda h, m, r: (f"Fixture Profile saved: {_name(m['profile'])}", str(m['profile'].get('props') or {})),
    "fixtures/delete": lambda h, m, r: (f"Fixture Profile deleted: {m['profile']}", ""),
    "fixtures/assign": lambda h, m, r: (f"Fixture Profile {m.get('profile') or 'by its rules'} for {', '.join(m['lights'])}", ""),
    "lights/override": lambda h, m, r: (f"Light settings: {', '.join(m['lights'])}", str(m['patch'])),
    "migration/import_group": lambda h, m, r: (f"Scene Group made from {m['helper']}", ""),
    "migration/link_group": lambda h, m, r: (f"{m['group']} replaces {m['helper']}", ""),
}


def _cmd(type_: str, schema: dict, fn):
    return websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/{type_}", **schema})(
        websocket_api.require_admin(websocket_api.async_response(_run_ws(fn))))


async def _b_plan(hass, msg):
    b = _built(hass)
    return {"plan": b.plan(msg["lights"]), "captured": b.capture(msg["lights"]) if msg.get("capture") else None}


async def _b_save(hass, msg):
    sc = await _built(hass).async_save(msg["scene"])
    return {"saved_scene": sc["id"]}


async def _b_delete(hass, msg):
    await _built(hass).async_delete(msg["scene_id"])


async def _b_apply(hass, msg):
    await _built(hass).async_apply(msg["scene_id"])


async def _b_try(hass, msg):
    """Show the values on the lights without saving (a command per light)."""
    from .apply import async_apply_targets  # noqa: PLC0415

    await async_apply_targets(hass, msg["lights"], methods=_lights(hass).effective())


async def _l_method(hass, msg):
    await _lights(hass).async_set_method(msg["light"], msg.get("white"), msg.get("effect_separate", False))


async def _f_add(hass, msg):
    return {"favorite": await _lights(hass).async_add_favorite(msg.get("name", ""), msg["value"])}


async def _f_update(hass, msg):
    await _lights(hass).async_update_favorite(msg["favorite"], msg.get("patch") or {})


async def _f_delete(hass, msg):
    await _lights(hass).async_delete_favorite(msg["favorite"])


async def _f_order(hass, msg):
    await _lights(hass).async_order_favorites(msg["ids"])


async def _m_import_group(hass, msg):
    """Make a Scene Group from one of the cards' Scene Groups."""
    copies = _jobs(hass).copies
    prop = next((p for p in copies.proposals if p["helper"] == msg["helper"]), None)
    if prop is None:
        raise HomeAssistantError(f"No card uses {msg['helper']} as a Scene Group")
    g = await _groups(hass).async_save_group({
        "name": msg.get("name") or prop["name"], "members": prop["members"], "scenes": prop["scenes"],
        "imported_from": prop["helper"]})
    return {"saved": g.id}


def _card_methods(hass, card: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The Send Methods a card had, per light: its per-light ones, and its card default for its other lights."""
    from .cards import expand_lights  # noqa: PLC0415

    out = {k: dict(v) for k, v in card["methods"].items()}
    if card["default_method"]:
        for light in expand_lights(hass, card["lights"], []):
            out.setdefault(light, dict(card["default_method"]))
    return out


async def _m_import_methods(hass, msg):
    """Copy the cards' Send Methods to the integration (only for lights that have none set here yet)."""
    copies, lights = _jobs(hass).copies, _lights(hass)
    done = []
    for card in copies.cards:
        for light, m in _card_methods(hass, card).items():
            if lights.method(light) or light in done:
                continue
            await lights.async_set_method(light, m.get("white"), bool(m.get("effect_separate")))
            done.append(light)
    return {"imported_methods": done}


async def _s_from_yaml(hass, msg):
    """A scenes.yaml scene's lights, as a Scene Builder draft (the page opens it; nothing is saved)."""
    st = hass.states.get(msg["entity_id"])
    targets = _groups(hass).source.targets(msg["entity_id"]) if st else None
    if not targets:
        raise HomeAssistantError(f"{msg['entity_id']} can't be read")
    lights = {e: dict(t) for e, t in targets.items() if e.startswith("light.")}
    name = str(st.attributes.get("friendly_name") or msg["entity_id"])
    return {"draft": {"name": name, "icon": st.attributes.get("icon") or "", "lights": lights,
                      "skipped": sorted(e for e in targets if not e.startswith("light."))}}


def _designs(hass):
    from .designs import get_designs  # noqa: PLC0415

    return get_designs(hass)


async def _d_cards(hass, msg):
    return {"design_cards": await _designs(hass).async_cards()}


async def _d_get(hass, msg):
    return {"design": _designs(hass).get(msg["design"])}


async def _d_save(hass, msg):
    d = await _designs(hass).async_save(msg["design"])
    return {"saved_design": d["id"], "design": d}


async def _d_duplicate(hass, msg):
    d = await _designs(hass).async_duplicate(msg["design"], msg.get("name"))
    return {"saved_design": d["id"]}


async def _d_rename(hass, msg):
    await _designs(hass).async_rename(msg["design"], msg["name"])


async def _d_delete(hass, msg):
    await _designs(hass).async_delete(msg["design"])


async def _d_import(hass, msg):
    res = await _designs(hass).async_import_all()
    return {"imported_designs": res, "design_cards": await _designs(hass).async_cards()}


async def _d_move(hass, msg):
    res = await _designs(hass).async_move(msg.get("url") or None, msg["path"], msg["print"])
    return {"moved": res, "design_cards": await _designs(hass).async_cards()}


async def _fx_save(hass, msg):
    return {"saved_profile": (await _lights(hass).async_save_profile(msg["profile"]))["id"]}


async def _fx_delete(hass, msg):
    await _lights(hass).async_delete_profile(msg["profile"])


async def _fx_order(hass, msg):
    await _lights(hass).async_order_profiles(msg["ids"])


async def _fx_assign(hass, msg):
    for light in msg["lights"]:
        await _lights(hass).async_assign(light, msg.get("profile"))


async def _l_override(hass, msg):
    for light in msg["lights"]:
        await _lights(hass).async_set_overrides(light, msg["patch"])


async def _fx_preview(hass, msg):
    """Calibration: show a value on lights, each with the given properties (a profile being tuned) or its own."""
    from .apply import async_apply_targets  # noqa: PLC0415

    lt = _lights(hass)
    eff = lt.effective()
    methods = {e: (msg.get("props") or {}).get(e, eff.get(e) or {}) for e in msg["lights"]}
    await async_apply_targets(hass, {e: {"state": "on", **msg["value"]} for e in msg["lights"]}, methods=methods)


async def _m_link_group(hass, msg):
    """Say a Scene Group (made by hand) replaces a card's helper."""
    m = _groups(hass)
    g = m.get(msg["group"])
    await m.async_save_group({**g.group, "imported_from": msg["helper"]})


async def _sx_load(hass, msg):
    from .scenes_index import async_load  # noqa: PLC0415

    return {"draft": await async_load(hass, msg["key"])}


async def _sx_save(hass, msg):
    from .scenes_index import async_save  # noqa: PLC0415

    return {"saved_where": await async_save(hass, msg["target"], msg["name"], msg.get("icon"), msg["lights"])}


async def _sx_delete(hass, msg):
    from .scenes_index import async_delete  # noqa: PLC0415

    await async_delete(hass, msg["key"])


async def _sx_play(hass, msg):
    from .scenes_index import async_play  # noqa: PLC0415

    await async_play(hass, msg["key"])


async def _act_get(hass, msg):
    from . import activity  # noqa: PLC0415

    return {"activity": activity.entries(hass), "activity_targets": activity.targets(hass)}


async def _act_clear(hass, msg):
    from . import activity  # noqa: PLC0415

    activity.clear(hass)
    return {"activity": [], "activity_targets": activity.targets(hass)}


async def _act_targets(hass, msg):
    from . import activity  # noqa: PLC0415

    t = activity.set_targets(hass, msg["targets"])
    return {"activity": activity.entries(hass), "activity_targets": t}


BUILDER_COMMANDS = [
    _cmd("activity/get", {}, _act_get),
    _cmd("activity/clear", {}, _act_clear),
    _cmd("activity/targets", {vol.Required("targets"): dict}, _act_targets),
    _cmd("scenes/load", {vol.Required("key"): str}, _sx_load),
    _cmd("scenes/save_in_place", {vol.Required("target"): dict, vol.Required("name"): str, vol.Optional("icon"): vol.Any(None, str),
                                  vol.Required("lights"): dict}, _sx_save),
    _cmd("scenes/delete_any", {vol.Required("key"): str}, _sx_delete),
    _cmd("scenes/play", {vol.Required("key"): str}, _sx_play),
    _cmd("migration/link_group", {vol.Required("helper"): str, vol.Required("group"): str}, _m_link_group),
    _cmd("fixtures/save", {vol.Required("profile"): dict}, _fx_save),
    _cmd("fixtures/delete", {vol.Required("profile"): str}, _fx_delete),
    _cmd("fixtures/order", {vol.Required("ids"): [str]}, _fx_order),
    _cmd("fixtures/assign", {vol.Required("lights"): [str], vol.Optional("profile"): vol.Any(None, str)}, _fx_assign),
    _cmd("fixtures/preview", {vol.Required("lights"): [str], vol.Required("value"): dict, vol.Optional("props"): dict}, _fx_preview),
    _cmd("lights/override", {vol.Required("lights"): [str], vol.Required("patch"): dict}, _l_override),
    _cmd("designs/cards", {}, _d_cards),
    _cmd("designs/get", {vol.Required("design"): str}, _d_get),
    _cmd("designs/save", {vol.Required("design"): dict}, _d_save),
    _cmd("designs/duplicate", {vol.Required("design"): str, vol.Optional("name"): str}, _d_duplicate),
    _cmd("designs/rename", {vol.Required("design"): str, vol.Required("name"): str}, _d_rename),
    _cmd("designs/delete", {vol.Required("design"): str}, _d_delete),
    _cmd("designs/import", {}, _d_import),
    _cmd("designs/move", {vol.Optional("url"): vol.Any(None, str), vol.Required("path"): list,
                          vol.Required("print"): str}, _d_move),
    _cmd("migration/import_methods", {}, _m_import_methods),
    _cmd("scenes/from_yaml", {vol.Required("entity_id"): str}, _s_from_yaml),
    _cmd("migration/import_group", {vol.Required("helper"): str, vol.Optional("name"): str}, _m_import_group),
    _cmd("scenes/plan", {vol.Required("lights"): [str], vol.Optional("capture", default=False): bool}, _b_plan),
    _cmd("scenes/save", {vol.Required("scene"): dict}, _b_save),
    _cmd("scenes/delete", {vol.Required("scene_id"): str}, _b_delete),
    _cmd("scenes/apply", {vol.Required("scene_id"): str}, _b_apply),
    _cmd("scenes/try", {vol.Required("lights"): dict}, _b_try),
    _cmd("lights/method", {vol.Required("light"): str, vol.Optional("white"): vol.Any(None, str),
                           vol.Optional("effect_separate", default=False): bool}, _l_method),
    _cmd("favorites/add", {vol.Optional("name", default=""): str, vol.Required("value"): dict}, _f_add),
    _cmd("favorites/update", {vol.Required("favorite"): str, vol.Optional("patch"): dict}, _f_update),
    _cmd("favorites/delete", {vol.Required("favorite"): str}, _f_delete),
    _cmd("favorites/order", {vol.Required("ids"): [str]}, _f_order),
]


def z2m_state(hass: HomeAssistant) -> dict[str, Any]:
    z = _groups(hass).z2m
    if z is None:
        return {"available": False, "groups": []}
    return {"available": z.available, "base": z.base, "groups": [g.info() for g in z.groups.values()]}


def ha_scenes(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Home Assistant's own scenes that can be read (scenes.yaml / its scene editor), not this integration's copies
    or Scene Builder scenes: the page lists them so they can be copied into the Scene Builder."""
    from .const import RECORDED_ID_PREFIX  # noqa: PLC0415

    src = _groups(hass).source
    out = []
    for st in hass.states.async_all("scene"):
        cid = st.attributes.get("id")
        if cid is None or str(cid).startswith(RECORDED_ID_PREFIX):
            continue
        t = src.targets(st.entity_id) or {}
        out.append({"entity_id": st.entity_id, "name": st.attributes.get("friendly_name") or st.entity_id,
                    "lights": sum(1 for e in t if e.startswith("light.")), "others": sum(1 for e in t if not e.startswith("light."))})
    return sorted(out, key=lambda x: x["name"].lower())


def _all_scenes(hass: HomeAssistant) -> list[dict[str, Any]]:
    from .scenes_index import all_scenes  # noqa: PLC0415

    try:
        return all_scenes(hass)
    except HomeAssistantError:
        return []


def cards_state(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every card, with where each thing it used went (the Migration tab)."""
    copies, groups = _jobs(hass).copies, _groups(hass)
    data = hass.data.get(DATA_ADMIN, {})
    lights = data.get("lights")
    out = []
    for c in copies.cards:
        m = _card_methods(hass, c)
        out.append({**c,
                    "scene_group_ok": bool(c.get("scene_group") and hass.states.get(c["scene_group"])),
                    "helpers_made": {h: next((g.id for g in groups.groups.values() if g.group.get("imported_from") == h), None)
                                     for h in c["helpers"]},
                    "methods_all": m,
                    "methods_missing": sorted(l for l in m if not (lights and lights.method(l)))})
    return out


def _replaced_by(hass: HomeAssistant, prop: dict[str, Any]) -> dict[str, Any]:
    """The Scene Group that replaces a card's helper: made from it (or linked by hand), or one with all its scenes."""
    groups = list(_groups(hass).groups.values())
    g = next((g for g in groups if g.group.get("imported_from") == prop["helper"]), None)
    if g:
        return {"imported": g.id, "imported_how": "made"}
    want = {s["scene"] for s in prop["scenes"]}
    g = next((g for g in groups if want and want <= {s["scene"] for s in g.group["scenes"]}), None)
    return {"imported": g.id, "imported_how": "scenes"} if g else {"imported": None}


def state(hass: HomeAssistant) -> dict[str, Any]:
    jobs = _jobs(hass)
    copies = jobs.copies
    scenes = []
    for scene, cand in copies.candidates.items():
        info = copies.candidate_info(scene)
        scenes.append({**info, "name": short_name(hass, scene), "source_name": cand.name})
    return {
        "version": VERSION,
        "running": jobs.label if jobs.running else None,
        "step": jobs.step if jobs.running else None,
        "step_since": jobs.step_since if jobs.running else None,
        "time_limit": copies.timeout,
        "busy": copies.busy,
        "scenes": scenes,
        "results": jobs.log.entries,
        "settle": copies.settle,
        "groups": group_state(hass),
        "z2m": z2m_state(hass),
        **builder_state(hass),
        "recorded": {src: r.get("config_id") for src, r in copies.recordings.items()},
        "proposals": [{**p, **_replaced_by(hass, p)} for p in copies.proposals],
        "scenes_file": copies.options.get("scenes_file") or "scenes.yaml",
        "cards": cards_state(hass),
        "designs": hass.data.get(DATA_ADMIN, {}).get("designs").summary() if hass.data.get(DATA_ADMIN, {}).get("designs") else [],
        "ha_scenes": ha_scenes(hass),
        "all_scenes": _all_scenes(hass),
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/state"})
@websocket_api.require_admin
@callback
def ws_state(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    try:
        connection.send_result(msg["id"], state(hass))
    except HomeAssistantError as err:
        connection.send_result(msg["id"], {"version": VERSION, "error": str(err)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/run",
        vol.Required("action"): vol.In(["check", "record", "record_all", "compare", "rounds", "play_z2m", "play_ha", "cancel"]),
        vol.Optional("scene"): str,
        vol.Optional("rounds", default=3): vol.All(int, vol.Range(min=1, max=10)),
    }
)
@websocket_api.require_admin
@callback
def ws_run(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    jobs = _jobs(hass)
    try:
        if msg["action"] == "cancel":
            jobs.cancel()
        else:
            jobs.start(msg["action"], msg.get("scene"), msg["rounds"])
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "failed", str(err))
        return
    connection.send_result(msg["id"], state(hass))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/verdict",
        vol.Required("entry"): str,
        vol.Required("verdict"): vol.Any(None, vol.In(["pass", "fail"])),
    }
)
@websocket_api.require_admin
@callback
def ws_verdict(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    jobs = _jobs(hass)
    if not jobs.log.set_verdict(msg["entry"], msg["verdict"]):
        connection.send_error(msg["id"], "not_found", "That result is gone")
        return
    connection.send_result(msg["id"], state(hass))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/copies/remove"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_copies_remove(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    jobs = _jobs(hass)
    removed = await jobs.copies.async_remove_copies()
    jobs.log.add("record", f"Removed {len(removed)} HA {'copy' if len(removed) == 1 else 'copies'} from scenes.yaml",
                 details=removed)
    connection.send_result(msg["id"], state(hass))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/clear"})
@websocket_api.require_admin
@callback
def ws_clear(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    _jobs(hass).log.clear()
    connection.send_result(msg["id"], state(hass))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/groups/save", vol.Required("group"): dict})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_group_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    try:
        g = await _groups(hass).async_save_group(msg["group"])
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], {**state(hass), "saved": g.id})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/groups/import", vol.Required("groups"): [dict],
     vol.Optional("replace", default=False): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_group_import(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Add exported groups. A group whose id exists is replaced only with `replace`; else it's kept as it is."""
    m = _groups(hass)
    added, replaced, skipped, missing = [], [], [], set()
    try:
        from .groups import normalize_group  # noqa: PLC0415

        for raw in msg["groups"]:
            normalize_group(raw)  # validates every one before anything is saved
        for raw in msg["groups"]:
            gid = raw.get("id")
            if gid and gid in m.groups and not msg["replace"]:
                skipped.append(gid)
                continue
            exists = bool(gid and gid in m.groups)
            g = await m.async_save_group(raw)
            (replaced if exists else added).append(g.id)
            for e in [*g.group["members"], *(s["scene"] for s in g.group["scenes"])]:
                if hass.states.get(e) is None:
                    missing.add(e)
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], {**state(hass), "imported": {
        "added": added, "replaced": replaced, "skipped": skipped, "missing": sorted(missing)}})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/groups/delete", vol.Required("group"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_group_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    try:
        await _groups(hass).async_delete_group(msg["group"])
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], state(hass))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/groups/act", vol.Required("group"): str,
     vol.Required("action"): vol.In(["apply", "off", "reevaluate"]), vol.Optional("scene"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_group_act(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    try:
        m = _groups(hass)
        g = m.get(msg["group"])
        if msg["action"] == "apply":
            await g.async_apply(m.resolve_scene(g, msg.get("scene") or ""), "card")
        elif msg["action"] == "off":
            await g.async_off()
        else:
            await m.source.async_refresh()
            g.evaluate()
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "failed", str(err))
        return
    connection.send_result(msg["id"], state(hass))


async def async_setup_admin(hass: HomeAssistant, jobs: Jobs, groups: SceneGroupManager, built=None,
                            lights=None, designs=None) -> None:
    """Register the commands, the page file and the panel (the commands and files once)."""
    data = hass.data.setdefault(DATA_ADMIN, {})
    data["jobs"] = jobs
    data["groups"] = groups
    data["built"] = built
    data["lights"] = lights
    data["designs"] = designs
    if not data.get("commands"):
        for command in (ws_state, ws_run, ws_verdict, ws_clear, ws_copies_remove, ws_group_save, ws_group_import, ws_group_delete, ws_group_act,
                        *BUILDER_COMMANDS):
            websocket_api.async_register_command(hass, command)
        data["commands"] = True
    if not data.get("static"):
        try:
            from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

            await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), False)])
            data["static"] = True
        except Exception as err:  # noqa: BLE001 - no http (tests): the commands still work
            _LOGGER.debug("page files not served: %s", err)
    try:
        from homeassistant.components import frontend, panel_custom  # noqa: PLC0415

        try:
            bust = int((FRONTEND_DIR / PANEL_FILE).stat().st_mtime)
        except OSError:
            bust = 0
        if PANEL_URL in hass.data.get(frontend.DATA_PANELS, {}):
            frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL,
            webcomponent_name="color-light-manager-panel",
            sidebar_title="Color Lights & Scenes",
            sidebar_icon="mdi:lightbulb-group",
            module_url=f"{STATIC_URL}/{PANEL_FILE}?v={VERSION}&m={bust}",
            require_admin=True,
            config_panel_domain=DOMAIN,
        )
    except Exception as err:  # noqa: BLE001 - no frontend (tests, safe mode)
        _LOGGER.debug("page not registered: %s", err)


@callback
def async_remove_admin(hass: HomeAssistant) -> None:
    data = hass.data.get(DATA_ADMIN, {})
    data.pop("groups", None)
    data.pop("built", None)
    data.pop("lights", None)
    data.pop("designs", None)
    jobs: Jobs | None = data.pop("jobs", None)
    if jobs is not None:
        jobs.cancel()
    try:
        from homeassistant.components import frontend  # noqa: PLC0415

        frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)
    except Exception:  # noqa: BLE001
        pass
