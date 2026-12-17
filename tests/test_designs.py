"""Card designs: import from the dashboards, cards that share one, moving a card to a pointer, the card's read."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from homeassistant.components.lovelace.const import LOVELACE_DATA

from custom_components.color_light_manager.const import DOMAIN

from .conftest import theater_card


class SavingDash:
    def __init__(self, config):
        self.config = config
        self.saved = None

    async def async_load(self, force):
        return copy.deepcopy(self.config)

    async def async_save(self, config):
        self.saved = config
        self.config = copy.deepcopy(config)


def _house():
    return {"type": "custom:color-light-manager-card", "title": "House", "presets": [{"id": "l", "mode": "light",
            "target_entities": ["light.lamp"]}], "sections": [{"id": "s", "type": "buttons"}]}


def _dash(*cards, grid=None):
    sec = [{"type": "grid", "cards": [c]} for c in cards]
    if grid:
        sec[0]["cards"][0]["grid_options"] = grid
    return {"views": [{"title": "Theater", "path": "theater", "sections": sec}]}


async def _ws(theater, hass_ws_client, token=None):
    client = await hass_ws_client(theater.hass, token) if token else await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        while True:
            m = await client.receive_json()
            if m.get("id") == n[0] and m["type"] == "result":
                return m

    return call, client


async def test_import_shares_designs_and_move_writes_the_pointer(theater, hass_ws_client):
    hass = theater.hass
    th = theater_card()
    th["title"] = "Lights"
    wall = {**copy.deepcopy(th), "title": "Theater", "scale": 1.3, "card_start_expanded": False}  # only dashboard settings differ
    home = SavingDash(_dash(copy.deepcopy(th), _house(), grid={"columns": "full"}))
    wallpanel = SavingDash(_dash(wall))
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={None: home, "dashboard-wallpanel": wallpanel})
    call, _ = await _ws(theater, hass_ws_client)

    cards = (await call("designs/cards"))["result"]["design_cards"]
    assert len(cards) == 3 and all(c["design"] is None for c in cards)
    res = (await call("designs/import"))["result"]
    assert len(res["imported_designs"]["added"]) == 2  # the theater (shared by home + wallpanel) and the house
    by = {(c["dashboard"], c["title"]): c for c in res["design_cards"]}
    t_home, t_wall = by[("lovelace", "Lights")], by[("dashboard-wallpanel", "Theater")]
    assert t_home["design"] == t_wall["design"] and t_home["pointer"] is None
    tid = t_home["design"]
    design = (await call("designs/get", design=tid))["result"]["design"]
    assert "type" not in design["config"] and design["config"]["presets"] == th["presets"]
    assert design["imported_from"] == [{"dashboard": "lovelace", "view": "Theater"}, {"dashboard": "dashboard-wallpanel", "view": "Theater"}]

    # A card that changed since the page listed it isn't touched.
    bad = (await call("designs/move", url=None, path=t_home["path"], print="nope"))
    assert not bad["success"] and home.saved is None

    moved = (await call("designs/move", url=None, path=t_home["path"], print=t_home["print"]))["result"]["moved"]
    card = home.saved["views"][0]["sections"][0]["cards"][0]
    assert card == {"type": "custom:color-light-scene-card", "design": tid, "grid_options": {"columns": "full"}}
    assert moved["backup"].startswith("color_light_manager_backups/lovelace.lovelace.")
    backup = json.loads((theater.path.parent / moved["backup"]).read_text())
    assert backup["views"][0]["sections"][0]["cards"][0]["presets"] == th["presets"]  # the old config, kept
    assert home.saved["views"][0]["sections"][1]["cards"][0]["type"] == "custom:color-light-manager-card"  # others left

    # The wallpanel card keeps what it differs in as its own settings.
    await call("designs/move", url="dashboard-wallpanel", path=t_wall["path"], print=t_wall["print"])
    wcard = wallpanel.saved["views"][0]["sections"][0]["cards"][0]
    assert wcard == {"type": "custom:color-light-scene-card", "design": tid, "scale": 1.3, "title": "Theater",
                     "start_collapsed": True}
    cards = (await call("designs/cards"))["result"]["design_cards"]
    assert sum(1 for c in cards if c["pointer"] == tid and c["pointer_ok"]) == 2
    again = await call("designs/move", url=None, path=t_home["path"], print=next(
        c for c in cards if c["dashboard"] == "lovelace" and c["pointer"])["print"])
    assert not again["success"]  # already a pointer


async def test_designs_save_duplicate_rename_delete_and_the_card_read(theater, hass_ws_client, hass_read_only_access_token):
    call, _ = await _ws(theater, hass_ws_client)
    r = (await call("designs/save", design={"name": "Theater", "config": {"type": "x", "title": "T", "presets": []}}))["result"]
    assert r["saved_design"] == "theater" and r["design"]["config"] == {"title": "T", "presets": []}
    assert (await call("designs/duplicate", design="theater", name="Theater wall"))["result"]["saved_design"] == "theater_wall"
    await call("designs/rename", design="theater_wall", name="Wall")
    st = (await call("state"))["result"]
    assert [d["name"] for d in st["designs"]] == ["Theater", "Wall"]
    assert not (await call("designs/save", design={"name": "", "config": {}}))["success"]

    # Any logged-in user can read a design (the card) and hears when one changes; editing stays admin-only.
    ucall, client = await _ws(theater, hass_ws_client, hass_read_only_access_token)
    assert (await ucall("card/design", design="theater"))["result"]["config"]["title"] == "T"
    assert not (await ucall("card/design", design="nope"))["success"]
    assert not (await ucall("designs/save", design={"name": "x", "config": {}}))["success"]
    await client.send_json({"id": 99, "type": f"{DOMAIN}/card/subscribe"})
    await client.receive_json()
    first = (await client.receive_json())["event"]
    assert set(first["designs"]) == {"theater", "theater_wall"} and first["designs"]["theater_wall"]["name"] == "Wall"
    await call("designs/save", design={"id": "theater", "name": "Theater", "config": {"title": "T2"}})
    ev = (await client.receive_json())["event"]
    assert ev["designs"]["theater"]["updated"] != first["designs"]["theater"]["updated"]
    await call("designs/delete", design="theater_wall")
    assert "theater_wall" not in (await client.receive_json())["event"]["designs"]
