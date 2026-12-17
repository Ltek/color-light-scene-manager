"""The card's websocket commands (any logged-in user), the select's scene list, and the card file."""

from __future__ import annotations

import asyncio

from homeassistant.core import HomeAssistant

from custom_components.color_light_manager import card as card_mod
from custom_components.color_light_manager.const import CARD_FILE, DOMAIN
from custom_components.color_light_manager.select import DATA_GROUPS

DINNER = "scene.theater_lighting_all_4_theater_scene_dinner"
COMFORT = "scene.theater_lighting_all_1_theater_scene_comfort"
SELECT = "select.theater_scene_group"


async def _group(hass: HomeAssistant):
    g = await hass.data[DATA_GROUPS].async_save_group(
        {"name": "Theater", "members": ["light.theater_all"], "scenes": [DINNER, COMFORT]})
    await hass.async_block_till_done()
    return g


async def test_select_lists_its_scenes(theater):
    await _group(theater.hass)
    assert theater.hass.states.get(SELECT).attributes["scenes"] == [DINNER, COMFORT]


async def test_card_subscribe_as_a_non_admin(theater, hass_ws_client, hass_read_only_access_token):
    hass = theater.hass
    await _group(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/card/subscribe"})
    assert (await client.receive_json())["success"]
    first = (await client.receive_json())["event"]
    assert first["ready"] is True
    g = first["groups"][0]
    assert g["entity_id"] == SELECT and g["scenes"] == [DINNER, COMFORT]
    assert "light.tray_1" in g["lights"] and "light.theater_all" not in g["lights"]
    assert first["favorites"] == [] and first["methods"] == {}

    # A non-admin adds a favorite: answered with the list, and every subscriber gets it.
    await client.send_json({"id": 2, "type": f"{DOMAIN}/card/favorites/add", "name": "Teal",
                            "value": {"rgb_color": [0, 128, 128]}})
    msgs = [await client.receive_json() for _ in range(2)]
    res = next(m for m in msgs if m.get("id") == 2 and m["type"] == "result")
    assert res["success"] and res["result"]["favorites"][0]["name"] == "Teal"
    ev = next(m for m in msgs if m["type"] == "event")
    assert ev["event"]["favorites"][0]["value"] == {"rgb_color": [0, 128, 128]}
    fid = res["result"]["favorites"][0]["id"]
    await client.send_json({"id": 3, "type": f"{DOMAIN}/card/favorites/delete", "favorite": fid})
    msgs = [await client.receive_json() for _ in range(2)]
    assert next(m for m in msgs if m.get("id") == 3 and m["type"] == "result")["result"]["favorites"] == []

    # The page's commands stay admin-only.
    await client.send_json({"id": 4, "type": f"{DOMAIN}/state"})
    assert not (await client.receive_json())["success"]


async def test_card_hears_send_methods_and_last_colours(theater, hass_ws_client):
    hass = theater.hass
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/card/subscribe"})
    await client.receive_json()
    await client.receive_json()
    lights = hass.data[f"{DOMAIN}_lights"]
    await lights.async_set_method("light.riser", "xy", False)
    ev = (await client.receive_json())["event"]
    assert ev["methods"] == {"light.riser": {"white": "xy"}}

    # Last colours change with every light: sent at most every COLORS_PUSH_DELAY.
    from unittest.mock import patch  # noqa: PLC0415

    with patch("custom_components.color_light_manager.lights.COLORS_PUSH_DELAY", 0.05):
        await hass.services.async_call("light", "turn_on", {"entity_id": "light.lamp", "color_temp_kelvin": 2700,
                                                           "brightness": 80}, blocking=True)
        ev = (await asyncio.wait_for(client.receive_json(), 5))["event"]
    assert ev["last_colors"]["light.lamp"]["color_temp_kelvin"] == 2700


async def test_turn_on_takes_rgbww(theater):
    hass = theater.hass
    await _group(hass)
    # rgbww is accepted (the card's RGBWW sliders); the fake lights ignore it, so only the call is checked.
    await hass.services.async_call(DOMAIN, "turn_on", {"group": SELECT, "lights": ["light.lamp"],
                                                       "rgbww_color": [0, 0, 0, 200, 100]}, blocking=True)


async def test_card_file_is_served_with_an_etag(tmp_path):
    path = card_mod.CARD_PATH
    assert path.name == CARD_FILE and path.is_file()
    body, etag = card_mod.card_file(path)
    assert body.startswith(b"// ===") and etag.startswith('"')
    from custom_components.color_light_manager.const import VERSION  # noqa: PLC0415

    assert f"// Version: v{VERSION}".encode() in body[:2000], "the card's version is the integration's"
    assert f'"v{VERSION}"'.encode() in body, "BUILD_NUMBER (minified)"
    assert card_mod.EDITOR_PATH.is_file() and b"__clscCore" in card_mod.EDITOR_PATH.read_bytes()[:3000]
    import gzip  # noqa: PLC0415

    assert gzip.decompress(card_mod.gz_file(path)) == body, "the .gz is this build's"
    # The www copy: written once, then left alone while unchanged.
    www = tmp_path / "www"
    assert card_mod.copy_to_www(str(www), path) is False  # www wasn't there: /local serves it from the next start
    assert (www / DOMAIN / CARD_FILE).read_bytes() == body
    assert card_mod.copy_to_www(str(www), path) is True


async def test_loader_imports_the_card_url():
    body, _ = card_mod.card_file(card_mod.LOADER_PATH)
    assert b'searchParams.get("card")' in body and b'customElements.get("color-light-scene-card")' in body


async def test_migration_shows_every_card_and_copies_send_methods(theater, hass_ws_client):
    """The Migration tab: each card with what it used; the cards' Send Methods are copied once asked."""
    from types import SimpleNamespace  # noqa: PLC0415

    from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415

    from .conftest import FakeDash, dashboard, theater_card  # noqa: PLC0415

    hass = theater.hass
    old = theater_card()
    old["entity_send_methods"] = {"light.riser": {"temperature_output_format": "rgbww", "effect_separate_call": True}}
    old["temperature_output_format"] = "xy"
    old["presets"].append({"id": "c", "mode": "color", "input_color_entity": "color.theater_blue"})
    new = {**theater_card(), "type": "custom:color-light-scene-card", "scene_group": SELECT, "title": "New"}
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={None: FakeDash(dashboard(old)), "dev": FakeDash(dashboard(new))})
    await _group(hass)
    from custom_components.color_light_manager.recorder import get_copies  # noqa: PLC0415

    await get_copies(hass).async_scan()
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/state"})
    st = (await client.receive_json())["result"]
    by = {c["dashboard"]: c for c in st["cards"]}
    o, n = by["lovelace"], by["dev"]
    assert o["type"] == "custom:color-light-manager-card" and o["helpers"] == ["input_select.theater_lighting_scenes"]
    assert o["color_entities"] == ["color.theater_blue"]
    assert o["methods_all"]["light.riser"] == {"white": "rgbww", "effect_separate": True}
    assert o["methods_all"]["light.tray_1"] == {"white": "xy"}  # the card default, for its other lights
    assert "light.riser" in o["methods_missing"]
    assert n["scene_group_ok"] is True and n["methods_all"] == {}

    await client.send_json({"id": 2, "type": f"{DOMAIN}/migration/import_methods"})
    res = (await client.receive_json())["result"]
    assert "light.riser" in res["imported_methods"]
    lights = hass.data[f"{DOMAIN}_lights"]
    assert lights.methods["light.riser"] == {"white": "rgbww", "effect_separate": True}
    assert lights.methods["light.tray_1"] == {"white": "xy"}
    assert not next(c for c in res["cards"] if c["dashboard"] == "lovelace")["methods_missing"]
    # Lights that already have one keep it.
    await lights.async_set_method("light.slats", "hs", False)
    await client.send_json({"id": 3, "type": f"{DOMAIN}/migration/import_methods"})
    await client.receive_json()
    assert lights.methods["light.slats"] == {"white": "hs"}


async def test_ha_scenes_listed_and_copied_into_a_draft(theater, hass_ws_client):
    hass = theater.hass
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/state"})
    st = (await client.receive_json())["result"]
    steel = next(s for s in st["ha_scenes"] if s["entity_id"] == "scene.steel_blue")
    assert steel["lights"] == 1
    await client.send_json({"id": 2, "type": f"{DOMAIN}/scenes/from_yaml", "entity_id": "scene.steel_blue"})
    d = (await client.receive_json())["result"]["draft"]
    assert d["name"] == "Steel Blue" and d["lights"]["light.floor"]["brightness"] == 255
    await client.send_json({"id": 3, "type": f"{DOMAIN}/scenes/from_yaml", "entity_id": DINNER})  # a Z2M scene: opaque
    assert not (await client.receive_json())["success"]


async def test_a_hand_made_group_with_the_same_scenes_replaces_the_helper(theater, hass_ws_client):
    from custom_components.color_light_manager.recorder import get_copies  # noqa: PLC0415

    hass = theater.hass
    await get_copies(hass).async_scan()
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/state"})
    prop = (await client.receive_json())["result"]["proposals"][0]
    assert prop["imported"] is None
    await hass.data[DATA_GROUPS].async_save_group({"name": "Mine", "members": ["light.theater_all"],
                                                    "scenes": [s["scene"] for s in prop["scenes"]] + [COMFORT]})
    await client.send_json({"id": 2, "type": f"{DOMAIN}/state"})
    p2 = (await client.receive_json())["result"]["proposals"][0]
    assert p2["imported"] == "mine" and p2["imported_how"] == "scenes"
    other = await hass.data[DATA_GROUPS].async_save_group({"name": "Other", "members": ["light.lamp"], "scenes": [COMFORT]})
    await client.send_json({"id": 3, "type": f"{DOMAIN}/migration/link_group", "helper": prop["helper"], "group": other.id})
    p3 = (await client.receive_json())["result"]["proposals"][0]
    assert p3["imported"] == "other" and p3["imported_how"] == "made"


async def test_card_and_editor_served_gzipped_with_etag(theater, hass_client_no_auth):
    from custom_components.color_light_manager.card import EDITOR_URL  # noqa: PLC0415
    from custom_components.color_light_manager.const import CARD_URL  # noqa: PLC0415

    client = await hass_client_no_auth()
    for url in (CARD_URL, EDITOR_URL):
        r = await client.get(url, headers={"Accept-Encoding": "gzip"}, auto_decompress=False)
        assert r.status == 200 and r.headers["Content-Encoding"] == "gzip", url
        r2 = await client.get(url, headers={"If-None-Match": r.headers["ETag"]})
        assert r2.status == 304
        r3 = await client.get(url, headers={"Accept-Encoding": "identity"})
        assert r3.status == 200 and "Content-Encoding" not in r3.headers and (await r3.text()).startswith("// ===")
