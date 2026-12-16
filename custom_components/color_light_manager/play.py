"""Play a scene and watch the lights: when each one reported, and what it settled at.

Used by Play & record (to copy a scene into scenes.yaml) and by measure (to compare how
in-step the lights start with a Zigbee2MQTT scene against its Home Assistant copy).

Times come from Home Assistant's state events, so they say when HA heard from each light, not
exactly when the bulb changed. For a Zigbee light that's Z2M's report, usually tens of ms after.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Any

from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    EVENT_STATE_CHANGED,
    EVENT_STATE_REPORTED,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util

# The colour attribute that goes with each colour mode (as light/reproduce_state uses them).
COLOR_ATTR = {
    "color_temp": "color_temp_kelvin",
    "hs": "hs_color",
    "xy": "xy_color",
    "rgb": "rgb_color",
    "rgbw": "rgbw_color",
    "rgbww": "rgbww_color",
}


@dataclass
class LightWatch:
    first: datetime | None = None  # first report after the scene was called
    last_change: datetime | None = None  # last real change (state or attributes)
    reports: int = 0
    changes: int = 0


@dataclass
class PlayResult:
    scene: str
    called_at: datetime
    call_ms: float  # how long the scene.turn_on call took to return
    settled_ms: float  # call → no light reported for `settle` seconds
    timed_out: bool
    lights: dict[str, LightWatch] = field(default_factory=dict)
    on_before: list[str] = field(default_factory=list)  # lights HA showed on when the scene was called
    commands: int = 0  # light service calls the scene made (0 for a Zigbee2MQTT scene: one MQTT message)

    @property
    def reported(self) -> list[str]:
        return [e for e, w in self.lights.items() if w.reports]

    @property
    def missing(self) -> list[str]:
        return [e for e, w in self.lights.items() if not w.reports]

    def _ms(self, t: datetime | None) -> float | None:
        return None if t is None else round((t - self.called_at).total_seconds() * 1000, 1)

    def summary(self) -> dict[str, Any]:
        firsts = [self._ms(w.first) for w in self.lights.values() if w.first]
        lasts = [self._ms(w.last_change) for w in self.lights.values() if w.last_change]
        return {
            "scene": self.scene,
            "called_at": self.called_at.isoformat(),
            "call_ms": round(self.call_ms, 1),
            "settled_ms": round(self.settled_ms, 1),
            "timed_out": self.timed_out,
            "lights_total": len(self.lights),
            "lights_reported": len(firsts),
            "first_ms": min(firsts) if firsts else None,
            "last_first_ms": max(firsts) if firsts else None,
            # The number that matters: from the first light to the last one starting.
            "spread_ms": round(max(firsts) - min(firsts), 1) if firsts else None,
            "done_ms": max(lasts) if lasts else None,
            "missing": self.missing,
            "on_before": self.on_before,
            "commands": self.commands,
            "changed": sum(1 for w in self.lights.values() if w.changes),
            "per_light": {
                e: {"first_ms": self._ms(w.first), "last_change_ms": self._ms(w.last_change),
                    "reports": w.reports, "changes": w.changes}
                for e, w in sorted(self.lights.items(), key=lambda kv: (kv[1].first is None, kv[1].first or self.called_at))
            },
        }


def _plain(value: Any) -> Any:
    """State values as plain YAML/JSON types (HA keeps colour modes as enums, colours as tuples)."""
    if isinstance(value, str):
        return str(value)  # StrEnum -> str
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return str(value)


def capture_light(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    """A light's state in scenes.yaml form: state, brightness, colour mode + its colour."""
    state = hass.states.get(entity_id)
    if state is None or state.state not in (STATE_ON, STATE_OFF):
        return None
    out: dict[str, Any] = {"state": str(state.state)}
    if state.state == STATE_OFF:
        return out
    attrs = state.attributes
    if attrs.get("brightness") is not None:
        out["brightness"] = attrs["brightness"]
    mode = attrs.get("color_mode")
    if mode:
        out["color_mode"] = str(mode)
        key = COLOR_ATTR.get(str(mode))
        if key and attrs.get(key) is not None:
            out[key] = attrs[key]
    effect = attrs.get("effect")
    if effect and str(effect).lower() not in ("none", "off"):
        out["effect"] = effect
    return _plain(out)


async def _wait_quiet(hass: HomeAssistant, last: list[float], start: float, settle: float, timeout: float) -> bool:
    """Wait until nothing reported for `settle` s (and `settle` s passed). True = timed out."""
    while True:
        now = time.monotonic()
        if now - start >= timeout:
            return True
        if now - start >= settle and now - last[0] >= settle:
            return False
        await asyncio.sleep(min(0.05, settle / 4) if settle > 0 else 0.01)


async def async_reset_off(hass: HomeAssistant, lights: list[str], wait: float, timeout: float) -> None:
    """Turn the lights off and wait until they've all reported off (or `wait` passed)."""
    on = [e for e in lights if (s := hass.states.get(e)) and s.state == STATE_ON]
    if not on:
        return
    await hass.services.async_call("light", "turn_off", {ATTR_ENTITY_ID: on}, blocking=True)
    # Wait until HA shows every one off (Zigbee2MQTT can take seconds to report it). Playing an HA scene before then
    # does nothing to a light HA still shows as the scene wants it: the scene skips lights that already match.
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if all((s := hass.states.get(e)) is None or s.state != STATE_ON for e in on):
            break
        await asyncio.sleep(0.05)
    # Then wait until they've gone quiet: Zigbee2MQTT can report the off for seconds, and a late report would
    # land in the measurement (or make a light look like part of the scene).
    await async_wait_quiet(hass, lights, quiet=min(wait, 2.0), timeout=timeout)


async def async_wait_quiet(hass: HomeAssistant, lights: list[str], *, quiet: float, timeout: float) -> None:
    """Return once none of the lights has reported for `quiet` seconds (or after `timeout`)."""
    last = [time.monotonic()]
    ids = set(lights)

    @callback
    def _on(event: Event) -> None:
        last[0] = time.monotonic()

    @callback
    def _filter(data: Any) -> bool:
        return data.get("entity_id") in ids

    # Real changes only: an unchanged state sent again (state_reported) doesn't mean the lights are still settling.
    unsubs = [hass.bus.async_listen(EVENT_STATE_CHANGED, _on, event_filter=_filter)]
    try:
        start = time.monotonic()
        while time.monotonic() - start < timeout and time.monotonic() - last[0] < quiet:
            await asyncio.sleep(0.05)
    finally:
        for u in unsubs:
            u()


async def async_play_and_watch(
    hass: HomeAssistant,
    scene: str,
    lights: list[str],
    *,
    settle: float,
    timeout: float,
    transition: float | None = None,
    apply: Callable[[], Awaitable[Any]] | None = None,
) -> PlayResult:
    """Call scene.turn_on (or `apply`) and watch the lights until they go quiet."""
    watch = {e: LightWatch() for e in lights}
    last = [time.monotonic()]

    @callback
    def _filter(event_data: Any) -> bool:
        return event_data.get("entity_id") in watch

    @callback
    def _on_event(event: Event) -> None:
        w = watch[event.data["entity_id"]]
        w.reports += 1
        if w.first is None:
            w.first = event.time_fired
        if event.event_type == EVENT_STATE_CHANGED:
            w.changes += 1
            w.last_change = event.time_fired
            # Only a real change counts toward "settled": many Zigbee2MQTT lights re-send an unchanged state every
            # second or so (state_reported), which would keep the wait going until its time limit.
            last[0] = time.monotonic()

    commands = [0]

    @callback
    def _on_call(event: Event) -> None:
        if event.data.get("domain") == "light":
            ids = (event.data.get("service_data") or {}).get(ATTR_ENTITY_ID) or []
            ids = [ids] if isinstance(ids, str) else ids
            commands[0] += sum(1 for e in ids if e in watch)

    on_before = [e for e in lights if (st := hass.states.get(e)) is not None and st.state == STATE_ON]
    unsubs = [
        hass.bus.async_listen(EVENT_CALL_SERVICE, _on_call),
        hass.bus.async_listen(EVENT_STATE_CHANGED, _on_event, event_filter=_filter),
        hass.bus.async_listen(EVENT_STATE_REPORTED, _on_event, event_filter=_filter),
    ]
    try:
        data: dict[str, Any] = {ATTR_ENTITY_ID: scene}
        if transition is not None:
            data["transition"] = transition
        called_at = dt_util.utcnow()
        start = time.monotonic()
        last[0] = start
        if apply is not None:
            await apply()
        else:
            await hass.services.async_call("scene", "turn_on", data, blocking=True)
        call_ms = (time.monotonic() - start) * 1000
        timed_out = await _wait_quiet(hass, last, start, settle, timeout)
        settled_ms = (time.monotonic() - start) * 1000
    finally:
        for unsub in unsubs:
            unsub()
    return PlayResult(scene, called_at, call_ms, settled_ms, timed_out, watch, on_before, commands[0])
