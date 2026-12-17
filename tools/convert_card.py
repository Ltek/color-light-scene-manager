#!/usr/bin/env python3
"""Move a Color Light Manager card's YAML onto the Color Light & Scene Card (the card this integration ships).

    tools/convert_card.py card.yaml [--scene-group select.theater_scene_group] > new-card.yaml

What changes (everything else, looks and layout included, is kept as it is):
- type: custom:color-light-manager-card → custom:color-light-scene-card
- with --scene-group: `scene_group` is set; scene buttons lose their Scene Selects (`selects`, the input_select
  the card used to set) and the old unused `scenes` lists; a Scene Tracker on the card's old helper shows the
  Scene Group instead; sections lose their default scene reset (`default_scene_group` / `_option`): the Scene
  Group sees for itself when the lights leave a scene.
- the card's Send Methods (`entity_send_methods`, `temperature_output_format`, `effect_separate_call`) go: they
  are set per light on the integration's page now. Per-light overrides found are listed on stderr, to copy
  there by hand.
- `debug` goes.
"""

from __future__ import annotations

import argparse
import sys

import yaml

OLD, NEW = "custom:color-light-manager-card", "custom:color-light-scene-card"
CARD_METHOD_KEYS = ("entity_send_methods", "temperature_output_format", "effect_separate_call")


def convert(card: dict, scene_group: str | None) -> tuple[dict, list[str]]:
    notes: list[str] = []
    if card.get("type") not in (OLD, NEW):
        raise SystemExit(f"not a Color Light Manager card: type {card.get('type')!r}")
    out: dict = {"type": NEW, **({"scene_group": scene_group} if scene_group else {})}
    for k, v in card.items():
        if k in ("type", "scene_group"):
            continue
        if k in CARD_METHOD_KEYS or k == "debug":
            if k == "entity_send_methods" and v:
                for light, m in v.items():
                    notes.append(f"Send Method to set on the integration's Lights tab: {light}: {m}")
            continue
        out[k] = v
    if not scene_group:
        return out, notes
    helpers: set[str] = set()
    presets = []
    for p in out.get("presets") or []:
        p = dict(p)
        if p.get("mode") == "scene":
            for sel in p.pop("selects", None) or []:
                if isinstance(sel, dict) and sel.get("entity"):
                    helpers.add(sel["entity"])
            p.pop("scenes", None)  # legacy, never fired
        presets.append(p)
    for p in presets:
        if p.get("mode") == "tracker" and (p.get("tracker_entity") in helpers or not p.get("tracker_entity")):
            p["tracker_entity"] = scene_group
    out["presets"] = presets
    sections = []
    for s in out.get("sections") or []:
        s = dict(s)
        if s.get("default_scene_group"):
            helpers.add(s["default_scene_group"])
        s.pop("default_scene_group", None)
        s.pop("default_scene_option", None)
        sections.append(s)
    if sections:
        out["sections"] = sections
    for h in sorted(helpers):
        notes.append(f"No longer used by this card: {h}")
    return out, notes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--scene-group")
    a = ap.parse_args()
    card = yaml.safe_load(open(a.file, encoding="utf-8"))
    out, notes = convert(card, a.scene_group)
    for n in notes:
        print(n, file=sys.stderr)
    yaml.safe_dump(out, sys.stdout, sort_keys=False, allow_unicode=True, width=200)


if __name__ == "__main__":
    main()
