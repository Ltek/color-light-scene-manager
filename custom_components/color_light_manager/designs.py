"""Card designs: the Color Light & Scene Card's layout and settings, kept by the integration.

A dashboard card holds only a pointer to its design, plus a few settings for that dashboard:

    type: custom:color-light-scene-card
    design: theater
    scale: 1.2            # the whole card
    text_scale: 1.1       # names, labels and values
    icon_scale: 1.0       # icons
    start_collapsed: true
    title: Theater
    icon: mdi:theater

Everything else (sections, buttons, looks, the Scene Group) is the design, edited on the integration's page
(Designs tab) and shared by every card that points at it. Home Assistant's own placement keys (grid_options,
visibility, view_layout) stay on the dashboard card.

Import: every card on the dashboards that has its whole config inline (the old Color Light Manager Card, or this
card without `design`) becomes a design. Cards that differ only in the dashboard settings above share one design.
Move: replaces one card on its dashboard by the pointer (and the settings it differs in), after a backup of that
dashboard's config.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .const import CARD_TYPE, DOMAIN, SCENE_CARD_TYPE, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY_DESIGNS = f"{DOMAIN}.designs"
SIGNAL_DESIGNS = f"{DOMAIN}_designs"
BACKUP_DIR = "color_light_manager_backups"

# Kept on the dashboard card (the pointer); never part of a design.
POINTER_KEYS = ("type", "design", "scale", "text_scale", "icon_scale", "start_collapsed", "title", "icon")
# Home Assistant's own keys: where the card sits on its dashboard.
HA_KEYS = ("grid_options", "visibility", "view_layout", "layout_options")
# Design keys a dashboard card may override, and the pointer key for each.
OVERRIDES = {"scale": "scale", "title": "title", "icon": "icon"}
MAX_DESIGNS = 200


def design_config(card: dict[str, Any]) -> dict[str, Any]:
    """A card's config as a design: without its type, the pointer's own keys or placement keys. Title, icon and
    scale are design settings too (a pointer may override them)."""
    skip = {"type", "design", "text_scale", "icon_scale", "start_collapsed", "debug", *HA_KEYS}
    return {k: copy.deepcopy(v) for k, v in card.items() if k not in skip}


def _shape(cfg: dict[str, Any]) -> str:
    """What two cards must share to use one design: everything but the dashboard settings."""
    rest = {k: v for k, v in cfg.items() if k not in ("title", "icon", "scale", "card_start_expanded")}
    return hashlib.sha1(json.dumps(rest, sort_keys=True).encode()).hexdigest()  # noqa: S324


def card_print(card: dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps(card, sort_keys=True).encode()).hexdigest()[:16]  # noqa: S324


def iter_located(node: Any, path: tuple = ()):
    """(path, card) for every Color Light Manager card, old or new, at any depth. path = keys/indices from the
    dashboard config's root, so the card can be found again to replace it."""
    if isinstance(node, dict):
        if node.get("type") in (CARD_TYPE, SCENE_CARD_TYPE):
            yield path, node
            return
        for k, v in node.items():
            yield from iter_located(v, (*path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from iter_located(v, (*path, i))


def _at(root: Any, path: tuple) -> Any:
    for p in path:
        root = root[p]
    return root


def view_title(config: Any, path: tuple) -> str:
    if len(path) >= 2 and path[0] == "views" and isinstance(path[1], int):
        try:
            v = config["views"][path[1]]
            return str(v.get("title") or v.get("path") or f"view {path[1] + 1}")
        except (KeyError, IndexError, TypeError):
            pass
    return ""


class Designs:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.designs: dict[str, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_DESIGNS)

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.designs = {d["id"]: d for d in data.get("designs") or [] if isinstance(d, dict) and d.get("id")}

    async def _save(self) -> None:
        await self._store.async_save({"designs": list(self.designs.values())})
        async_dispatcher_send(self.hass, SIGNAL_DESIGNS)

    # ---- read
    def get(self, design_id: str) -> dict[str, Any]:
        if design_id not in self.designs:
            raise HomeAssistantError(f"No card design {design_id}")
        return self.designs[design_id]

    def revs(self) -> dict[str, str]:
        return {i: d["updated"] for i, d in self.designs.items()}

    def summary(self) -> list[dict[str, Any]]:
        return sorted(({"id": d["id"], "name": d["name"], "updated": d["updated"], "imported_from": d.get("imported_from") or [],
                        "scene_group": d["config"].get("scene_group"), "buttons": len(d["config"].get("presets") or []),
                        "sections": len(d["config"].get("sections") or [])} for d in self.designs.values()),
                      key=lambda d: d["name"].lower())

    # ---- write
    def _new_id(self, name: str) -> str:
        base = slugify(name) or "design"
        did, n = base, 2
        while did in self.designs:
            did, n = f"{base}_{n}", n + 1
        return did

    async def async_save(self, raw: dict[str, Any]) -> dict[str, Any]:
        name = str(raw.get("name") or "").strip()
        if not name:
            raise HomeAssistantError("A design needs a name")
        cfg = raw.get("config")
        if not isinstance(cfg, dict):
            raise HomeAssistantError("A design needs a config")
        did = str(raw.get("id") or "").strip()
        if did and did not in self.designs:
            did = slugify(did) or ""
        if not did:
            if len(self.designs) >= MAX_DESIGNS:
                raise HomeAssistantError(f"At most {MAX_DESIGNS} designs")
            did = self._new_id(name)
        old = self.designs.get(did) or {}
        now = dt_util.utcnow().isoformat()
        d = {"id": did, "name": name, "config": design_config(cfg), "created": old.get("created", now), "updated": now,
             "imported_from": raw.get("imported_from", old.get("imported_from") or [])}
        self.designs[did] = d
        await self._save()
        return d

    async def async_duplicate(self, design_id: str, name: str | None = None) -> dict[str, Any]:
        src = self.get(design_id)
        return await self.async_save({"name": name or f"{src['name']} (copy)", "config": copy.deepcopy(src["config"]),
                                      "imported_from": []})

    async def async_rename(self, design_id: str, name: str) -> None:
        d = self.get(design_id)
        if not name.strip():
            raise HomeAssistantError("A design needs a name")
        d["name"] = name.strip()
        d["updated"] = dt_util.utcnow().isoformat()
        await self._save()

    async def async_delete(self, design_id: str) -> None:
        self.get(design_id)
        del self.designs[design_id]
        await self._save()

    # ---- import from the dashboards
    async def async_cards(self) -> list[dict[str, Any]]:
        """Every card on every dashboard, located, with the design it points at or would be imported into."""
        from .cards import async_load_dashboards  # noqa: PLC0415

        out = []
        by_shape = {_shape(d["config"]): d["id"] for d in self.designs.values()}
        for url, config in (await async_load_dashboards(self.hass)).items():
            for path, card in iter_located(config):
                pointer = card.get("design")
                cfg = design_config(card) if not pointer else None
                out.append({
                    "dashboard": url or "lovelace", "url": url, "path": list(path), "view": view_title(config, path),
                    "title": str(card.get("title") or (self.designs.get(pointer) or {}).get("config", {}).get("title") or ""),
                    "type": card.get("type"), "print": card_print(card),
                    "pointer": pointer, "pointer_ok": bool(pointer and pointer in self.designs),
                    "design": pointer or (by_shape.get(_shape(cfg)) if cfg else None),
                    "buttons": len(((cfg if cfg is not None else (self.designs.get(pointer) or {}).get("config")) or {}).get("presets") or []),
                    "scene_group": (cfg if cfg is not None else (self.designs.get(pointer) or {}).get("config") or {}).get("scene_group"),
                })
        return out

    async def async_import_all(self) -> dict[str, Any]:
        """A design for every inline card that doesn't match one yet; cards that differ only in the dashboard
        settings share one."""
        from .cards import async_load_dashboards  # noqa: PLC0415

        by_shape = {_shape(d["config"]): d["id"] for d in self.designs.values()}
        added, matched = [], []
        for url, config in (await async_load_dashboards(self.hass)).items():
            for path, card in iter_located(config):
                if card.get("design"):
                    continue
                cfg = design_config(card)
                where = {"dashboard": url or "lovelace", "view": view_title(config, path)}
                did = by_shape.get(_shape(cfg))
                if did:
                    d = self.designs[did]
                    if where not in d["imported_from"]:
                        d["imported_from"].append(where)
                    matched.append(did)
                    continue
                name = " · ".join(x for x in (str(cfg.get("title") or "Card"), where["view"]) if x)
                d = await self.async_save({"name": name, "config": cfg, "imported_from": [where]})
                by_shape[_shape(cfg)] = d["id"]
                added.append(d["id"])
        await self._save()
        return {"added": added, "matched": sorted(set(matched))}

    async def async_move(self, url: str | None, path: list, card_print_: str) -> dict[str, Any]:
        """Replace one inline card on its dashboard by the pointer to its design (imported first if needed).
        The dashboard's config is backed up beside the HA config first. Refuses if the card changed since the page
        listed it (its fingerprint), so the wrong card is never replaced."""
        from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415

        ll = self.hass.data.get(LOVELACE_DATA)
        dash = getattr(ll, "dashboards", {}).get(url) if ll else None
        if dash is None or not hasattr(dash, "async_save"):
            raise HomeAssistantError("That dashboard can't be changed here (YAML mode?): paste the pointer by hand")
        config = await dash.async_load(False)
        try:
            card = _at(config, tuple(path))
        except (KeyError, IndexError, TypeError) as err:
            raise HomeAssistantError("That card isn't there any more: reload the page") from err
        if not isinstance(card, dict) or card_print(card) != card_print_:
            raise HomeAssistantError("That card changed since the page was loaded: reload the page")
        if card.get("design"):
            raise HomeAssistantError("That card already points at a design")
        cfg = design_config(card)
        did = next((d["id"] for d in self.designs.values() if _shape(d["config"]) == _shape(cfg)), None)
        if did is None:
            where = {"dashboard": url or "lovelace", "view": view_title(config, tuple(path))}
            did = (await self.async_save({"name": " · ".join(x for x in (str(cfg.get("title") or "Card"), where["view"]) if x),
                                          "config": cfg, "imported_from": [where]}))["id"]
        design = self.designs[did]["config"]
        pointer: dict[str, Any] = {"type": SCENE_CARD_TYPE, "design": did}
        for key, pkey in OVERRIDES.items():
            if key in cfg and cfg.get(key) != design.get(key):
                pointer[pkey] = cfg[key]
        if "card_start_expanded" in cfg and cfg.get("card_start_expanded") != design.get("card_start_expanded"):
            pointer["start_collapsed"] = not cfg["card_start_expanded"]
        for k in HA_KEYS:
            if k in card:
                pointer[k] = card[k]
        backup = await self.hass.async_add_executor_job(self._backup, url or "lovelace", config)
        parent = _at(config, tuple(path[:-1]))
        parent[path[-1]] = pointer
        await dash.async_save(config)
        _LOGGER.info("Card on %s moved to design %s (backup %s)", url or "lovelace", did, backup)
        return {"design": did, "pointer": pointer, "backup": backup}

    def _backup(self, name: str, config: Any) -> str:
        d = self.hass.config.path(BACKUP_DIR)
        os.makedirs(d, exist_ok=True)
        stamp = dt_util.utcnow().strftime("%Y%m%d-%H%M%S")
        p = os.path.join(d, f"lovelace.{slugify(name) or 'dashboard'}.{stamp}.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=1, ensure_ascii=False)
        return os.path.relpath(p, self.hass.config.config_dir)


@callback
def get_designs(hass: HomeAssistant) -> Designs:
    from .admin import DATA_ADMIN  # noqa: PLC0415

    d = hass.data.get(DATA_ADMIN, {}).get("designs")
    if d is None:
        raise HomeAssistantError("Color Light & Scene Manager isn't set up")
    return d
