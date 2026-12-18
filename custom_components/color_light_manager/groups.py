"""Scene Groups: a set of lights and the scenes that belong to them, and which scene the group is in.

A Scene Group's state is worked out from what its lights are doing, so a scene started by an automation, voice, a
wall button or the card all count, and a light changed by hand takes the group out of its scene once it's past
the tolerances.

States: off (every light off), scene (the lights match one of the group's scenes), none (they match nothing),
and applying (a scene was just started: it's kept while the lights fade, then checked).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import time
from typing import Any
import uuid

from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .cards import expand_lights
from .const import DOMAIN, STORAGE_VERSION
from .matcher import POLICIES, TOLERANT, Tolerances, check_entity
from .sources import SceneSource

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY_GROUPS = f"{DOMAIN}.scene_groups"
SIGNAL_GROUPS = f"{DOMAIN}_groups"  # a group was added / removed / changed
EVENT_SCENE_CHANGED = f"{DOMAIN}_scene_changed"

OFF = "off"
NONE = "none"
SCENE = "scene"
APPLYING = "applying"
OPTION_NONE = "None"
OPTION_OFF = "Off"

OFF_SHARED = ("if_unused", "always", "never")
DEFAULT_GRACE = 2.0  # a just-started scene is kept until its lights have been quiet this long
MAX_APPLYING = 30.0  # … but never longer than this (plus the transition)
EVAL_DELAY = 0.3  # bursts of state changes are evaluated once
UNAVAILABLE = (STATE_UNAVAILABLE, STATE_UNKNOWN)


def signal_group(group_id: str) -> str:
    return f"{DOMAIN}_group_{group_id}"


def normalize_group(raw: dict[str, Any], existing_ids: set[str] | None = None) -> dict[str, Any]:
    """A Scene Group as stored. Raises ServiceValidationError for a bad one."""
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ServiceValidationError("A Scene Group needs a name")
    rid = str(raw.get("id") or "").strip() or slugify(name) or uuid.uuid4().hex[:8]
    if existing_ids is not None and not raw.get("id"):
        base, n = rid, 2
        while rid in existing_ids:
            rid = f"{base}_{n}"
            n += 1
    members = [str(e) for e in (raw.get("members") or []) if isinstance(e, str) and "." in e]
    scenes = []
    seen: set[str] = set()
    for s in raw.get("scenes") or []:
        if isinstance(s, str):
            s = {"scene": s}
        sid = str(s.get("scene") or "")
        if not sid.startswith("scene.") or sid in seen:
            continue
        seen.add(sid)
        scenes.append({"scene": sid, "name": str(s.get("name") or "").strip()})
    policy = raw.get("policy") or TOLERANT
    if policy not in POLICIES:
        raise ServiceValidationError(f"policy must be one of {', '.join(POLICIES)}")
    off_shared = raw.get("off_shared") or "if_unused"
    if off_shared not in OFF_SHARED:
        raise ServiceValidationError(f"off_shared must be one of {', '.join(OFF_SHARED)}")
    off_scene = raw.get("off_scene") or None
    if off_scene is not None and not str(off_scene).startswith("scene."):
        raise ServiceValidationError("off_scene must be a scene")
    tol = Tolerances.from_dict(raw.get("tolerances"))
    priority = raw.get("priority")
    return {
        "id": rid,
        "name": name,
        "area_id": raw.get("area_id") or None,
        "members": members,
        "scenes": scenes,
        "off_scene": off_scene,
        "off_shared": off_shared,
        "policy": policy,
        "tolerances": {"brightness_pct": tol.brightness_pct, "xy": tol.xy, "kelvin": tol.kelvin},
        "grace": float(raw.get("grace", DEFAULT_GRACE)),
        "transition": None if raw.get("transition") in (None, "") else float(raw["transition"]),
        "priority": None if priority in (None, "") else int(priority),
        **({"imported_from": str(raw["imported_from"])} if raw.get("imported_from") else {}),
    }


@dataclass
class SceneResult:
    scene: str
    readable: bool
    ok: bool
    reasons: list[str] = field(default_factory=list)
    targets: int = 0
    drift: list[tuple[str, Any]] = field(default_factory=list)  # (light, matcher.Drift) while it still matches


# The smallest drift worth a number: a bulb reports brightness in 1/254 steps, so 1 point is the finest it can show
DRIFT_STEP = {"brightness": 1.0, "kelvin": 10.0, "colour": 0.004}
DRIFT_UNIT = {"brightness": "%", "kelvin": " K", "colour": ""}


def drift_text(kind: str, diff: float) -> str:
    """+2 %, -80 K, 0.012 (a colour distance has no direction)."""
    return f"{diff:.3f}" if kind == "colour" else f"{diff:+.0f}{DRIFT_UNIT[kind]}"


class SceneGroup:
    """One Scene Group's live state."""

    def __init__(self, manager: SceneGroupManager, group: dict[str, Any]) -> None:
        self.manager = manager
        self.hass = manager.hass
        self.group = group
        self.status = NONE
        self.scene: str | None = None
        self.source: str | None = None  # card, automation, external, startup
        self.since = dt_util.utcnow()
        self.diverged_from: str | None = None
        self.results: dict[str, SceneResult] = {}
        self.lights: list[str] = []
        self.lights_on = 0
        self.last_activated: dict[str, float] = {}
        self._applying_until = 0.0
        self._applying_started = 0.0
        self._transition = 0.0
        self._snapshot: dict[str, tuple[str, dict]] | None = None  # for opaque scenes
        self._unsubs: list[CALLBACK_TYPE] = []
        self._eval_unsub: CALLBACK_TYPE | None = None
        self._grace_unsub: CALLBACK_TYPE | None = None
        self._drift_seen: dict[tuple[str, str], int] = {}

    # ---- names / options
    @property
    def id(self) -> str:
        return self.group["id"]

    def scene_name(self, scene: str) -> str:
        for s in self.group["scenes"]:
            if s["scene"] == scene and s["name"]:
                return s["name"]
        from .recorder import copy_name  # noqa: PLC0415

        # A Zigbee2MQTT scene's own name is "<Z2M group> <scene>": shown without the group part.
        return copy_name(self.hass, scene).removesuffix(" (HA)") if self.hass.states.get(scene) else scene

    def options(self) -> list[str]:
        names: list[str] = []
        for s in self.group["scenes"]:
            n = self.scene_name(s["scene"])
            base, i = n, 2
            while n in names or n in (OPTION_NONE, OPTION_OFF):
                n = f"{base} ({i})"
                i += 1
            names.append(n)
        return [*names, OPTION_NONE, OPTION_OFF]

    def scene_for_option(self, option: str) -> str | None:
        for s, n in zip(self.group["scenes"], self.options()):
            if n == option:
                return s["scene"]
        return None

    def current_option(self) -> str:
        if self.status == OFF:
            return OPTION_OFF
        if self.status in (SCENE, APPLYING) and self.scene:
            for s, n in zip(self.group["scenes"], self.options()):
                if s["scene"] == self.scene:
                    return n
        return OPTION_NONE

    # ---- lifecycle
    @callback
    def start(self) -> None:
        self._rewatch()
        self.source = "startup"
        self.evaluate()

    @callback
    def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs = []
        for attr in ("_eval_unsub", "_grace_unsub"):
            if (u := getattr(self, attr)) is not None:
                u()
                setattr(self, attr, None)

    @callback
    def _rewatch(self) -> None:
        for u in self._unsubs:
            u()
        self.lights = expand_lights(self.hass, self.group["members"], [])
        others = [m for m in self.group["members"] if not m.startswith("light.")]
        groups = [m for m in self.group["members"] if m.startswith("light.") and m not in self.lights]
        scenes = [s["scene"] for s in self.group["scenes"]]
        watched = sorted({*self.lights, *others, *groups})
        self._unsubs = [
            async_track_state_change_event(self.hass, watched, self._member_changed),
            async_track_state_change_event(self.hass, scenes, self._scene_activated),
        ]

    # ---- events
    @callback
    def _member_changed(self, event: Event) -> None:
        if event.data["entity_id"] not in self.lights and self.hass.states.get(event.data["entity_id"]):
            # A group's members may have changed: watch the new ones.
            new = expand_lights(self.hass, self.group["members"], [])
            if new != self.lights:
                self._rewatch()
        if self.status == APPLYING and self._grace_unsub is not None:
            self._arm_grace()  # still settling: Zigbee2MQTT reports a scene's lights over several seconds
        self._schedule_eval()

    @callback
    def _scene_activated(self, event: Event) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is None or old is None or new.state in UNAVAILABLE or new.state == old.state:
            return  # appeared / went away / same activation
        scene = event.data["entity_id"]
        if self.status == APPLYING and self.scene == scene and time.monotonic() < self._applying_until:
            return  # our own apply
        ctx = new.context
        source = "card" if ctx and ctx.user_id else "automation"
        self._start_applying(scene, source, self.group.get("transition"))

    @callback
    def _schedule_eval(self) -> None:
        if self._eval_unsub is not None:
            return

        @callback
        def _run(_now) -> None:
            self._eval_unsub = None
            self.evaluate()

        self._eval_unsub = async_call_later(self.hass, EVAL_DELAY, _run)

    @callback
    def _start_applying(self, scene: str, source: str, transition: float | None) -> None:
        self.last_activated[scene] = time.monotonic()
        prev = self.current_option()
        self.status = APPLYING
        self.scene = scene
        self.source = source
        self.since = dt_util.utcnow()
        self.diverged_from = None
        self._snapshot = None
        self._transition = float(transition or 0)
        self._applying_started = time.monotonic()
        self._applying_until = self._applying_started + MAX_APPLYING + self._transition
        self._arm_grace()
        self._changed(prev)

    @callback
    def _arm_grace(self) -> None:
        """(Re)start the quiet timer: the scene is checked once its lights stop reporting (or at the limit)."""
        if self._grace_unsub is not None:
            self._grace_unsub()
        quiet = float(self.group.get("grace") or DEFAULT_GRACE)
        now = time.monotonic()
        wait = max(quiet, self._applying_started + self._transition - now + quiet)
        wait = min(wait, max(0.0, self._applying_until - now))

        @callback
        def _done(_now) -> None:
            self._grace_unsub = None
            self._applying_until = 0.0
            self.evaluate(after_apply=True)

        self._grace_unsub = async_call_later(self.hass, wait, _done)

    # ---- evaluation
    def _tol(self) -> Tolerances:
        return Tolerances.from_dict(self.group.get("tolerances"))

    def check_scene(self, scene: str) -> SceneResult:
        targets = self.manager.source.targets(scene)
        if targets is None:
            return SceneResult(scene, False, False, ["can't be read: matched by \"last started\" only"])
        tol, policy = self._tol(), self.group.get("policy", TOLERANT)
        reasons, n, drift = [], 0, []
        # A scene's intended values reach a light through its Fixture Profile (adjust): compare against what the
        # light was sent. Learned values are what the lights reported, so they're compared as they are.
        observed = bool(getattr(self.manager.source, "observed", lambda _s: False)(scene))
        props = self.manager.methods_fn() if self.manager.methods_fn else {}
        methods = {} if observed else props
        if methods:
            from .fixtures import adjust  # noqa: PLC0415

            targets = {e: (adjust(w, methods[e]) if isinstance(w, dict) and e in methods else w) for e, w in targets.items()}
        for eid, want in targets.items():
            st = self.hass.states.get(eid)
            if st is None or st.state in UNAVAILABLE:
                continue  # unavailable members are ignored
            n += 1
            # A fixture's own tolerances (its profile's, or its own) over the group's
            chk = check_entity(eid, want, st.state, st.attributes, tol.for_light(props.get(eid)), policy)
            if not chk.ok:
                reasons.append(chk.reason)
            else:
                drift.extend((eid, d) for d in chk.drift)
        return SceneResult(scene, True, n > 0 and not reasons, reasons, n, drift)

    def _snapshot_now(self) -> dict[str, tuple[str, dict]]:
        out = {}
        for eid in self.lights:
            if (st := self.hass.states.get(eid)) is not None:
                out[eid] = (st.state, dict(st.attributes))
        return out

    def _snapshot_holds(self) -> list[str]:
        """Reasons the lights moved away from the snapshot (opaque scenes); [] = still there."""
        if self._snapshot is None:
            return ["no snapshot"]
        tol, policy, reasons = self._tol(), self.group.get("policy", TOLERANT), []
        for eid, (state, attrs) in self._snapshot.items():
            st = self.hass.states.get(eid)
            if st is None or st.state in UNAVAILABLE:
                continue
            want = {"state": state, **{k: attrs[k] for k in ("brightness", "color_mode", "xy_color",
                                                             "color_temp_kelvin", "hs_color") if k in attrs}}
            chk = check_entity(eid, want, st.state, st.attributes, tol, policy)
            if not chk.ok:
                reasons.append(chk.reason)
        return reasons

    @callback
    def evaluate(self, after_apply: bool = False) -> None:
        self._evaluate(after_apply)
        from . import activity  # noqa: PLC0415

        if activity.tracing(self.hass):
            parts = [f"{self.scene_name(s)} {'✓' if r.ok else '✗ ' + '; '.join(r.reasons[:2]) if r.readable else '(last started)'}"
                     for s, r in self.results.items()]
            activity.trace(self.hass, f"{self.group['name']}: checked → {self.current_option()}",
                           f"{self.lights_on}/{len(self.lights)} on; " + " | ".join(parts), subject=self.id)

    @callback
    def _evaluate(self, after_apply: bool = False) -> None:
        prev = self.current_option()
        avail = [e for e in self.lights if (s := self.hass.states.get(e)) and s.state not in UNAVAILABLE]
        self.lights_on = sum(1 for e in avail if self.hass.states.get(e).state == STATE_ON)
        self.results = {s["scene"]: self.check_scene(s["scene"]) for s in self.group["scenes"]}
        if self.status == APPLYING and time.monotonic() < self._applying_until:
            self._changed(prev)
            return
        if avail and self.lights_on == 0:
            self._set(OFF, None, prev)
            return
        cur = self.scene if self.status in (SCENE, APPLYING) else None
        matches = [r.scene for r in self.results.values() if r.ok]
        if cur and cur in matches:
            self._set(SCENE, cur, prev)
            return
        if cur and not self.results.get(cur, SceneResult(cur, True, False)).readable:
            if after_apply or self._snapshot is None:
                self._snapshot = self._snapshot_now()
            moved = self._snapshot_holds()
            if not moved:
                self._set(SCENE, cur, prev)
                return
            self.results[cur].reasons = moved
        if matches:
            best = max(matches, key=lambda s: (self.last_activated.get(s, 0), self.results[s].targets))
            if best != cur and self.status != APPLYING:
                self.source = "external" if not self.last_activated.get(best) else self.source
            self._set(SCENE, best, prev)
            return
        if cur:
            self.diverged_from = cur
        self._set(NONE, None, prev)

    @callback
    def _set(self, status: str, scene: str | None, prev: str) -> None:
        if status != self.status or scene != self.scene:
            self.since = dt_util.utcnow()
        if status != SCENE:
            self._snapshot = None
        self.status, self.scene = status, scene
        if status == SCENE:
            self.diverged_from = None
        self._changed(prev)

    def drift_report(self, display: bool = True) -> list[dict[str, Any]]:
        """While in a scene it still matches: each light's distance from the scene's own value, most of its tolerance
        used first. ``display`` keeps only what is worth showing (half the tolerance, and at least one step); the log
        keeps everything past one step. Nothing for a scene that can't be read or under the strict policy."""
        if self.status != SCENE or not self.scene or self.group.get("policy", TOLERANT) != TOLERANT:
            return []
        res = self.results.get(self.scene)
        if res is None or not res.readable:
            return []
        out = []
        for eid, d in res.drift:
            floor = DRIFT_STEP[d.kind]
            if abs(d.diff) < max(floor, d.tol / 2 if display else 0):
                continue
            st = self.hass.states.get(eid)
            out.append({"light": eid, "name": (st.name if st else eid), "kind": d.kind, "diff": round(d.diff, 3),
                        "text": drift_text(d.kind, d.diff), "tol": d.tol, "now": d.now, "want": d.want,
                        "use": round(abs(d.diff) / d.tol, 2) if d.tol else 0})
        return sorted(out, key=lambda x: -x["use"])

    @callback
    def _note_drift(self) -> None:
        """Log drift (Activity → Drift, off until switched on): when a light's drift first shows and when it changes by
        a step, not on every check."""
        if self.status != SCENE:
            self._drift_seen.clear()
            return
        from . import activity  # noqa: PLC0415

        if not activity.wants(self.hass, "drift"):
            self._drift_seen.clear()
            return
        now = {}
        for d in self.drift_report(display=False):
            key = (d["light"], d["kind"])
            q = round(d["diff"] / DRIFT_STEP[d["kind"]])
            now[key] = q
            if self._drift_seen.get(key) == q:
                continue
            note = self.manager.light_note_fn(d["light"]) if self.manager.light_note_fn else ""
            unit = DRIFT_UNIT[d["kind"]]
            vals = f"{d['now']:.0f}{unit} vs {d['want']:.0f}{unit} in the scene" if d["now"] is not None else "colour distance (xy)"
            activity.drift(self.hass, f"{self.group['name']}: {d['name']} {d['kind']} {d['text']}",
                           f"{self.scene_name(self.scene)}: {vals} · tolerance {d['tol']:g}{unit} ({round(d['use'] * 100)} % used)"
                           + (f" · {note}" if note else ""),
                           subject=self.id, extra={"group": self.group["name"], "scene": self.scene, **d, "note": note})
        self._drift_seen = now

    @callback
    def _changed(self, prev: str) -> None:
        self._note_drift()
        now = self.current_option()
        if now != prev:
            self.hass.bus.async_fire(
                EVENT_SCENE_CHANGED, {"group": self.id, "from": prev, "to": now, "source": self.source}
            )
            from . import activity  # noqa: PLC0415

            why = ""
            if now == OPTION_NONE and self.diverged_from:
                why = ((self.results.get(self.diverged_from) or SceneResult("", True, False)).reasons or ["a light changed"])[0]
            activity.info(self.hass, f"{self.group['name']}: {prev} → {now}",
                          "; ".join(x for x in (f"by {self.source}" if self.source else "", why) if x), subject=self.id)
        async_dispatcher_send(self.hass, signal_group(self.id))

    # ---- actions
    async def async_apply(self, scene: str, source: str = "card", transition: float | None = None) -> None:
        if scene not in [s["scene"] for s in self.group["scenes"]]:
            raise ServiceValidationError(f"{scene} isn't one of {self.group['name']}'s scenes")
        from . import activity  # noqa: PLC0415

        t = transition if transition is not None else self.group.get("transition")
        self._start_applying(scene, source, t)
        try:
            await self.manager.source.async_apply(scene, t)
        except Exception as err:
            activity.error(self.hass, f"{self.group['name']}: {self.scene_name(scene)} didn't start", str(err), subject=self.id)
            raise
        activity.action(self.hass, f"{self.group['name']}: {self.scene_name(scene)} started",
                        "; ".join(x for x in (f"by {source}", f"transition {t} s" if t else "", scene) if x), subject=self.id)

    def off_lights(self) -> list[str]:
        """The group's lights that Off turns off (on now, and not in use by another group unless allowed)."""
        mode = self.group.get("off_shared", "if_unused")
        out = []
        for eid in self.lights:
            st = self.hass.states.get(eid)
            if st is None or st.state != STATE_ON:
                continue
            others = [r for r in self.manager.groups.values() if r is not self and eid in r.lights]
            if others and mode == "never":
                continue
            if others and mode == "if_unused" and any(r.status in (SCENE, APPLYING) for r in others):
                continue
            out.append(eid)
        return out

    async def async_off(self, transition: float | None = None) -> None:
        from . import activity  # noqa: PLC0415

        if self.group.get("off_scene"):
            await self.manager.source.async_apply(self.group["off_scene"], transition)
            activity.action(self.hass, f"{self.group['name']}: Off", f"its Off scene {self.group['off_scene']}", subject=self.id)
            return
        ids = self.off_lights()
        if not ids:
            activity.info(self.hass, f"{self.group['name']}: Off", "nothing was on", subject=self.id)
            return
        z2m = self.manager.z2m
        used, left = z2m.cover(ids) if z2m and z2m.available else ([], list(ids))
        try:
            await self.manager.async_lights_off(ids, transition)
        except Exception as err:
            activity.error(self.hass, f"{self.group['name']}: Off didn't work", str(err), subject=self.id)
            raise
        activity.action(self.hass, f"{self.group['name']}: Off", "; ".join(x for x in (
            f"Zigbee2MQTT group {', '.join(g.name for g in used)}" if used else "",
            f"{len(left)} light{'' if len(left) == 1 else 's'} by light.turn_off" if left else "") if x), subject=self.id)

    async def async_turn_on(self, data: dict[str, Any], lights: list[str] | None = None) -> None:
        ids = expand_lights(self.hass, lights, []) if lights else list(self.lights)
        if lights and (stray := [e for e in ids if e not in self.lights]):
            raise ServiceValidationError(f"Not in {self.group['name']}: {', '.join(stray)}")
        if not ids:
            return
        await self.manager.async_lights_on(ids, data)

    def info(self) -> dict[str, Any]:
        z2m = self.manager.z2m
        used, left = z2m.cover(self.lights) if z2m and z2m.available else ([], list(self.lights))
        return {
            "off_parts": {"z2m": [g.name for g in used], "lights": left},
            "status": self.status,
            "option": self.current_option(),
            "scene": self.scene,
            "source": self.source,
            "since": self.since.isoformat(),
            "diverged_from": self.diverged_from,
            "drift": self.drift_report(),
            "lights": self.lights,
            "lights_on": self.lights_on,
            "results": {
                s: {"readable": r.readable, "ok": r.ok, "reasons": r.reasons, "targets": r.targets}
                for s, r in self.results.items()
            },
        }


class SceneGroupManager:
    def __init__(self, hass: HomeAssistant, source: SceneSource) -> None:
        self.hass = hass
        self.source = source
        self.groups: dict[str, SceneGroup] = {}
        self.z2m = None  # Z2M, when Zigbee2MQTT is reachable over MQTT
        self.methods_fn = None  # -> {light: Send Method}
        self.light_note_fn = None  # light -> "Manufacturer Model · Fixture Profile" (for the drift log)
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_GROUPS)
        self._unsubs: list[Callable[[], None]] = []

    async def async_lights_off(self, ids: list[str], transition: float | None = None) -> None:
        """Turn lights off with as few commands as possible: one per Zigbee2MQTT group they fill, so those go dark
        together, and HA's light.turn_off for the rest. All sent at the same moment."""
        import asyncio  # noqa: PLC0415

        used, left = self.z2m.cover(ids) if self.z2m and self.z2m.available else ([], list(ids))
        jobs = [self.z2m.async_off(g.name, transition) for g in used]
        if left:
            data: dict[str, Any] = {ATTR_ENTITY_ID: left}
            if transition is not None:
                data["transition"] = transition
            jobs.append(self.hass.services.async_call("light", "turn_off", data, blocking=True))
        await asyncio.gather(*jobs)

    async def async_lights_on(self, ids: list[str], data: dict[str, Any]) -> None:
        """light.turn_on with each light's Send Method: a white goes in the format its controller wants, and an
        effect in its own command where it must. Lights that need the same data share one call."""
        import asyncio  # noqa: PLC0415

        from .apply import white_data  # noqa: PLC0415
        from .fixtures import adjust, adjust_after_white  # noqa: PLC0415

        methods = self.methods_fn() if self.methods_fn else {}
        batches: dict[str, tuple[dict[str, Any], list[str], Any]] = {}
        for eid in ids:
            m = methods.get(eid) or {}
            d = adjust(data, m)   # its Fixture Profile: white range and offset, brightness floor, gains, transition
            k = d.get("color_temp_kelvin")
            if k is not None and m.get("white", "kelvin") != "kelvin":
                d.pop("color_temp_kelvin")
                d.update(adjust_after_white(white_data(k, m["white"]), m, True))
            effect = d.pop("effect", None) if m.get("effect_separate") and len(d) > 1 else None
            key = repr(sorted(d.items())) + repr(effect)
            batches.setdefault(key, (d, [], effect))[1].append(eid)

        async def _send(d, group, effect) -> None:
            await self.hass.services.async_call("light", "turn_on", {**d, ATTR_ENTITY_ID: group}, blocking=True)
            if effect:
                await self.hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: group, "effect": effect},
                                                    blocking=True)

        from . import activity  # noqa: PLC0415

        if activity.tracing(self.hass):
            for d, g, e in batches.values():
                activity.trace(self.hass, f"light.turn_on: {len(g)} light{'' if len(g) == 1 else 's'}",
                               f"{', '.join(g)} ← {d}{f' then effect {e}' if e else ''}")
        await asyncio.gather(*(_send(d, g, e) for d, g, e in batches.values()))

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        await self.source.async_refresh()
        for raw in data.get("groups") or []:
            try:
                group = normalize_group(raw)
            except ServiceValidationError as err:
                _LOGGER.warning("Scene Group %s skipped: %s", raw.get("id"), err)
                continue
            self.groups[group["id"]] = SceneGroup(self, group)

    @callback
    def start(self) -> None:
        for r in self.groups.values():
            r.start()

    @callback
    def stop(self) -> None:
        for r in self.groups.values():
            r.stop()

    async def async_scenes_reloaded(self) -> None:
        await self.source.async_refresh()
        for r in self.groups.values():
            r.evaluate()

    async def _async_save(self) -> None:
        await self._store.async_save({"groups": [r.group for r in self.groups.values()]})

    def get(self, group_id: str) -> SceneGroup:
        if group_id not in self.groups:
            raise ServiceValidationError(f"No Scene Group {group_id}")
        return self.groups[group_id]

    async def async_save_group(self, raw: dict[str, Any]) -> SceneGroup:
        group = normalize_group(raw, set(self.groups))
        old = self.groups.get(group["id"])
        if old is not None:
            old.stop()
        rt = SceneGroup(self, group)
        if old is not None:
            rt.last_activated = old.last_activated
            rt.status, rt.scene, rt.source = old.status, old.scene, old.source
        self.groups[group["id"]] = rt
        await self._async_save()
        rt.start()
        async_dispatcher_send(self.hass, SIGNAL_GROUPS)
        return rt

    async def async_delete_group(self, group_id: str) -> None:
        rt = self.get(group_id)
        rt.stop()
        del self.groups[group_id]
        await self._async_save()
        async_dispatcher_send(self.hass, SIGNAL_GROUPS)

    def group_for(self, value: str) -> SceneGroup:
        """By id, name, or its select entity."""
        if value in self.groups:
            return self.groups[value]
        for r in self.groups.values():
            if r.group["name"].lower() == value.lower():
                return r
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

        ent = er.async_get(self.hass).async_get(value)
        if ent and ent.platform == DOMAIN and ent.unique_id.startswith("group_"):
            return self.get(ent.unique_id.removeprefix("group_").removesuffix("_scene"))
        raise ServiceValidationError(f"No Scene Group {value}")

    def resolve_scene(self, rt: SceneGroup, value: str) -> str:
        if value.startswith("scene."):
            return value
        scene = rt.scene_for_option(value)
        if scene is None:
            raise ServiceValidationError(f"{rt.group['name']} has no scene {value}")
        return scene

