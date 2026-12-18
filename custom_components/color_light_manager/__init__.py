"""Color Light & Scene Manager (Ltek).

Scene Groups: a set of lights and the scenes that replace each other on them, with a select that says which
scene the group is in, worked out from what the lights are doing (groups.py). Scene copies: the scenes that
Color Light Manager cards use but Home Assistant can't read (Zigbee2MQTT scenes stored on the bulbs) are
copied into scenes.yaml with Play & record (recorder.py). The page (sidebar → Color Lights & Scenes) runs
both.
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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.typing import ConfigType

from .const import CONF_Z2M_BASE, DOMAIN, SERVICE_MEASURE, SERVICE_PLAY_AND_RECORD, SERVICE_SCAN
from .admin import DATA_ADMIN, async_remove_admin, async_setup_admin
from .jobs import Jobs
from .builder import BuiltScenes
from .groups import SceneGroupManager
from .lights import LightSettings
from .recorder import SceneCopies, get_copies
from .results import ResultsLog
from .scene import DATA_BUILT
from .select import DATA_GROUPS
from .sources import ScenesYamlSource
from .z2m import DEFAULT_BASE, Z2M

_LOGGER = logging.getLogger(__name__)
DATA_LIGHTS = f"{DOMAIN}_lights"
PLATFORMS = [Platform.BUTTON, Platform.SCENE, Platform.SELECT]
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
GROUP = vol.Required("group")
LIGHT_FIELDS = {
    vol.Optional("brightness"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
    vol.Optional("brightness_pct"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
    vol.Optional("rgb_color"): vol.All(vol.ExactSequence((cv.byte,) * 3), vol.Coerce(list)),
    vol.Optional("xy_color"): vol.All(vol.ExactSequence((cv.small_float, cv.small_float)), vol.Coerce(list)),
    vol.Optional("hs_color"): vol.All(vol.ExactSequence((vol.Coerce(float), vol.Coerce(float))), vol.Coerce(list)),
    vol.Optional("rgbw_color"): vol.All(vol.ExactSequence((cv.byte,) * 4), vol.Coerce(list)),
    vol.Optional("rgbww_color"): vol.All(vol.ExactSequence((cv.byte,) * 5), vol.Coerce(list)),
    vol.Optional("color_temp_kelvin"): cv.positive_int,
    vol.Optional("effect"): cv.string,
    vol.Optional("transition"): vol.All(vol.Coerce(float), vol.Range(min=0, max=300)),
}
APPLY_SCHEMA = vol.Schema(
    {GROUP: cv.string, vol.Required("scene"): cv.string,
     vol.Optional("transition"): vol.All(vol.Coerce(float), vol.Range(min=0, max=300))}
)
OFF_SCHEMA = vol.Schema({GROUP: cv.string, vol.Optional("transition"): vol.All(vol.Coerce(float), vol.Range(min=0, max=300))})
TURN_ON_SCHEMA = vol.All(vol.Schema({vol.Optional("group"): cv.string, vol.Optional("lights"): cv.entity_ids, **LIGHT_FIELDS}),
                         cv.has_at_least_one_key("group", "lights"))
REEVALUATE_SCHEMA = vol.Schema({vol.Optional("group"): cv.string})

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
    from .card import async_register_card  # noqa: PLC0415

    await async_register_card(hass)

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

    for name in ("learn", SERVICE_PLAY_AND_RECORD):  # play_and_record: the first builds' name
        hass.services.async_register(
            DOMAIN, name, _record, RECORD_SCHEMA, supports_response=SupportsResponse.OPTIONAL
        )
    hass.services.async_register(
        DOMAIN, SERVICE_MEASURE, _measure, MEASURE_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, SERVICE_SCAN, _scan, supports_response=SupportsResponse.OPTIONAL)

    def _groups() -> SceneGroupManager:
        if (m := hass.data.get(DATA_GROUPS)) is None:
            raise HomeAssistantError("Color Light & Scene Manager isn't set up")
        return m

    def _source(call: ServiceCall) -> str:
        return "card" if call.context.user_id else "automation"

    async def _apply(call: ServiceCall) -> None:
        m = _groups()
        g = m.group_for(call.data["group"])
        await g.async_apply(m.resolve_scene(g, call.data["scene"]), _source(call), call.data.get("transition"))

    async def _off(call: ServiceCall) -> None:
        await _groups().group_for(call.data["group"]).async_off(call.data.get("transition"))

    async def _turn_on(call: ServiceCall) -> None:
        data = {k: v for k, v in call.data.items() if k not in ("group", "lights")}
        if call.data.get("group"):
            await _groups().group_for(call.data["group"]).async_turn_on(data, call.data.get("lights"))
            return
        from .cards import expand_lights  # noqa: PLC0415

        m = _groups()  # any lights: each with its Fixture Profile
        ids = expand_lights(hass, call.data["lights"], [])
        if ids:
            await m.async_lights_on(ids, data)

    async def _reevaluate(call: ServiceCall) -> None:
        m = _groups()
        await m.source.async_refresh()
        for g in ([m.group_for(call.data["group"])] if call.data.get("group") else m.groups.values()):
            g.evaluate()

    hass.services.async_register(DOMAIN, "apply", _apply, APPLY_SCHEMA)
    hass.services.async_register(DOMAIN, "off", _off, OFF_SCHEMA)
    hass.services.async_register(DOMAIN, "turn_on", _turn_on, TURN_ON_SCHEMA)
    hass.services.async_register(DOMAIN, "reevaluate", _reevaluate, REEVALUATE_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from . import activity  # noqa: PLC0415

    await activity.async_load(hass)
    copies = SceneCopies(hass, dict(entry.options))
    await copies.async_load()
    hass.data[DOMAIN] = copies
    log = ResultsLog(hass)
    await log.async_load()
    lights = LightSettings(hass)
    await lights.async_load()
    hass.data[DATA_LIGHTS] = lights
    source = ScenesYamlSource(hass, lambda: copies.scenes_path, lambda: copies.recordings,
                              lambda: hass.data.get(DATA_BUILT))
    groups = SceneGroupManager(hass, source)
    await groups.async_load()
    z2m = Z2M(hass, entry.options.get(CONF_Z2M_BASE) or DEFAULT_BASE)
    await z2m.async_start()
    groups.z2m = z2m
    lights.z2m = z2m
    groups.methods_fn = lights.effective
    groups.light_note_fn = lights.note
    built = BuiltScenes(hass, lambda: groups.z2m, lights.effective)
    await built.async_load()
    hass.data[DATA_BUILT] = built
    entry.async_on_unload(z2m.stop)
    entry.async_on_unload(z2m.on_change(lambda: [g.evaluate() for g in groups.groups.values()] and None))
    entry.async_on_unload(z2m.on_change(lambda: lights._registry_changed(None)))

    @callback
    def _devices_changed(_event: Event) -> None:
        z2m.rematch()

    entry.async_on_unload(hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _devices_changed))
    hass.data[DATA_GROUPS] = groups
    from .designs import Designs  # noqa: PLC0415

    designs = Designs(hass)
    await designs.async_load()
    await async_setup_admin(hass, Jobs(hass, copies, log), groups, built, lights, designs)

    debouncer = Debouncer(hass, _LOGGER, cooldown=2.0, immediate=False, function=copies.async_scan)

    @callback
    def _changed(_event: Event | None = None) -> None:
        hass.async_create_task(debouncer.async_call())

    scenes_debouncer = Debouncer(hass, _LOGGER, cooldown=1.5, immediate=False,
                                 function=groups.async_scenes_reloaded)

    @callback
    def _scenes_changed(_event: Event | None = None) -> None:
        _changed()
        hass.async_create_task(scenes_debouncer.async_call())

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Dashboards and scenes are only all there once HA has started.
    @callback
    def _started(_event: Event | None = None) -> None:
        groups.start()
        lights.start()
        _scenes_changed()

    entry.async_on_unload(lights.stop)
    if hass.state is CoreState.running:
        await copies.async_scan()
        groups.start()
        lights.start()
    else:
        entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _started))
    entry.async_on_unload(groups.stop)
    entry.async_on_unload(hass.bus.async_listen("lovelace_updated", _changed))
    entry.async_on_unload(hass.bus.async_listen("call_service", _scene_reloaded(_scenes_changed)))
    entry.async_on_unload(debouncer.async_shutdown)
    entry.async_on_unload(scenes_debouncer.async_shutdown)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    from .card import SIGNAL_CARD_RELOADED  # noqa: PLC0415

    async_dispatcher_send(hass, SIGNAL_CARD_RELOADED)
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
        hass.data.pop(DATA_GROUPS, None)
        hass.data.pop(DATA_BUILT, None)
        if (lights := hass.data.pop(DATA_LIGHTS, None)) is not None:
            await lights.async_flush()
        from . import activity  # noqa: PLC0415

        await activity.async_flush(hass)
        from .card import SIGNAL_CARD_RELOADED  # noqa: PLC0415

        async_dispatcher_send(hass, SIGNAL_CARD_RELOADED)
    return ok

