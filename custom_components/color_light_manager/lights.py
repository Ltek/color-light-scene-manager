"""Per-light settings and memory: Send Methods, last known colours, and the shared Favorites.

- **Send Methods** (moved from the card's `entity_send_methods`): how a light's controller wants a white sent
  (Kelvin, xy, hs, rgb, rgbw, rgbww) and whether an effect goes in its own command. Applied to everything the
  integration sends: HA parts of scenes, `color_light_manager.turn_on` (the card), automations and voice through
  those actions.
- **Last known colours**: the colour each light last had while on, so a card can show it while the light is off.
  Kept in HA, so every phone shows the same (the card kept them per browser).
- **Favorites**: colours saved from the card, shared by every device.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import uuid

from homeassistant.const import EVENT_STATE_CHANGED, STATE_ON
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .apply import WHITE_FORMATS
from .const import DOMAIN, STORAGE_VERSION
from .play import capture_light

STORAGE_KEY_LIGHTS = f"{DOMAIN}.lights"
MAX_FAVORITES = 200
# Sent when Send Methods, Favorites or last colours change (the cards follow it). Last colours change with
# every light, so they're sent at most this often.
SIGNAL_LIGHTS = f"{DOMAIN}_lights_changed"
COLORS_PUSH_DELAY = 5.0


class LightSettings:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.methods: dict[str, dict[str, Any]] = {}
        self.last_colors: dict[str, dict[str, Any]] = {}
        self.favorites: list[dict[str, Any]] = []
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_LIGHTS)
        self._unsub = None
        self._push_unsub: CALLBACK_TYPE | None = None

    @callback
    def _notify(self, what: str) -> None:
        async_dispatcher_send(self.hass, SIGNAL_LIGHTS, what)

    @callback
    def _notify_colors_later(self) -> None:
        if self._push_unsub is not None:
            return

        @callback
        def _run(_now) -> None:
            self._push_unsub = None
            self._notify("last_colors")

        self._push_unsub = async_call_later(self.hass, COLORS_PUSH_DELAY, _run)

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.methods = dict(data.get("methods") or {})
        self.last_colors = dict(data.get("last_colors") or {})
        self.favorites = list(data.get("favorites") or [])

    @callback
    def _data(self) -> dict[str, Any]:
        return {"methods": self.methods, "last_colors": self.last_colors, "favorites": self.favorites}

    @callback
    def _save_later(self) -> None:
        self._store.async_delay_save(self._data, 10)

    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # ---- last colours
    @callback
    def start(self) -> None:
        for st in self.hass.states.async_all("light"):
            self._remember(st.entity_id)
        self._unsub = self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed, event_filter=self._is_light)

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self._push_unsub:
            self._push_unsub()
            self._push_unsub = None

    @staticmethod
    @callback
    def _is_light(data: Mapping[str, Any]) -> bool:
        return str(data.get("entity_id", "")).startswith("light.")

    @callback
    def _changed(self, event: Event) -> None:
        if self._remember(event.data["entity_id"]):
            self._save_later()
            self._notify_colors_later()

    @callback
    def _remember(self, entity_id: str) -> bool:
        st = self.hass.states.get(entity_id)
        if st is None or st.state != STATE_ON or st.attributes.get("entity_id"):
            return False  # off, or a light group (its members are remembered)
        cap = capture_light(self.hass, entity_id)
        if not cap or not any(k in cap for k in ("color_temp_kelvin", "xy_color", "hs_color", "rgb_color",
                                                  "rgbw_color", "rgbww_color", "brightness")):
            return False
        cap.pop("state", None)
        old = self.last_colors.get(entity_id) or {}
        if {k: v for k, v in old.items() if k != "at"} == cap:
            return False
        self.last_colors[entity_id] = {**cap, "at": dt_util.utcnow().isoformat()}
        return True

    # ---- Send Methods
    def method(self, entity_id: str) -> dict[str, Any]:
        return self.methods.get(entity_id) or {}

    async def async_set_method(self, entity_id: str, white: str | None, effect_separate: bool) -> None:
        if white not in (None, "", *WHITE_FORMATS):
            raise ServiceValidationError(f"white must be one of {', '.join(WHITE_FORMATS)}")
        m = {}
        if white and white != "kelvin":
            m["white"] = white
        if effect_separate:
            m["effect_separate"] = True
        if m:
            self.methods[entity_id] = m
        else:
            self.methods.pop(entity_id, None)  # the default: stored as nothing
        await self.async_flush()
        self._notify("methods")

    # ---- Favorites
    async def async_add_favorite(self, name: str, value: Mapping[str, Any]) -> dict[str, Any]:
        if len(self.favorites) >= MAX_FAVORITES:
            raise ServiceValidationError(f"At most {MAX_FAVORITES} favorites")
        fav = {"id": uuid.uuid4().hex[:10], "name": str(name or "").strip() or "Favorite", "value": dict(value)}
        self.favorites.append(fav)
        await self.async_flush()
        self._notify("favorites")
        return fav

    async def async_update_favorite(self, fav_id: str, patch: Mapping[str, Any]) -> None:
        for f in self.favorites:
            if f["id"] == fav_id:
                if "name" in patch:
                    f["name"] = str(patch["name"]).strip() or f["name"]
                if isinstance(patch.get("value"), Mapping):
                    f["value"] = dict(patch["value"])
                await self.async_flush()
                self._notify("favorites")
                return
        raise ServiceValidationError("That favorite is gone")

    async def async_delete_favorite(self, fav_id: str) -> None:
        self.favorites = [f for f in self.favorites if f["id"] != fav_id]
        await self.async_flush()
        self._notify("favorites")

    async def async_order_favorites(self, ids: list[str]) -> None:
        pos = {i: n for n, i in enumerate(ids)}
        self.favorites.sort(key=lambda f: pos.get(f["id"], len(pos)))
        await self.async_flush()
        self._notify("favorites")
