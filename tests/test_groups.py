"""Scene Groups: matching, the state machine, the select, Off with shared lights, the page's commands."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.groups import normalize_group
from custom_components.color_light_manager.matcher import STICKY, STRICT, Tolerances, check_light
from custom_components.color_light_manager.select import DATA_GROUPS

from .conftest import DINNER

COMFORT = "scene.theater_lighting_all_1_theater_scene_comfort"
DINNER_ID = "scene.theater_lighting_all_4_theater_scene_dinner"
SPORTS = "scene.theater_lighting_all_3_theater_scene_sports"
SELECT = "select.theater_scene_group"
T = Tolerances()


# ---------------------------------------------------------------- matcher
def test_matcher_white_and_colour():
    want = {"state": "on", "brightness": 120, "color_mode": "color_temp", "color_temp_kelvin": 2700}
    assert check_light("l", want, "on", {"brightness": 125, "color_mode": "color_temp", "color_temp_kelvin": 2800}, T).ok
    r = check_light("l", want, "on", {"brightness": 125, "color_mode": "color_temp", "color_temp_kelvin": 3000}, T)
    assert not r.ok and "3000 K vs 2700 K" in r.reason
    r = check_light("l", want, "on", {"brightness": 160, "color_mode": "color_temp", "color_temp_kelvin": 2700}, T)
    assert not r.ok and "brightness 63 % vs 47 %" in r.reason
    # A bulb that reports xy for a temperature it was set to: converted, still matches
    from homeassistant.util import color as cu

    xy = cu.color_RGB_to_xy(*(int(round(v)) for v in cu.color_temperature_to_rgb(2700)))
    assert check_light("l", want, "on", {"brightness": 120, "color_mode": "xy", "xy_color": xy}, T).ok
    # Colour: xy distance; a target given in rgb is converted
    c = {"state": "on", "color_mode": "xy", "xy_color": [0.15, 0.06]}
    assert check_light("l", c, "on", {"color_mode": "xy", "xy_color": (0.16, 0.065)}, T).ok
    assert not check_light("l", c, "on", {"color_mode": "xy", "xy_color": (0.2, 0.1)}, T).ok
    assert check_light("l", {"state": "on", "rgb_color": [0, 0, 255]}, "on",
                       {"color_mode": "xy", "xy_color": cu.color_RGB_to_xy(0, 0, 255)}, T).ok
    # Off, strict, sticky
    assert check_light("l", {"state": "off"}, "off", {}, T).ok
    assert not check_light("l", {"state": "off"}, "on", {}, T).ok
    assert not check_light("l", want, "on", {"brightness": 123, "color_mode": "color_temp", "color_temp_kelvin": 2700}, T, STRICT).ok
    assert check_light("l", want, "on", {"brightness": 10, "color_mode": "xy", "xy_color": (0.2, 0.2)}, T, STICKY).ok


def test_normalize_group():
    g = normalize_group({"name": "Theater", "members": ["light.a", "bad"], "scenes": ["scene.x", "scene.x", "nope"]})
    assert g["id"] == "theater" and g["members"] == ["light.a"] and g["scenes"] == [{"scene": "scene.x", "name": ""}]
    assert normalize_group({"name": "Theater"}, {"theater"})["id"] == "theater_2"
    with pytest.raises(ServiceValidationError):
        normalize_group({"name": ""})
    with pytest.raises(ServiceValidationError):
        normalize_group({"name": "x", "policy": "loose"})


# ---------------------------------------------------------------- the group in HA
@pytest.fixture(autouse=True)
def quick():
    with patch("custom_components.color_light_manager.groups.EVAL_DELAY", 0.01):
        yield


async def settle(hass: HomeAssistant, s: float = 0.35) -> None:
    await hass.async_block_till_done()
    await asyncio.sleep(s)
    await hass.async_block_till_done()


@pytest.fixture
async def ws(theater, hass_ws_client):
    client = await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind: str, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        return await client.receive_json()

    return call


@pytest.fixture
async def group(theater, ws):
    """The theater group: Dinner (recorded, so readable), Comfort (opaque), Sports (recorded)."""
    hass = theater.hass
    for scene in (DINNER_ID, SPORTS):
        await hass.services.async_call(DOMAIN, "play_and_record", {"scene": scene}, blocking=True, return_response=True)
    await hass.services.async_call("light", "turn_off", {"entity_id": "all"}, blocking=True)
    msg = await ws("groups/save", group={
        "name": "Theater", "members": ["light.theater_all"], "grace": 0.2,
        "scenes": [{"scene": DINNER_ID, "name": "Dinner"}, {"scene": COMFORT, "name": "Comfort"},
                   {"scene": SPORTS, "name": "Sports"}],
    })
    assert msg["success"], msg
    await settle(hass)
    return hass.data[DATA_GROUPS].groups["theater"]


async def test_select_created_and_off(theater, group):
    st = theater.hass.states.get(SELECT)
    assert st.attributes["options"] == ["Dinner", "Comfort", "Sports", "None", "Off"]
    assert st.state == "Off"
    assert st.attributes["lights_total"] == 6  # the five + the lamp


async def test_apply_then_matched_then_manual_change(theater, group):
    hass = theater.hass
    events = []
    hass.bus.async_listen("color_light_manager_scene_changed", lambda e: events.append(e.data))
    await hass.services.async_call("select", "select_option", {"entity_id": SELECT, "option": "Dinner"}, blocking=True)
    assert hass.states.get(SELECT).attributes["status"] == "applying"
    await settle(hass, 0.5)
    st = hass.states.get(SELECT)
    assert st.state == "Dinner" and st.attributes["status"] == "scene", st.attributes
    # Within the tolerances: still Dinner
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": 32}, blocking=True)
    await settle(hass, 0.1)
    assert hass.states.get(SELECT).state == "Dinner"
    # Past them: None, with the reason
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": 200}, blocking=True)
    await settle(hass, 0.1)
    st = hass.states.get(SELECT)
    assert st.state == "None" and st.attributes["diverged_from"] == DINNER_ID
    assert "light.riser: brightness" in " ".join(group.results[DINNER_ID].reasons)
    assert [e["to"] for e in events][-2:] == ["Dinner", "None"]


async def test_scene_started_elsewhere_and_outside_ha(theater, group):
    hass = theater.hass
    # scene.turn_on from an automation, not through the group
    await hass.services.async_call("scene", "turn_on", {"entity_id": SPORTS}, blocking=True)
    await settle(hass, 0.5)
    st = hass.states.get(SELECT)
    assert st.state == "Sports" and st.attributes["source"] == "automation"
    # A wall button recalls Dinner on the bulbs: HA sees only the lights change
    for eid, vals in DINNER.items():
        theater.lights[eid].apply(vals)
    await settle(hass, 0.2)
    st = hass.states.get(SELECT)
    assert st.state == "Dinner" and st.attributes["source"] == "external"


async def test_opaque_scene_matched_until_a_light_moves(theater, group):
    hass = theater.hass
    await hass.services.async_call(DOMAIN, "apply", {"group": "Theater", "scene": "Comfort"}, blocking=True)
    await settle(hass, 0.5)
    assert hass.states.get(SELECT).state == "Comfort"
    assert not group.results[COMFORT].readable
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.slats", "brightness": 10}, blocking=True)
    await settle(hass, 0.1)
    assert hass.states.get(SELECT).state == "None"


async def test_off_and_shared_lights(theater, group, ws):
    hass = theater.hass
    await hass.services.async_call(DOMAIN, "apply", {"group": "theater", "scene": DINNER_ID}, blocking=True)
    await settle(hass, 0.5)
    # A second group shares the trays and is in a scene (Dinner covers them too)
    msg = await ws("groups/save", group={"name": "Trays", "members": ["light.tray_1", "light.tray_2"], "grace": 0.2,
                                         "scenes": [DINNER_ID]})
    assert msg["success"]
    await settle(hass, 0.2)
    assert hass.states.get("select.trays_scene_group").state != "Off"
    await hass.services.async_call("select", "select_option", {"entity_id": SELECT, "option": "Off"}, blocking=True)
    await settle(hass, 0.2)
    assert hass.states.get("light.riser").state == "off"
    assert hass.states.get("light.tray_1").state == "on"  # in use by Trays
    # never touches anything outside the group
    assert hass.states.get(SELECT).state == "None"


async def test_turn_on_only_group_lights(theater, group):
    hass = theater.hass
    await hass.services.async_call(DOMAIN, "turn_on", {"group": "theater", "lights": ["light.riser"],
                                                       "brightness": 99}, blocking=True)
    assert hass.states.get("light.riser").attributes["brightness"] == 99
    hass.states.async_set("light.elsewhere", "off")
    with pytest.raises(ServiceValidationError, match="Not in Theater"):
        await hass.services.async_call(DOMAIN, "turn_on", {"group": "theater", "lights": ["light.elsewhere"]},
                                       blocking=True)


async def test_none_cant_be_chosen(theater, group):
    with pytest.raises(ServiceValidationError):
        await theater.hass.services.async_call("select", "select_option", {"entity_id": SELECT, "option": "None"},
                                               blocking=True)


async def test_page_state_delete_and_reload(theater, group, ws):
    hass = theater.hass
    st = (await ws("state"))["result"]
    g = next(x for x in st["groups"] if x["id"] == "theater")
    assert g["entity_id"] == SELECT and g["options"][0] == "Dinner"
    assert g["results"][COMFORT]["readable"] is False
    msg = await ws("groups/act", group="theater", action="apply", scene="Sports")
    assert msg["success"]
    assert await hass.config_entries.async_reload(theater.entry.entry_id)
    await settle(hass)
    assert "theater" in hass.data[DATA_GROUPS].groups
    assert hass.states.get(SELECT) is not None
    assert (await ws("groups/delete", group="theater"))["success"]
    await settle(hass, 0.1)
    assert hass.states.get(SELECT) is None


async def test_kept_while_lights_keep_reporting(theater, group):
    """A Zigbee2MQTT recall is reported light by light over seconds: the group waits for quiet, no flicker."""
    hass = theater.hass
    seen = []
    hass.bus.async_listen("color_light_manager_scene_changed", lambda e: seen.append(e.data["to"]))
    from unittest.mock import AsyncMock

    group.manager.source.async_apply = AsyncMock()  # the bulbs' reports come in below, one at a time
    await hass.services.async_call(DOMAIN, "apply", {"group": "theater", "scene": "Dinner"}, blocking=True)
    # lights arrive one at a time, 0.15 s apart (longer in total than the 0.2 s quiet time)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.lamp"}, blocking=True)
    for eid, vals in DINNER.items():
        await asyncio.sleep(0.15)
        theater.lights[eid].apply(vals)
        assert hass.states.get(SELECT).attributes["status"] == "applying"
    await settle(hass, 0.5)
    assert hass.states.get(SELECT).state == "Dinner"
    assert "None" not in seen, seen


async def test_import_export(theater, group, ws):
    hass = theater.hass
    st = (await ws("state"))["result"]
    exported = {k: v for k, v in st["groups"][0].items() if k in ("id", "name", "members", "scenes", "tolerances")}
    # Keep: the existing one is left alone; a new one is added; missing entities are reported
    new = {"name": "Hall", "members": ["light.tray_1", "light.nowhere"], "scenes": ["scene.gone"]}
    msg = await ws("groups/import", groups=[{**exported, "name": "Changed"}, new], replace=False)
    assert msg["success"], msg
    r = msg["result"]["imported"]
    assert r["skipped"] == ["theater"] and r["added"] == ["hall"]
    assert r["missing"] == ["light.nowhere", "scene.gone"]
    assert hass.data[DATA_GROUPS].groups["theater"].group["name"] == "Theater"
    # Replace
    msg = await ws("groups/import", groups=[{**exported, "name": "Changed"}], replace=True)
    assert msg["result"]["imported"]["replaced"] == ["theater"]
    assert hass.data[DATA_GROUPS].groups["theater"].group["name"] == "Changed"
    # A bad one in the batch: nothing is saved
    msg = await ws("groups/import", groups=[{"name": "Fine"}, {"name": ""}])
    assert not msg["success"] and "fine" not in hass.data[DATA_GROUPS].groups


# ---------------------------------------------------------------- drift: still in the scene, off its value
def test_matcher_drift_and_light_tolerance():
    want = {"state": "on", "brightness": 153, "color_mode": "color_temp", "color_temp_kelvin": 2700}  # 60 %
    r = check_light("l", want, "on", {"brightness": 158, "color_mode": "color_temp", "color_temp_kelvin": 2780}, T)
    assert r.ok
    by = {d.kind: d for d in r.drift}
    assert abs(by["brightness"].diff - 5 / 2.55) < 0.01 and by["brightness"].tol == 3
    assert by["kelvin"].diff == 80 and by["kelvin"].tol == 150
    # A failing check has no drift; strict has a much smaller tolerance
    assert not check_light("l", want, "on", {"brightness": 200, "color_mode": "color_temp", "color_temp_kelvin": 2700}, T).ok
    # A fixture's own tolerance over the group's
    t2 = T.for_light({"tol_brightness": 10, "tol_kelvin": 40})
    assert (t2.brightness_pct, t2.kelvin, t2.xy) == (10, 40, T.xy)
    assert not check_light("l", want, "on", {"brightness": 153, "color_mode": "color_temp", "color_temp_kelvin": 2780}, t2).ok
    assert check_light("l", want, "on", {"brightness": 170, "color_mode": "color_temp", "color_temp_kelvin": 2700}, t2).ok
    assert T.for_light({"white": "xy"}) is T


async def test_drift_line_and_log(theater, group, ws):
    hass = theater.hass
    await hass.services.async_call("select", "select_option", {"entity_id": SELECT, "option": "Dinner"}, blocking=True)
    await settle(hass, 0.5)
    assert hass.states.get(SELECT).state == "Dinner"
    assert group.drift_report() == []  # the lights are where the scene put them (or within a step)
    msg = await ws("activity/targets", targets={"log": {"drift": True}})
    assert msg["success"]
    cur = hass.states.get("light.riser").attributes["brightness"]
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": cur + 5}, blocking=True)
    await settle(hass, 0.2)
    st = hass.states.get(SELECT)
    assert st.state == "Dinner", st.attributes
    rep = group.drift_report()
    r = next(x for x in rep if x["light"] == "light.riser" and x["kind"] == "brightness")
    assert r["diff"] > 0 and r["text"].startswith("+") and 0 < r["use"] < 1
    # The state the page reads carries it, and the log noted it once
    assert any(x["light"] == "light.riser" for x in group.info()["drift"])
    logged = [e for e in (await ws("activity/get"))["result"]["activity"] if e["cat"] == "drift"]
    assert logged and "riser" in logged[0]["what"].lower() and "tolerance" in logged[0]["detail"]
    n = len(logged)
    await settle(hass, 0.3)
    again = [e for e in (await ws("activity/get"))["result"]["activity"] if e["cat"] == "drift"]
    assert sum(e.get("count", 1) for e in again) == sum(e.get("count", 1) for e in logged) and len(again) == n
    # Past the tolerance it leaves the scene: no drift
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": 250}, blocking=True)
    await settle(hass, 0.2)
    assert hass.states.get(SELECT).state == "None" and group.drift_report() == []
