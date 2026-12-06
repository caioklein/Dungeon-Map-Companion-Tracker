"""Build the Money Maker reference data from Forever client exports and local assets."""

import argparse
import csv
import json
from pathlib import Path
from struct import Struct, unpack_from
import sys

from PIL import Image


BUILD = "1.60.1.71037"
# These two builds share the Item and ItemSparse layouts used below.
CACHE_BUILDS = {70938, 71037}
ITEM = 0x50238EC2
ITEM_SPARSE = 0x919BE54E
ITEM_APPEARANCE = 0x42261B89
ITEM_MODIFIED_APPEARANCE = 0xE491AC55
TABLES = {ITEM, ITEM_SPARSE, ITEM_APPEARANCE, ITEM_MODIFIED_APPEARANCE}
HOTFIX = Struct("<4siiiIiiB3x")
FALLBACK_ICON = 134400
TILE, SIDE = 32, 16


def records_from(path):
    cache = path.read_bytes()
    if len(cache) < 44:
        return
    magic, version, build = unpack_from("<4sII", cache)
    if (magic, version) != (b"XFTH", 9) or build not in CACHE_BUILDS:
        return
    offset = 44
    while offset + HOTFIX.size <= len(cache):
        tag, _, push, _, table, item, size, state = HOTFIX.unpack_from(cache, offset)
        start = offset + HOTFIX.size
        offset = start + size
        if tag != b"XFTH" or size < 0 or offset > len(cache):
            break
        if state == 1 and size and item > 0 and table in TABLES:
            yield (table, item), push, cache[start:offset]


def apply_local_cache(wow, types, names, appearances, modified):
    folder = wow / "_forever_" / "Cache" / "ADB" / "enUS"
    cache_files = sorted(folder.glob("DBCache.bin*.tmp"))
    cache_files.append(folder / "DBCache.bin")
    latest = {}
    for path in cache_files:
        try:
            for key, push, blob in records_from(path):
                if key not in latest or push >= latest[key][0]:
                    latest[key] = push, blob
        except (OSError, ValueError):
            continue

    for (table, item), (_, blob) in latest.items():
        if table == ITEM and len(blob) >= 17:
            # Item layout 9A2A4834. Class, subclass and icon use fixed offsets.
            category, subtype = unpack_from("<iB", blob)
            icon, = unpack_from("<I", blob, 13)
            if 0 <= category <= 30:
                types[item] = icon, category, subtype
        elif table == ITEM_SPARSE:
            # ItemSparse layout 6FCC3191. Display is the fifth inline string.
            text = blob.split(b"\0", 5)
            if len(text) == 6 and text[4]:
                try:
                    names[item] = text[4].decode("utf-8")
                except UnicodeDecodeError:
                    continue
        elif table == ITEM_APPEARANCE and len(blob) >= 9:
            appearances[item], = unpack_from("<I", blob, 5)
        elif table == ITEM_MODIFIED_APPEARANCE and len(blob) >= 20:
            modified[item] = unpack_from("<IIII", blob, 4)


def make_catalog(exports, wow, output, extractor):
    sys.path.insert(0, str(extractor))
    from casc import Casc, Encrypted
    from minimap import blp

    def read(table):
        with (exports / f"{table}.csv").open(encoding="utf-8-sig", newline="") as source:
            yield from csv.DictReader(source)

    types = {int(row["ID"]): (int(row["IconFileDataID"]), int(row["ClassID"]), int(row["SubclassID"]))
             for row in read("Item")}
    names = {int(row["ID"]): row["Display_lang"] for row in read("ItemSparse") if row["Display_lang"].strip()}
    categories = {int(row["ClassID"]): row["ClassName_lang"].replace("(OBSOLETE)", "") for row in read("ItemClass")}
    subcategories = {}
    for row in read("ItemSubClass"):
        label = row["VerboseName_lang"] or row["DisplayName_lang"]
        if label:
            subcategories.setdefault(int(row["ClassID"]), {})[int(row["SubClassID"])] = label

    appearances = {int(row["ID"]): int(row["DefaultIconFileDataID"]) for row in read("ItemAppearance")}
    modified = {int(row["ID"]): (int(row["ItemID"]), int(row["ItemAppearanceModifierID"]),
                                  int(row["ItemAppearanceID"]), int(row["OrderIndex"]))
                for row in read("ItemModifiedAppearance")}
    apply_local_cache(wow, types, names, appearances, modified)
    for item, _, appearance, _ in sorted(modified.values(), key=lambda row: (row[1] != 0, row[3])):
        if item in types and not types[item][0] and appearances.get(appearance):
            _, category, subtype = types[item]
            types[item] = appearances[appearance], category, subtype
    client = Casc(str(wow), "wowf")
    output.mkdir(parents=True, exist_ok=True)
    icons = []
    missing = []
    sheet = Image.new("RGBA", (TILE * SIDE, TILE * SIDE))

    def save_sheet():
        sheet.save(output / f"icons-{(len(icons) - 1) // (SIDE * SIDE)}.png", optimize=True)

    for icon in sorted({icon for icon, _, _ in types.values() if icon > 0} | {FALLBACK_ICON}):
        try:
            tile = blp(client.read(icon)).convert("RGBA").resize((TILE, TILE), Image.Resampling.LANCZOS)
        except (Encrypted, KeyError, OSError, ValueError):
            missing.append(icon)
            continue
        index = len(icons) % (SIDE * SIDE)
        icons.append(icon)
        sheet.paste(tile, (index % SIDE * TILE, index // SIDE * TILE))
        if len(icons) % (SIDE * SIDE) == 0:
            save_sheet()
            sheet = Image.new("RGBA", (TILE * SIDE, TILE * SIDE))
    if len(icons) % (SIDE * SIDE):
        save_sheet()

    data = {
        "build": BUILD, "categories": categories, "subcategories": subcategories, "icons": icons,
        "items": {item: (names.get(item, ""), *fields) for item, fields in sorted(types.items())},
    }
    (output / "catalog.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Prepared {len(types):,} items and {len(icons):,} icons. {len(missing):,} icon textures unavailable.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--wow", type=Path, required=True)
    parser.add_argument("--extractor", type=Path, required=True, help="Folder containing the CASC and BLP readers")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "companion-art" / "items")
    args = parser.parse_args()
    make_catalog(args.exports, args.wow, args.output, args.extractor)
