"""Config flow, options, and rescanning when a dashboard changes."""

from __future__ import annotations

from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.color_light_manager.const import DOMAIN

from .conftest import dashboard, theater_card


async def test_config_flow_single_entry(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT


async def test_options_split_exclude_lines(theater):
    hass = theater.hass
    flow = await hass.config_entries.options.async_init(theater.entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {"scenes_file": "scenes.yaml", "exclude": "*_lv\n\n light.stormaudio \n", "settle_seconds": 1.5,
         "timeout_seconds": 20},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert theater.entry.options["exclude"] == ["*_lv", "light.stormaudio"]
    await hass.async_block_till_done()
    assert hass.data[DOMAIN].settle == 1.5


async def test_dashboard_change_rescans(theater):
    hass = theater.hass
    copies = hass.data[DOMAIN]
    card = theater_card()
    card["scenes"] = []
    card["presets"] = card["presets"][:1]  # only Dinner left
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    hass.data[LOVELACE_DATA].dashboards[None].config = dashboard(card)
    hass.bus.async_fire("lovelace_updated", {"url_path": None})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await hass.async_block_till_done()
    assert list(copies.candidates) == ["scene.theater_lighting_all_4_theater_scene_dinner"]
    buttons = [s for s in hass.states.async_all("button") if s.attributes.get("source_scene")]
    assert [b.attributes["source_scene"] for b in buttons] == ["scene.theater_lighting_all_4_theater_scene_dinner"]
