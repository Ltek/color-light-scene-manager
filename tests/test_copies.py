"""Scene copies: finding candidates, Play & record, measure, the buttons."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml

from custom_components.color_light_manager.cards import card_scene_lights, expand_lights, iter_cards
from custom_components.color_light_manager.const import DEFAULT_EXCLUDE, DOMAIN
from custom_components.color_light_manager.recorder import copy_id, copy_name

from .conftest import COMFORT, DINNER, dashboard, theater_card

COMFORT_ID = "scene.theater_lighting_all_1_theater_scene_comfort"
DINNER_ID = "scene.theater_lighting_all_4_theater_scene_dinner"
LEAVES = ["light.tray_1", "light.tray_2", "light.slats", "light.riser", "light.floor"]


def test_iter_cards_finds_nested_card():
    assert list(iter_cards(dashboard(theater_card()))) == [theater_card()]


def test_card_scene_lights():
    out = card_scene_lights(theater_card())
    assert out[COMFORT_ID] == ["light.theater_all"]
    assert out[DINNER_ID] == ["light.theater_all"]
    assert "scene.steel_blue" in out


async def test_expand_opens_groups_and_drops_excludes(theater):
    assert expand_lights(theater.hass, ["light.theater_all"], DEFAULT_EXCLUDE) == [*LEAVES, "light.lamp"]
    assert expand_lights(theater.hass, ["light.theater_all"], ["light.la*"]) == LEAVES


async def test_candidates_are_the_unreadable_scenes(theater):
    copies = theater.hass.data[DOMAIN]
    assert len(copies.candidates) == 4 and {COMFORT_ID, DINNER_ID} <= set(copies.candidates)
    assert copies.candidates[DINNER_ID].lights == [*LEAVES, "light.lamp"]


async def test_buttons_one_per_candidate_plus_all(theater):
    reg = er.async_get(theater.hass)
    ids = {e.entity_id for e in er.async_entries_for_config_entry(reg, theater.entry.entry_id)}
    assert len(ids) == 5
    states = [theater.hass.states.get(i) for i in ids]
    assert {s.attributes.get("source_scene") for s in states} == {*theater.hass.data[DOMAIN].candidates, None}


async def test_learn_keeps_values_and_writes_nothing(theater):
    hass: HomeAssistant = theater.hass
    before = theater.path.read_text()
    res = await hass.services.async_call(DOMAIN, "learn", {"scene": DINNER_ID}, blocking=True, return_response=True)
    assert res["copy_entity_id"] is None and res["config_id"] is None
    assert theater.path.read_text() == before  # scenes.yaml untouched
    copies = hass.data[DOMAIN]
    assert copies.learned(DINNER_ID)
    assert copies.recordings[DINNER_ID]["targets"]["light.floor"] == {"state": "off"}
    assert res["off_in_scene"] == ["light.floor"]
    # Learned values make the scene readable for matching
    from custom_components.color_light_manager.select import DATA_GROUPS

    assert DATA_GROUPS in hass.data and hass.data[DATA_GROUPS].source.targets(DINNER_ID) is not None
    # ▶ HA sends those values a command per light, from all off
    out = await hass.services.async_call(DOMAIN, "measure", {"scene": DINNER_ID, "copy": True}, blocking=True,
                                         return_response=True)
    assert out["commands"] == 5 and out["changed"] == 4  # the 5 learned lights; the floor was already off
    for eid, vals in DINNER.items():
        st = hass.states.get(eid)
        assert (st.state == "off") if vals is None else (st.attributes["brightness"] == vals["brightness"]), eid


async def test_play_and_record_writes_a_copy(theater):
    hass: HomeAssistant = theater.hass
    hass.data[DOMAIN].options["write_copies"] = True
    hass.states.async_set("light.theater_all", "on", hass.states.get("light.theater_all").attributes)
    res = await hass.services.async_call(
        DOMAIN, "play_and_record", {"scene": DINNER_ID}, blocking=True, return_response=True
    )
    assert res["copy_entity_id"] is not None
    assert res["lights"] == sorted(LEAVES)
    assert res["skipped"] == ["light.lamp"]  # in the group, but the scene doesn't change it
    data = load_yaml(str(theater.path))
    entry = next(e for e in data if e.get("id") == copy_id(DINNER_ID))
    assert entry["entities"]["light.floor"] == {"state": "off"}  # found by the second pass
    assert res["off_in_scene"] == ["light.floor"]
    assert hass.states.get("light.lamp").state == "off"  # turned on for the second pass, put back
    assert entry["entities"]["light.riser"] == {
        "state": "on", "brightness": 30, "color_mode": "xy", "xy_color": [0.15, 0.06]
    }
    assert entry["entities"]["light.slats"]["color_temp_kelvin"] == 2700
    # The rest of scenes.yaml is kept, and a backup was made.
    assert any(e.get("id") == "steel" for e in data)
    assert (theater.path.parent / "scenes.yaml.bak-color-light-manager").exists()

    # The copy works: from all off it brings the lights back to Dinner.
    await hass.services.async_call("light", "turn_off", {"entity_id": LEAVES}, blocking=True)
    await hass.services.async_call("scene", "turn_on", {"entity_id": res["copy_entity_id"]}, blocking=True)
    await hass.async_block_till_done()
    for eid, vals in DINNER.items():
        st = hass.states.get(eid)
        if vals is None:
            assert st.state == "off"
        else:
            assert st.state == "on" and st.attributes["brightness"] == vals["brightness"], eid


async def test_rerecord_replaces_the_same_copy(theater):
    hass = theater.hass
    hass.data[DOMAIN].options["write_copies"] = True
    first = await hass.services.async_call(DOMAIN, "play_and_record", {"scene": COMFORT_ID},
                                           blocking=True, return_response=True)
    second = await hass.services.async_call(DOMAIN, "play_and_record", {"scene": COMFORT_ID},
                                            blocking=True, return_response=True)
    assert second["replaced"] is True
    assert first["copy_entity_id"] == second["copy_entity_id"]
    data = load_yaml(str(theater.path))
    assert sum(1 for e in data if e.get("id") == copy_id(COMFORT_ID)) == 1
    # The copy isn't a candidate itself.
    assert second["copy_entity_id"] not in hass.data[DOMAIN].candidates


async def test_measure_z2m_against_copy(theater):
    hass = theater.hass
    await hass.services.async_call(DOMAIN, "play_and_record", {"scene": COMFORT_ID}, blocking=True,
                                   return_response=True)
    z2m = await hass.services.async_call(DOMAIN, "measure", {"scene": COMFORT_ID}, blocking=True,
                                         return_response=True)
    ha = await hass.services.async_call(DOMAIN, "measure", {"scene": COMFORT_ID, "copy": True}, blocking=True,
                                        return_response=True)
    assert z2m["lights_reported"] == ha["lights_reported"] == len(COMFORT)
    # One broadcast vs five unicasts one after another.
    assert z2m["spread_ms"] < 15
    assert ha["spread_ms"] >= 3 * 30
    assert set(ha["per_light"]) == set(COMFORT)


async def test_measure_copy_before_recording_fails(theater):
    with pytest.raises(HomeAssistantError, match="hasn't been learned"):
        await theater.hass.services.async_call(DOMAIN, "measure", {"scene": DINNER_ID, "copy": True},
                                               blocking=True, return_response=True)


async def test_scene_without_card_needs_lights(theater):
    hass = theater.hass
    hass.states.async_set("scene.other_z2m", "unknown", {"friendly_name": "Other"})
    with pytest.raises(HomeAssistantError, match="Give the lights"):
        await hass.services.async_call(DOMAIN, "play_and_record", {"scene": "scene.other_z2m"},
                                       blocking=True, return_response=True)


async def test_unreported_lights_are_skipped(theater):
    """A light in the card that the scene doesn't touch isn't put in the copy, unless asked."""
    hass = theater.hass
    res = await hass.services.async_call(
        DOMAIN, "play_and_record", {"scene": DINNER_ID, "lights": ["light.theater_all"]},
        blocking=True, return_response=True,
    )
    assert "light.lamp" not in res["lights"] and res["skipped"] == ["light.lamp"]
    res = await hass.services.async_call(
        DOMAIN, "play_and_record",
        {"scene": DINNER_ID, "lights": ["light.theater_all"], "include_unreported": True},
        blocking=True, return_response=True,
    )
    assert "light.lamp" in res["lights"] and res["skipped"] == []


async def test_record_button_notifies(theater):
    hass = theater.hass
    reg = er.async_get(hass)
    button = next(e.entity_id for e in er.async_entries_for_config_entry(reg, theater.entry.entry_id)
                  if e.unique_id.endswith(DINNER_ID))
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    st = hass.states.get(button)
    assert st.attributes["learned"] is True
    assert st.attributes["recorded_lights"] == 5


async def test_copy_name_drops_z2m_group(hass):
    reg = er.async_get(hass)
    reg.async_get_or_create("scene", "mqtt", "x1", suggested_object_id="theater_lighting_all_4_theater_scene_dinner")
    hass.states.async_set(DINNER_ID, "unknown", {"friendly_name": "Theater_Lighting_All Theater_Scene_Dinner"})
    assert copy_name(hass, DINNER_ID) == "Theater Scene Dinner (HA)"
    hass.states.async_set("scene.x", "unknown", {"friendly_name": "Movie_Night"})
    assert copy_name(hass, "scene.x") == "Movie Night (HA)"


async def test_remove_copies(theater, hass_ws_client):
    hass = theater.hass
    hass.data[DOMAIN].options["write_copies"] = True
    await hass.services.async_call(DOMAIN, "learn", {"scene": COMFORT_ID}, blocking=True, return_response=True)
    assert hass.data[DOMAIN].copy_entity_id(COMFORT_ID)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/copies/remove"})
    msg = await client.receive_json()
    assert msg["success"]
    await hass.async_block_till_done()
    assert hass.data[DOMAIN].copy_entity_id(COMFORT_ID) is None
    assert hass.data[DOMAIN].learned(COMFORT_ID)  # the values stay
    from homeassistant.util.yaml import load_yaml

    assert [e["id"] for e in load_yaml(str(theater.path))] == ["steel"]
