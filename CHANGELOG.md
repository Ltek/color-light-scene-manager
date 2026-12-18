# Changelog

## v2026.12.18.27

- **Lights found** (Lights → Fixture Profiles): every kind of light in Home Assistant, by manufacturer and model, with
  how many lights it has and what Zigbee2MQTT knows of it (read from `bridge/devices`: the Zigbee model and manufacturer
  the device reports, the definition's vendor and model number, its white range, its channels). **Create profile**
  makes a Fixture Profile with a rule for that model (it opens to set how it's driven); **Create a profile for each**
  does them all. Kinds with a profile show which one.
- **No more profile order**: the profile whose rule fits a light most closely wins (a model before a manufacturer
  before a device type), so the up / down buttons are gone.
- **Fixture Profile rows** follow the design guide: the name with an "N lights" tag, the rule and the settings as
  chips; Edit opens the profile in place.
- **Lights list**: each light's facts (entity id, make and model, type, area) and how it's driven (profile, white,
  effect) are chips; its own settings are in the accent colour. The pencil opens the controls under it.
- **Area and Label filters** show only what's picked (or **All**); each list opens on its own.

## v2026.12.18.26

- **Scene Groups: no status chip.** The filled scene button (or Off) is the group's state; nothing lit means it's in no
  scene. The "Left <scene>" line is gone.
- **Drift**: while a group is in a scene, a line names the lights that still match it but sit off its values, inside
  their tolerance: `Drift: Kitchen Cans +2%, Kitchen Island -3% +80 K` (the one using most of its tolerance first,
  three at most, then `+N more`; hover for the light's value, the scene's and its tolerance). A light shows once it's
  half its tolerance off. Works for Scene Builder, scenes.yaml and learned Zigbee2MQTT scenes; not under the strict
  policy or for scenes that can't be read. The select's `None` state is unchanged.
- **Drift log** (Activity → What's logged, off by default): notes a light's drift when it first shows and when it
  changes by a step, with the scene, the light's value and the scene's, the share of its tolerance used, and its model
  and Fixture Profile, to find the lights and controllers that drift.
- **Fixture Profiles: scene-matching tolerances** (brightness %, colour xy, white K) per kind of light, over the Scene
  Group's. Empty keeps the group's.
- **Rows easier to read**: a Scene Group's, a scene's and a card design's facts are chips under the name (the entity id,
  lights on, who set it, the Off route in green; learned in green, not learned in amber, part of a Scene Builder scene).
- **Action icons larger and further apart**: 24px in a 40px round hit area, 8px apart (design guide updated).
- **Card Designs**: each design shows the cards it's on ("On N cards", open it for the list, with **Move to the
  integration** for cards still inline). The old "Cards on your dashboards" section is now **Unassigned cards**, shown
  only when there are cards no design has yet or whose design is gone, with **Import all cards**.

## v2026.12.17.25

- **Activity tab** (new): what Color Light & Scene Manager did (Actions: scenes started, Off and how it reached the
  lights, scenes stored or written, scenes learned, designs and Fixture Profiles saved, cards moved), what it saw
  (Info: a Scene Group's scene changing, from what to what, by whom, and why it left a scene), what failed (Errors), and
  Trace when you turn it on (every check with its reasons, each light command and Zigbee2MQTT message). Each kind can
  go to this log, Home Assistant's log, or both (defaults: Errors, Actions, Info here; Errors in Home Assistant's).
  Search, filter chips, Copy, Clear; the last 500 are kept, a repeat within a minute is counted.
- **Migration is gone**: **Learn** (the Zigbee2MQTT scenes to learn, with Results) replaces it; **Scene Groups from your
  cards** moved to the bottom of the Scene Groups tab. The cards themselves are on Card Designs. The tab with something
  left to do has the accent border.
- **The page follows the design guide**: every section is a collapsible card (title, count, chevron on the right,
  accent edge when open), including the Palette; filter chips with icons and counts, badges in the same shape; list
  rows with a leading icon or swatch, a one-line description and the action icons at the right end; fields with the
  label beside the control and accent group subtitles; slider readouts bold; the footer's Star and Report pills.

## v2026.12.17.24

- **Scenes tab: every scene in one list**, with a chip for where each comes from (Scene Builder, Zigbee2MQTT,
  scenes.yaml, HA copy, other), source filter chips with counts, and search. Each can be started; Zigbee2MQTT scenes
  show their group, scene id and whether they're learned (ones with no entity in Home Assistant are listed too).
- **Edit a scene where it lives:**
  - **Zigbee2MQTT**: its group's lights are set to the values, left to settle, then stored again under the same scene
    id (`scene_store`), so its entity, Scene Groups and automations keep working. The values are kept as the scene's
    learned values, so its Scene Group matches it. It holds exactly its group's lights. Opening one that isn't learned
    shows what the lights show now.
  - **scenes.yaml**: the lights are written back (its other entities kept) and the scenes reloaded.
  - **Scene Builder**: as before.
- **Copy into a new Scene Builder scene**, and **Delete** (Zigbee2MQTT: `scene_remove` in its group; scenes.yaml: taken
  out of the file, with a backup) for each.

## v2026.12.17.23

- **Layout Board** (designer): a design can place its parts on a grid instead of one under another: sections, single
  buttons (an Off or a Scene Tracker beside the others, say) and the area buttons, each spanning as many columns and
  rows as you like. Drag a part to move it, drag its corner to span more cells, or type its column, row and size;
  align it in its cells (fill, top, middle, bottom). Board settings: columns, row height, gap, and **stack below**: under
  that card width every part takes the full width, in reading order.
  - A buttons section on the board arranges its own buttons: wrap (centred or from the start), fixed columns, equal
    cells, one row with even spacing, one row that scrolls, one column; its gap; fill its cells or hug its buttons.
  - Parts that share cells are flagged. Parts not on the board go below it. Start over, or stop using the board, any
    time; a design without a board is drawn as before.

## v2026.12.17.22

- **The card is a quarter of the size on dashboards.** It's now built from one source
  (`frontend/src/color-light-scene-card.js`, by `tools/build_card.mjs`) into two minified files: the card (165 KB,
  47 KB gzipped), which every dashboard loads, and its editor (443 KB, 101 KB gzipped), loaded only when something is
  edited (the designer, the style libraries, a card's editor). Before: one 1.1 MB file. The integration sends them
  gzipped to browsers that take it.
- Code nothing used any more is gone (the old Scene Manager, Scene Groups helper manager, Color Entities manager,
  local Favorites panel, old Fixture Profile panels, unused card-frame helpers): 55 KB of source.
- Fix: a pointer card's editor could be replaced by the full editor when a style library loaded after it.

## v2026.12.17.21

- **The designer** holds only what belongs to the design: Scene Group (now first), Card Appearance (with the
  Favorites bar checkbox), Section Layout, Buttons, Button Behavior Defaults, Sliders, Color Values, Default Entities.
  The version row, and the Send Methods, Color Entities, Scenes and Favorites notes, are gone.
- **Style libraries** (Frame Styles, Header Rules, Button Styles) moved out of the designer to their own section on the
  Card Designs tab: they're shared by every design (and Easy Entity Styler). A card with its whole config on the
  dashboard still has them in its editor.

## v2026.12.17.20

- **Migration tab**: the tab has an accent border while something there is left to do, and each section (From your
  cards, Scene Groups from your cards, Scene Inspection, Results) is collapsible, collapsed by default, with what's
  left to do on its header.
- **Scene Groups from your cards**: a Scene Group with all of a helper's scenes now counts as its replacement (one made
  by hand, too), and **Replaced by…** links one by hand.
- **Card Designs**: each card on your dashboards shows its button count and Scene Group, so cards with the same title
  can be told apart.

## v2026.12.17.19

- **Fixture Profiles** (Lights tab): how a kind of controller wants to be driven, set once for every light of that
  kind: how a white is sent, the effect in its own command, its white range, the lowest level it lights at, no
  transition, and colour tuning (white shift and red / green / blue gains). A light gets the first profile whose rule
  matches its device (manufacturer, model number, device type), or one picked for it; a light can still change single
  settings, and a setting equal to its profile's isn't kept, so later changes to the profile reach it. Profiles can be
  reordered (the first matching rule wins), exported and imported.
  - **Built in: Gledopto RGB+CCT (pro)**, matched on the model "Zigbee LED Controller RGB+CCT (pro)": white as xy,
    effect separately.
  - **Calibrate**: a colour or white on a reference light and on one of the profile's lights, with the tuning being
    edited, without saving (optionally updated as you tune).
  - Everything the integration sends uses them (scenes, Off, the card, `color_light_manager.turn_on`, automations), and
    the Scene Groups' matching compares a scene's values as the light was sent them, so a tuned light still matches.
- **Lights** (was Send Methods): collapsible, with area and label chips (only the ones the lights use), search, and
  per light its device type, area and profile as chips, its profile (Auto / a profile / None), and white and effect
  showing "Default (xy, from Gledopto RGB+CCT (pro))" until the light has its own setting.
- `color_light_manager.turn_on` takes `lights` without a `group` (each with its profile); the card sends every colour
  through it, so lights outside a Scene Group get their profile too.
- The Lights tab's sections are collapsible.

## v2026.12.17.18

- **Card designs.** A Color Light & Scene Card's whole layout and settings (sections, buttons, looks, Scene Group)
  can be kept by the integration, and the dashboard card only points at it: `design: <id>`, plus, for that dashboard,
  `scale`, `text_scale`, `icon_scale`, `start_collapsed`, `title` and `icon`. One design can be on several
  dashboards; a change shows on all of them.
  - **Card Designs tab** (new): the designs, each with Edit, Duplicate, Rename, Export, Delete and the card YAML
    to point at it; **Import** designs (JSON).
  - **The designer**: the card's editor, with the real card as a live preview; Save / Saved.
  - **Cards on your dashboards**: every Color Light Manager card (old or new). **Import all cards** makes a design of
    each card that keeps its whole config on the dashboard; cards that differ only in title, icon, size or starting
    collapsed share one. **Move to the integration** backs up that dashboard (to
    `color_light_manager_backups/` in the config folder), then replaces the card by its pointer, keeping what it
    differed in as its own settings and Home Assistant's placement keys (`grid_options`, `visibility`). It refuses
    if the card changed since the page listed it.
  - A pointer card's editor (on the dashboard) holds only the design picker, those settings and a link to the
    designer. New cards from the card picker point at a design.
  - The card keeps the last design in the browser, so it draws at once on the next load, and fetches it again when
    it changes. Any logged-in user can read designs; editing them stays admin-only.
- Cards with their whole config inline keep working as before.

## v2026.12.17.17

- **Favorites → Make a Color Entity** (Lights tab): a favorite becomes a Color Entity in the Palette, with its colour
  or white and its brightness; then you choose whether the favorite goes.

## v2026.12.17.16

- **Everything the card used to manage is on the integration's page now**, and the card's editor points there:
  - **Lights → Palette** (new): your Color Entities, with their colour or white, brightness, which cards and scenes
    use each, and making and deleting them (through the Color helper, as Settings → Helpers does).
  - **Scenes → Home Assistant scenes** (new): the scenes in `scenes.yaml` (the old card's Scene Manager wrote these),
    each with **Copy into the Scene Builder**.
  - **Migration → From your cards** (new): every Color Light Manager card on your dashboards (old or new) and where
    what it used lives now: the card type, its Scene Group, Send Methods, colours, scenes, Fixture Profiles.
    **Copy the cards' Send Methods to the Lights tab** copies them, for lights that have none set yet.
- **The card's editor**: Color Entities, Scenes and Favorites are notes with a link to the page; Fixture Profiles
  is gone (no card used one; a button that still has one keeps working); Scene Selects and the section default
  scene reset show only on a button or section that still has old ones (to remove them). The Scene Tracker lists
  the Scene Groups first.
- **Favorites a browser kept for the old card** move into Home Assistant the first time the new card loads there
  (skipping ones already there).

## v2026.12.17.15

- **The card loads on pages opened before it was there.** A small loader on every page (an extra frontend module)
  loads the card where a dashboard says "Custom element doesn't exist: color-light-scene-card" (a page kept open
  through the install or a restart); Home Assistant then draws the card by itself. It loads the resource's own
  file, so the card never loads twice. Pages opened before this build still need one reload.
- **A page reloads itself once when Home Assistant has a newer build** than the card it runs (after an update and
  restart with the page left open), as Plex Center does.

## v2026.12.17.14

- **The Color Light & Scene Card ships with the integration** (`custom:color-light-scene-card`; the integration
  adds it as a Dashboard resource). It is the Color Light Manager Card (v294) with its looks, layouts and editor,
  now on the integration:
  - **Scene Group** per card (`scene_group`, picked in the editor): scene buttons start their scene through the
    group (`color_light_manager.apply`) and are lit while the group's select says it's on; Off for the card's
    lights is the group's Off (`color_light_manager.off`), so only its own lights go off; a Scene Tracker shows the
    group's scene. No more input_select writes for that group.
  - Colours, whites and sliders for the group's lights go through `color_light_manager.turn_on` (each light's Send
    Method). Lights outside a group get `light.turn_on` with their Send Method from the integration.
  - Last colours and Favorites come from the integration, the same on every device and user.
  - Without the integration the card shows one notice.
  - The editor's Send Methods panel points at the integration's Lights tab; its Scene Groups panel is now the
    card's Scene Group picker.
  - It can sit on the same dashboard as the old HACS card.
- Websocket commands for the card, open to every logged-in user: `card/subscribe` (Scene Groups, Send Methods,
  last colours, Favorites, pushed when they change) and `card/favorites/*`. The page's commands stay admin-only.
- The Scene Group select lists its scenes (`scenes` attribute, in option order).
- `color_light_manager.turn_on` takes `rgbw_color` and `rgbww_color`.
- `tools/convert_card.py`: moves an old card's YAML onto the new card.

## v2026.12.16.13

- **Scene Groups from your cards** (Migration tab): each Color Light Manager card's Scene Group (the `input_select`
  its scene buttons set) is listed with its scenes, their names and the lights, and **Make a Scene Group** turns it
  into a real one. It also lists the automations and scripts that still use the old helper, to point at the new
  select. The helper itself is left as it is.

## v2026.12.16.12

- **Scene Builder (Scenes tab).** Make and edit scenes from any lights: each light On or Off, its brightness, and a
  white (Kelvin), a colour, or a **palette** colour (your Color Entities). **Capture** takes what the lights are doing
  now; **Show on the lights** sends the values without saving.
  - Each scene is a `scene.*` entity, so Scene Groups, automations and voice can use it.
  - It's applied in **parts**, all at once: one Zigbee2MQTT group command for each Z2M group the scene fills (stored
    in the bulbs, so those lights change together), and a command per light for the rest. The editor shows the split
    before you save. Saving sets the Z2M lights to the values, then stores them; deleting removes them from Z2M.
  - A scene whose palette colour has changed since it was saved says so.
  - Scene Groups match a built scene by its values.
- **Lights tab.**
  - **Send Methods** per light (moved from the card): send a white as Kelvin, xy, hue/saturation, RGB, RGBW or
    RGBWW, and an effect in its own command. Used by everything the integration sends, including
    `color_light_manager.turn_on`.
  - Each light's **last colour**, kept in Home Assistant (the same on every device).
  - **Favorites**, shared by every device: add, rename, reorder, delete.

## v2026.12.16.11

- **Play & record is now Learn.** It keeps what each light does in the integration (for Scene Groups' matching) and
  no longer writes an HA copy to `scenes.yaml`: the copy isn't needed, and an HA scene changes its lights one by
  one, which the theater test showed clearly against the Zigbee2MQTT scene. Settings can still turn the copies on.
  Copies written by earlier builds can be removed from the Migration tab (the learned values are kept).
- **▶ HA** (was ▶ HA copy) and Compare send the learned values a command per light, all at once.
- Action `color_light_manager.learn` (`play_and_record` still works).

## v2026.12.16.10

- **Zigbee2MQTT over MQTT.** The integration reads Zigbee2MQTT's groups (`zigbee2mqtt/bridge/groups`: members and
  stored scenes) and matches each member to its Home Assistant light. A Z2M group doesn't need a light entity in HA.
- **Off is one group command per Zigbee2MQTT group**, so the lights go dark at the same moment; lights outside a Z2M
  group it fills get `light.turn_off`, sent at the same time. Each group's card says how Off reaches its lights.
- Settings: the Zigbee2MQTT base topic (`zigbee2mqtt` by default).

## v2026.12.16.9

- **Fix: a play could start before Home Assistant saw the lights go off.** It waited at most 3 s for the off, and
  Zigbee2MQTT can be slower; an HA scene then skips the lights HA still shows as it wants them, so nothing changed
  ("0/12 lights"). Plays now wait until every light shows off (up to the time limit).
- Each ▶ play's result says how many lights changed, how many light commands were sent, and any light that still
  showed on when the scene started; a play where no light reported is marked as failed.

## v2026.12.16.8

- **Fix: ▶ Z2M scene, ▶ HA copy, Compare and Play & record could wait a minute or more** before finishing. They wait
  for the lights to settle, and counted every report, but many Zigbee2MQTT lights re-send an unchanged state every
  second or so, so the lights never looked settled until the time limit (30 s, twice per play). Only real changes
  count now.
- The running bar shows how long the current step has been going.
- The editor's **Saved** button is transparent with a green border and green text, as in the other integrations.

## v2026.12.16.7

- **Scene Groups no longer flicker to None after a Zigbee2MQTT scene.** Z2M reports a scene's lights one by one over
  several seconds (8.6 s for the theater's Bright). A just-started scene is now kept until the group's lights have
  stopped reporting for the settling time (2 s by default, at most 30 s plus the transition), then checked.
- **Every play starts clean**: after turning the lights off, Play & record, Compare and measure wait until the lights
  have gone quiet, so late "off" reports don't land in the recording or the numbers.
- **▶ Z2M scene and ▶ HA copy** on the Migration tab: each plays one way only, from all off, to watch and compare.
- **Scene Groups tab**: actions are icons (why, export, edit, delete); scenes and Off are chips; a dashed
  **+ Scene Group** with **Import** and **Export all** beside it. **Export** one group or all as JSON, **Import**
  them (an existing group is replaced only if you say so; entities not found are listed).
- **Editor**: Cancel and Save on its title row; Save is a green **Saved** when nothing has changed.

## v2026.12.16.6

- **Fix: Play & record missed the lights a scene keeps off.** From all off, a light the scene keeps off doesn't
  change, and Zigbee2MQTT sends nothing for it, so it was left out of the copy (the theater's Dinner copy had 4 of
  its 12 lights). A second pass now turns just those lights on and plays the scene again: the ones that go off are
  recorded as off; the rest are put back off. Record Dinner again to fix its copy.
- **Entity pickers** on the page work as Plex Center's: focus lists every light or scene, typing filters by any
  words of the name or id, tap one (or Enter) to pick it. Half-typed text is never added.

## v2026.12.16.5

- **Scene Groups**: a set of lights and the scenes that replace each other on them, each with a select
  (`select.<name>_scene_group`) whose state is worked out from what the lights are doing.
  - A scene started anywhere counts (the card, an automation, voice, a Zigbee2MQTT wall button); a light changed by
    hand past the tolerances takes the group to None, and `diverged_from` says which scene it left; all lights off is
    Off.
  - Choosing an option starts the scene (kept while it settles, then checked) or turns the group off. Off turns off
    only the group's lights, and leaves a light on that another group in a scene also uses.
  - Zigbee2MQTT scenes are matched through their HA copy; scenes HA can't read count as "last started, and nothing
    changed since".
  - Colours are compared in xy, whites in Kelvin, converting when a bulb reports in the other mode. When a group
    leaves its scene: past the tolerances (default), on any change, or only when a light turns on or off.
- **Scene Groups tab** on the page: each group with its scene, a button per scene, Off, and **Why** (which lights
  don't match, and by how much); add, edit and delete groups.
- Actions `color_light_manager.apply`, `.off`, `.turn_on`, `.reevaluate`; event
  `color_light_manager_scene_changed`.

## v2026.12.16.4

- The page's tab is now **Migration**, and its first section **Scene Inspection**.

## v2026.12.16.3

- **The integration's page** (sidebar → Color Lights & Scenes, admins only): the *Scene copies* tab lists every scene
  to copy with the lights it will record and its HA copy, and runs **Check**, **Play & record** (one or all),
  **Compare** (the Z2M scene, then its HA copy) and **Compare all, 3 rounds** (ends with a summary per scene).
- **Results** are kept across restarts (the newest 500), each with **Pass** / **Fail**, plus **Copy report** and
  **Clear**. One job at a time, with **Stop**.

## v2026.12.16.2

- First published build. One pattern less in the default never-record list: only lights that report after the
  scene plays are recorded, so anything the scene doesn't change stays out of the copy anyway.

## v2026.12.16.1

- First build: scene copies.
  - Finds the scenes Color Light Manager cards use that Home Assistant can't read (Zigbee2MQTT scenes stored on the
    bulbs) and adds a **Play & record** button for each, plus **Play & record all**, on the *Scene copies* device.
    Found again when a dashboard changes or scenes reload.
  - Play & record turns the card's lights off, plays the scene, waits until the lights settle, and saves the lights
    that reported to `scenes.yaml` as "<scene> (HA)". A copy is replaced, never doubled; a backup of `scenes.yaml`
    is kept before the first write. Lights that match the never-record patterns (slaves, Tapo …) are
    left out.
  - `color_light_manager.measure`: plays a scene, or its HA copy, from all off and returns when each light reported
    and the spread from the first to the last.
  - `color_light_manager.play_and_record` and `color_light_manager.scan_cards` actions.
