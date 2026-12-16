"""Fixtures: fake Zigbee lights, a fake Zigbee2MQTT scene and a fake dashboard.

The lights share one "radio": each command to one light waits its turn (like Z2M sending unicast
commands one after another through the coordinator). The fake Z2M scene is one group broadcast:
every light changes at the same moment. So an HA copy should spread out; the Z2M scene shouldn't.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    setup_test_component_platform,
)

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.scene import DATA_COMPONENT as SCENE_COMPONENT, Scene
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import dump, load_yaml

from custom_components.color_light_manager.const import DOMAIN

RADIO_STEP = 0.03  # one unicast command
CARD = "custom:color-light-manager-card"

DINNER = {
    "light.tray_1": {"brightness": 120, "color_mode": "xy", "xy_color": (0.52, 0.41)},
    "light.tray_2": {"brightness": 120, "color_mode": "xy", "xy_color": (0.52, 0.41)},
    "light.slats": {"brightness": 60, "color_mode": "color_temp", "color_temp_kelvin": 2700},
    "light.riser": {"brightness": 30, "color_mode": "xy", "xy_color": (0.15, 0.06)},
    "light.floor": None,  # the scene turns it off
}
COMFORT = {
    "light.tray_1": {"brightness": 200, "color_mode": "color_temp", "color_temp_kelvin": 3000},
    "light.tray_2": {"brightness": 200, "color_mode": "color_temp", "color_temp_kelvin": 3000},
    "light.slats": {"brightness": 150, "color_mode": "color_temp", "color_temp_kelvin": 3000},
    "light.riser": {"brightness": 90, "color_mode": "color_temp", "color_temp_kelvin": 3000},
    "light.floor": {"brightness": 40, "color_mode": "color_temp", "color_temp_kelvin": 3000},
}


class FakeLight(LightEntity):
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.XY, ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = 2000
    _attr_max_color_temp_kelvin = 6500

    def __init__(self, object_id: str, radio: asyncio.Lock) -> None:
        self._attr_name = object_id
        self._attr_unique_id = object_id
        self.entity_id = f"light.{object_id}"
        self._radio = radio
        self._attr_is_on = False
        self._attr_brightness = None
        self._attr_color_mode = ColorMode.COLOR_TEMP
        self._attr_color_temp_kelvin = 3000
        self._attr_xy_color = None
        self.commands = 0

    def apply(self, values: dict[str, Any] | None) -> None:
        if values is None:
            self._attr_is_on = False
        else:
            self._attr_is_on = True
            self._attr_brightness = values.get("brightness", self._attr_brightness or 255)
            if "xy_color" in values:
                self._attr_color_mode = ColorMode.XY
                self._attr_xy_color = tuple(values["xy_color"])
            if "color_temp_kelvin" in values:
                self._attr_color_mode = ColorMode.COLOR_TEMP
                self._attr_color_temp_kelvin = values["color_temp_kelvin"]
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        async with self._radio:
            await asyncio.sleep(RADIO_STEP)
            self.commands += 1
            self.apply({k: v for k, v in kwargs.items() if k in ("brightness", "xy_color", "color_temp_kelvin")})

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.apply(None)


class FakeZ2MScene(Scene):
    """A scene stored on the bulbs: HA can't read it (no entity_id attribute)."""

    _attr_should_poll = False

    def __init__(self, object_id: str, values: dict[str, Any], lights: dict[str, FakeLight]) -> None:
        self._attr_name = object_id
        self._attr_unique_id = object_id
        self.entity_id = f"scene.{object_id}"
        self._values = values
        self._lights = lights

    async def async_activate(self, **kwargs: Any) -> None:
        async def _broadcast() -> None:
            await asyncio.sleep(RADIO_STEP)  # one group frame for all of them
            for eid, vals in self._values.items():
                light = self._lights[eid]
                if vals is None and not light.is_on:
                    continue  # as Zigbee2MQTT: nothing is published for a light already as the scene wants it
                light.apply(vals)

        self.hass.async_create_task(_broadcast())


class FakeDash:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    async def async_load(self, force: bool) -> dict[str, Any]:
        return self.config


def theater_card() -> dict[str, Any]:
    return {
        "type": CARD,
        "entities": ["light.theater_all"],
        "scenes": [
            "scene.theater_lighting_all_1_theater_scene_comfort",
            "scene.theater_lighting_all_2_theater_scene_bright",
            "scene.theater_lighting_all_3_theater_scene_sports",
        ],
        "presets": [
            {"id": "p1", "mode": "scene", "scene_ref": "scene.theater_lighting_all_4_theater_scene_dinner",
             "target_mode": "none", "target_entities": [],
             "selects": [{"entity": "input_select.theater_lighting_scenes", "option": "Dinner"}]},
            {"id": "p3", "mode": "scene", "scene_ref": "scene.theater_lighting_all_2_theater_scene_bright",
             "selects": [{"entity": "input_select.theater_lighting_scenes", "option": "Bright"}]},
            {"id": "p2", "mode": "scene", "scene_ref": "scene.steel_blue"},  # readable: not a candidate
        ],
    }


def dashboard(card: dict[str, Any]) -> dict[str, Any]:
    return {"views": [{"sections": [{"cards": [{"type": "vertical-stack", "cards": [card]}]}]}]}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return


@pytest.fixture(autouse=True)
def fast():
    with patch("custom_components.color_light_manager.recorder.RESET_WAIT", 0.1):
        yield


@pytest.fixture
async def theater(hass: HomeAssistant, tmp_path):
    """Six fake lights (one that no scene uses), the group, four Z2M scenes, one readable scene."""
    hass.config.config_dir = str(tmp_path)
    radio = asyncio.Lock()
    lights = {f"light.{n}": FakeLight(n, radio) for n in ("tray_1", "tray_2", "slats", "riser", "floor", "lamp")}
    setup_test_component_platform(hass, "light", list(lights.values()))
    assert await async_setup_component(hass, "light", {"light": [{"platform": "test"}]})

    scenes_yaml = [
        {"id": "steel", "name": "Steel Blue", "entities": {"light.floor": {"state": "on", "brightness": 255}}},
    ]
    (tmp_path / "scenes.yaml").write_text(dump(scenes_yaml))
    (tmp_path / "configuration.yaml").write_text("scene: !include scenes.yaml\n")
    z2m = [
        FakeZ2MScene("theater_lighting_all_1_theater_scene_comfort", COMFORT, lights),
        FakeZ2MScene("theater_lighting_all_2_theater_scene_bright", {**COMFORT, "light.floor": {"brightness": 255}}, lights),
        FakeZ2MScene("theater_lighting_all_3_theater_scene_sports", {**DINNER, "light.floor": {"brightness": 90}}, lights),
        FakeZ2MScene("theater_lighting_all_4_theater_scene_dinner", DINNER, lights),
    ]
    # The Z2M scenes come from a config entry (like MQTT's); scenes.yaml holds the readable ones.
    assert await async_setup_component(hass, "scene", {"scene": load_yaml(str(tmp_path / "scenes.yaml"))})
    await hass.data[SCENE_COMPONENT].async_add_entities(z2m)
    await hass.async_block_till_done()

    # The theater group: holds a nested group, and a lamp that no scene changes.
    hass.states.async_set("light.theater_all", "on", {"entity_id": ["light.theater_trays", "light.slats",
                                                                    "light.riser", "light.floor",
                                                                    "light.lamp"]})
    hass.states.async_set("light.theater_trays", "on", {"entity_id": ["light.tray_1", "light.tray_2"]})
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={None: FakeDash(dashboard(theater_card()))})

    entry = MockConfigEntry(domain=DOMAIN, options={"settle_seconds": 0.3, "timeout_seconds": 10})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return SimpleNamespace(hass=hass, lights=lights, entry=entry, path=tmp_path / "scenes.yaml")
