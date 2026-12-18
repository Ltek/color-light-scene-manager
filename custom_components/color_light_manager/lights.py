"""Per-light settings and memory: Send Methods, last known colours, and the shared Favorites.

- **Send Methods** (moved from the card's `entity_send_methods`): how a light's controller wants a white sent
  (Kelvin, xy, hs, rgb, rgbw, rgbww) and whether an effect goes in its own command. Applied to everything the
  integration sends: HA parts of scenes, `color_light_manager.turn_on` (the card), automations and voice through
  those actions.
- **Last known colours**: the colour each light last had while on, so a card can show it while the light is off.
  Kept in HA, so every phone shows the same (the card kept them per browser).
- **Favorites**: colours saved from the card, shared by every device.
- **Fixture Profiles** (fixtures.py): a profile's properties apply to every light it covers (by its match rules, or
  picked by hand); a light's own Send Method settings (``methods``) override single properties.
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
from .fixtures import GLEDOPTO_PRO, PROPS, clean_props, device_type, matches, specificity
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
        self.profiles: list[dict[str, Any]] = []      # Fixture Profiles (the most specific matching rule wins; a tie goes to the older one)
        self.assigned: dict[str, str] = {}             # light -> profile id picked by hand ("none" = no profile)
        self._eff: dict[str, dict[str, Any]] | None = None   # cached effective properties per light
        self._info: dict[str, dict[str, Any]] | None = None  # cached device info per light
        self.z2m = None  # the Z2M link, for what Zigbee2MQTT knows of each light's device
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
        if data.get("profiles") is None:
            import copy  # noqa: PLC0415

            self.profiles = [copy.deepcopy(GLEDOPTO_PRO)]  # the first time: the built-in profile
        else:
            self.profiles = list(data["profiles"])
        self.assigned = dict(data.get("assigned") or {})

    @callback
    def _data(self) -> dict[str, Any]:
        return {"methods": self.methods, "last_colors": self.last_colors, "favorites": self.favorites,
                "profiles": self.profiles, "assigned": self.assigned}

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
        from homeassistant.helpers import device_registry as dr, entity_registry as er  # noqa: PLC0415

        from homeassistant.helpers import area_registry as ar, label_registry as lr  # noqa: PLC0415

        self._reg_unsubs = [self.hass.bus.async_listen(ev, self._registry_changed) for ev in (
            dr.EVENT_DEVICE_REGISTRY_UPDATED, er.EVENT_ENTITY_REGISTRY_UPDATED, ar.EVENT_AREA_REGISTRY_UPDATED,
            lr.EVENT_LABEL_REGISTRY_UPDATED)]

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self._push_unsub:
            self._push_unsub()
            self._push_unsub = None
        for u in getattr(self, "_reg_unsubs", []):
            u()
        self._reg_unsubs = []

    @callback
    def _registry_changed(self, _event: Event) -> None:
        self._eff = self._info = None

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

    # ---- Fixture Profiles and Send Methods
    def info(self) -> dict[str, dict[str, Any]]:
        """Per light (not light groups): manufacturer, model, device type, area, labels, from the registries."""
        if self._info is not None:
            return self._info
        from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er  # noqa: PLC0415
        from homeassistant.helpers import label_registry as lr  # noqa: PLC0415

        ereg, dreg, areg, lreg = er.async_get(self.hass), dr.async_get(self.hass), ar.async_get(self.hass), lr.async_get(self.hass)

        def lname(i):
            lab = lreg.async_get_label(i)
            return lab.name if lab else i

        out: dict[str, dict[str, Any]] = {}
        for st in self.hass.states.async_all("light"):
            if st.attributes.get("entity_id"):
                continue  # a light group
            ent = ereg.async_get(st.entity_id)
            dev = dreg.async_get(ent.device_id) if ent and ent.device_id else None
            area_id = (ent.area_id if ent else None) or (dev.area_id if dev else None)
            area = areg.async_get_area(area_id) if area_id else None
            ieee = next((str(i[1]).removeprefix("zigbee2mqtt_").lower() for i in (dev.identifiers if dev else ())
                         if i[0] == "mqtt" and str(i[1]).startswith("zigbee2mqtt_0x")), None)
            z2m = (getattr(self.z2m, "devices", None) or {}).get(ieee) if ieee else None
            a = st.attributes
            kel = [a.get("min_color_temp_kelvin"), a.get("max_color_temp_kelvin")]
            out[st.entity_id] = {
                "name": st.attributes.get("friendly_name") or st.entity_id,
                **({"z2m": z2m} if z2m else {}),
                **({"kelvin": [int(kel[0]), int(kel[1])]} if all(isinstance(k, (int, float)) for k in kel) else {}),
                "integration": (ent.platform if ent else "") or "",
                "manufacturer": (dev.manufacturer if dev else None) or "",
                "model": (dev.model if dev else None) or "",
                "device_type": device_type(st.attributes),
                "area": area.name if area else "",
                "labels": sorted({lname(i) for i in (ent.labels if ent else set()) | (dev.labels if dev and hasattr(dev, "labels") else set())}),
            }
        self._info = out
        return out

    def profile_for(self, entity_id: str, info: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        """(profile, how): picked by hand ("chosen", or "none"), else the first whose rule matches ("rule")."""
        pick = self.assigned.get(entity_id)
        if pick == "none":
            return None, "none"
        if pick:
            p = next((x for x in self.profiles if x["id"] == pick), None)
            if p is not None:
                return p, "chosen"
        info = info if info is not None else self.info().get(entity_id) or {}
        # The most specific matching rule wins (model > manufacturer > device type); a tie goes to the older profile
        best = max((p for p in self.profiles if matches(p.get("match") or {}, info)),
                   key=lambda p: specificity(p.get("match") or {}), default=None)
        return (best, "rule") if best else (None, "")

    def effective(self) -> dict[str, dict[str, Any]]:
        """light -> the properties it's driven with: its own overrides on top of its profile's."""
        if self._eff is not None:
            return self._eff
        out: dict[str, dict[str, Any]] = {}
        info = self.info()
        for eid in set(info) | set(self.methods):
            prof, _how = self.profile_for(eid, info.get(eid))
            props = {**((prof or {}).get("props") or {}), **(self.methods.get(eid) or {})}
            if props.get("white") == "kelvin":
                props.pop("white")
            props = {k: v for k, v in props.items() if v not in (None, False)}
            if props:
                out[eid] = props
        self._eff = out
        return out

    def note(self, entity_id: str) -> str:
        """\"Manufacturer Model · Fixture Profile\" for a light, for the drift log."""
        inf = self.info().get(entity_id) or {}
        prof, _how = self.profile_for(entity_id, inf)
        return " · ".join(x for x in (" ".join(y for y in (inf.get("manufacturer"), inf.get("model")) if y), (prof or {}).get("name")) if x)

    def method(self, entity_id: str) -> dict[str, Any]:
        return self.effective().get(entity_id) or {}

    def lights_state(self) -> dict[str, dict[str, Any]]:
        """For the page: each light's device info, profile (and how), own overrides and what it ends up with."""
        out = {}
        eff = self.effective()
        for eid, inf in self.info().items():
            prof, how = self.profile_for(eid, inf)
            out[eid] = {**inf, "profile": prof["id"] if prof else None, "profile_how": how,
                        "overrides": self.methods.get(eid) or {}, "effective": eff.get(eid) or {}}
        return out

    def light_kinds(self) -> list[dict[str, Any]]:
        """The kinds of light found (manufacturer + model + device type), each with its lights, the profile that
        covers them (if one does) and what Zigbee2MQTT knows of the model: for "Create profile"."""
        kinds: dict[tuple[str, str, str], dict[str, Any]] = {}
        for eid, inf in self.info().items():
            if not (inf.get("manufacturer") or inf.get("model")):
                continue
            key = (inf.get("manufacturer") or "", inf.get("model") or "", inf.get("device_type") or "")
            k = kinds.setdefault(key, {"manufacturer": key[0], "model": key[1], "device_type": key[2], "lights": [],
                                       "profiles": set(), "z2m": None, "kelvin": None, "integration": inf.get("integration", "")})
            k["lights"].append(eid)
            prof, how = self.profile_for(eid, inf)
            if prof:
                k["profiles"].add(prof["id"])
            k["z2m"] = k["z2m"] or inf.get("z2m")
            k["kelvin"] = k["kelvin"] or (inf.get("z2m") or {}).get("kelvin") or inf.get("kelvin")
        out = []
        for k in kinds.values():
            z = k["z2m"] or {}
            name = " ".join(x for x in (z.get("vendor") or k["manufacturer"], z.get("description") or k["model"]) if x)
            out.append({**k, "profiles": sorted(k["profiles"]), "name": name, "covered": len(k["profiles"]) > 0})
        return sorted(out, key=lambda k: (k["covered"], -len(k["lights"]), k["name"].lower()))

    def profiles_state(self) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for eid, inf in self.info().items():
            prof, _ = self.profile_for(eid, inf)
            if prof:
                counts[prof["id"]] = counts.get(prof["id"], 0) + 1
        return [{**p, "lights": counts.get(p["id"], 0)} for p in self.profiles]

    @callback
    def _changed_methods(self) -> None:
        self._eff = None
        self._notify("methods")

    async def async_set_method(self, entity_id: str, white: str | None, effect_separate: bool) -> None:
        """The first builds' form: white + effect separately, as this light's own settings."""
        if white not in (None, "", *WHITE_FORMATS):
            raise ServiceValidationError(f"white must be one of {', '.join(WHITE_FORMATS)}")
        await self.async_set_overrides(entity_id, {"white": white or None, "effect_separate": bool(effect_separate) or None},
                                       replace=True)

    async def async_set_overrides(self, entity_id: str, patch: dict[str, Any], replace: bool = False) -> None:
        """A light's own settings (None = take its profile's). A value equal to its profile's is not kept, so a
        later change to the profile reaches the light."""
        cur = {} if replace else dict(self.methods.get(entity_id) or {})
        for k, v in patch.items():
            if k not in PROPS:
                raise ServiceValidationError(f"Unknown property {k}")
            if v is None or v == "":
                cur.pop(k, None)
            else:
                cur[k] = v
        cur = clean_props(cur, override=True)
        prof, _ = self.profile_for(entity_id)
        base = {"white": "kelvin", "effect_separate": False, "no_transition": False,
                **((prof or {}).get("props") or {})}
        cur = {k: v for k, v in cur.items() if base.get(k) != v}
        if cur:
            self.methods[entity_id] = cur
        else:
            self.methods.pop(entity_id, None)
        await self.async_flush()
        self._changed_methods()

    async def async_save_profile(self, raw: dict[str, Any]) -> dict[str, Any]:
        from homeassistant.util import slugify  # noqa: PLC0415

        name = str(raw.get("name") or "").strip()
        if not name:
            raise ServiceValidationError("A Fixture Profile needs a name")
        pid = str(raw.get("id") or "").strip()
        ids = {p["id"] for p in self.profiles}
        if not pid or pid not in ids:
            base = slugify(name) or "profile"
            pid, n = base, 2
            while pid in ids:
                pid, n = f"{base}_{n}", n + 1
        m = raw.get("match") or {}
        prof = {"id": pid, "name": name,
                "match": {k: str(m.get(k) or "").strip() for k in ("manufacturer", "model", "device_type")},
                "props": clean_props(raw.get("props"))}
        i = next((n for n, p in enumerate(self.profiles) if p["id"] == pid), None)
        if i is None:
            self.profiles.append(prof)
        else:
            self.profiles[i] = prof
        self._info = None
        # Overrides equal to the new values aren't needed any more.
        for eid in list(self.methods):
            p, _ = self.profile_for(eid)
            if p and p["id"] == pid:
                keep = {k: v for k, v in self.methods[eid].items() if prof["props"].get(k, {"white": "kelvin"}.get(k, False)) != v}
                if keep:
                    self.methods[eid] = keep
                else:
                    self.methods.pop(eid)
        await self.async_flush()
        self._changed_methods()
        return prof

    async def async_delete_profile(self, pid: str) -> None:
        self.profiles = [p for p in self.profiles if p["id"] != pid]
        self.assigned = {k: v for k, v in self.assigned.items() if v != pid}
        await self.async_flush()
        self._changed_methods()

    async def async_order_profiles(self, ids: list[str]) -> None:
        pos = {i: n for n, i in enumerate(ids)}
        self.profiles.sort(key=lambda p: pos.get(p["id"], len(pos)))
        await self.async_flush()
        self._changed_methods()

    async def async_assign(self, entity_id: str, pid: str | None) -> None:
        """Pick a profile for a light by hand ("none" = no profile; None = back to the rules)."""
        if pid and pid != "none" and pid not in {p["id"] for p in self.profiles}:
            raise ServiceValidationError(f"No Fixture Profile {pid}")
        if pid:
            self.assigned[entity_id] = pid
        else:
            self.assigned.pop(entity_id, None)
        await self.async_flush()
        self._changed_methods()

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
