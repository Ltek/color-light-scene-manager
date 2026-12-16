"""Play & record buttons: one per scene to copy, and one for all of them."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NAME, VERSION
from .recorder import SceneCopies

_LOGGER = logging.getLogger(__name__)
NOTIFY_ID = f"{DOMAIN}_recorded"


def _device(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_scene_copies")},
        name="Scene copies",
        manufacturer="Ltek",
        model=NAME,
        sw_version=VERSION,
        entry_type=DeviceEntryType.SERVICE,
    )


def _text(result: dict[str, Any]) -> str:
    if "error" in result:
        return f"**{result['source']}**: {result['error']}"
    lines = [
        f"**{result['name']}** → `{result.get('copy_entity_id') or result['config_id']}`"
        f" (from `{result['source']}`)",
        f"{len(result['lights'])} lights recorded; the first to the last started {result['spread_ms']} ms apart.",
    ]
    if result.get("skipped"):
        lines.append("Not recorded, they didn't report: " + ", ".join(f"`{e}`" for e in result["skipped"]))
    return "\n".join(lines)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    copies: SceneCopies = hass.data[DOMAIN]
    known: dict[str, RecordButton] = {}
    add([RecordAllButton(entry, copies)])

    @callback
    def _sync() -> None:
        new = [RecordButton(entry, copies, s) for s in copies.candidates if s not in known]
        for b in new:
            known[b.scene] = b
        if new:
            add(new)
        reg = er.async_get(hass)
        for scene in [s for s in known if s not in copies.candidates]:
            button = known.pop(scene)
            if button.entity_id and reg.async_get(button.entity_id):
                reg.async_remove(button.entity_id)
        for b in known.values():
            if b.hass is not None:
                b.async_write_ha_state()

    entry.async_on_unload(async_dispatcher_connect(hass, f"{DOMAIN}_candidates", _sync))
    _sync()


class _Base(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, copies: SceneCopies) -> None:
        self.copies = copies
        self._attr_device_info = _device(entry)

    async def _notify(self, results: list[dict[str, Any]]) -> None:
        persistent_notification.async_create(
            self.hass,
            "\n\n".join(_text(r) for r in results) or "Nothing to record.",
            title="Scene copies",
            notification_id=NOTIFY_ID,
        )


class RecordButton(_Base):
    _attr_icon = "mdi:record-rec"

    def __init__(self, entry: ConfigEntry, copies: SceneCopies, scene: str) -> None:
        super().__init__(entry, copies)
        self.scene = scene
        self._attr_unique_id = f"{entry.entry_id}_record_{scene}"
        self._attr_name = f"Play & record {copies.candidates[scene].name}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.copies.candidate_info(self.scene) | {"busy": self.copies.busy}

    async def async_press(self) -> None:
        if self.copies.busy:
            raise HomeAssistantError(f"Busy with {self.copies.busy}")

        async def _go() -> None:
            try:
                result = await self.copies.async_play_and_record(self.scene)
            except HomeAssistantError as err:
                result = {"source": self.scene, "error": str(err)}
            await self._notify([result])

        # A recording takes several seconds: don't hold the dashboard's call open.
        self.hass.async_create_background_task(_go(), f"{DOMAIN} record {self.scene}")


class RecordAllButton(_Base):
    _attr_icon = "mdi:record-circle-outline"
    _attr_name = "Play & record all"

    def __init__(self, entry: ConfigEntry, copies: SceneCopies) -> None:
        super().__init__(entry, copies)
        self._attr_unique_id = f"{entry.entry_id}_record_all"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"scenes": sorted(self.copies.candidates), "busy": self.copies.busy}

    async def async_press(self) -> None:
        if self.copies.busy:
            raise HomeAssistantError(f"Busy with {self.copies.busy}")

        async def _go() -> None:
            await self._notify(await self.copies.async_record_all())

        self.hass.async_create_background_task(_go(), f"{DOMAIN} record all")
