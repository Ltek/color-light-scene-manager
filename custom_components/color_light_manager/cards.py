"""Find Color Light Manager cards on the dashboards, and the scenes they use.

A *candidate* is a scene that a card uses but whose contents Home Assistant can't read: it has no
`entity_id` attribute, so it isn't in scenes.yaml (a Zigbee2MQTT scene stored on the bulbs, for
example). Each one can be copied into scenes.yaml with Play & record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import CARD_TYPES, RECORDED_ID_PREFIX

_LOGGER = logging.getLogger(__name__)


@dataclass
class Candidate:
    """A scene a card uses that HA can't read, and the lights to record it from."""

    scene: str
    name: str
    lights: list[str] = field(default_factory=list)  # leaves, excludes applied
    dashboards: list[str] = field(default_factory=list)


def iter_cards(node: Any):
    """Every Color Light Manager card config inside a dashboard config, at any depth."""
    if isinstance(node, dict):
        if node.get("type") in CARD_TYPES:
            yield node
            return
        for value in node.values():
            yield from iter_cards(value)
    elif isinstance(node, list):
        for value in node:
            yield from iter_cards(value)


def card_scene_lights(card: dict) -> dict[str, list[str]]:
    """scene id -> the light ids the card would point it at (before group expansion).

    The card's Default Entities, plus the button's own targets for a scene button.
    """
    defaults = [e for e in (card.get("entities") or []) if isinstance(e, str)]
    out: dict[str, list[str]] = {}

    def add(scene: Any, extra: list[str] | None = None) -> None:
        if not isinstance(scene, str) or not scene.startswith("scene."):
            return
        lst = out.setdefault(scene, [])
        for e in [*defaults, *(extra or [])]:
            if e not in lst:
                lst.append(e)

    for scene in card.get("scenes") or []:
        add(scene)
    for preset in card.get("presets") or []:
        if not isinstance(preset, dict):
            continue
        extra = [e for e in (preset.get("target_entities") or []) if isinstance(e, str)]
        add(preset.get("scene_ref"), extra)
        for scene in preset.get("scenes") or []:
            add(scene, extra)
    return out


def is_excluded(entity_id: str, patterns: list[str]) -> bool:
    """True when the entity id matches one of the exclude patterns (shell style)."""
    return any(fnmatch(entity_id, p) for p in patterns if p)


def _is_z2m_group(hass: HomeAssistant, entity_id: str) -> bool:
    """A Zigbee2MQTT group light: its members are recorded instead (it reports averages)."""
    ent = er.async_get(hass).async_get(entity_id)
    if ent is None or ent.device_id is None:
        return False
    dev = dr.async_get(hass).async_get(ent.device_id)
    return bool(
        dev
        and (dev.model or "").lower() == "group"
        and (dev.manufacturer or "").lower().startswith("zigbee2mqtt")
    )


def expand_lights(hass: HomeAssistant, ids: list[str], exclude: list[str]) -> list[str]:
    """Expand light groups to the lights they hold (any depth), drop excludes and non-lights."""
    out: list[str] = []
    seen: set[str] = set()

    def walk(eid: str, depth: int) -> None:
        if eid in seen or depth > 8:
            return
        seen.add(eid)
        if not eid.startswith("light.") or is_excluded(eid, exclude):
            return
        state = hass.states.get(eid)
        members = state.attributes.get("entity_id") if state else None
        if isinstance(members, (list, tuple)) and members:
            for m in members:
                walk(m, depth + 1)
            return
        if _is_z2m_group(hass, eid):
            return
        out.append(eid)

    for eid in ids:
        walk(eid, 0)
    return out


def is_readable(hass: HomeAssistant, scene: str) -> bool:
    """True when HA knows what's in the scene (scenes.yaml / UI scenes list their entities)."""
    state = hass.states.get(scene)
    return bool(state and isinstance(state.attributes.get("entity_id"), (list, tuple)))


def is_recorded_copy(hass: HomeAssistant, scene: str) -> bool:
    """True for a scene this integration wrote."""
    state = hass.states.get(scene)
    return bool(state and str(state.attributes.get("id", "")).startswith(RECORDED_ID_PREFIX))


async def async_load_dashboards(hass: HomeAssistant) -> dict[str, Any]:
    """url_path ('' for the default) -> dashboard config, for every dashboard that loads."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA
    except ImportError:  # pragma: no cover
        return {}
    data = hass.data.get(LOVELACE_DATA)
    if data is None:
        return {}
    out: dict[str, Any] = {}
    for url, dash in list(getattr(data, "dashboards", {}).items()):
        try:
            config = await dash.async_load(False)
        except Exception as err:  # noqa: BLE001 - an empty or broken dashboard is skipped
            _LOGGER.debug("Dashboard %s not read: %s", url, err)
            continue
        out[url or ""] = config
    return out


def friendly(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return str(state.attributes.get("friendly_name", entity_id)) if state else entity_id


async def async_find_candidates(hass: HomeAssistant, exclude: list[str]) -> list[Candidate]:
    """Every scene a card uses that HA can't read, with the lights to record it from."""
    found: dict[str, Candidate] = {}
    for url, config in (await async_load_dashboards(hass)).items():
        for card in iter_cards(config):
            for scene, ids in card_scene_lights(card).items():
                if is_readable(hass, scene) or is_recorded_copy(hass, scene):
                    continue
                if hass.states.get(scene) is None:
                    continue  # the card names a scene that doesn't exist (any more)
                cand = found.setdefault(scene, Candidate(scene, friendly(hass, scene)))
                for light in expand_lights(hass, ids, exclude):
                    if light not in cand.lights:
                        cand.lights.append(light)
                if url not in cand.dashboards:
                    cand.dashboards.append(url)
    return sorted(found.values(), key=lambda c: c.scene)


def card_group_proposals(card: dict) -> list[dict[str, Any]]:
    """The card's Scene Groups: each `input_select` its scene buttons set, with the scenes and the option for each.

    A scene button with `selects: [{entity: input_select.x, option: Dinner}]` and `scene_ref: scene.y` means
    "scene.y is Dinner in x". The group's lights are the card's Default Entities plus the buttons' own targets.
    """
    defaults = [e for e in (card.get("entities") or []) if isinstance(e, str)]
    out: dict[str, dict[str, Any]] = {}
    for p in card.get("presets") or []:
        if not isinstance(p, dict):
            continue
        scene = p.get("scene_ref")
        for sel in p.get("selects") or []:
            helper = sel.get("entity") if isinstance(sel, dict) else None
            if not isinstance(helper, str) or not helper.startswith("input_select."):
                continue
            prop = out.setdefault(helper, {"helper": helper, "members": list(defaults), "scenes": []})
            for e in p.get("target_entities") or []:
                if isinstance(e, str) and e not in prop["members"]:
                    prop["members"].append(e)
            if isinstance(scene, str) and scene.startswith("scene.") and \
                    scene not in [s["scene"] for s in prop["scenes"]]:
                prop["scenes"].append({"scene": scene, "name": str(sel.get("option") or "")})
    return [p for p in out.values() if p["scenes"]]


async def async_find_group_proposals(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every card Scene Group on every dashboard, merged by helper, with what else still uses the helper."""
    from homeassistant.components.automation import automations_with_entity  # noqa: PLC0415
    from homeassistant.components.script import scripts_with_entity  # noqa: PLC0415

    merged: dict[str, dict[str, Any]] = {}
    for url, config in (await async_load_dashboards(hass)).items():
        for card in iter_cards(config):
            for prop in card_group_proposals(card):
                m = merged.setdefault(prop["helper"], {**prop, "members": [], "scenes": [], "dashboards": []})
                for e in prop["members"]:
                    if e not in m["members"]:
                        m["members"].append(e)
                for s in prop["scenes"]:
                    if s["scene"] not in [x["scene"] for x in m["scenes"]]:
                        m["scenes"].append(s)
                if url not in m["dashboards"]:
                    m["dashboards"].append(url)
    for m in merged.values():
        name = friendly(hass, m["helper"])
        if name == m["helper"]:  # the helper is gone: make a name from its id
            name = m["helper"].split(".", 1)[1].replace("_", " ").title()
        for suffix in (" Scenes", " scenes", " Scene", " scene"):
            name = name.removesuffix(suffix)
        m["name"] = name.strip() or m["helper"]
        try:
            m["used_by"] = sorted({*automations_with_entity(hass, m["helper"]), *scripts_with_entity(hass, m["helper"])})
        except (KeyError, AttributeError):  # automation / script not loaded
            m["used_by"] = []
    return sorted(merged.values(), key=lambda m: m["helper"])


def _walk_views(config: Any):
    """(view title, card) for every Color Light Manager card, at any depth, with the view it's on."""
    views = config.get("views") if isinstance(config, dict) else None
    for view in views if isinstance(views, list) else []:
        if not isinstance(view, dict):
            continue
        title = str(view.get("title") or view.get("path") or "")
        for card in iter_cards(view):
            yield title, card


def card_inventory(card: dict) -> dict[str, Any]:
    """What one card uses that now lives in the integration: what the Migration tab shows per card."""
    presets = [p for p in card.get("presets") or [] if isinstance(p, dict)]
    sections = [s for s in card.get("sections") or [] if isinstance(s, dict)]
    helpers = sorted({sel.get("entity") for p in presets for sel in (p.get("selects") or [])
                      if isinstance(sel, dict) and str(sel.get("entity", "")).startswith("input_select.")}
                     | {s["default_scene_group"] for s in sections if s.get("default_scene_group")}
                     | {p["tracker_entity"] for p in presets
                        if str(p.get("tracker_entity", "")).startswith("input_select.")})
    methods: dict[str, dict[str, Any]] = {}
    for light, m in (card.get("entity_send_methods") or {}).items():
        if not isinstance(m, dict):
            continue
        out = {}
        if m.get("temperature_output_format") and m["temperature_output_format"] != "kelvin":
            out["white"] = m["temperature_output_format"]
        if m.get("effect_separate_call"):
            out["effect_separate"] = True
        if out:
            methods[light] = out
    default = {}
    if card.get("temperature_output_format") and card["temperature_output_format"] != "kelvin":
        default["white"] = card["temperature_output_format"]
    if card.get("effect_separate_call"):
        default["effect_separate"] = True
    lights = sorted({e for e in (card.get("entities") or []) if isinstance(e, str)}
                    | {e for p in presets for e in (p.get("target_entities") or []) if isinstance(e, str)})
    return {
        "title": str(card.get("title") or ""),
        "type": card.get("type"),
        "scene_group": card.get("scene_group"),
        "helpers": helpers,
        "methods": methods,
        "default_method": default,
        "lights": lights,
        "color_entities": sorted({p["input_color_entity"] for p in presets if p.get("input_color_entity")}),
        "profiles": sorted({str(p["profile_ref"]) for p in presets if p.get("profile_ref")}),
        "scenes": sorted({p["scene_ref"] for p in presets if str(p.get("scene_ref", "")).startswith("scene.")}),
        "buttons": len(presets),
    }


async def async_card_inventory(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every Color Light Manager card (old or new) on every dashboard, with what it uses."""
    out = []
    for url, config in (await async_load_dashboards(hass)).items():
        for view, card in _walk_views(config):
            out.append({"dashboard": url or "lovelace", "view": view, **card_inventory(card)})
    return out
