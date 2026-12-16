"""Zigbee2MQTT: groups over MQTT, matching members to lights, Off with one group command."""

from __future__ import annotations

import asyncio
import json

import pytest

from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.select import DATA_GROUPS

TRAYS_AND_FRIENDS = ["light.tray_1", "light.tray_2", "light.slats", "light.riser", "light.floor"]


def link_devices(hass) -> dict[str, str]:
    """Make each fake light a Zigbee2MQTT device (as MQTT discovery would)."""
    mqtt_entry = hass.config_entries.async_entries("mqtt")[0]
    dreg, ereg = dr.async_get(hass), er.async_get(hass)
    ieee = {}
    for i, eid in enumerate([*TRAYS_AND_FRIENDS, "light.lamp"], 1):
        addr = f"0x00000000000000{i:02x}"
        dev = dreg.async_get_or_create(config_entry_id=mqtt_entry.entry_id,
                                       identifiers={("mqtt", f"zigbee2mqtt_{addr}")}, name=eid)
        ereg.async_update_entity(eid, device_id=dev.id)
        ieee[eid] = addr
    return ieee


def groups_payload(ieee: dict[str, str]) -> str:
    return json.dumps([
        {"id": 1, "friendly_name": "Theater_Lighting_All",
         "members": [{"ieee_address": ieee[e], "endpoint": 11} for e in TRAYS_AND_FRIENDS],
         "scenes": [{"id": 1, "name": "Theater_Scene_Comfort"}, {"id": 4, "name": "Theater_Scene_Dinner"}]},
        {"id": 2, "friendly_name": "Trays", "members": [{"ieee_address": ieee[e], "endpoint": 11}
                                                        for e in ("light.tray_1", "light.tray_2")], "scenes": []},
        {"id": 3, "friendly_name": "Ghost", "members": [{"ieee_address": "0xdead", "endpoint": 1}], "scenes": []},
    ])


@pytest.mark.parametrize("expected_lingering_timers", [True])  # MQTT's own housekeeping timer
async def test_groups_matched_and_off_by_group(mqtt_mock, theater, hass_ws_client):
    hass = theater.hass
    z2m = hass.data[DATA_GROUPS].z2m
    assert z2m.available
    ieee = link_devices(hass)
    async_fire_mqtt_message(hass, "zigbee2mqtt/bridge/groups", groups_payload(ieee), retain=True)
    await hass.async_block_till_done()
    all_ = z2m.groups["Theater_Lighting_All"]
    assert sorted(all_.lights) == sorted(TRAYS_AND_FRIENDS) and not all_.unmatched
    assert all_.scenes == {1: "Theater_Scene_Comfort", 4: "Theater_Scene_Dinner"}
    assert z2m.groups["Ghost"].unmatched == ["0xdead"]
    # Which group a Z2M scene entity belongs to
    assert z2m.group_of_scene("scene.theater_lighting_all_4_theater_scene_dinner") == (all_, 4)
    # Cover: the biggest group that's fully in the set, the rest left over
    used, left = z2m.cover([*TRAYS_AND_FRIENDS, "light.lamp"])
    assert [g.name for g in used] == ["Theater_Lighting_All"] and left == ["light.lamp"]
    used, left = z2m.cover(["light.tray_1", "light.tray_2", "light.riser"])
    assert [g.name for g in used] == ["Trays"] and left == ["light.riser"]

    # A Scene Group's Off: one group command for the five, light.turn_off for the lamp
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/groups/save", "group": {
        "name": "Theater", "members": ["light.theater_all"], "grace": 0.2,
        "scenes": ["scene.theater_lighting_all_4_theater_scene_dinner"]}})
    msg = await client.receive_json()
    assert msg["success"], msg
    g = next(x for x in msg["result"]["groups"] if x["id"] == "theater")
    assert g["off_parts"] == {"z2m": ["Theater_Lighting_All"], "lights": ["light.lamp"]}
    assert msg["result"]["z2m"]["available"] and len(msg["result"]["z2m"]["groups"]) == 3
    await hass.services.async_call("light", "turn_on", {"entity_id": [*TRAYS_AND_FRIENDS, "light.lamp"]}, blocking=True)
    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call(DOMAIN, "off", {"group": "theater", "transition": 1}, blocking=True)
    await hass.async_block_till_done()
    sent = [(c.args[0], json.loads(c.args[1])) for c in mqtt_mock.async_publish.call_args_list]
    assert sent == [("zigbee2mqtt/Theater_Lighting_All/set", {"state": "OFF", "transition": 1.0})]
    assert hass.states.get("light.lamp").state == "off"
    assert hass.states.get("light.riser").state == "on"  # the fake bulbs don't hear MQTT: only the command matters


async def test_no_mqtt_falls_back(theater):
    hass = theater.hass
    z2m = hass.data[DATA_GROUPS].z2m
    assert not z2m.available
    await hass.services.async_call("light", "turn_on", {"entity_id": TRAYS_AND_FRIENDS}, blocking=True)
    m = hass.data[DATA_GROUPS]
    await m.async_lights_off(TRAYS_AND_FRIENDS)
    await asyncio.sleep(0)
    assert all(hass.states.get(e).state == "off" for e in TRAYS_AND_FRIENDS)
