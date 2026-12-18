"""Color Light & Scene Manager's Activity log: what the integration did, what it saw, what failed.

Five categories, each switched on or off for this log and for Home Assistant's log separately (page → Activity):

- **Errors**: something didn't work (a command, a save, Zigbee2MQTT not reachable).
- **Actions**: what the integration did: a scene started, Off, colours sent through color_light_manager.turn_on, a
  scene stored in Zigbee2MQTT or written to scenes.yaml, a scene learned, a card design saved or moved.
- **Info**: what it saw: a Scene Group's scene changed (from, to, who), why a group left its scene.
- **Drift**: a light that still matches its scene but sits off the scene's value (inside the tolerance): which light,
  by how much, what share of its tolerance, its model and Fixture Profile, to find the lights and controllers that
  drift. Off by default.
- **Trace**: the detail, to follow a problem: every evaluation with its reasons, each command sent, Zigbee2MQTT
  messages. Off by default: it's a lot.

Defaults: Errors, Actions and Info in this log; only Errors in Home Assistant's log. The last 500 entries are kept in
`.storage/color_light_manager.activity` (saved 10 s after the last change). The same entry within a minute adds to
the count of the last one instead of a new line.
"""

from __future__ import annotations

from collections import deque
import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, STORAGE_VERSION

_LOGGER = logging.getLogger(__package__)
CATS = ("error", "action", "info", "drift", "trace")
DEFAULTS = {"log": {"error": True, "action": True, "info": True, "drift": False, "trace": False},
            "ha": {"error": True, "action": False, "info": False, "drift": False, "trace": False}}
KEEP = 500
SAME_S = 60
SAVE_DELAY_S = 10
DATA = f"{DOMAIN}_activity"
SIGNAL = f"{DOMAIN}_activity"


class _Log:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.entries: deque[dict[str, Any]] = deque(maxlen=KEEP)
        self.targets = {t: dict(v) for t, v in DEFAULTS.items()}
        self.store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.activity")
        self.n = 0


def _log(hass: HomeAssistant) -> _Log:
    if (lg := hass.data.get(DATA)) is None:
        lg = hass.data[DATA] = _Log(hass)
    return lg


async def async_load(hass: HomeAssistant) -> None:
    lg = _log(hass)
    data = await lg.store.async_load() or {}
    for t in DEFAULTS:
        for c, v in ((data.get("targets") or {}).get(t) or {}).items():
            if c in CATS:
                lg.targets[t][c] = bool(v)
    lg.entries.extend(e for e in data.get("entries") or [] if isinstance(e, dict))
    lg.n = max([int(e.get("n", 0)) for e in lg.entries] or [0])


@callback
def _save_later(hass: HomeAssistant) -> None:
    lg = _log(hass)
    lg.store.async_delay_save(lambda: {"targets": lg.targets, "entries": list(lg.entries)}, SAVE_DELAY_S)


async def async_flush(hass: HomeAssistant) -> None:
    lg = _log(hass)
    await lg.store.async_save({"targets": lg.targets, "entries": list(lg.entries)})


def targets(hass: HomeAssistant) -> dict[str, dict[str, bool]]:
    return {t: dict(v) for t, v in _log(hass).targets.items()}


@callback
def set_targets(hass: HomeAssistant, changes: dict[str, dict[str, bool]]) -> dict[str, dict[str, bool]]:
    lg = _log(hass)
    for t, cats in (changes or {}).items():
        if t in lg.targets:
            for c, v in (cats or {}).items():
                if c in CATS:
                    lg.targets[t][c] = bool(v)
    _save_later(hass)
    return targets(hass)


def entries(hass: HomeAssistant) -> list[dict[str, Any]]:
    return list(reversed(_log(hass).entries))  # newest first


@callback
def clear(hass: HomeAssistant) -> None:
    _log(hass).entries.clear()
    _save_later(hass)
    async_dispatcher_send(hass, SIGNAL)


@callback
def add(hass: HomeAssistant, cat: str, what: str, detail: str = "", *, subject: str = "", extra: dict | None = None) -> None:
    """One entry. `what` is the line ("Theater: Dinner started"), `detail` the rest, `subject` what it's about (a
    Scene Group, a scene, a light) so the page can filter by it."""
    if cat not in CATS:
        cat = "info"
    lg = _log(hass)
    text = f"{what}{f': {detail}' if detail else ''}"
    if lg.targets["ha"].get(cat):
        (_LOGGER.warning if cat == "error" else _LOGGER.info)("%s", text)
    else:
        _LOGGER.debug("%s", text)
    if not lg.targets["log"].get(cat):
        return
    now = time.time()
    last = lg.entries[-1] if lg.entries else None
    if last and last["cat"] == cat and last["what"] == what and last.get("detail") == detail and now - last.get("t", 0) < SAME_S:
        last["count"] = last.get("count", 1) + 1
        last["t"] = now
        last["at"] = dt_util.utcnow().isoformat()
    else:
        lg.n += 1
        lg.entries.append({"n": lg.n, "t": now, "at": dt_util.utcnow().isoformat(), "cat": cat, "what": what,
                           **({"detail": detail} if detail else {}), **({"subject": subject} if subject else {}),
                           **({"extra": extra} if extra else {})})
    _save_later(hass)
    async_dispatcher_send(hass, SIGNAL)


def wants(hass: HomeAssistant, cat: str) -> bool:
    """Is this category switched on for either log? (so a costly entry isn't worked out for nothing)"""
    t = _log(hass).targets
    return bool(t["log"].get(cat) or t["ha"].get(cat))


def drift(hass: HomeAssistant, what: str, detail: str = "", **kw: Any) -> None:
    add(hass, "drift", what, detail, **kw)


def error(hass: HomeAssistant, what: str, detail: str = "", **kw: Any) -> None:
    add(hass, "error", what, detail, **kw)


def action(hass: HomeAssistant, what: str, detail: str = "", **kw: Any) -> None:
    add(hass, "action", what, detail, **kw)


def info(hass: HomeAssistant, what: str, detail: str = "", **kw: Any) -> None:
    add(hass, "info", what, detail, **kw)


def trace(hass: HomeAssistant, what: str, detail: str = "", **kw: Any) -> None:
    """Only built when Trace is on somewhere (callers may check tracing() first for costly detail)."""
    add(hass, "trace", what, detail, **kw)


def tracing(hass: HomeAssistant) -> bool:
    lg = _log(hass)
    return lg.targets["log"].get("trace", False) or lg.targets["ha"].get("trace", False)
