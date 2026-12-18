"""Fixture Profiles: how a kind of light controller wants to be driven, set once and used for every light of that kind.

A profile is a named set of properties:

- ``white``: how a white is sent (kelvin, xy, hs, rgb, rgbw, rgbww);
- ``effect_separate``: an effect goes in its own command, after the colour (some controllers flash otherwise);
- ``kelvin_min`` / ``kelvin_max``: the white range the fixture really has (whites outside it are clamped);
- ``brightness_floor``: the lowest level (1–254) the fixture visibly lights at; 1–255 is spread over floor–255, so
  1 % is the dimmest visible level on every fixture;
- ``no_transition``: drop ``transition`` (for controllers that ignore it, or flash with it);
- ``tol_brightness`` / ``tol_xy`` / ``tol_kelvin``: how far the fixture may sit from a scene and still match it
  (over the Scene Group's tolerances);
- ``kelvin_offset``, ``gain_r`` / ``gain_g`` / ``gain_b``: colour tuning, so the same colour looks the same on
  different fixtures: a white is shifted by the offset, a colour's channels are scaled by the gains.

A light gets a profile from the profile's match rules (manufacturer, model number and device type, from Home
Assistant's device registry; empty = any), or picked by hand, and can override single properties. The values used
are: the light's own, then its profile's, then the defaults.

Everything this integration sends goes through ``adjust()`` (and the Send Method conversion), and the Scene Groups'
matching applies the same ``adjust()`` to a scene's intended values, so a tuned light still matches its scene.
Learned values (what the lights reported) are compared as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.util import color as cu

WHITE_FORMATS = ("kelvin", "xy", "hs", "rgb", "rgbw", "rgbww")
PROPS = ("white", "effect_separate", "kelvin_min", "kelvin_max", "brightness_floor", "no_transition",
         "kelvin_offset", "gain_r", "gain_g", "gain_b", "tol_brightness", "tol_xy", "tol_kelvin")
DEVICE_TYPES = ("RGBCCT", "RGBW", "RGB", "CCT", "Dimmer", "On/off")
GLEDOPTO_PRO = {
    "id": "gledopto_rgbcct_pro",
    "name": "Gledopto RGB+CCT (pro)",
    "match": {"manufacturer": "Gledopto", "model": "Zigbee LED Controller RGB+CCT (pro)", "device_type": ""},
    "props": {"white": "xy", "effect_separate": True},
}


def device_type(attrs: Mapping[str, Any] | None) -> str:
    """RGBCCT, RGBW, RGB, CCT, Dimmer or On/off, from the light's supported colour modes."""
    modes = {str(m) for m in (attrs or {}).get("supported_color_modes") or []}
    colour = bool(modes & {"xy", "hs", "rgb"})
    if "rgbww" in modes or (colour and "color_temp" in modes):
        return "RGBCCT"
    if "rgbw" in modes:
        return "RGBW"
    if colour:
        return "RGB"
    if "color_temp" in modes:
        return "CCT"
    if "brightness" in modes:
        return "Dimmer"
    return "On/off" if modes else ""


def clean_props(raw: Mapping[str, Any] | None, override: bool = False) -> dict[str, Any]:
    """Only known properties with valid values. A profile leaves defaults out; a light's override keeps an explicit
    Kelvin / off, so it can undo its profile's setting."""
    raw = raw or {}
    out: dict[str, Any] = {}
    if raw.get("white") in WHITE_FORMATS and (raw["white"] != "kelvin" or override):
        out["white"] = raw["white"]
    for k in ("effect_separate", "no_transition"):
        if raw.get(k) is True or (override and raw.get(k) is False):
            out[k] = bool(raw[k])

    def num(k, lo, hi, integer=True):
        v = raw.get(k)
        if v in (None, ""):
            return
        try:
            v = float(v)
        except (TypeError, ValueError):
            return
        v = max(lo, min(hi, v))
        out[k] = int(round(v)) if integer else round(v, 3)

    num("kelvin_min", 1000, 10000)
    num("kelvin_max", 1000, 10000)
    num("brightness_floor", 1, 254)
    num("kelvin_offset", -3000, 3000)
    # How far this kind of light may sit from a scene and still count as in it (over the Scene Group's)
    num("tol_brightness", 0.5, 25, integer=False)
    num("tol_xy", 0.002, 0.2, integer=False)
    num("tol_kelvin", 10, 1000)
    for g in ("gain_r", "gain_g", "gain_b"):
        num(g, 0.2, 2.0, integer=False)
        if out.get(g) == 1.0 and not override:
            out.pop(g)
    if out.get("kelvin_offset") == 0 and not override:
        out.pop("kelvin_offset")
    return out


def _rgb_of(attr: str, v: Any) -> list[float] | None:
    try:
        if attr == "rgb_color":
            return [float(x) for x in v[:3]]
        if attr == "xy_color":
            return list(cu.color_xy_to_RGB(float(v[0]), float(v[1])))
        if attr == "hs_color":
            return list(cu.color_hs_to_RGB(float(v[0]), float(v[1])))
    except (TypeError, ValueError, IndexError, ZeroDivisionError):
        return None
    return None


def _back(attr: str, rgb: list[float]) -> Any:
    r, g, b = (max(0, min(255, int(round(x)))) for x in rgb)
    if attr == "rgb_color":
        return [r, g, b]
    if (r, g, b) == (0, 0, 0):
        r = g = b = 1
    if attr == "xy_color":
        x, y = cu.color_RGB_to_xy(r, g, b)
        return [round(x, 4), round(y, 4)]
    h, s = cu.color_RGB_to_hs(r, g, b)
    return [round(h, 2), round(s, 2)]


def _gains(props: Mapping[str, Any]) -> tuple[float, float, float] | None:
    g = (float(props.get("gain_r", 1)), float(props.get("gain_g", 1)), float(props.get("gain_b", 1)))
    return None if g == (1.0, 1.0, 1.0) else g


def apply_gains(attr: str, value: Any, gains: tuple[float, float, float]) -> Any:
    """A colour with its channels scaled by the gains (scaled back down so none passes 255)."""
    if attr in ("rgbw_color", "rgbww_color"):
        ch = [float(x) for x in value]
        ch[:3] = [c * k for c, k in zip(ch[:3], gains)]
        top = max(ch[:3]) or 1
        if top > 255:
            ch[:3] = [c * 255 / top for c in ch[:3]]
        return [max(0, min(255, int(round(c)))) for c in ch]
    rgb = _rgb_of(attr, value)
    if rgb is None:
        return value
    out = [c * k for c, k in zip(rgb, gains)]
    top = max(out) or 1
    if top > 255:
        out = [c * 255 / top for c in out]
    return _back(attr, out)


def adjust(data: Mapping[str, Any], props: Mapping[str, Any] | None) -> dict[str, Any]:
    """light.turn_on data (or a scene target) as this fixture should get it: white range and offset, brightness
    floor, colour gains, no transition. The white *format* is converted later (apply.white_data)."""
    out = dict(data)
    if not props:
        return out
    k = out.get("color_temp_kelvin")
    if k is None and out.get("color_temp"):
        try:
            k = 1_000_000 / float(out.pop("color_temp"))
        except (TypeError, ValueError, ZeroDivisionError):
            k = None
    if k is not None:
        k = float(k) + float(props.get("kelvin_offset", 0))
        if props.get("kelvin_min"):
            k = max(k, float(props["kelvin_min"]))
        if props.get("kelvin_max"):
            k = min(k, float(props["kelvin_max"]))
        out["color_temp_kelvin"] = int(round(k))
    floor = props.get("brightness_floor")
    if floor and out.get("brightness") is not None:
        b = float(out["brightness"])
        if b > 0:
            out["brightness"] = int(round(floor + (b - 1) * (255 - floor) / 254))
    if (g := _gains(props)) is not None:
        for attr in ("xy_color", "hs_color", "rgb_color", "rgbw_color", "rgbww_color"):
            if out.get(attr) is not None:
                out[attr] = apply_gains(attr, out[attr], g)
    if props.get("no_transition"):
        out.pop("transition", None)
    return out


def adjust_after_white(data: Mapping[str, Any], props: Mapping[str, Any] | None, was_white: bool) -> dict[str, Any]:
    """Gains also apply to a white the Send Method turned into a colour (xy / rgb …)."""
    if not props or not was_white or (g := _gains(props)) is None:
        return dict(data)
    out = dict(data)
    for attr in ("xy_color", "hs_color", "rgb_color", "rgbw_color", "rgbww_color"):
        if out.get(attr) is not None:
            out[attr] = apply_gains(attr, out[attr], g)
    return out


def specificity(rule: Mapping[str, Any]) -> int:
    """How narrow a rule is: a model beats a manufacturer, which beats a device type (so no order is needed)."""
    return sum(w for f, w in (("model", 4), ("manufacturer", 2), ("device_type", 1)) if str(rule.get(f) or "").strip())


def matches(rule: Mapping[str, Any], info: Mapping[str, Any]) -> bool:
    """A profile's rule (manufacturer, model, device type; empty = any) against a light's device info."""
    fields = [f for f in ("manufacturer", "model", "device_type") if str(rule.get(f) or "").strip()]
    if not fields:
        return False  # a profile with no rule is only ever picked by hand
    return all(str(rule[f]).strip().lower() == str(info.get(f) or "").strip().lower() for f in fields)
