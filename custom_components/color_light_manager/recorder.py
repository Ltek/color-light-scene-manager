"""Copies of unreadable scenes: find them, Play & record them into scenes.yaml, measure them."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .cards import Candidate, async_card_inventory, async_find_candidates, async_find_group_proposals, expand_lights, friendly
from .const import (
    CONF_EXCLUDE,
    CONF_SCENES_FILE,
    CONF_SETTLE,
    CONF_TIMEOUT,
    CONF_WRITE_COPIES,
    DEFAULT_EXCLUDE,
    DEFAULT_SCENES_FILE,
    DEFAULT_SETTLE,
    DEFAULT_TIMEOUT,
    DOMAIN,
    EVENT_RECORDED,
    RECORDED_ID_PREFIX,
    RECORDED_NAME_SUFFIX,
    RESET_WAIT,
    SIGNAL_CANDIDATES,
    STORAGE_KEY_RECORDINGS,
    STORAGE_VERSION,
)
from .play import PlayResult, async_play_and_watch, async_reset_off, async_wait_quiet, capture_light
from .apply import async_apply_targets
from .scenes_file import async_remove_scenes, async_upsert_scene

_LOGGER = logging.getLogger(__name__)


def copy_name(hass: HomeAssistant, scene: str) -> str:
    """'Theater_Lighting_All Theater_Scene_Dinner' -> 'Theater Scene Dinner (HA)'.

    Zigbee2MQTT names its scene entities '<group> <scene>'; the group part is dropped.
    """
    name = friendly(hass, scene)
    ent = er.async_get(hass).async_get(scene)
    if ent is not None and ent.platform == "mqtt" and " " in name.strip():
        name = name.strip().split(" ", 1)[1]
    name = re.sub(r"[_\s]+", " ", name).strip() or scene.split(".", 1)[1]
    return f"{name}{RECORDED_NAME_SUFFIX}"


def copy_id(scene: str) -> str:
    return f"{RECORDED_ID_PREFIX}{slugify(scene.split('.', 1)[1])}"


class SceneCopies:
    """Owns the candidates, the recordings store and the one-at-a-time lock."""

    def __init__(self, hass: HomeAssistant, options: dict[str, Any]) -> None:
        self.hass = hass
        self.options = options
        self.candidates: dict[str, Candidate] = {}
        self.proposals: list[dict[str, Any]] = []  # the cards' Scene Groups (input_select + scene buttons)
        self.cards: list[dict[str, Any]] = []  # every card on the dashboards, with what it uses (Migration tab)
        self.recordings: dict[str, dict[str, Any]] = {}
        self.busy: str | None = None
        self._lock = asyncio.Lock()
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_RECORDINGS)

    # ---- options
    @property
    def scenes_path(self) -> str:
        return self.hass.config.path(self.options.get(CONF_SCENES_FILE) or DEFAULT_SCENES_FILE)

    @property
    def exclude(self) -> list[str]:
        ex = self.options.get(CONF_EXCLUDE)
        return list(DEFAULT_EXCLUDE if ex is None else ex)

    @property
    def settle(self) -> float:
        return float(self.options.get(CONF_SETTLE, DEFAULT_SETTLE))

    @property
    def timeout(self) -> float:
        return float(self.options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT))

    # ---- storage
    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.recordings = dict(data.get("recordings") or {})

    async def _async_save(self) -> None:
        await self._store.async_save({"recordings": self.recordings})

    # ---- candidates
    async def async_scan(self) -> list[Candidate]:
        found = await async_find_candidates(self.hass, self.exclude)
        self.candidates = {c.scene: c for c in found}
        try:
            self.proposals = await async_find_group_proposals(self.hass)
        except Exception as err:  # noqa: BLE001 - the copies still work without them
            _LOGGER.debug("card Scene Groups not read: %s", err)
            self.proposals = []
        try:
            self.cards = await async_card_inventory(self.hass)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("cards not read: %s", err)
            self.cards = []
        async_dispatcher_send(self.hass, SIGNAL_CANDIDATES)
        return found

    def copy_entity_id(self, scene: str) -> str | None:
        """The HA copy of a scene, when it exists."""
        cid = copy_id(scene)  # also finds a copy written by an earlier build
        for state in self.hass.states.async_all("scene"):
            if state.attributes.get("id") == cid:
                return state.entity_id
        return None

    def _lights_for(self, scene: str, lights: list[str] | None) -> list[str]:
        if lights:
            out = expand_lights(self.hass, lights, self.exclude)
        elif scene in self.candidates:
            out = list(self.candidates[scene].lights)
        elif scene in self.recordings:
            out = list(self.recordings[scene].get("lights_considered") or [])
        else:
            out = []
        if not out:
            raise HomeAssistantError(
                f"No lights to watch for {scene}: it isn't used by a Color Light Manager card. "
                "Give the lights with `lights:`."
            )
        return out

    async def _run(self, label: str, make):
        """Run make() under the lock: one play at a time, a second one is refused."""
        if self._lock.locked():
            raise HomeAssistantError(f"Busy with {self.busy}; try again when it's done")
        async with self._lock:
            self.busy = label
            async_dispatcher_send(self.hass, SIGNAL_CANDIDATES)
            try:
                return await make()
            finally:
                self.busy = None
                async_dispatcher_send(self.hass, SIGNAL_CANDIDATES)

    async def _play(self, scene: str, lights: list[str], reset: bool, transition: float | None,
                    targets: dict[str, Any] | None = None) -> PlayResult:
        """Play a scene (or, with `targets`, send its learned values a command per light) and watch."""
        if targets is None and self.hass.states.get(scene) is None:
            raise HomeAssistantError(f"{scene} doesn't exist")
        if reset:
            await async_reset_off(self.hass, lights, RESET_WAIT, self.timeout)
        apply = None
        if targets is not None:
            async def apply():
                await async_apply_targets(self.hass, targets, transition=transition)
        return await async_play_and_watch(
            self.hass, scene, lights, settle=self.settle, timeout=self.timeout, transition=transition, apply=apply
        )

    def learned(self, scene: str) -> bool:
        return bool((self.recordings.get(scene) or {}).get("targets"))

    async def async_remove_copies(self) -> list[str]:
        """Take every HA copy this integration wrote out of scenes.yaml (the learned values are kept)."""
        removed = await async_remove_scenes(self.hass, self.scenes_path, RECORDED_ID_PREFIX)
        if removed:
            await self.hass.services.async_call("scene", "reload", {}, blocking=True)
        for rec in self.recordings.values():
            if rec.get("config_id") in removed:
                rec["config_id"] = None
        await self._async_save()
        return removed

    # ---- Play & record
    async def async_play_and_record(
        self,
        scene: str,
        *,
        lights: list[str] | None = None,
        reset: bool = True,
        name: str | None = None,
        include_unreported: bool = False,
    ) -> dict[str, Any]:
        lights = self._lights_for(scene, lights)
        return await self._run(
            f"recording {scene}", lambda: self._record(scene, lights, reset, name, include_unreported)
        )

    async def _record(
        self, scene: str, lights: list[str], reset: bool, name: str | None, include_unreported: bool
    ) -> dict[str, Any]:
        result = await self._play(scene, lights, reset, None)
        keep = lights if include_unreported else list(result.reported)
        second: list[str] = []
        if reset and not include_unreported:
            # A light the scene keeps off doesn't change from all-off, so it never reports (Zigbee2MQTT sends
            # nothing for a light already as the scene wants it). Second pass: turn just those lights on and play
            # the scene again; the ones that go off are part of the scene, as off. The rest are put back off.
            second = await self._second_pass(scene, [e for e in lights if e not in result.reported])
            keep += second
        entities: dict[str, Any] = {}
        for light in keep:
            if (cap := capture_light(self.hass, light)) is not None:
                entities[light] = cap
        if not entities:
            raise HomeAssistantError(
                f"No light reported after {scene} was played, so nothing was recorded. "
                "Check that the scene works, or give the lights with `lights:`."
            )
        config_id = copy_id(scene)
        entry = {"id": config_id, "name": name or copy_name(self.hass, scene), "entities": entities}
        replaced = False
        if self.options.get(CONF_WRITE_COPIES, False):
            # Optional: an HA scene with the same values. Not needed for matching (the values are kept here), and
            # an HA scene ripples (a command per light), so it's off by default.
            replaced = await async_upsert_scene(self.hass, self.scenes_path, entry)
            await self.hass.services.async_call("scene", "reload", {}, blocking=True)
        else:
            config_id = None
        summary = result.summary()
        rec = {
            "source": scene,
            "config_id": config_id,
            "name": entry["name"],
            "recorded_at": dt_util.utcnow().isoformat(),
            "lights": sorted(entities),
            "lights_considered": lights,
            "skipped": sorted(set(lights) - set(entities)),
            "off_in_scene": sorted(second),
            "targets": entities,
            "spread_ms": summary["spread_ms"],
            "settled_ms": summary["settled_ms"],
            "timed_out": summary["timed_out"],
        }
        self.recordings[scene] = rec
        await self._async_save()
        copy = self.copy_entity_id(scene)
        out = {**rec, "copy_entity_id": copy, "replaced": replaced, "measure": summary}
        self.hass.bus.async_fire(
            EVENT_RECORDED, {"source": scene, "copy": copy, "lights": len(entities), "replaced": replaced}
        )
        _LOGGER.info("Learned %s (%d lights)%s", scene, len(entities), f", HA copy {copy}" if copy else "")
        from . import activity  # noqa: PLC0415

        activity.action(self.hass, f"Learned {entry['name']}", f"{len(entities)} lights; {scene}", subject=scene)
        return out

    async def _second_pass(self, scene: str, quiet: list[str]) -> list[str]:
        """Of the lights that didn't report, the ones the scene turns off."""
        quiet = [e for e in quiet if (st := self.hass.states.get(e)) is not None and st.state == "off"]
        if not quiet:
            return []
        await self.hass.services.async_call("light", "turn_on", {"entity_id": quiet}, blocking=True)
        start = time.monotonic()
        while time.monotonic() - start < min(RESET_WAIT * 3, self.timeout):
            if all((s := self.hass.states.get(e)) is not None and s.state == "on" for e in quiet):
                break
            await asyncio.sleep(0.05)
        await async_wait_quiet(self.hass, quiet, quiet=min(RESET_WAIT, 2.0), timeout=self.timeout)
        res = await async_play_and_watch(self.hass, scene, quiet, settle=self.settle, timeout=self.timeout)
        off = [e for e in res.reported if (s := self.hass.states.get(e)) is not None and s.state == "off"]
        stray = [e for e in quiet if e not in off and (s := self.hass.states.get(e)) is not None and s.state == "on"]
        if stray:  # not in the scene: back off, as they were
            await self.hass.services.async_call("light", "turn_off", {"entity_id": stray}, blocking=True)
        return off

    async def async_record_all(self) -> list[dict[str, Any]]:
        out = []
        for scene in list(self.candidates):
            try:
                out.append(await self.async_play_and_record(scene))
            except HomeAssistantError as err:
                out.append({"source": scene, "error": str(err)})
        return out

    # ---- measure
    async def async_measure(
        self,
        scene: str,
        *,
        copy: bool = False,
        lights: list[str] | None = None,
        reset: bool = True,
        transition: float | None = None,
    ) -> dict[str, Any]:
        source = scene
        targets = None
        if copy:
            if not self.learned(scene):
                raise HomeAssistantError(f"{scene} hasn't been learned yet: press Learn first")
            targets = self.recordings[scene]["targets"]
        if lights:
            watch = expand_lights(self.hass, lights, self.exclude)
        elif source in self.recordings:
            watch = list(self.recordings[source]["lights"])
        else:
            watch = self._lights_for(source, None)
        result = await self._run(f"measuring {scene}", lambda: self._play(scene, watch, reset, transition, targets))
        return {**result.summary(), "source": source, "copy": copy}

    def candidate_info(self, scene: str) -> dict[str, Any]:
        cand = self.candidates.get(scene)
        rec = self.recordings.get(scene) or {}
        return {
            "source_scene": scene,
            "lights": cand.lights if cand else [],
            "dashboards": cand.dashboards if cand else [],
            "copy_entity_id": self.copy_entity_id(scene),
            "learned": self.learned(scene),
            "recorded_at": rec.get("recorded_at"),
            "recorded_lights": len(rec.get("lights") or []),
            "skipped": rec.get("skipped") or [],
            "spread_ms": rec.get("spread_ms"),
        }


def get_copies(hass: HomeAssistant) -> SceneCopies:
    copies = hass.data.get(DOMAIN)
    if copies is None:
        raise HomeAssistantError("Color Light & Scene Manager isn't set up")
    return copies
