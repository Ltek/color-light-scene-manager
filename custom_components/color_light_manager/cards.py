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

from .const import CARD_TYPE, RECORDED_ID_PREFIX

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
        if node.get("type") == CARD_TYPE:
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
