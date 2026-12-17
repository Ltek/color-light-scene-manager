"""Every scene in one list (Scene Builder, Zigbee2MQTT, scenes.yaml, other), and editing one where it lives."""

from __future__ import annotations

import json

import pytest

from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from homeassistant.util.yaml import load_yaml

from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.select import DATA_GROUPS

from .test_z2m import TRAYS_AND_FRIENDS, groups_payload, link_devices

DINNER = "scene.theater_lighting_all_4_theater_scene_dinner"


async def _ws(theater, hass_ws_client):
    client = await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        while True:
            m = await client.receive_json()
            if m.get("id") == n[0] and m["type"] == "result":
                return m

    return call


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_one_list_and_editing_where_they_live(mqtt_mock, theater, hass_ws_client):
    hass = theater.hass
    ieee = link_devices(hass)
    async_fire_mqtt_message(hass, "zigbee2mqtt/bridge/groups", groups_payload(ieee), retain=True)
    await hass.async_block_till_done()
    call = await _ws(theater, hass_ws_client)
    st = (await call("state"))["result"]
    by = {x["entity_id"] or x["key"]: x for x in st["all_scenes"]}
    assert by["scene.steel_blue"]["source"] == "yaml" and by["scene.steel_blue"]["editable"]
    assert by[DINNER]["source"] == "z2m" and by[DINNER]["group"] == "Theater_Lighting_All" and by[DINNER]["scene_id"] == 4
    assert by[DINNER]["lights"] == len(TRAYS_AND_FRIENDS) and by[DINNER]["learned"] is False
    assert "scene.theater_lighting_all_2_theater_scene_bright" in by  # not in a Z2M group: listed as "other"
    assert by["scene.theater_lighting_all_2_theater_scene_bright"]["source"] == "other"

    # Zigbee2MQTT: the group's lights get the values, then scene_store under the same id; the values are learned
    d = (await call("scenes/load", key=by[DINNER]["key"]))["result"]["draft"]
    assert d["target"]["kind"] == "z2m" and d["target"]["values"] == "now" and sorted(d["lights"]) == sorted(TRAYS_AND_FRIENDS)
    lights = {e: {"state": "on", "brightness": 50, "color_mode": "color_temp", "color_temp_kelvin": 2700} for e in TRAYS_AND_FRIENDS}
    bad = await call("scenes/save_in_place", target=d["target"], name="Dinner", lights={**lights, "light.lamp": {"state": "on"}})
    assert not bad["success"] and "Not in the Zigbee2MQTT group" in bad["error"]["message"]
    mqtt_mock.async_publish.reset_mock()
    r = await call("scenes/save_in_place", target=d["target"], name="Theater_Scene_Dinner", lights=lights)
    assert r["success"], r
    pubs = [(c.args[0], json.loads(c.args[1])) for c in mqtt_mock.async_publish.call_args_list]
    assert ("zigbee2mqtt/Theater_Lighting_All/set", {"scene_store": {"ID": 4, "name": "Theater_Scene_Dinner"}}) in pubs
    rec = hass.data[DOMAIN].recordings[DINNER]
    assert rec["targets"]["light.tray_1"]["brightness"] == 50
    st = (await call("state"))["result"]
    assert next(x for x in st["all_scenes"] if x["entity_id"] == DINNER)["learned"] is True

    # Delete a Zigbee2MQTT scene: scene_remove in its group
    mqtt_mock.async_publish.reset_mock()
    assert (await call("scenes/delete_any", key=by[DINNER]["key"]))["success"]
    pubs = [(c.args[0], json.loads(c.args[1])) for c in mqtt_mock.async_publish.call_args_list]
    assert ("zigbee2mqtt/Theater_Lighting_All/set", {"scene_remove": 4}) in pubs


async def test_scenes_yaml_edited_and_deleted_in_place(theater, hass_ws_client):
    call = await _ws(theater, hass_ws_client)
    st = (await call("state"))["result"]
    by = {x["entity_id"] or x["key"]: x for x in st["all_scenes"]}
    assert by["scene.steel_blue"]["source"] == "yaml" and by["scene.steel_blue"]["editable"]
    # scenes.yaml: edited in place, other entities kept
    d = (await call("scenes/load", key=by["scene.steel_blue"]["key"]))["result"]["draft"]
    assert d["target"]["kind"] == "yaml" and d["lights"]["light.floor"]["brightness"] == 255
    r = await call("scenes/save_in_place", target=d["target"], name="Steel", icon=None,
                   lights={"light.floor": {"state": "on", "brightness": 80}, "light.lamp": {"state": "off"}})
    assert r["success"], r
    data = load_yaml(str(theater.path))
    steel = next(e for e in data if e["id"] == "steel")
    assert steel["name"] == "Steel" and steel["entities"]["light.floor"]["brightness"] == 80 and steel["entities"]["light.lamp"] == {"state": "off"}

    assert theater.hass.states.get("scene.steel_blue").attributes["friendly_name"] == "Steel"
    r = await call("scenes/delete_any", key=by["scene.steel_blue"]["key"])
    assert r["success"], r
    assert not [e for e in load_yaml(str(theater.path)) or [] if e["id"] == "steel"]
