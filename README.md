# Color Light & Scene Manager (Ltek)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Ltek&repository=color-light-scene-manager&category=integration)

A Home Assistant integration for room-based light scenes, and the future home of the
[Color Light Manager Card](https://github.com/Ltek/color-light-manager-card).

**Early build.** It does one thing so far: copies scenes that Home Assistant can't read into `scenes.yaml`, and
times how in-step the lights start. Rooms (one scene select per room, worked out from what the lights are doing),
the bundled card and Send Methods come next. See [CHANGELOG.md](CHANGELOG.md).

## The page

Sidebar → **Color Lights & Scenes** (admins only; also Settings → Devices & services → Color Light & Scene Manager →
Configure). The *Migration* tab lists the scenes to copy with the lights each will record, and runs everything
below under **Scene Inspection**: **Check**, **Play & record** (one or all), **Compare** (the scene, then its HA copy) and **Compare all, 3
rounds**. Every result is kept, newest first, with **Pass** / **Fail** buttons and **Copy report** for the whole log.
Only one thing runs at a time; **Stop** ends it.

## Scene copies (Play & record)

Some scenes live outside Home Assistant: a Zigbee2MQTT scene is stored in the bulbs, so HA only knows its name.
The integration reads your dashboards, finds every scene a Color Light Manager card uses that HA can't read, and
gives each one a **Play & record** button (on the *Scene copies* device, plus **Play & record all**).

Play & record:

1. turns the card's lights off (light groups are opened up; never-record patterns are left out),
2. plays the scene and waits until no light has reported for 2 s,
3. saves every light that reported, as it is now, to `scenes.yaml` as **"<scene> (HA)"** (id `clm_<scene>`),
   replacing an earlier copy of the same scene, and reloads scenes.

A notification lists what was recorded and any light that didn't report. Before the first write, a backup is kept
beside the file: `scenes.yaml.bak-color-light-manager`. The original scene is left as it is.

## Actions

| Action | What it does |
|---|---|
| `color_light_manager.play_and_record` | As the button, for one `scene`; optional `lights`, `name`, `reset` (default on), `include_unreported`. Returns what was recorded. |
| `color_light_manager.measure` | Plays a `scene` (or with `copy: true` its HA copy) from all off and returns when each light reported, and `spread_ms`: first light to last. |
| `color_light_manager.scan_cards` | Reads the dashboards again and returns the scenes to copy. |

Times are when Home Assistant heard from each light, not exactly when the bulb changed.

Compare plays the scene from all off, waits 3 s dark, then plays its HA copy the same way, and logs both spreads and
the order the copy's lights started in.

## Options

Settings → Devices & services → Color Light & Scene Manager → Configure: the scenes file, lights never to record
(patterns, one per line: by default `*_lv`, `*_sv`, Tapo, `gdo`, `ax6000`, `*_floodlight_timed`), how
long "settled" is, and the time-out.

## Install

HACS → ⋮ → Custom repositories → `https://github.com/Ltek/color-light-scene-manager`, category Integration →
download, restart Home Assistant, then Settings → Devices & services → Add integration →
*Color Light & Scene Manager*.
