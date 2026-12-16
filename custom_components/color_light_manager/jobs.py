"""The page's jobs: check, Play & record, compare and rounds. One at a time, in the background,
each writing its result to the results log as it goes."""

from __future__ import annotations

import asyncio
import logging
from statistics import mean, median
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .recorder import SceneCopies, copy_name
from .results import ResultsLog

_LOGGER = logging.getLogger(__name__)
COMPARE_GAP = 3.0  # seconds dark between the Z2M play and the copy's


def short_name(hass: HomeAssistant, scene: str) -> str:
    return copy_name(hass, scene).removesuffix(" (HA)")


def _ms(v: Any) -> str:
    return "—" if v is None else f"{v:.0f} ms"


class Jobs:
    def __init__(self, hass: HomeAssistant, copies: SceneCopies, log: ResultsLog) -> None:
        self.hass = hass
        self.copies = copies
        self.log = log
        self.label: str | None = None
        self._step: str | None = None
        self.step_since: float | None = None
        self._task: asyncio.Task | None = None

    @property
    def step(self) -> str | None:
        return self._step

    @step.setter
    def step(self, value: str | None) -> None:
        self._step = value
        self.step_since = dt_util.utcnow().timestamp() if value else None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @callback
    def start(self, action: str, scene: str | None = None, rounds: int = 3) -> None:
        if self.running or self.copies.busy:
            raise HomeAssistantError(f"Busy with {self.label or self.copies.busy}")
        scenes = list(self.copies.candidates)
        if action in ("record", "compare", "play_z2m", "play_ha"):
            if not scene or scene not in self.copies.candidates:
                raise HomeAssistantError(f"{scene} isn't a scene to copy")
        jobs = {
            "check": ("Check", lambda: self._check()),
            "record": (f"Learn {self._n(scene)}", lambda: self._record([scene])),
            "record_all": ("Learn all", lambda: self._record(scenes)),
            "compare": (f"Compare {self._n(scene)}", lambda: self._compare(scene)),
            "rounds": (f"{rounds} rounds", lambda: self._rounds(scenes, rounds)),
            "play_z2m": (f"Play {self._n(scene)} (Z2M scene)", lambda: self._play_one(scene, False)),
            "play_ha": (f"Play {self._n(scene)} (HA, a command per light)", lambda: self._play_one(scene, True)),
        }
        if action not in jobs:
            raise HomeAssistantError(f"Unknown action {action}")
        self.label, make = jobs[action]
        self._task = self.hass.async_create_background_task(self._wrap(make), f"color_light_manager {action}")

    @callback
    def cancel(self) -> bool:
        if not self.running:
            return False
        self._task.cancel()
        return True

    async def _wrap(self, make) -> None:
        try:
            await make()
        except asyncio.CancelledError:
            self.log.add("error", f"{self.label}: stopped", ok=False)
            raise
        except Exception as err:  # noqa: BLE001 - shown on the page, not lost in HA's log
            _LOGGER.exception("%s failed", self.label)
            self.log.add("error", f"{self.label}: {err}", ok=False)
        finally:
            self.label = None
            self.step = None

    def _n(self, scene: str | None) -> str:
        return short_name(self.hass, scene) if scene else ""

    # ---- check
    async def _check(self) -> None:
        found = await self.copies.async_scan()
        details = []
        for c in found:
            copy = self.copies.copy_entity_id(c.scene)
            learned = self.copies.learned(c.scene)
            details.append(f"{self._n(c.scene)} ({c.scene}): {len(c.lights)} lights, "
                           f"{'learned' if learned else 'not learned yet'}{', HA copy ' + copy if copy else ''}")
            details.append("    " + ", ".join(c.lights))
        self.log.add("check", f"Check: {len(found)} scene(s) to copy", details=details)

    # ---- Play & record
    async def _record(self, scenes: list[str]) -> None:
        for scene in scenes:
            self.step = f"Learning {self._n(scene)}"
            try:
                r = await self.copies.async_play_and_record(scene)
            except HomeAssistantError as err:
                self.log.add("record", f"{self._n(scene)}: not learned: {err}", scene=scene, ok=False)
                continue
            details = [f"Recorded: {', '.join(r['lights'])}"]
            if r.get("off_in_scene"):
                details.append(f"Off in this scene (found by the second pass): {', '.join(r['off_in_scene'])}")
            if r["skipped"]:
                details.append(f"Didn't report, so not recorded: {', '.join(r['skipped'])}")
            details.append(f"Start spread {_ms(r['spread_ms'])}, settled {_ms(r['settled_ms'])}"
                           + (" (timed out)" if r["timed_out"] else ""))
            where = f", HA copy {r['copy_entity_id']}" if r.get("copy_entity_id") else ""
            self.log.add("record", f"{self._n(scene)} learned: {len(r['lights'])} lights{where}",
                         scene=scene, details=details,
                         data={"copy": r["copy_entity_id"]})
            await asyncio.sleep(2)

    # ---- play one way, to watch
    async def _play_one(self, scene: str, copy: bool) -> None:
        self.step = f"{self._n(scene)}: {'HA, a command per light' if copy else 'Z2M scene'}"
        r = await self.copies.async_measure(scene, copy=copy)
        how = "HA, its learned values (a command per light)" if copy else "Z2M scene (one group command)"
        details = [
            f"HA heard from {r['lights_reported']}/{r['lights_total']} lights between {_ms(r['first_ms'])} and "
            f"{_ms(r['last_first_ms'])} (when Zigbee2MQTT reported them, not when they changed)",
            f"{r['changed']} lights changed; {r['commands']} light commands sent"
            + (f"; {len(r['on_before'])} still showed on when it started: {', '.join(r['on_before'])}" if r["on_before"] else ""),
        ]
        self.log.add("play", f"Played {self._n(scene)}: {how}", scene=scene, ok=r["lights_reported"] > 0, details=details,
            data={"copy": copy, "spread": r["spread_ms"]})

    # ---- compare
    async def _pair(self, scene: str) -> tuple[dict[str, Any], dict[str, Any]]:
        self.step = f"{self._n(scene)}: Z2M scene"
        z = await self.copies.async_measure(scene)
        await asyncio.sleep(COMPARE_GAP)
        self.step = f"{self._n(scene)}: HA, a command per light"
        h = await self.copies.async_measure(scene, copy=True)
        return z, h

    async def _compare(self, scene: str) -> None:
        if not self.copies.learned(scene):
            raise HomeAssistantError(f"{self._n(scene)} isn't learned yet: press Learn first")
        z, h = await self._pair(scene)
        order = ", ".join(f"{e.split('.', 1)[1]} {_ms(v['first_ms'])}" for e, v in h["per_light"].items())
        self.log.add(
            "compare",
            f"{self._n(scene)}: Z2M {_ms(z['spread_ms'])}, HA {_ms(h['spread_ms'])}",
            scene=scene,
            details=[
                f"Z2M: {z['lights_reported']}/{z['lights_total']} lights reported, first after "
                f"{_ms(z['first_ms'])}, all done {_ms(z['done_ms'])}",
                f"HA: {h['lights_reported']}/{h['lights_total']} lights reported, first after "
                f"{_ms(h['first_ms'])}, all done {_ms(h['done_ms'])}",
                f"HA order: {order}",
            ],
            data={"z2m": z["spread_ms"], "ha": h["spread_ms"]},
        )

    # ---- rounds
    async def _rounds(self, scenes: list[str], rounds: int) -> None:
        scenes = [s for s in scenes if self.copies.learned(s)]
        if not scenes:
            raise HomeAssistantError("No scene is learned yet: press Learn first")
        got: dict[str, dict[str, list[float]]] = {s: {"z2m": [], "ha": []} for s in scenes}
        for n in range(1, rounds + 1):
            for scene in scenes:
                self.step = f"Round {n} of {rounds}: {self._n(scene)}"
                z, h = await self._pair(scene)
                for key, res in (("z2m", z), ("ha", h)):
                    if res["spread_ms"] is not None:
                        got[scene][key].append(res["spread_ms"])
                self.log.add("round", f"Round {n} {self._n(scene)}: Z2M {_ms(z['spread_ms'])}, "
                             f"HA {_ms(h['spread_ms'])}", scene=scene,
                             data={"round": n, "z2m": z["spread_ms"], "ha": h["spread_ms"]})
                await asyncio.sleep(1)
        details = []
        rows = []
        for scene, v in got.items():
            row = {"scene": scene, "name": self._n(scene)}
            for key in ("z2m", "ha"):
                vals = v[key]
                row[key] = {"median": median(vals), "max": max(vals)} if vals else None
            rows.append(row)
            details.append(
                f"{row['name']}: Z2M median {_ms(row['z2m'] and row['z2m']['median'])} "
                f"(worst {_ms(row['z2m'] and row['z2m']['max'])}), HA median {_ms(row['ha'] and row['ha']['median'])} "
                f"(worst {_ms(row['ha'] and row['ha']['max'])})"
            )
        all_z = [x for v in got.values() for x in v["z2m"]]
        all_h = [x for v in got.values() for x in v["ha"]]
        title = (f"Summary of {rounds} rounds: Z2M {_ms(mean(all_z) if all_z else None)}, "
                 f"HA {_ms(mean(all_h) if all_h else None)} (average start spread)")
        self.log.add("summary", title, details=details, data={"rows": rows})
