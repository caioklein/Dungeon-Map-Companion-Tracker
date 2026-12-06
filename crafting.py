"""WoW Forever profession recipes and material requirements."""

from collections import Counter
from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Craft:
    spell: int
    name: str
    professions: tuple
    output: int
    variable_yield: bool
    reagents: tuple


class CraftingCatalog:
    def __init__(self, folder):
        try:
            data = json.loads((folder / "crafting.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.crafts = {int(item): tuple(Craft(spell, name, tuple(professions), output, variable, tuple(map(tuple, reagents)))
                                        for spell, name, professions, output, variable, reagents in recipes)
                       for item, recipes in data.get("crafts", {}).items()}
        self.output_professions = {item: tuple(sorted({name for craft in recipes for name in craft.professions}))
                                   for item, recipes in self.crafts.items()}
        self.recipe_professions = {int(item): tuple(professions) for item, professions in data.get("recipes", {}).items()}

    def requirements(self, item, craft, expand):
        if not expand:
            return dict(craft.reagents)
        materials, surplus = Counter(), Counter()

        def add_material(reagent, count, ancestors):
            choices = self.crafts.get(reagent, ())
            if len(choices) != 1 or choices[0].variable_yield or reagent in ancestors:
                materials[reagent] += count
                return
            consumed = min(count, surplus[reagent])
            surplus[reagent] -= consumed
            count -= consumed
            if not count:
                return
            recipe = choices[0]
            batches = (count + recipe.output - 1) // recipe.output
            surplus[reagent] += batches * recipe.output - count
            for child, quantity in recipe.reagents:
                add_material(child, quantity * batches, ancestors | {reagent})

        for reagent, count in craft.reagents:
            add_material(reagent, count, {item})
        return dict(materials)
