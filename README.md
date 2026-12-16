# Color Light & Scene Manager (Ltek)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Ltek&repository=color-light-scene-manager&category=integration)

A Home Assistant integration for room-based light scenes, and the future home of the
[Color Light Manager Card](https://github.com/Ltek/color-light-manager-card).

**Early build.** It has Scene Groups (a select per group that follows what its lights are doing) and the scene
copies (Play & record). The Scene Builder, the bundled card and Send Methods come next. See
[CHANGELOG.md](CHANGELOG.md).

## Scene Groups

A Scene Group is a set of lights and the scenes that replace each other on them, such as the theater's Comfort,
Bright, Sports and Dinner. It isn't tied to a room: a group can cover part of a room or several.

Each group has a select, `select.<name>_scene_group`. Its options are the group's scenes, **None** and **Off**:

- **Which scene it's in** comes from the lights, not from what was last pressed. A scene started anywhere (an
  automation, voice, a wall button, Zigbee2MQTT) counts. A light changed by hand takes the group to **None** once
  it's past the tolerances (brightness 3 %, colour 0.02 xy, white 150 K by default), and the select's
  `diverged_from` attribute says which scene it left. **Off** when every light is off.
- **Choosing an option** starts that scene, or turns the group off. While a scene fades in, the group keeps it
  (until its lights have stopped reporting for 2 s, plus any transition) and then checks the lights.
- **Off** turns off only the group's lights. A light that's also in another group that's in a scene is left on
  (configurable).
- **Scenes HA can't read** (a Zigbee2MQTT scene stored in the bulbs) are matched through their HA copy (see Scene
  copies below). Without one, they count as "last started, and no light changed past the tolerances since".

The page's **Why** list shows, for every scene, whether the lights match it and which ones don't
("light.riser: brightness 78 % vs 12 %"). Each change fires `color_light_manager_scene_changed`
(`group`, `from`, `to`, `source`).


## The page

Sidebar → **Color Lights & Scenes** (admins only; also Settings → Devices & services → Color Light & Scene Manager →
Configure). The *Scene Groups* tab lists every group with the scene it's in, a button per scene, Off and Why, and
exports or imports groups as JSON (one or all), and adds or edits a group: name, lights, scenes (in order, each with an optional name), when a group leaves its scene,
the tolerances, the settling time, a transition, shared lights at Off, and an optional Off scene. The *Migration* tab lists the scenes to copy with the lights each will record, and runs everything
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
3. turns on just the lights that didn't report and plays the scene again: the ones that go off are off in the
   scene (from all off they don't change, so they can't report); the rest are put back off,
4. saves every light that reported, as it is now, to `scenes.yaml` as **"<scene> (HA)"** (id `clm_<scene>`),
   replacing an earlier copy of the same scene, and reloads scenes.

A notification lists what was recorded and any light that didn't report. Before the first write, a backup is kept
beside the file: `scenes.yaml.bak-color-light-manager`. The original scene is left as it is.

## Actions

| Action | What it does |
|---|---|
| `color_light_manager.apply` | Starts a Scene Group's `scene` (its name in the select, or the scene entity); optional `transition`. `group` is the group's name, id or select. |
| `color_light_manager.off` | Turns the group's lights off (or runs its Off scene). |
| `color_light_manager.turn_on` | `light.turn_on` for the group's lights, or some of them (`lights`). |
| `color_light_manager.reevaluate` | Reads the scenes again and checks every group (or one). |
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
