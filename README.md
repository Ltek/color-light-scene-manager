# Color Light & Scene Manager (Ltek)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Ltek&repository=color-light-scene-manager&category=integration)

A Home Assistant integration for light scenes that know when they're on, with its own Dashboard card, the
**Color Light & Scene Card** (the [Color Light Manager Card](https://github.com/Ltek/color-light-manager-card) moved
onto the integration).

- **Scene Groups**: a set of lights and the scenes that replace each other on them, with a select that says which
  scene the lights are in, worked out from what they're doing.
- **Zigbee2MQTT first**: scenes and Off go to Zigbee2MQTT groups as one group command, so the lights change together.
- **Scene Builder**: scenes from any lights, applied in parts (Z2M groups together, the rest a command per light).
- **Send Methods, last colours and Favorites**, kept in Home Assistant for every device and automation.

- **The card** ships with the integration and loads on every dashboard by itself. See [CHANGELOG.md](CHANGELOG.md).

## Install

HACS → ⋮ → Custom repositories → `https://github.com/Ltek/color-light-scene-manager`, category Integration →
download, restart Home Assistant, then Settings → Devices & services → Add integration →
*Color Light & Scene Manager*. Everything is set up on its page: sidebar → **Color Lights & Scenes** (admins only).

## Scene Groups

A Scene Group is a set of lights and the scenes that replace each other on them, such as the theater's Comfort,
Bright, Sports and Dinner. It isn't tied to a room: a group can cover part of a room or several, and a light can be
in more than one group.

Each group has a select, `select.<name>_scene_group`. Its options are the group's scenes, **None** and **Off**.

- **Which scene it's in** comes from the lights, not from what was pressed last. A scene started anywhere (the card,
  an automation, voice, a Zigbee2MQTT wall button) counts. A light changed by hand takes the group to **None** once
  it's past the tolerances (brightness 3 %, colour 0.02 xy, white 150 K by default); the `diverged_from` attribute
  says which scene it left. **Off** when every light is off.
- **Choosing an option** starts that scene, or turns the group off. While a scene comes in, the group keeps it until
  its lights have stopped reporting for 2 s (Zigbee2MQTT reports a scene's lights over several seconds), then checks.
- **Off** turns off only the group's lights: one Zigbee2MQTT group command for each Z2M group it fills, `light.turn_off`
  for the rest, all at once. A light that's also in another group that's in a scene is left on (configurable). A group
  can run an Off scene instead.
- **Matching** compares colours in xy and whites in Kelvin, converting when a bulb reports in the other mode. A
  Zigbee2MQTT scene is matched by its learned values (Migration tab); a scene that can't be read counts as "last
  started, and nothing changed since".

```yaml
# React to the scene changing, whoever changed it
trigger:
  - trigger: state
    entity_id: select.theater_scene_group
# Start a scene
action: select.select_option
target: {entity_id: select.theater_scene_group}
data: {option: Bright}
```

Each change also fires `color_light_manager_scene_changed` (`group`, `from`, `to`, `source`: card / automation /
external).

## The card

`custom:color-light-scene-card` (*Color Light & Scene Card (Ltek)* in the card picker). The integration adds it as
a Dashboard resource; there's nothing to install from HACS for it. It shows state and sends requests; the
integration decides:

- **Scene Group** (`scene_group: select.<name>_scene_group`, in the editor under *Scene Group*): a scene button
  whose scene is in the group starts it through the group and is lit while the group is in it, wherever the scene
  was started. Off for the card's lights turns the group off (its own lights only). A Scene Tracker shows the
  group's scene when its entity is the group's select.
- **Colours, whites and sliders** for the group's lights go through `color_light_manager.turn_on`, so each light
  gets its Send Method. Lights outside a group get a plain `light.turn_on`, with their Send Method too.
- **Last colours and Favorites** come from the integration: the same on every device.

**Card designs.** A card's whole layout and settings can be kept by the integration (page → **Card Designs**), and the
dashboard card only points at it:

```yaml
type: custom:color-light-scene-card
design: theater
# for this dashboard only (each optional):
scale: 1.2            # the whole card
text_scale: 1.1       # names, labels and values
icon_scale: 1         # icons
start_collapsed: true
title: Theater
icon: mdi:theater
```

The same design can be on several dashboards; edit it once in the designer (the real card as its preview) and every
card that shows it changes. **Import all cards** makes a design of every card on your dashboards (cards that differ
only in the settings above share one); **Move to the integration** backs up that dashboard to
`color_light_manager_backups/` and replaces the card by its pointer. Designs can be duplicated, exported and imported.

The old card's YAML moves over with its looks and layout: change `type:` to `custom:color-light-scene-card`, add
`scene_group:`, and drop the buttons' Scene Selects for that group's helper. `tools/convert_card.py` does it.
Both cards can be on the same dashboard while you move over.

## The page

- **Scene Groups**: each group with its scene, a chip per scene and Off, and **Why** (which lights don't match each
  scene, and by how much). Add, edit, delete, and export or import groups as JSON.
- **Scenes** (the Scene Builder): lights with their values (On/Off, brightness, a white, a colour, or a palette colour
  from your Color Entities). **Capture** takes what the lights are doing now; **Show on the lights** tries the values.
  Each scene is a `scene.*` entity. It's applied in parts, all at once: one group command for each Zigbee2MQTT group
  the scene fills (stored in the bulbs, so those lights change together), a command per light for the rest. Saving
  sets the Z2M lights to the values, then stores them; deleting removes them from Zigbee2MQTT.
- **Lights**: each light's **Send Method** (send a white as Kelvin, xy, hue/saturation, RGB, RGBW or RGBWW; an effect
  in its own command), its last colour, and the shared **Favorites**.
- **Migration**:
  - **Scene Groups from your cards**: each card's Scene Group (the `input_select` its scene buttons set) can be made
    into a real one; the automations and scripts that still use the old helper are listed.
  - **Scene Inspection**: the scenes your cards use that HA can't read (Zigbee2MQTT scenes in the bulbs). **Learn**
    plays one, waits for the lights to settle and keeps what each light did (a second pass finds the lights a scene
    keeps off). **▶ Z2M scene** and **▶ HA** play one way only, to watch; **Compare** plays both and logs how far
    apart the lights started. Results are kept, with Pass / Fail and **Copy report**.

## Zigbee2MQTT

Over Home Assistant's MQTT integration, the integration reads Zigbee2MQTT's groups (`zigbee2mqtt/bridge/groups`:
members and stored scenes) and matches each member to its HA light. A Z2M group doesn't need a light entity in HA.
It sends `{"state": "OFF"}` for Off and `scene_store` / `scene_recall` / `scene_remove` for the Scene Builder's
scenes, each to `zigbee2mqtt/<group>/set`. A Z2M group is used only when every one of its lights is in the set,
since a group command reaches all of them. Without MQTT, everything is sent a command per light.

## Actions

| Action | What it does |
|---|---|
| `color_light_manager.apply` | Starts a Scene Group's `scene` (its name in the select, or the scene entity); optional `transition`. `group` is the group's name, id or select. |
| `color_light_manager.off` | Turns the group's lights off (or runs its Off scene). |
| `color_light_manager.turn_on` | `light.turn_on` for the group's lights, or some of them (`lights`), with each light's Send Method. |
| `color_light_manager.reevaluate` | Reads the scenes again and checks every group (or one). |
| `color_light_manager.learn` | Learns a `scene` (as the page's Learn). `play_and_record` is its old name. |
| `color_light_manager.measure` | Plays a `scene` (or with `copy: true` its learned values) from all off and returns when each light reported. |
| `color_light_manager.scan_cards` | Reads the dashboards again. |

## Settings

Settings → Devices & services → Color Light & Scene Manager → Configure: the scenes file, lights never to learn
(patterns, one per line; by default `*_lv`, `*_sv`, Tapo, `gdo`, `ax6000`, `*_floodlight_timed`), how long
"settled" is, the time-out, whether Learn also writes an HA scene to the scenes file (off: not needed, and an HA
scene changes its lights one by one), and the Zigbee2MQTT base topic.

## Building the card

The card's source is `custom_components/color_light_manager/frontend/src/color-light-scene-card.js`. `tools/release.sh`
builds it (`cd tools && npm ci`, then `node tools/build_card.mjs`) into `frontend/color-light-scene-card.js` and
`frontend/color-light-scene-card-editor.js`, with a `.gz` of each. The built files are committed, so HACS installs
them as they are.
