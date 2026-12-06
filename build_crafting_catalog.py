"""Build the recipe catalog from WoW Forever client-table CSV exports."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path


PROFESSION_ROOTS = {40, 129, 164, 165, 171, 182, 185, 186, 197, 202, 333, 356, 393}


def build_catalog(exports, item_catalog, output):
    def rows(table):
        with (exports / f"{table}.csv").open(encoding="utf-8-sig", newline="") as source:
            yield from csv.DictReader(source)

    items = json.loads(item_catalog.read_text(encoding="utf-8"))
    skill_lines = {int(row["ID"]): row for row in rows("SkillLine")}
    professions = defaultdict(set)
    for row in rows("SkillLineAbility"):
        skill = int(row["SkillLine"])
        if skill not in skill_lines:
            continue
        parent = int(skill_lines[skill]["ParentSkillLineID"])
        root = parent or skill
        if root in PROFESSION_ROOTS:
            professions[int(row["Spell"])].add(skill_lines[root]["DisplayName_lang"])

    names = {int(row["ID"]): row["Name_lang"] for row in rows("SpellName")}
    reagents = {}
    for row in rows("SpellReagents"):
        spell = int(row["SpellID"])
        if spell not in professions:
            continue
        amounts = Counter()
        for slot in range(8):
            item = int(row[f"Reagent_{slot}"])
            count = int(row[f"ReagentCount_{slot}"])
            if item > 0 and count > 0:
                amounts[item] += count
        if amounts:
            reagents[spell] = sorted(amounts.items())

    crafts = defaultdict(list)
    for row in rows("SpellEffect"):
        spell = int(row["SpellID"])
        item = int(row["EffectItemType"])
        if row["Effect"] != "24" or item <= 0 or spell not in reagents or row["DifficultyID"] != "0":
            continue
        name = names.get(spell) or items["items"].get(str(item), ("",))[0] or f"Recipe #{spell}"
        if "(test)" in name.casefold() or "[dnt]" in name.casefold():
            continue
        count = max(1, int(float(row["EffectBasePointsF"])))
        if any(reagent == item for reagent, _ in reagents[spell]):
            continue
        crafts[item].append((spell, name, sorted(professions[spell]), count, float(row["Variance"]) != 0,
                             reagents[spell]))

    learn_effects = {int(row["ID"]): int(row["SpellID"]) for row in rows("ItemEffect") if row["TriggerType"] == "6"}
    recipes = defaultdict(set)
    subclasses = items["subcategories"].get("9", {})
    for item, (name, _, category, subclass) in items["items"].items():
        label = subclasses.get(str(subclass))
        if name and category == 9 and subclass != 0 and label:
            recipes[int(item)].add(label)
    for row in rows("ItemXItemEffect"):
        spell = learn_effects.get(int(row["ItemEffectID"]))
        if spell in professions:
            recipes[int(row["ItemID"])].update(professions[spell])

    output.write_text(json.dumps({"build": items["build"],
                                  "crafts": {item: sorted(options) for item, options in sorted(crafts.items())},
                                  "recipes": {item: sorted(labels) for item, labels in sorted(recipes.items())}},
                                 ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Built {len(crafts):,} crafted outputs and {len(recipes):,} profession recipe items.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exports", required=True, type=Path)
    parser.add_argument("--items", type=Path, default=Path(__file__).parent / "companion-art" / "items" / "catalog.json")
    args = parser.parse_args()
    build_catalog(args.exports, args.items, args.items.with_name("crafting.json"))
