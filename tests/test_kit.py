"""Runs the scene timing test kit's script against the integration (when the kit is on this machine)."""

from __future__ import annotations

from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml

KIT = Path("/shared/user/code/_tests/clm-scene-timing/script-test.yaml")
pytestmark = pytest.mark.skipif(not KIT.exists(), reason="test kit not on this machine")


@pytest.fixture
async def kit(theater):
    hass: HomeAssistant = theater.hass
    items: list[dict] = []
    hass.states.async_set("todo.test_scenes", "0")

    async def add_item(call: ServiceCall):
        items.append({"summary": call.data["item"], "description": call.data.get("description")})

    async def get_items(call: ServiceCall):
        return {"todo.test_scenes": {"items": list(reversed(items))}}

    hass.services.async_register("todo", "add_item", add_item)
    hass.services.async_register("todo", "get_items", get_items, supports_response=SupportsResponse.ONLY)
    assert await async_setup_component(hass, "persistent_notification", {})
    assert await async_setup_component(hass, "script", {"script": {"clm_scene_timing_test": load_yaml(str(KIT))}})

    async def run(part: str, **extra):
        await hass.services.async_call("script", "clm_scene_timing_test", {"part": part, **extra}, blocking=True)
        await hass.async_block_till_done()

    return hass, items, run


async def test_kit_runs_every_part(kit):
    hass, items, run = kit
    await run("check")
    assert items[-1]["summary"].endswith("1 check: 4 scene(s) to copy"), items[-1]
    assert "light.tray_1" in items[-1]["description"]

    await run("c1")  # before recording: the copy is missing, and says so
    assert "HA copy missing" in items[-1]["summary"], items[-1]

    await run("record")
    recs = [i for i in items if " 2 recorded " in i["summary"]]
    assert len(recs) == 4, [i["summary"] for i in items]
    assert "5 lights" in recs[0]["summary"] and "Recorded: " in recs[0]["description"]

    await run("c4")
    line = items[-1]["summary"]
    assert "6 Dinner: Z2M" in line and "HA " in line and "missing" not in line, line
    assert "HA order: " in items[-1]["description"]

    await run("mark_ok", about="c4")
    assert items[-1]["summary"] == "✓ Pass: 6 Dinner"
    await run("mark_no", about="record")
    assert items[-1]["summary"] == "✗ Fail: 2 record"

    await run("report")
    assert any("6 Dinner" in i["summary"] for i in items)


async def test_kit_rounds(kit, monkeypatch):
    hass, items, run = kit
    await run("record")
    n = len(items)
    await run("rounds")
    rounds = [i["summary"] for i in items[n:]]
    assert len(rounds) == 12, rounds
    assert all("—" not in r for r in rounds), rounds
