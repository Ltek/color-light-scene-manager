"""The Activity log: what's logged where, entries from scene starts / Off / Scene Group changes, merging, clear."""

from __future__ import annotations

from custom_components.color_light_manager import activity
from custom_components.color_light_manager.const import DOMAIN
from custom_components.color_light_manager.select import DATA_GROUPS

DINNER = "scene.theater_lighting_all_4_theater_scene_dinner"


async def test_activity_log(theater, hass_ws_client):
    hass = theater.hass
    client = await hass_ws_client(hass)
    n = [0]

    async def call(kind, **data):
        n[0] += 1
        await client.send_json({"id": n[0], "type": f"{DOMAIN}/{kind}", **data})
        m = await client.receive_json()
        return m.get("result", m)

    g = await hass.data[DATA_GROUPS].async_save_group({"name": "Theater", "members": ["light.theater_all"], "scenes": [DINNER]})
    await g.async_apply(DINNER, "card")
    await hass.async_block_till_done()
    await g.async_off()
    r = await call("activity/get")
    whats = [e["what"] for e in r["activity"]]
    assert any(w.startswith("Theater: ") and w.endswith(" started") for w in whats)
    assert "Theater: Off" in whats
    assert any("→" in w for w in whats), whats  # the Scene Group's scene changed (Info)
    assert r["activity_targets"]["log"]["trace"] is False and r["activity_targets"]["ha"]["error"] is True
    # Trace is off: nothing traced; on: every check is
    assert not [e for e in r["activity"] if e["cat"] == "trace"]
    await call("activity/targets", targets={"log": {"trace": True}})
    g.evaluate()
    r = await call("activity/get")
    assert [e for e in r["activity"] if e["cat"] == "trace" and "checked" in e["what"]]
    # The same entry within a minute adds to the count
    activity.error(hass, "Something", "failed")
    activity.error(hass, "Something", "failed")
    r = await call("activity/get")
    assert r["activity"][0]["what"] == "Something" and r["activity"][0]["count"] == 2
    # A failing page command is an Error
    await call("designs/delete", design="nope")
    r = await call("activity/get")
    assert r["activity"][0]["cat"] == "error" and "designs delete" in r["activity"][0]["what"]
    assert (await call("activity/clear"))["activity"] == []
