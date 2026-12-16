"""The Scene copies results: every check, recording, comparison and verdict, kept across restarts."""

from __future__ import annotations

from typing import Any
import uuid

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, STORAGE_VERSION

MAX_ENTRIES = 500
STORAGE_KEY_LOG = f"{DOMAIN}.results"


class ResultsLog:
    def __init__(self, hass: HomeAssistant) -> None:
        self.entries: list[dict[str, Any]] = []  # oldest first
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY_LOG)

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.entries = list(data.get("entries") or [])

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: {"entries": self.entries}, 1.0)

    async def async_flush(self) -> None:
        await self._store.async_save({"entries": self.entries})

    @callback
    def add(self, kind: str, title: str, *, scene: str | None = None, details: list[str] | None = None,
            data: dict[str, Any] | None = None, ok: bool = True) -> dict[str, Any]:
        """kind: check | record | compare | round | summary | error."""
        entry = {
            "id": uuid.uuid4().hex[:12],
            "at": dt_util.utcnow().isoformat(),
            "kind": kind,
            "title": title,
            "scene": scene,
            "details": details or [],
            "data": data or {},
            "ok": ok,
            "verdict": None,
        }
        self.entries.append(entry)
        del self.entries[:-MAX_ENTRIES]
        self._save()
        return entry

    @callback
    def set_verdict(self, entry_id: str, verdict: str | None) -> bool:
        for entry in self.entries:
            if entry["id"] == entry_id:
                entry["verdict"] = verdict
                self._save()
                return True
        return False

    @callback
    def clear(self) -> None:
        self.entries = []
        self._save()
