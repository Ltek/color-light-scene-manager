"""One select per Scene Group: its scene, worked out from the lights. Choosing an option applies it."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NAME, VERSION
from .groups import OPTION_NONE, OPTION_OFF, SIGNAL_GROUPS, SceneGroupManager, SceneGroup, signal_group

DATA_GROUPS = f"{DOMAIN}_groups"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    manager: SceneGroupManager = hass.data[DATA_GROUPS]
    known: dict[str, SceneGroupSelect] = {}

    @callback
    def _sync() -> None:
        new = [SceneGroupSelect(entry, manager, rid) for rid in manager.groups if rid not in known]
        for e in new:
            known[e.group_id] = e
        if new:
            add(new)
        reg = er.async_get(hass)
        for rid in [r for r in known if r not in manager.groups]:
            ent = known.pop(rid)
            if ent.entity_id and reg.async_get(ent.entity_id):
                reg.async_remove(ent.entity_id)
        for e in known.values():
            if e.hass is not None:
                e.refresh()

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_GROUPS, _sync))
    _sync()


class SceneGroupSelect(SelectEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:palette"
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, manager: SceneGroupManager, group_id: str) -> None:
        self.manager = manager
        self.group_id = group_id
        group = manager.groups[group_id].group
        self._attr_unique_id = f"group_{group_id}_scene"
        self._attr_name = "Scene Group"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"group_{group_id}")},
            name=group["name"],
            manufacturer="Ltek",
            model=f"{NAME} Scene Group",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
            suggested_area=None,
        )

    @property
    def rt(self) -> SceneGroup:
        return self.manager.groups[self.group_id]

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_group(self.group_id), self.refresh))

    @callback
    def refresh(self) -> None:
        if self.group_id in self.manager.groups and self.hass is not None:
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self.group_id in self.manager.groups

    @property
    def options(self) -> list[str]:
        return self.rt.options() if self.available else [OPTION_NONE, OPTION_OFF]

    @property
    def current_option(self) -> str | None:
        return self.rt.current_option() if self.available else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rt = self.rt
        return {
            "group": self.group_id,
            "status": rt.status,
            "scene_id": rt.scene,
            "scenes": [s["scene"] for s in rt.group["scenes"]],  # in option order (the card's scene buttons)
            "source": rt.source,
            "since": rt.since.isoformat(),
            "diverged_from": rt.diverged_from,
            "lights_on": rt.lights_on,
            "lights_total": len(rt.lights),
        }

    async def async_select_option(self, option: str) -> None:
        rt = self.rt
        if option == OPTION_OFF:
            await rt.async_off()
            return
        if option == OPTION_NONE:
            raise ServiceValidationError("None is where a Scene Group is when its lights match no scene; it can't be chosen")
        scene = rt.scene_for_option(option)
        if scene is None:
            raise ServiceValidationError(f"{option} isn't one of {rt.group['name']}'s scenes")
        ctx = self._context
        await rt.async_apply(scene, source="card" if ctx and ctx.user_id else "automation")
