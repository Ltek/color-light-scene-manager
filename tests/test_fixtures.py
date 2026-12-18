"""Fixture Profiles: device types, adjust(), rules from the device registry, overrides, sending and matching."""

from __future__ import annotations

import pytest

from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.color_light_manager.apply import turn_on_data
from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.fixtures import adjust, clean_props, device_type, matches
from custom_components.color_light_manager.select import DATA_GROUPS


def test_device_type():
    assert device_type({"supported_color_modes": ["xy", "color_temp"]}) == "RGBCCT"
    assert device_type({"supported_color_modes": ["rgbww"]}) == "RGBCCT"
    assert device_type({"supported_color_modes": ["rgbw"]}) == "RGBW"
    assert device_type({"supported_color_modes": ["hs"]}) == "RGB"
    assert device_type({"supported_color_modes": ["color_temp"]}) == "CCT"
    assert device_type({"supported_color_modes": ["brightness"]}) == "Dimmer"
    assert device_type({"supported_color_modes": ["onoff"]}) == "On/off"


def test_adjust_and_send():
    p = {"kelvin_min": 2200, "kelvin_offset": 100, "brightness_floor": 30, "no_transition": True,
         "gain_r": 1.0, "gain_g": 0.8, "gain_b": 1.0}
    out = adjust({"color_temp_kelvin": 2000, "brightness": 1, "transition": 2}, p)
    assert out == {"color_temp_kelvin": 2200, "brightness": 30}  # offset, then clamped; floor; no transition
    assert adjust({"brightness": 255}, p)["brightness"] == 255
    assert adjust({"rgb_color": [200, 200, 200]}, p)["rgb_color"] == [200, 160, 200]
    assert adjust({"rgb_color": [255, 100, 0]}, {"gain_r": 1.5})["rgb_color"] == [255, 67, 0]  # scaled back
    # The Send Method: a white sent as xy, with the gains on the converted colour
    d = turn_on_data({"state": "on", "brightness": 100, "color_mode": "color_temp", "color_temp_kelvin": 2700},
                     {"white": "xy", "gain_b": 0.5})
    assert "xy_color" in d and "color_temp_kelvin" not in d
    plain = turn_on_data({"state": "on", "color_temp_kelvin": 2700}, {"white": "xy"})
    assert d["xy_color"] != plain["xy_color"]
    assert matches({"manufacturer": "Gledopto", "model": "M"}, {"manufacturer": "gledopto", "model": "m"})
    assert not matches({"manufacturer": "Gledopto", "model": "M"}, {"manufacturer": "Gledopto", "model": "N"})
    assert not matches({}, {"manufacturer": "x"})
    assert clean_props({"white": "kelvin", "effect_separate": False, "gain_r": 1}) == {}
    assert clean_props({"white": "kelvin", "effect_separate": False}, override=True) == {"white": "kelvin", "effect_separate": False}


@pytest.fixture
async def gledopto(theater):
    """tray_1 and riser are Gledopto RGB+CCT (pro) controllers."""
    hass = theater.hass
    dreg, ereg = dr.async_get(hass), er.async_get(hass)
    for eid in ("light.tray_1", "light.riser"):
        dev = dreg.async_get_or_create(config_entry_id=theater.entry.entry_id, identifiers={("test", eid)},
                                       manufacturer="Gledopto", model="Zigbee LED Controller RGB+CCT (pro)")
        ereg.async_update_entity(eid, device_id=dev.id)
    await hass.async_block_till_done()
    lights = hass.data[f"{DOMAIN}_lights"]
    lights._info = lights._eff = None
    return lights


async def test_builtin_profile_rules_and_overrides(theater, gledopto):
    lights = gledopto
    assert [p["id"] for p in lights.profiles] == ["gledopto_rgbcct_pro"]
    eff = lights.effective()
    assert eff["light.tray_1"] == {"white": "xy", "effect_separate": True}
    assert "light.slats" not in eff
    st = lights.lights_state()
    assert st["light.tray_1"]["profile"] == "gledopto_rgbcct_pro" and st["light.tray_1"]["profile_how"] == "rule"
    assert st["light.tray_1"]["device_type"] == "RGBCCT"
    # A light's own setting overrides one property; one equal to the profile's isn't kept.
    await lights.async_set_overrides("light.tray_1", {"white": "kelvin"})
    assert lights.effective()["light.tray_1"] == {"effect_separate": True}
    await lights.async_set_overrides("light.tray_1", {"white": "xy"})
    assert "light.tray_1" not in lights.methods
    # Picked by hand: none, then back to the rules.
    await lights.async_assign("light.riser", "none")
    assert "light.riser" not in lights.effective()
    await lights.async_assign("light.riser", None)
    assert lights.effective()["light.riser"]["white"] == "xy"
    # A profile with no rule covers only lights picked by hand.
    p = await lights.async_save_profile({"name": "Warm strips", "props": {"kelvin_max": 3000}})
    await lights.async_assign("light.slats", p["id"])
    assert lights.effective()["light.slats"] == {"kelvin_max": 3000}
    assert {x["id"]: x["lights"] for x in lights.profiles_state()} == {"gledopto_rgbcct_pro": 2, "warm_strips": 1}
    await lights.async_delete_profile(p["id"])
    assert "light.slats" not in lights.effective() and "light.slats" not in lights.assigned


async def test_sending_and_matching_go_through_the_profile(theater, gledopto):
    hass = theater.hass
    lights = gledopto
    await lights.async_save_profile({"id": "gledopto_rgbcct_pro", "name": "Gledopto RGB+CCT (pro)",
                                     "match": {"manufacturer": "Gledopto", "model": "Zigbee LED Controller RGB+CCT (pro)"},
                                     "props": {"white": "kelvin", "brightness_floor": 40}})
    sent = []

    async def _capture(call):
        sent.append(dict(call.data))

    hass.services.async_register("light", "turn_on", _capture)
    await hass.services.async_call(DOMAIN, "turn_on", {"lights": ["light.tray_1", "light.slats"], "brightness": 1},
                                   blocking=True)
    by = {tuple(d["entity_id"]): d for d in sent}
    assert by[("light.tray_1",)]["brightness"] == 40 and by[("light.slats",)]["brightness"] == 1

    # Matching: a scene asks for brightness 1; the Gledopto light was sent (and reports) 40: still a match.
    m = hass.data[DATA_GROUPS]
    g = await m.async_save_group({"name": "T", "members": ["light.tray_1"], "scenes": ["scene.steel_blue"]})
    m.source._by_id["steel"] = {"light.tray_1": {"state": "on", "brightness": 1}}
    hass.states.async_set("light.tray_1", "on", {"brightness": 40})
    assert g.check_scene("scene.steel_blue").ok
    hass.states.async_set("light.tray_1", "on", {"brightness": 1})
    assert not g.check_scene("scene.steel_blue").ok


async def test_page_commands(theater, gledopto, hass_ws_client):
    client = await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        return await client.receive_json()

    st = (await call("state"))["result"]
    assert st["light_info"]["light.riser"]["profile"] == "gledopto_rgbcct_pro"
    assert st["fixture_profiles"][0]["lights"] == 2
    r = (await call("lights/override", lights=["light.riser", "light.slats"], patch={"effect_separate": False}))["result"]
    assert r["light_info"]["light.riser"]["overrides"] == {"effect_separate": False}
    assert r["light_info"]["light.slats"]["overrides"] == {}  # equal to its (no) profile's default
    r = (await call("fixtures/save", profile={"name": "CCT", "match": {"device_type": "CCT"}, "props": {"white": "kelvin"}}))
    assert r["success"] and r["result"]["saved_profile"] == "cct"
    assert (await call("fixtures/assign", lights=["light.slats"], profile="cct"))["success"]
    assert (await call("fixtures/preview", lights=["light.slats"], value={"brightness": 100}, props={"light.slats": {"gain_r": 0.5}}))["success"]


def test_z2m_device_summary():
    from custom_components.color_light_manager.z2m import device_summary

    d = device_summary({"ieee_address": "0xF0D1B80000072AEB", "friendly_name": "Deck strip", "model_id": "FLEX RGBW",
                        "manufacturer": "LEDVANCE", "software_build_id": "1.2",
                        "definition": {"model": "4052899926110", "vendor": "OSRAM", "description": "Flex RGBW",
                                       "exposes": [{"type": "light", "features": [
                                           {"name": "state"}, {"name": "brightness"},
                                           {"name": "color_temp", "value_min": 153, "value_max": 526}, {"name": "color_xy"}]}]}})
    assert d["ieee"] == "0xf0d1b80000072aeb" and d["zigbee_model"] == "FLEX RGBW" and d["vendor"] == "OSRAM"
    assert d["kelvin"] == [1901, 6536] and "color_xy" in d["features"]
    assert device_summary({"ieee_address": "0x1", "definition": {"exposes": [{"type": "switch"}]}}) is None
    assert device_summary({"ieee_address": "0x2", "type": "Coordinator"}) is None


async def test_most_specific_rule_and_light_kinds(theater, gledopto):
    lights = gledopto
    # A broad rule saved after the specific one doesn't take its lights; a narrower one does, whatever the order
    await lights.async_save_profile({"name": "Any Gledopto", "match": {"manufacturer": "Gledopto"}, "props": {"no_transition": True}})
    assert lights.lights_state()["light.tray_1"]["profile"] == "gledopto_rgbcct_pro"
    lights.profiles.reverse()
    lights._eff = None
    assert lights.lights_state()["light.tray_1"]["profile"] == "gledopto_rgbcct_pro"
    kinds = {(k["manufacturer"], k["model"]): k for k in lights.light_kinds()}
    k = kinds[("Gledopto", "Zigbee LED Controller RGB+CCT (pro)")]
    assert sorted(k["lights"]) == ["light.riser", "light.tray_1"] and k["covered"] and k["profiles"] == ["gledopto_rgbcct_pro"]
    assert k["name"] == "Gledopto Zigbee LED Controller RGB+CCT (pro)"
