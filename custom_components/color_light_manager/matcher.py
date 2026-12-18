"""Does a light (or any entity) match what a scene asked for? Pure functions, no HA state machine.

Every comparison returns a reason, so the page can show why a room isn't in a scene
("light.riser: brightness 62 % vs 40 %").

Colours are compared in CIE xy (a distance), except when both sides are white (colour temperature),
which compares Kelvin. A light that reports xy for a scene that set a temperature (or the other way
round) is converted, since many bulbs report in a different mode than they were set in.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping

from homeassistant.util import color as cu

STRICT = "strict"
TOLERANT = "tolerant"
STICKY = "sticky"
POLICIES = (TOLERANT, STRICT, STICKY)


@dataclass(frozen=True)
class Tolerances:
    brightness_pct: float = 3.0  # of full brightness
    xy: float = 0.02  # CIE xy distance
    kelvin: float = 150.0
    position: float = 5.0  # covers
    temperature: float = 0.5  # climate target

    def for_light(self, props: Mapping[str, Any] | None) -> "Tolerances":
        """This light's own tolerances (its Fixture Profile's or its own settings) over the group's."""
        if not props or not any(k in props for k in ("tol_brightness", "tol_xy", "tol_kelvin")):
            return self
        return Tolerances(float(props.get("tol_brightness", self.brightness_pct)), float(props.get("tol_xy", self.xy)),
                          float(props.get("tol_kelvin", self.kelvin)), self.position, self.temperature)

    @classmethod
    def for_policy(cls, policy: str, base: "Tolerances") -> "Tolerances":
        if policy == STRICT:
            return cls(0.5, 0.004, 20.0, 1.0, 0.1)
        return base

    @classmethod
    def from_dict(cls, d: Mapping[str, Any] | None) -> "Tolerances":
        d = d or {}
        dflt = cls()
        return cls(
            float(d.get("brightness_pct", dflt.brightness_pct)),
            float(d.get("xy", dflt.xy)),
            float(d.get("kelvin", dflt.kelvin)),
            float(d.get("position", dflt.position)),
            float(d.get("temperature", dflt.temperature)),
        )


@dataclass(frozen=True)
class Drift:
    """How far a light that still matches is from the scene's own value (inside the tolerance).

    ``diff`` is the light minus the scene (brightness in percentage points, white in Kelvin; a colour is a distance, so
    it has no sign); ``tol`` is the tolerance it was judged against; ``now`` / ``want`` are the two values (None for a
    colour)."""

    kind: str  # brightness | kelvin | colour
    diff: float
    tol: float
    now: float | None = None
    want: float | None = None


@dataclass(frozen=True)
class Check:
    ok: bool
    reason: str = ""
    drift: tuple[Drift, ...] = ()


OK = Check(True)


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _xy_of(attrs: Mapping[str, Any]) -> tuple[float, float] | None:
    """The colour as xy, from whatever the attributes carry (xy first, then hs, rgb, rgbw, rgbww)."""
    try:
        if (xy := attrs.get("xy_color")) is not None:
            return float(xy[0]), float(xy[1])
        if (hs := attrs.get("hs_color")) is not None:
            return cu.color_hs_to_xy(float(hs[0]), float(hs[1]))
        if (rgb := attrs.get("rgb_color")) is not None:
            return cu.color_RGB_to_xy(int(rgb[0]), int(rgb[1]), int(rgb[2]))
        if (rgbw := attrs.get("rgbw_color")) is not None:
            return cu.color_RGB_to_xy(*cu.color_rgbw_to_rgb(*(int(v) for v in rgbw)))
        if (rgbww := attrs.get("rgbww_color")) is not None:
            return cu.color_RGB_to_xy(*cu.color_rgbww_to_rgb(*(int(v) for v in rgbww), 2000, 6500))
    except (TypeError, ValueError, IndexError, ZeroDivisionError):
        return None
    return None


def _kelvin_of(attrs: Mapping[str, Any]) -> float | None:
    k = _num(attrs.get("color_temp_kelvin"))
    if k is None and (m := _num(attrs.get("color_temp"))):  # mireds, older scenes
        k = 1_000_000 / m
    return k


def _kelvin_xy(k: float) -> tuple[float, float]:
    return cu.color_RGB_to_xy(*(int(round(v)) for v in cu.color_temperature_to_rgb(k)))


def _is_white(attrs: Mapping[str, Any]) -> bool:
    return str(attrs.get("color_mode")) == "color_temp" or (
        _kelvin_of(attrs) is not None and _xy_of(attrs) is None
    )


def check_light(name: str, target: Mapping[str, Any], state: str, attrs: Mapping[str, Any], tol: Tolerances,
                policy: str = TOLERANT) -> Check:
    want = str(target.get("state", "on"))
    if want != state:
        return Check(False, f"{name}: {state} vs {want}")
    if want != "on" or policy == STICKY:
        return OK
    tol = Tolerances.for_policy(policy, tol)
    drift: list[Drift] = []
    # Brightness
    tb, sb = _num(target.get("brightness")), _num(attrs.get("brightness"))
    if tb is not None and sb is not None:
        if abs(tb - sb) > tol.brightness_pct * 255 / 100:
            return Check(False, f"{name}: brightness {round(sb / 2.55)} % vs {round(tb / 2.55)} %")
        drift.append(Drift("brightness", (sb - tb) / 2.55, tol.brightness_pct, sb / 2.55, tb / 2.55))
    # Colour
    t_white, s_white = _is_white(target), _is_white(attrs)
    tk, sk = _kelvin_of(target), _kelvin_of(attrs)
    if t_white and s_white and tk is not None and sk is not None:
        if abs(tk - sk) > tol.kelvin:
            return Check(False, f"{name}: {round(sk)} K vs {round(tk)} K")
        drift.append(Drift("kelvin", sk - tk, tol.kelvin, sk, tk))
        return Check(True, "", tuple(drift))
    txy = _kelvin_xy(tk) if t_white and tk is not None else _xy_of(target)
    if txy is None:
        return Check(True, "", tuple(drift)) if drift else OK  # the scene set no colour
    sxy = _kelvin_xy(sk) if s_white and sk is not None else _xy_of(attrs)
    if sxy is None:
        return Check(False, f"{name}: no colour reported")
    d = math.dist(txy, sxy)
    if d > tol.xy:
        return Check(False, f"{name}: colour off by {d:.3f} (xy {sxy[0]:.3f},{sxy[1]:.3f} vs {txy[0]:.3f},{txy[1]:.3f})")
    drift.append(Drift("colour", d, tol.xy))
    # Effect
    if (te := target.get("effect")) and str(te).lower() not in ("none", "off") and attrs.get("effect") != te:
        return Check(False, f"{name}: effect {attrs.get('effect')} vs {te}")
    return Check(True, "", tuple(drift)) if drift else OK


def check_entity(entity_id: str, target: Mapping[str, Any] | str, state: str, attrs: Mapping[str, Any],
                 tol: Tolerances, policy: str = TOLERANT) -> Check:
    """Any domain. Lights in detail; covers by position; others by state."""
    if isinstance(target, str):
        target = {"state": target}
    domain = entity_id.split(".", 1)[0]
    if domain == "light":
        return check_light(entity_id, target, state, attrs, tol, policy)
    want = target.get("state")
    if domain == "cover" and (tp := _num(target.get("current_position"))) is not None:
        sp = _num(attrs.get("current_position"))
        if sp is None or abs(tp - sp) > tol.position:
            return Check(False, f"{entity_id}: position {sp} vs {tp}")
        return OK
    if want is not None and str(want) != state:
        return Check(False, f"{entity_id}: {state} vs {want}")
    return OK
