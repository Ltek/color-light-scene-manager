"""Send lights to the values a scene wants, one command per light, all at the same moment.

Used for the parts of a scene that no Zigbee2MQTT group command can reach, and for "▶ HA" on the Migration tab.
Each light's Send Method (how its controller wants a white sent) is applied here, so automations and voice get
the same result as the card.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.util import color as cu

# How a controller wants a white temperature sent (the card's Send Methods)
WHITE_FORMATS = ("kelvin", "xy", "hs", "rgb", "rgbw", "rgbww")
COLOUR_ATTRS = ("xy_color", "hs_color", "rgb_color", "rgbw_color", "rgbww_color")
MODE_ATTR = {"xy": "xy_color", "hs": "hs_color", "rgb": "rgb_color", "rgbw": "rgbw_color", "rgbww": "rgbww_color"}


def white_data(kelvin: float, fmt: str, warm: float = 2000, cool: float = 6500) -> dict[str, Any]:
    """light.turn_on data for a white, in the format the light's controller handles well."""
    k = max(1000.0, min(40000.0, float(kelvin)))
    if fmt == "xy":
        rgb = cu.color_temperature_to_rgb(k)
        return {"xy_color": list(cu.color_RGB_to_xy(*(int(round(v)) for v in rgb)))}
    if fmt == "hs":
        return {"hs_color": list(cu.color_temperature_to_hs(k))}
    if fmt == "rgb":
        return {"rgb_color": [int(round(v)) for v in cu.color_temperature_to_rgb(k)]}
    if fmt == "rgbw":
        r, g, b = (int(round(v)) for v in cu.color_temperature_to_rgb(k))
        w = min(r, g, b)
        return {"rgbw_color": [r - w, g - w, b - w, w]}
    if fmt == "rgbww":
        return {"rgbww_color": list(cu.color_temperature_to_rgbww(k, 255, int(cool), int(warm)))}
    return {"color_temp_kelvin": int(round(k))}


def turn_on_data(target: Mapping[str, Any], method: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """light.turn_on data (without the entity) for a scene target: brightness, then its colour or white, as the
    light's Fixture Profile wants them (fixtures.adjust: white range and offset, brightness floor, colour gains)."""
    from .fixtures import adjust, adjust_after_white  # noqa: PLC0415

    method = method or {}
    target = adjust(target, method)
    out: dict[str, Any] = {}
    if target.get("brightness") is not None:
        out["brightness"] = int(target["brightness"])
    mode = str(target.get("color_mode") or "")
    k = target.get("color_temp_kelvin")
    if k is None and target.get("color_temp"):
        k = 1_000_000 / float(target["color_temp"])
    colours = [a for a in COLOUR_ATTRS if target.get(a) is not None]
    if k is not None and (mode in ("", "color_temp") or not colours):
        out.update(adjust_after_white(white_data(k, method.get("white", "kelvin")), method, True))
    elif colours:
        attr = MODE_ATTR.get(mode) if MODE_ATTR.get(mode) in colours else colours[0]
        out[attr] = list(target[attr])
    if target.get("effect") and str(target["effect"]).lower() not in ("none", "off"):
        out["effect"] = target["effect"]
    return out


async def async_apply_targets(
    hass: HomeAssistant,
    targets: Mapping[str, Mapping[str, Any]],
    *,
    transition: float | None = None,
    methods: Mapping[str, Mapping[str, Any]] | None = None,
) -> int:
    """Send every light its target at once. Returns how many commands were sent."""
    methods = methods or {}
    calls = []
    for eid, target in targets.items():
        if not eid.startswith("light."):
            continue
        method = methods.get(eid) or {}
        extra = {"transition": transition} if transition is not None and not method.get("no_transition") else {}
        if str(target.get("state", "on")) == "off":
            calls.append(hass.services.async_call("light", "turn_off", {ATTR_ENTITY_ID: eid, **extra}, blocking=True))
            continue
        data = turn_on_data(target, method)
        effect = data.pop("effect", None) if method.get("effect_separate") else None

        async def _one(eid=eid, data=data, effect=effect, extra=extra) -> None:
            await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: eid, **data, **extra}, blocking=True)
            if effect:  # some controllers flash when colour and effect arrive together
                await hass.services.async_call("light", "turn_on", {ATTR_ENTITY_ID: eid, "effect": effect},
                                               blocking=True)

        calls.append(_one())
    await asyncio.gather(*calls)
    return len(calls)
