"""Item metadata and icon sheets shared by saved and live market rows."""

from dataclasses import dataclass
from functools import lru_cache
import json

from PIL import Image, ImageTk


TILE, SIDE = 32, 16
FALLBACK_ICON = 134400


@dataclass(frozen=True)
class ItemDetails:
    name: str
    icon: int
    category: str
    subcategory: str


class ItemCatalog:
    def __init__(self, folder, master):
        self.folder = folder
        self.master = master
        try:
            data = json.loads((folder / "catalog.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.items = data.get("items", {})
        self.categories = data.get("categories", {})
        self.subcategories = data.get("subcategories", {})
        self.icon_index = {icon: position for position, icon in enumerate(data.get("icons", []))}
        self.photos = {}

    def details(self, quote):
        name, icon, category, subcategory = self.items.get(str(quote.item), ("", 0, None, None))
        label = quote.name if quote.name and quote.name != f"Item #{quote.item}" else name or f"Item #{quote.item}"
        category = str(quote.class_id if quote.class_id is not None else category)
        subcategory = str(quote.subclass_id if quote.subclass_id is not None else subcategory)
        return ItemDetails(label, quote.icon or icon, self.categories.get(category, "Uncategorized"),
                           self.subcategories.get(category, {}).get(subcategory, ""))

    @lru_cache(maxsize=6)
    def sheet(self, page):
        with Image.open(self.folder / f"icons-{page}.png") as image:
            return image.convert("RGBA")

    def picture(self, icon, size=22):
        if icon not in self.icon_index:
            icon = FALLBACK_ICON
        if icon not in self.icon_index:
            return ""
        key = icon, size
        if key not in self.photos:
            page, position = divmod(self.icon_index[icon], SIDE * SIDE)
            x, y = position % SIDE * TILE, position // SIDE * TILE
            try:
                tile = self.sheet(page).crop((x, y, x + TILE, y + TILE))
                tile = tile.resize((size, size), Image.Resampling.LANCZOS)
                self.photos[key] = ImageTk.PhotoImage(tile, master=self.master)
            except OSError:
                self.photos[key] = ""
        return self.photos[key]
