"""Constants for Color Light & Scene Manager."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "color_light_manager"
NAME: Final = "Color Light & Scene Manager (Ltek)"
VERSION: Final = "2026.12.17.18"

# The cards whose dashboards are scanned for scenes to copy: the old HACS card, and the card this
# integration ships (card.py).
CARD_TYPE: Final = "custom:color-light-manager-card"
SCENE_CARD_TYPE: Final = "custom:color-light-scene-card"
CARD_TYPES: Final = (CARD_TYPE, SCENE_CARD_TYPE)
CARD_FILE: Final = "color-light-scene-card.js"
CARD_URL: Final = f"/{DOMAIN}/{CARD_FILE}"
LOCAL_CARD_URL: Final = f"/local/{DOMAIN}/{CARD_FILE}"  # a copy in www: served from HA's start
LOADER_FILE: Final = "color-light-scene-loader.js"
LOADER_URL: Final = f"/{DOMAIN}/{LOADER_FILE}"

# Options
CONF_SCENES_FILE: Final = "scenes_file"
CONF_EXCLUDE: Final = "exclude"
CONF_SETTLE: Final = "settle_seconds"
CONF_TIMEOUT: Final = "timeout_seconds"
CONF_Z2M_BASE: Final = "z2m_base_topic"
CONF_WRITE_COPIES: Final = "write_copies"

DEFAULT_SCENES_FILE: Final = "scenes.yaml"
# Never part of a light list (user's rules): dimmer / relay slaves, Tapo, garage door, router,
# timed floodlights.
DEFAULT_EXCLUDE: Final = [
    "*_lv",
    "*_sv",
    "*tapo*",
    "*gdo*",
    "*ax6000*",
    "*_floodlight_timed",
]
DEFAULT_SETTLE: Final = 2.0  # seconds with no light reporting = the scene has settled
DEFAULT_TIMEOUT: Final = 30.0  # give up waiting after this long
RESET_WAIT: Final = 3.0  # after turning the lights off before a measurement

# The id prefix of every scene this integration writes to scenes.yaml.
RECORDED_ID_PREFIX: Final = "clm_"
RECORDED_NAME_SUFFIX: Final = " (HA)"

STORAGE_VERSION: Final = 1
STORAGE_KEY_RECORDINGS: Final = f"{DOMAIN}.recordings"

SERVICE_PLAY_AND_RECORD: Final = "play_and_record"
SERVICE_MEASURE: Final = "measure"
SERVICE_SCAN: Final = "scan_cards"

SIGNAL_CANDIDATES: Final = f"{DOMAIN}_candidates"
EVENT_RECORDED: Final = f"{DOMAIN}_scene_recorded"
