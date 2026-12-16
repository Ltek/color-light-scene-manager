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


def z2m_state(hass: HomeAssistant) -> dict[str, Any]:
    z = _groups(hass).z2m
    if z is None:
        return {"available": False, "groups": []}
    return {"available": z.available, "base": z.base, "groups": [g.info() for g in z.groups.values()]}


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
        "recorded": {src: r.get("config_id") for src, r in copies.recordings.items()},
        "scenes_file": copies.options.get("scenes_file") or "scenes.yaml",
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


async def async_setup_admin(hass: HomeAssistant, jobs: Jobs, groups: SceneGroupManager) -> None:
    """Register the commands, the page file and the panel (the commands and files once)."""
    data = hass.data.setdefault(DATA_ADMIN, {})
    data["jobs"] = jobs
    data["groups"] = groups
    if not data.get("commands"):
        for command in (ws_state, ws_run, ws_verdict, ws_clear, ws_copies_remove, ws_group_save, ws_group_import, ws_group_delete, ws_group_act):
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
    jobs: Jobs | None = data.pop("jobs", None)
    if jobs is not None:
        jobs.cancel()
    try:
        from homeassistant.components import frontend  # noqa: PLC0415

        frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)
    except Exception:  # noqa: BLE001
        pass
