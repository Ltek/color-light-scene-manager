"""The Color Light & Scene Card that ships with the integration: its file, and what it asks the integration.

The card shows state and sends requests; the integration decides. It reads:
- the Scene Groups (their select entity and scenes), to start scenes, turn a group off and show which scene is on;
- each light's Send Method, last known colour and the shared Favorites (lights.py).

Every logged-in user can use these commands (the card is on everyone's dashboards); the page's commands
(admin.py) stay admin-only. Favorites are shared by every device, so any user can add, rename, reorder or
delete one, as they could on the old card (there, per browser).
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import shutil
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import CARD_FILE, CARD_URL, DOMAIN, LOADER_FILE, LOADER_URL, LOCAL_CARD_URL, NAME, VERSION

_LOGGER = logging.getLogger(__name__)
CARD_PATH = Path(__file__).parent / "frontend" / CARD_FILE
# The editor (built from the same source by tools/build_card.mjs): the card loads it, beside itself, when something is
# edited, so dashboards never download it.
EDITOR_FILE = CARD_FILE.replace(".js", "-editor.js")
EDITOR_PATH = CARD_PATH.with_name(EDITOR_FILE)
EDITOR_URL = CARD_URL.replace(CARD_FILE, EDITOR_FILE)
LOADER_PATH = Path(__file__).parent / "frontend" / LOADER_FILE
DATA_CARD = f"{DOMAIN}_card"
_CACHE: dict[str, tuple[float, bytes, str]] = {}
SIGNAL_CARD_RELOADED = f"{DOMAIN}_card_reloaded"  # the integration was set up (again): cards ask afresh


# ---------------------------------------------------------------- what the card reads


def card_state(hass: HomeAssistant) -> dict[str, Any]:
    """Everything a card needs from the integration (empty lists until it's set up)."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    from .admin import DATA_ADMIN  # noqa: PLC0415

    data = hass.data.get(DATA_ADMIN, {})
    lights, groups, designs = data.get("lights"), data.get("groups"), data.get("designs")
    reg = er.async_get(hass)
    out_groups = []
    if groups is not None:
        for g in groups.groups.values():
            out_groups.append({
                "id": g.id,
                "name": g.group["name"],
                "entity_id": reg.async_get_entity_id("select", DOMAIN, f"group_{g.id}_scene"),
                "scenes": [s["scene"] for s in g.group["scenes"]],
                "lights": list(g.lights),
            })
    return {
        "version": VERSION,
        "ready": lights is not None and groups is not None,
        "groups": out_groups,
        # what each light is driven with (its Fixture Profile + its own settings), in the card's terms
        "methods": {e: {k: v for k, v in m.items() if k in ("white", "effect_separate")} for e, m in lights.effective().items()} if lights else {},
        "last_colors": dict(lights.last_colors) if lights else {},
        "favorites": list(lights.favorites) if lights else [],
        # id -> {updated, name}: a card asks for its design again when `updated` changes
        "designs": {i: {"updated": d["updated"], "name": d["name"]} for i, d in designs.designs.items()} if designs else {},
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/card/subscribe"})
@callback
def ws_card_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """The card's state now, then again whenever Send Methods, Favorites, last colours or the groups change."""
    from .designs import SIGNAL_DESIGNS  # noqa: PLC0415
    from .groups import SIGNAL_GROUPS  # noqa: PLC0415
    from .lights import SIGNAL_LIGHTS  # noqa: PLC0415

    @callback
    def _send(*_args: Any) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], card_state(hass)))

    unsubs = [async_dispatcher_connect(hass, SIGNAL_LIGHTS, _send), async_dispatcher_connect(hass, SIGNAL_GROUPS, _send),
              async_dispatcher_connect(hass, SIGNAL_CARD_RELOADED, _send), async_dispatcher_connect(hass, SIGNAL_DESIGNS, _send)]

    @callback
    def _unsub() -> None:
        for u in unsubs:
            u()

    connection.subscriptions[msg["id"]] = _unsub
    connection.send_result(msg["id"])
    _send()


def _lights(hass: HomeAssistant):
    from .admin import DATA_ADMIN  # noqa: PLC0415

    lt = hass.data.get(DATA_ADMIN, {}).get("lights")
    if lt is None:
        raise HomeAssistantError(f"{NAME} isn't set up")
    return lt


def _fav_cmd(type_: str, schema: dict, fn):
    async def handler(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
        try:
            extra = await fn(_lights(hass), msg) or {}
        except HomeAssistantError as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        connection.send_result(msg["id"], {"favorites": list(_lights(hass).favorites), **extra})

    return websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/card/{type_}", **schema})(
        websocket_api.async_response(handler))


async def _add(lt, msg):
    return {"favorite": await lt.async_add_favorite(msg.get("name", ""), msg["value"])}


async def _update(lt, msg):
    await lt.async_update_favorite(msg["favorite"], msg.get("patch") or {})


async def _delete(lt, msg):
    await lt.async_delete_favorite(msg["favorite"])


async def _order(lt, msg):
    await lt.async_order_favorites(msg["ids"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/card/design", vol.Required("design"): str})
@callback
def ws_card_design(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """One design's config, for a card that points at it (any logged-in user)."""
    from .admin import DATA_ADMIN  # noqa: PLC0415

    designs = hass.data.get(DATA_ADMIN, {}).get("designs")
    d = designs.designs.get(msg["design"]) if designs else None
    if d is None:
        connection.send_error(msg["id"], "not_found", f"No card design {msg['design']}")
        return
    connection.send_result(msg["id"], {"id": d["id"], "name": d["name"], "updated": d["updated"], "config": d["config"]})


CARD_COMMANDS = [
    ws_card_subscribe,
    ws_card_design,
    _fav_cmd("favorites/add", {vol.Optional("name", default=""): str, vol.Required("value"): dict}, _add),
    _fav_cmd("favorites/update", {vol.Required("favorite"): str, vol.Optional("patch"): dict}, _update),
    _fav_cmd("favorites/delete", {vol.Required("favorite"): str}, _delete),
    _fav_cmd("favorites/order", {vol.Required("ids"): [str]}, _order),
]


# ---------------------------------------------------------------- serving the card


def card_file(path: Path) -> tuple[bytes, str]:
    """The card's bytes and ETag, re-read when the file changes."""
    mtime = path.stat().st_mtime
    hit = _CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1], hit[2]
    body = path.read_bytes()
    etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'  # noqa: S324 - a cache tag, not security
    _CACHE[str(path)] = (mtime, body, etag)
    return body, etag


def gz_file(path: Path) -> bytes | None:
    """The build's .gz of a file, when it's there and made from this very file (else None: send it plain)."""
    gz = path.with_name(path.name + ".gz")
    try:
        if gz.stat().st_mtime + 1 < path.stat().st_mtime:
            return None
        return gz.read_bytes()
    except OSError:
        return None


class SceneCardView(HomeAssistantView):
    """GET the card's (or the loader's) JavaScript (no login, like any Dashboard resource). `no-cache` + ETag, so
    every device asks for a newer copy on each load and gets a quick 304 when nothing changed."""

    requires_auth = False

    def __init__(self, path: Path, url: str = CARD_URL, name: str = f"{DOMAIN}:card") -> None:
        self._path = path
        self.url = url
        self.name = name

    async def get(self, request: web.Request) -> web.Response:
        hass = request.app["hass"]
        body, etag = await hass.async_add_executor_job(card_file, self._path)
        headers = {"Cache-Control": "no-cache", "ETag": etag, "Vary": "Accept-Encoding"}
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers=headers)
        if "gzip" in request.headers.get("Accept-Encoding", "") and (gz := await hass.async_add_executor_job(gz_file, self._path)):
            return web.Response(body=gz, content_type="application/javascript", charset="utf-8",
                                headers={**headers, "Content-Encoding": "gzip"})
        return web.Response(body=body, content_type="application/javascript", charset="utf-8", headers=headers)


def copy_to_www(www: str, js: Path) -> bool:
    """Copy the card to <config>/www/color_light_manager/ (only when it changed). True when /local serves it now:
    HA serves www only if the folder was there when it started, so a www made here counts from the next start."""
    served = os.path.isdir(www)
    dst_dir = os.path.join(www, DOMAIN)
    dst = os.path.join(dst_dir, js.name)
    os.makedirs(dst_dir, exist_ok=True)
    if not os.path.isfile(dst) or Path(dst).read_bytes() != js.read_bytes():
        tmp = dst + ".tmp"
        shutil.copyfile(js, tmp)
        os.replace(tmp, dst)
    return served


async def _register_resource(hass: HomeAssistant, url: str) -> bool:
    """Add or update the card's Dashboard resource. False when resources can't be edited (YAML mode, no Lovelace)."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415
        from homeassistant.components.lovelace.resources import ResourceStorageCollection  # noqa: PLC0415
    except ImportError:
        return False
    ll = hass.data.get(LOVELACE_DATA)
    res = getattr(ll, "resources", None)
    if not isinstance(res, ResourceStorageCollection):
        return False
    if not res.loaded:
        await res.async_load()
        res.loaded = True
    ours = [i for i in res.async_items() if str(i.get("url", "")).split("?", 1)[0] in (CARD_URL, LOCAL_CARD_URL)]
    if not ours:
        await res.async_create_item({"res_type": "module", "url": url})
        _LOGGER.info("Added the Color Light & Scene Card as a dashboard resource: %s", url)
    else:
        first, *extra = ours
        if first.get("url") != url or first.get("type") != "module":
            await res.async_update_item(first["id"], {"res_type": "module", "url": url})
            _LOGGER.info("Updated the Color Light & Scene Card resource: %s", url)
        for item in extra:
            await res.async_delete_item(item["id"])
    return True


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the bundled card and load it on every dashboard.

    The card is a Dashboard resource (Settings → Dashboards → Resources), the way cards normally load, so HA has it
    before a dashboard renders. Its URL changes with the build. Only when resources can't be edited (dashboards in
    YAML mode, no Lovelace, an error) does the loader load it instead.

    The loader (an extra frontend module, on every page) loads the card where a page has none: a page opened before
    the resource was there, or before a restart changed its URL ("Custom element doesn't exist"). It imports the
    resource's own URL, so the card is never loaded twice.
    """
    data = hass.data.setdefault(DATA_CARD, {})
    if not data.get("commands"):
        for command in CARD_COMMANDS:
            websocket_api.async_register_command(hass, command)
        data["commands"] = True
    if not CARD_PATH.is_file():
        return
    try:
        bust = int(CARD_PATH.stat().st_mtime)
    except OSError:
        bust = 0
    try:
        local = await hass.async_add_executor_job(copy_to_www, hass.config.path("www"), CARD_PATH)
        if EDITOR_PATH.is_file():   # beside the card, where the card looks for it
            await hass.async_add_executor_job(copy_to_www, hass.config.path("www"), EDITOR_PATH)
    except Exception as err:  # noqa: BLE001 - the integration's own path still works
        _LOGGER.debug("card not copied to www: %s", err)
        local = False
    url = f"{LOCAL_CARD_URL if local else CARD_URL}?v={VERSION}&m={bust}"
    try:
        from homeassistant.components import frontend  # noqa: PLC0415

        if not data.get("view"):
            hass.http.register_view(SceneCardView(CARD_PATH))
            hass.http.register_view(SceneCardView(EDITOR_PATH, EDITOR_URL, f"{DOMAIN}:editor"))
            hass.http.register_view(SceneCardView(LOADER_PATH, LOADER_URL, f"{DOMAIN}:loader"))
            data["view"] = True
    except Exception as err:  # noqa: BLE001 - the integration still works without the card
        _LOGGER.warning("Color Light & Scene Card not served: %s", err)
        return
    try:
        await _register_resource(hass, url)
    except Exception as err:  # noqa: BLE001 - the loader still loads the card
        _LOGGER.warning("Could not add the card as a dashboard resource (%s); the loader loads it instead", err)
    try:
        from urllib.parse import quote  # noqa: PLC0415

        loader = f"{LOADER_URL}?v={VERSION}&m={bust}&card={quote(url, safe='/')}"
        if data.get("loader") != loader:
            if data.get("loader"):
                frontend.remove_extra_js_url(hass, data["loader"])
            frontend.add_extra_js_url(hass, loader)
            data["loader"] = loader
    except Exception as err:  # noqa: BLE001 - no frontend (tests, safe mode)
        _LOGGER.warning("Color Light & Scene Card loader not registered: %s", err)
