"""Color Light & Scene Manager (Ltek).

This early build holds the scene copies: it finds the scenes that Color Light Manager cards use but
Home Assistant can't read (Zigbee2MQTT scenes stored on the bulbs), and copies each one into
scenes.yaml with Play & record. `measure` times how in-step the lights start for any scene. The
page (sidebar → Color Lights & Scenes) runs all of it and keeps the results.
Rooms, the room scene select and matching come next.
"""

from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import (
    CoreState,
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, SERVICE_MEASURE, SERVICE_PLAY_AND_RECORD, SERVICE_SCAN
from .admin import DATA_ADMIN, async_remove_admin, async_setup_admin
from .jobs import Jobs
from .recorder import SceneCopies, get_copies
from .results import ResultsLog

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.BUTTON]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

RECORD_SCHEMA = vol.Schema(
    {
        vol.Required("scene"): cv.entity_id,
        vol.Optional("lights"): cv.entity_ids,
        vol.Optional("reset", default=True): cv.boolean,
        vol.Optional("name"): cv.string,
        vol.Optional("include_unreported", default=False): cv.boolean,
    }
)
MEASURE_SCHEMA = vol.Schema(
    {
        vol.Required("scene"): cv.entity_id,
        vol.Optional("copy", default=False): cv.boolean,
        vol.Optional("lights"): cv.entity_ids,
        vol.Optional("reset", default=True): cv.boolean,
        vol.Optional("transition"): vol.All(vol.Coerce(float), vol.Range(min=0, max=300)),
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def _record(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await get_copies(hass).async_play_and_record(
            d["scene"], lights=d.get("lights"), reset=d["reset"], name=d.get("name"),
            include_unreported=d["include_unreported"],
        )

    async def _measure(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await get_copies(hass).async_measure(
            d["scene"], copy=d["copy"], lights=d.get("lights"), reset=d["reset"],
            transition=d.get("transition"),
        )

    async def _scan(call: ServiceCall) -> ServiceResponse:
        copies = get_copies(hass)
        found = await copies.async_scan()
        return {"candidates": [copies.candidate_info(c.scene) | {"name": c.name} for c in found]}

    hass.services.async_register(
        DOMAIN, SERVICE_PLAY_AND_RECORD, _record, RECORD_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_MEASURE, _measure, MEASURE_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, SERVICE_SCAN, _scan, supports_response=SupportsResponse.OPTIONAL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    copies = SceneCopies(hass, dict(entry.options))
    await copies.async_load()
    hass.data[DOMAIN] = copies
    log = ResultsLog(hass)
    await log.async_load()
    await async_setup_admin(hass, Jobs(hass, copies, log))

    debouncer = Debouncer(hass, _LOGGER, cooldown=2.0, immediate=False, function=copies.async_scan)

    @callback
    def _changed(_event: Event | None = None) -> None:
        hass.async_create_task(debouncer.async_call())

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Dashboards and scenes are only all there once HA has started.
    if hass.state is CoreState.running:
        await copies.async_scan()
    else:
        entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _changed))
    entry.async_on_unload(hass.bus.async_listen("lovelace_updated", _changed))
    entry.async_on_unload(hass.bus.async_listen("call_service", _scene_reloaded(_changed)))
    entry.async_on_unload(debouncer.async_shutdown)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


def _scene_reloaded(cb):
    @callback
    def _on(event: Event) -> None:
        if event.data.get("domain") == "scene" and event.data.get("service") == "reload":
            cb()

    return _on


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        jobs = hass.data.get(DATA_ADMIN, {}).get("jobs")
        async_remove_admin(hass)
        if jobs is not None:
            await jobs.log.async_flush()
        hass.data.pop(DOMAIN, None)
    return ok

