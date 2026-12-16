# Changelog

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
