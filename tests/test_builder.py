"""Scene Builder scenes (Z2M + HA parts), Send Methods, last colours, Favorites, the palette."""

from __future__ import annotations

import asyncio
import json

import pytest
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.scene import DATA_BUILT

from .test_z2m import groups_payload, link_devices

DINNERISH = {
    "light.tray_1": {"state": "on", "brightness": 120, "color_mode": "xy", "xy_color": [0.52, 0.41]},
    "light.tray_2": {"state": "on", "brightness": 120, "color_mode": "xy", "xy_color": [0.52, 0.41]},
    "light.riser": {"state": "on", "brightness": 30, "color_mode": "color_temp", "color_temp_kelvin": 2700},
}


@pytest.fixture
async def ws(theater, hass_ws_client):
    client = await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind: str, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        return await client.receive_json()

    return call


def sent(mqtt_mock):
    return [(c.args[0], json.loads(c.args[1])) for c in mqtt_mock.async_publish.call_args_list
            if c.args[0].startswith("zigbee2mqtt/") and not c.args[0].startswith("zigbee2mqtt/bridge")]


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_mixed_scene_store_apply_match_delete(mqtt_mock, theater, ws):
    hass = theater.hass
    async_fire_mqtt_message(hass, "zigbee2mqtt/bridge/groups", groups_payload(link_devices(hass)), retain=True)
    await hass.async_block_till_done()

    plan = (await ws("scenes/plan", lights=list(DINNERISH)))["result"]["plan"]
    assert plan == {"z2m": [{"group": "Trays", "lights": ["light.tray_1", "light.tray_2"]}], "ha": ["light.riser"]}

    mqtt_mock.async_publish.reset_mock()
    msg = await ws("scenes/save", scene={"name": "Movie Dinner", "lights": DINNERISH})
    assert msg["success"], msg
    sc = next(s for s in msg["result"]["built"] if s["id"] == "movie_dinner")
    assert [p["kind"] for p in sc["parts"]] == ["z2m", "ha"]
    assert sc["parts"][0] == {"kind": "z2m", "group": "Trays", "scene_id": 1, "lights": ["light.tray_1", "light.tray_2"]}
    # The trays were set first, then stored in the bulbs
    assert hass.states.get("light.tray_1").attributes["brightness"] == 120
    assert sent(mqtt_mock) == [("zigbee2mqtt/Trays/set", {"scene_store": {"ID": 1, "name": "Movie Dinner"}})]
    eid = sc["entity_id"]
    assert eid == "scene.movie_dinner"
    await hass.async_block_till_done()
    assert hass.states.get(eid).attributes["parts"] == [{"kind": "z2m", "group": "Trays", "lights": 2},
                                                        {"kind": "ha", "lights": 1}]

    # Apply: one recall for the trays, a command for the riser, at once
    await hass.services.async_call("light", "turn_off", {"entity_id": "all"}, blocking=True)
    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call("scene", "turn_on", {"entity_id": eid}, blocking=True)
    assert sent(mqtt_mock) == [("zigbee2mqtt/Trays/set", {"scene_recall": 1})]
    assert hass.states.get("light.riser").attributes["color_temp_kelvin"] == 2700
    assert hass.states.get("light.tray_1").state == "off"  # the fake bulbs don't hear MQTT

    # Matching knows a built scene's targets
    built = hass.data[DATA_BUILT]
    assert built.targets(eid)["light.riser"]["brightness"] == 30
    for e, t in DINNERISH.items():
        theater.lights[e].apply({k: v for k, v in t.items() if k != "state"})
    msg = await ws("groups/save", group={"name": "Trays and riser", "members": list(DINNERISH), "grace": 0.1,
                                         "scenes": [eid]})
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()
    assert hass.states.get("select.trays_and_riser_scene_group").state == "Movie Dinner"

    # Edit: same Z2M scene id; the riser moves to... still HA; delete removes the stored Z2M scene
    mqtt_mock.async_publish.reset_mock()
    msg = await ws("scenes/save", scene={"id": "movie_dinner", "name": "Movie Dinner", "lights": DINNERISH})
    assert sent(mqtt_mock)[-1] == ("zigbee2mqtt/Trays/set", {"scene_store": {"ID": 1, "name": "Movie Dinner"}})
    mqtt_mock.async_publish.reset_mock()
    assert (await ws("scenes/delete", scene_id="movie_dinner"))["success"]
    assert sent(mqtt_mock) == [("zigbee2mqtt/Trays/set", {"scene_remove": 1})]
    await hass.async_block_till_done()
    assert hass.states.get(eid) is None


async def test_without_mqtt_everything_is_ha(theater, ws):
    hass = theater.hass
    msg = await ws("scenes/save", scene={"name": "Plain", "lights": DINNERISH})
    sc = next(s for s in msg["result"]["built"] if s["id"] == "plain")
    assert sc["parts"] == [{"kind": "ha", "lights": list(DINNERISH)}]
    await hass.services.async_call("light", "turn_off", {"entity_id": "all"}, blocking=True)
    await hass.services.async_call("scene", "turn_on", {"entity_id": "scene.plain"}, blocking=True)
    assert all(hass.states.get(e).state == "on" for e in DINNERISH)
    with pytest.raises(Exception):
        await hass.data[DATA_BUILT].async_save({"name": "", "lights": DINNERISH})


async def test_capture_and_try(theater, ws):
    hass = theater.hass
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": 77}, blocking=True)
    res = (await ws("scenes/plan", lights=["light.riser", "light.slats"], capture=True))["result"]
    assert res["captured"]["light.riser"]["brightness"] == 77
    assert res["captured"]["light.slats"] == {"state": "off"}
    await ws("scenes/try", lights={"light.slats": {"state": "on", "brightness": 50}})
    assert hass.states.get("light.slats").attributes["brightness"] == 50


async def test_send_methods(theater, ws):
    hass = theater.hass
    assert (await ws("lights/method", light="light.riser", white="xy"))["success"]
    assert (await ws("state"))["result"]["methods"] == {"light.riser": {"white": "xy"}}
    await ws("groups/save", group={"name": "Theater", "members": ["light.theater_all"], "scenes": []})
    await hass.services.async_call(DOMAIN, "turn_on", {"group": "theater", "color_temp_kelvin": 2700}, blocking=True)
    assert hass.states.get("light.riser").attributes["color_mode"] == "xy"  # sent as xy
    assert hass.states.get("light.slats").attributes["color_mode"] == "color_temp"  # the default: Kelvin
    # Back to the default: stored as nothing
    await ws("lights/method", light="light.riser", white="kelvin")
    assert (await ws("state"))["result"]["methods"] == {}
    bad = await ws("lights/method", light="light.riser", white="cmyk")
    assert not bad["success"]


async def test_last_colors_and_favorites(theater, ws):
    hass = theater.hass
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.riser", "brightness": 40,
                                                        "xy_color": [0.3, 0.3]}, blocking=True)
    await hass.async_block_till_done()
    st = (await ws("state"))["result"]
    assert st["last_colors"]["light.riser"]["xy_color"] == [0.3, 0.3]
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.riser"}, blocking=True)
    assert (await ws("state"))["result"]["last_colors"]["light.riser"]["brightness"] == 40  # kept while off
    a = (await ws("favorites/add", name="Golden", value={"color_temp_kelvin": 2000}))["result"]["favorite"]
    b = (await ws("favorites/add", name="Blue", value={"xy_color": [0.15, 0.06]}))["result"]["favorite"]
    await ws("favorites/update", favorite=a["id"], patch={"name": "Gold"})
    st = (await ws("favorites/order", ids=[b["id"], a["id"]]))["result"]
    assert [f["name"] for f in st["favorites"]] == ["Blue", "Gold"]
    st = (await ws("favorites/delete", favorite=b["id"]))["result"]
    assert [f["name"] for f in st["favorites"]] == ["Gold"]


async def test_palette(theater, ws):
    hass = theater.hass
    hass.states.async_set("color.golden", "#ffb347", {"friendly_name": "Golden",
                                                     "color_params": {"color_temp_kelvin": 2000, "brightness": 200}})
    hass.states.async_set("color.blue", "#3392ff", {"friendly_name": "Blue"})
    pal = (await ws("state"))["result"]["palette"]
    assert [p["name"] for p in pal] == ["Blue", "Golden"]
    assert pal[1]["value"] == {"brightness": 200, "color_mode": "color_temp", "color_temp_kelvin": 2000}
    assert pal[0]["value"] == {"color_mode": "rgb", "rgb_color": [0x33, 0x92, 0xFF]}
    lights = {"light.riser": {"state": "on", **pal[1]["value"], "color_entity": "color.golden"}}
    msg = await ws("scenes/save", scene={"name": "Gold", "lights": lights})
    sc = next(s for s in msg["result"]["built"] if s["id"] == "gold")
    assert sc["palette_changed"] == []
    hass.states.async_set("color.golden", "#ff0000", {"friendly_name": "Golden",
                                                     "color_params": {"rgb_color": [255, 0, 0]}})
    sc = next(s for s in (await ws("state"))["result"]["built"] if s["id"] == "gold")
    assert sc["palette_changed"] == ["light.riser"]
