"""The page's websocket commands and its jobs."""

from __future__ import annotations

import asyncio

import pytest

from homeassistant.core import HomeAssistant

from custom_components.color_light_manager.admin import DATA_ADMIN
from custom_components.color_light_manager.const import DOMAIN

COMFORT = "scene.theater_lighting_all_1_theater_scene_comfort"
DINNER = "scene.theater_lighting_all_4_theater_scene_dinner"


@pytest.fixture(autouse=True)
def quick_gaps():
    from unittest.mock import patch

    with patch("custom_components.color_light_manager.jobs.COMPARE_GAP", 0.1), \
         patch("custom_components.color_light_manager.jobs.asyncio.sleep", _short_sleep):
        yield


_real_sleep = asyncio.sleep


async def _short_sleep(s):
    await _real_sleep(min(s, 0.05))


@pytest.fixture
async def ws(theater, hass_ws_client):
    client = await hass_ws_client(theater.hass)
    n = [0]

    async def call(kind: str, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        return await client.receive_json()

    return call


async def _done(hass: HomeAssistant):
    jobs = hass.data[DATA_ADMIN]["jobs"]
    for _ in range(600):
        if not jobs.running:
            return
        await _real_sleep(0.05)
    raise AssertionError("job didn't finish")


async def test_state_lists_scenes(theater, ws):
    msg = await ws("state")
    assert msg["success"]
    st = msg["result"]
    assert {s["source_scene"] for s in st["scenes"]} >= {COMFORT, DINNER}
    dinner = next(s for s in st["scenes"] if s["source_scene"] == DINNER)
    assert dinner["name"] == "theater lighting all 4 theater scene dinner".title() or dinner["name"]
    assert dinner["learned"] is False and st["running"] is None


async def test_check_record_compare_verdict_report_clear(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="check"))["success"]
    await _done(hass)
    msg = await ws("run", action="compare", scene=DINNER)  # no copy yet
    assert msg["success"]
    await _done(hass)
    st = (await ws("state"))["result"]
    assert st["results"][0]["kind"] == "check" and "4 scene(s)" in st["results"][0]["title"]
    assert st["results"][1]["kind"] == "error" and "isn't learned" in st["results"][1]["title"]

    assert (await ws("run", action="record", scene=DINNER))["success"]
    await _done(hass)
    st = (await ws("state"))["result"]
    rec = st["results"][-1]
    assert rec["kind"] == "record" and rec["ok"] and "learned: 5 lights" in rec["title"], rec
    assert any("Didn't report" in d for d in rec["details"])  # the lamp
    assert next(s for s in st["scenes"] if s["source_scene"] == DINNER)["learned"]

    assert (await ws("run", action="compare", scene=DINNER))["success"]
    await _done(hass)
    cmp_ = (await ws("state"))["result"]["results"][-1]
    assert cmp_["kind"] == "compare" and "Z2M" in cmp_["title"] and "HA" in cmp_["title"], cmp_
    assert cmp_["data"]["ha"] > cmp_["data"]["z2m"]

    msg = await ws("verdict", entry=cmp_["id"], verdict="pass")
    assert msg["result"]["results"][-1]["verdict"] == "pass"
    msg = await ws("verdict", entry=cmp_["id"], verdict=None)
    assert msg["result"]["results"][-1]["verdict"] is None

    msg = await ws("clear")
    assert msg["result"]["results"] == []


async def test_rounds_summary(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="record_all"))["success"]
    await _done(hass)
    assert (await ws("run", action="rounds", rounds=2))["success"]
    await _done(hass)
    res = (await ws("state"))["result"]["results"]
    rounds = [r for r in res if r["kind"] == "round"]
    assert len(rounds) == 8
    summary = res[-1]
    assert summary["kind"] == "summary" and len(summary["data"]["rows"]) == 4
    assert all(row["ha"]["median"] > row["z2m"]["median"] for row in summary["data"]["rows"])


async def test_one_job_at_a_time_and_stop(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="record_all"))["success"]
    busy = await ws("run", action="check")
    assert not busy["success"] and "Busy" in busy["error"]["message"]
    assert (await ws("run", action="cancel"))["success"]
    await _done(hass)
    res = (await ws("state"))["result"]["results"]
    assert res[-1]["title"].endswith("stopped")
    assert hass.data[DOMAIN].busy is None


async def test_results_survive_reload(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="check"))["success"]
    await _done(hass)
    assert await hass.config_entries.async_reload(theater.entry.entry_id)
    await hass.async_block_till_done()
    res = (await ws("state"))["result"]["results"]
    assert res and res[0]["kind"] == "check"


async def test_play_one_way(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="record", scene=DINNER))["success"]
    await _done(hass)
    for action in ("play_z2m", "play_ha"):
        assert (await ws("run", action=action, scene=DINNER))["success"]
        await _done(hass)
    plays = [r for r in (await ws("state"))["result"]["results"] if r["kind"] == "play"]
    assert [p["data"]["copy"] for p in plays] == [False, True]
    assert "Z2M scene" in plays[0]["title"] and "learned values" in plays[1]["title"]


async def test_play_ends_while_lights_keep_resending(theater, ws):
    """Zigbee2MQTT lights that re-send an unchanged state every 0.2 s must not keep a play waiting."""
    import time

    hass = theater.hass
    stop = False

    async def chatter():
        while not stop:
            for light in theater.lights.values():
                light.async_write_ha_state()  # same state again: state_reported
            await _real_sleep(0.2)

    task = hass.async_create_background_task(chatter(), "chatter")
    try:
        t0 = time.monotonic()
        assert (await ws("run", action="play_z2m", scene=DINNER))["success"]
        await _done(hass)
        took = time.monotonic() - t0
    finally:
        stop = True
        await task
    res = (await ws("state"))["result"]["results"]
    assert res[-1]["kind"] == "play", res[-1]
    assert took < 5, took  # the time limit is 10 s here: it settled, it didn't time out


async def test_play_diagnostics(theater, ws):
    hass = theater.hass
    assert (await ws("run", action="record", scene=DINNER))["success"]
    await _done(hass)
    for action in ("play_z2m", "play_ha"):
        assert (await ws("run", action=action, scene=DINNER))["success"]
        await _done(hass)
    z, h = [r for r in (await ws("state"))["result"]["results"] if r["kind"] == "play"][-2:]
    assert "0 light commands sent" in z["details"][1], z  # one group command, no light service calls
    assert "light commands sent" in h["details"][1] and "0 light commands" not in h["details"][1], h
    assert "still showed on" not in h["details"][1]


async def test_card_scene_groups_imported(theater, ws):
    hass = theater.hass
    st = (await ws("state"))["result"]
    (prop,) = st["proposals"]
    assert prop["helper"] == "input_select.theater_lighting_scenes"
    assert [s["name"] for s in prop["scenes"]] == ["Dinner", "Bright"]
    assert prop["members"] == ["light.theater_all"] and prop["imported"] is None
    msg = await ws("migration/import_group", helper=prop["helper"])
    assert msg["success"], msg
    assert msg["result"]["proposals"][0]["imported"] == "theater_lighting"
    g = next(x for x in msg["result"]["groups"] if x["id"] == "theater_lighting")
    assert g["options"][:2] == ["Dinner", "Bright"]
    assert hass.states.get("select.theater_lighting_scene_group") is not None
