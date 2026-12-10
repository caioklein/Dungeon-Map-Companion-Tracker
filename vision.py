from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import struct
from time import monotonic

import cv2
import numpy as np
from PIL import Image


WIDTH, HEIGHT, WORLD_WIDTH = 1002, 668, 1120.6
REFERENCE_SCALE = 0.60
HEADER_COLORS = np.array(
    [(14, 20, 28), (28, 20, 28), (14, 34, 28), (14, 20, 42), (28, 34, 28), (28, 34, 42)],
    dtype=np.int16,
)
GRID_ROWS, GRID_COLUMNS = 9, 23
PAYLOAD_SIZE = 44


@dataclass(frozen=True)
class Rect:
    left: float
    top: float
    width: float
    height: float

    def contains(self, x, y):
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height

    def pixels(self, width, height):
        return (
            round(self.left * width), round(self.top * height),
            round((self.left + self.width) * width), round((self.top + self.height) * height),
        )


@dataclass(frozen=True)
class Layout:
    page: Rect
    canvas: Rect
    minimap: Rect
    transform: tuple
    radius: float
    instance: int
    floor: int
    surveyed: bool = False
    level_spacing: float = 0
    other_areas_visible: bool = False

    def art_position(self, u, v, level_delta=0):
        xx, xy, x0, yx, yy, y0 = self.transform
        x = xx * u + xy * v + x0
        y = yx * u + yy * v + y0 - level_delta * self.level_spacing
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None
        point = self.page.left + x * self.page.width, self.page.top + y * self.page.height
        return point if self.canvas.contains(*point) else None


def decode_layout(data):
    if len(data) != PAYLOAD_SIZE or data[0] not in (1, 2):
        return None
    surveyed = data[0] == 2
    instance = int.from_bytes(data[1:3], "big")
    floor = data[3] & 63 if surveyed else data[3]
    stacked = surveyed and bool(data[3] & 128)
    if not instance or not floor:
        return None
    a = b = 0
    for value in data[:-2]:
        a = (a + value) % 255
        b = (b + a) % 255
    if data[-2:] != bytes((a, b)):
        return None
    values = struct.unpack(">19H", data[4:-2])
    geometry = [(number - 32768) / 4096 for number in values[:18]]
    page, canvas, minimap = (Rect(*geometry[index:index + 4]) for index in (0, 4, 8))
    level_spacing = page.top if stacked else 0
    if stacked:
        if level_spacing <= 0:
            return None
        page = canvas
    for box in (canvas, minimap):
        if not (0 <= box.left < box.left + box.width <= 1.001
                and 0 <= box.top < box.top + box.height <= 1.001):
            return None
    if page.width <= 0 or page.height <= 0:
        return None
    return Layout(page, canvas, minimap, tuple(geometry[12:18]), values[-1] / 16,
                  instance, floor, surveyed, level_spacing, stacked and bool(data[3] & 64))


SURVEY_GRID = (52, 36)


def surveyed_layer(position, matched_layer, areas):
    """Resolve the surface under a match when adjacent WMO rooms overlap."""
    x, y = position
    columns, rows = SURVEY_GRID
    containing = []
    for layer, area in enumerate(areas):
        left, top, right, bottom = area["rect"]
        if not (left <= x < right and top <= y < bottom):
            continue
        column = int((x - left) / (right - left) * columns)
        row = int((y - top) / (bottom - top) * rows)
        if area["hit"][row * columns + column] == "1":
            if layer == matched_layer:
                return matched_layer
            containing.append(layer)
    # The image matcher dilates its search masks to allow for small errors
    # near steps. Switch floors only if the undilated masks resolve the overlap.
    return containing[0] if len(containing) == 1 else matched_layer


def surveyed_position(layout, position, layer, areas):
    area = areas[layer]
    level_delta = 0
    if layout.level_spacing:
        if layout.floor > len(areas):
            return None, "The selected area has no matching terrain reference."
        selected = areas[layout.floor - 1]
        if layer + 1 != layout.floor and (not layout.other_areas_visible
                                        or selected.get("wing") and selected.get("wing") != area.get("wing")):
            return None, f"Select Area {layer + 1} to see your position."
        level_delta = area["level"] - selected["level"]
    elif area["page"] != layout.floor:
        return None, f"Switch to Floor {area['page']} to see your position."
    return layout.art_position(*position, level_delta=level_delta), f"Your position is in {area['name']}, outside the visible map."


class LayoutReader:
    def __init__(self):
        self.last = None

    def reset(self):
        self.last = None

    def read(self, bgr):
        if self.last:
            layout = self._sample(bgr, *self.last)
            if layout:
                return layout
        self.last = None
        # The map window is centered and the finder is at the right of its header.
        height, width = bgr.shape[:2]
        offset = width // 2
        header = np.ascontiguousarray(bgr[:height // 2, offset:])
        first, second = (tuple(int(value) for value in color) for color in HEADER_COLORS[4:])

        # The parchment header is within six RGB levels of a finder color.
        # Look for the precise border first so it does not merge with the skin.
        for tolerance in (2, 6):
            masks = [cv2.inRange(header, tuple(value - tolerance for value in color),
                                 tuple(value + tolerance for value in color)) for color in (first, second)]
            _, _, regions, _ = cv2.connectedComponentsWithStats(cv2.bitwise_or(*masks), connectivity=8)
            for left, top, width, height, area in regions[1:]:
                if not (23 <= width <= 260 and 9 <= height <= 68 and 3.3 <= width / height <= 4.5):
                    continue
                if not 0.08 <= area / (width * height) <= 0.35:
                    continue
                left += offset
                x = left + width // (2 * GRID_COLUMNS)
                y = top + height // (2 * GRID_ROWS)
                xs = self._finder_centers(bgr[y, left:left + width], GRID_COLUMNS)
                ys = self._finder_centers(bgr[top:top + height, x], GRID_ROWS)
                if xs is None or ys is None:
                    continue
                candidate = (left + xs, top + ys)
                layout = self._sample(bgr, *candidate)
                if layout:
                    self.last = candidate
                    return layout

    @staticmethod
    def _finder_centers(pixels, count):
        # Use the alternating border cells as a ruler. At fractional UI scales
        # the game rounds some cells to one pixel and others to two.
        distances = np.max(np.abs(pixels.astype(np.int16)[:, None] - HEADER_COLORS[4:]), axis=-1)
        shades = np.argmin(distances, axis=1)
        boundaries = np.flatnonzero(shades[1:] != shades[:-1]) + 1
        if shades[0] != 0 or len(boundaries) != count - 1 or np.min(distances, axis=1).max() > 6:
            return None
        edges = np.concatenate(([0], boundaries, [len(pixels)]))
        return (edges[1:] + edges[:-1] - 1) // 2

    @staticmethod
    def _sample(bgr, xs, ys):
        if xs[-1] >= bgr.shape[1] or ys[-1] >= bgr.shape[0]:
            return None
        colors = bgr[ys[:, None], xs].astype(np.int16)
        distances = np.max(np.abs(colors[:, :, None] - HEADER_COLORS), axis=-1)
        indexes = np.argmin(distances, axis=-1)
        if not np.all(indexes[0] == 4 + np.arange(GRID_COLUMNS) % 2):
            return None
        if not np.all(indexes[:, 0] == 4 + np.arange(GRID_ROWS) % 2):
            return None
        payload = indexes[1:, 1:].reshape(-1, 4)
        if (payload > 3).any() or np.min(distances, axis=-1).max() > 6:
            return None
        return decode_layout(bytes((payload @ [64, 16, 4, 1]).tolist()))


def load_hall_references():
    folder = Path(__file__).with_name("Layers")
    layers = []
    for name in ("overview", "lower", "caves"):
        with Image.open(folder / f"3065-{name}.png") as image:
            layers.append(np.array(image.convert("L")))
    return layers[0], tuple(layers[1:])


class ReferenceCatalog:
    SURVEYS = {109: "temple-areas.json", 229: "spire-areas.json", 230: "brd-areas.json"}

    def __init__(self, folder=None):
        self.folder = folder or Path(__file__).with_name("Layers")
        self.instances = json.loads((self.folder / "catalog.json").read_text(encoding="utf-8"))

    def floor(self, instance, index):
        dungeon = self.instances.get(str(instance))
        if dungeon:
            return dungeon["floors"].get(str(index))

    def title(self, instance, index):
        dungeon = self.instances[str(instance)]
        info = dungeon["floors"][str(index)]
        if info["name"] == dungeon["name"]:
            return dungeon["name"]
        return f'{dungeon["name"]} · {info["name"]}'

    @lru_cache(maxsize=5)
    def matcher(self, instance, index):
        info = self.floor(instance, index)
        if not info or not info.get("files"):
            return None
        images = []
        for filename in info["files"]:
            with Image.open(self.folder / filename) as image:
                images.append(np.array(image.convert("L")))
        # A minimap can show adjoining floors near a stair. Its context
        # variants add terrain for matching, while the primary image still
        # defines which part of the selected floor can hold the player.
        centers = None
        if info.get("center_on_primary"):
            terrain = (images[0] > int(images[0][0, 0]) + 17).astype(np.uint8)
            centers = (terrain,) * len(images)
        return FloorMatcher(images[0], images[1:], info["world_width"], centers)

    def other_floors(self, instance, current):
        floors = self.instances.get(str(instance), {}).get("floors", {})
        alternatives = (int(index) for index, floor in floors.items() if int(index) != current and floor.get("files"))
        return sorted(alternatives, key=lambda index: (abs(index - current), index))

    @lru_cache(maxsize=1)
    def survey(self, instance):
        filename = self.SURVEYS.get(instance)
        if filename is None:
            return None, None
        data = json.loads((self.folder / filename).read_text(encoding="utf-8"))
        images, centers = [], []
        for area in data["areas"]:
            with Image.open(self.folder / area["file"]) as image:
                images.append(np.array(image.convert("L")))
            left, top, right, bottom = (round(coord * size) for coord, size in zip(area["rect"], (WIDTH, HEIGHT) * 2))
            footprint = np.frombuffer(area["hit"].encode("ascii"), dtype=np.uint8).reshape(SURVEY_GRID[::-1]) == ord("1")
            mask = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
            mask[top:bottom, left:right] = cv2.resize(footprint.astype(np.uint8),
                                                       (right - left, bottom - top), interpolation=cv2.INTER_NEAREST)
            centers.append(mask)
        west, east = data["bounds"][1], data["bounds"][3]
        return FloorMatcher(images[0], images[1:], west - east, centers), data["areas"]


def features(gray):
    image = np.asarray(gray, dtype=np.float32) / 255
    image = cv2.GaussianBlur(image, (0, 0), 0.9)
    dx = cv2.Sobel(image, cv2.CV_32F, 1, 0, scale=0.25)
    dy = cv2.Sobel(image, cv2.CV_32F, 0, 1, scale=0.25)
    return np.dstack((dx, dy))


class FloorFallback:
    """Suggest a different floor after two strong matches with its reference."""

    def __init__(self, catalog, instance, current):
        self.catalog, self.instance = catalog, instance
        self.floors = catalog.other_floors(instance, current)
        self.reset()

    def reset(self):
        self.index = 0
        self.candidate = None
        self.misses = 0

    def locate(self, minimap, radius):
        if not self.floors:
            return None
        self.misses += 1
        if self.misses <= 2:
            return None
        index = self.floors[self.index]
        if self.candidate is None:
            self.candidate = self.catalog.matcher(self.instance, index)
            self.candidate.reset()
        matcher = self.candidate
        point = matcher.locate(minimap, radius)
        match = matcher.previous or matcher.pending
        if match is None or match.score < 0.72:
            self.candidate = None
            self.index = (self.index + 1) % len(self.floors)
            return None
        if point is not None:
            return index


@dataclass(frozen=True)
class Match:
    x: float
    y: float
    diameter: int
    score: float
    layer: int

    def distance(self, other):
        return float(np.hypot(self.x - other.x, self.y - other.y))


class FloorMatcher:
    """Localize the center of the minimap, independent of the icons it draws."""

    MIN_SCORE = 0.47
    MIN_GAP = 0.065
    SEARCH_HALF_WIDTH = 72
    SEPARATION = 13
    PAD = 190
    MAX_DIAMETER = 900

    def __init__(self, reference, layers=(), world_width=WORLD_WIDTH, centers=None):
        self.world_width = world_width
        self.reference_scale = min(REFERENCE_SCALE, world_width / 700)
        self.width = round(WIDTH * self.reference_scale)
        self.height = round(HEIGHT * self.reference_scale)
        self.references = []
        for image in (reference, *layers):
            if image.shape != (HEIGHT, WIDTH):
                raise ValueError("A floor reference has the wrong dimensions.")
            downsized = cv2.resize(image, (self.width, self.height), interpolation=cv2.INTER_AREA)
            padded = cv2.copyMakeBorder(downsized, self.PAD, self.PAD, self.PAD, self.PAD,
                                        cv2.BORDER_CONSTANT, value=int(image[0, 0]))
            self.references.append(features(padded))
        self.layers = tuple(range(len(self.references)))
        self.centers = None
        self.minimum_diameter = 18 if centers is not None else 35
        if centers is not None:
            self.centers = []
            for mask in centers:
                small = cv2.resize(mask, (self.width, self.height), interpolation=cv2.INTER_NEAREST)
                small = cv2.dilate(small, np.ones((5, 5), np.uint8))
                self.centers.append((small != 0, cv2.boundingRect(small)))
        self.sizes = {}
        self.reset()

    def reset(self):
        self.anchor = None
        self.anchor_time = 0
        self.radius = None
        self.suspend()

    def suspend(self):
        self.previous = None
        self.pending = None

    def _template(self, minimap, occluded, diameter):
        # Cropping the outer ring before matching prevents the compass and mask
        # edge from posing as terrain. The native player arrow is always central.
        if diameter not in self.sizes:
            half = min(round(diameter * 0.39), self.PAD - 2)
            ys, xs = np.ogrid[-half:half + 1, -half:half + 1]
            radius = np.hypot(xs, ys)
            inner = min(diameter * 0.11, half * 0.36)
            mask = ((radius >= inner) & (radius <= min(half, diameter * 0.37))).astype(np.uint8)
            self.sizes[diameter] = (half, mask)
        half, mask = self.sizes[diameter]
        # Sample a bounded patch of the virtual image at the real scale. At
        # wide zoom the outer edge can be hundreds of reference pixels away.
        size = 2 * half + 5
        sx, sy = minimap.shape[1] / diameter, minimap.shape[0] / diameter
        start = diameter // 2 - half - 1.5
        transform = np.float32([[sx, 0, start * sx - 0.5], [0, sy, start * sy - 0.5]])
        flags = cv2.WARP_INVERSE_MAP
        resized = cv2.warpAffine(minimap, transform, (size, size), flags=flags | cv2.INTER_LINEAR)
        region = np.s_[2:-2, 2:-2]
        template = features(resized)[region]
        if occluded is not None:
            covered = cv2.warpAffine(occluded, transform, (size, size), flags=flags | cv2.INTER_NEAREST)
            mask = mask & (covered[region] == 0).astype(np.uint8)
        samples = int(mask.sum())
        if samples < 80:
            return None, None
        # At wide zoom most of a small room's minimap can be blank. Require
        # enough total edge detail without penalizing the surrounding space.
        energy = np.square(template[mask != 0]).sum()
        if energy < 2 * min(samples, 4000) * 0.016 ** 2:
            return None, None
        return np.ascontiguousarray(template), mask

    def _search(self, minimap, sizes, around=None, occluded=None, layers=None):
        best = []
        layers = self.layers if layers is None else layers
        left, top, right, bottom = 0, 0, self.width, self.height
        if around:
            span = self.SEARCH_HALF_WIDTH
            left, top = max(0, int(around.x) - span), max(0, int(around.y) - span)
            right, bottom = min(right, int(around.x) + span), min(bottom, int(around.y) + span)
        for diameter in sizes:
            template, mask = self._template(minimap, occluded, diameter)
            if template is None:
                continue
            half = template.shape[0] // 2
            for index in layers:
                x0, y0, x1, y1 = left, top, right, bottom
                if self.centers:
                    _, (x, y, w, h) = self.centers[index]
                    x0, y0, x1, y1 = max(x0, x), max(y0, y), min(x1, x + w), min(y1, y + h)
                    if x1 <= x0 or y1 <= y0:
                        continue
                area = self.references[index][y0 + self.PAD - half:y1 + self.PAD + half,
                                              x0 + self.PAD - half:x1 + self.PAD + half]
                response = cv2.matchTemplate(area, template, cv2.TM_CCORR_NORMED, mask=mask)
                if self.centers:
                    response[~self.centers[index][0][y0:y1, x0:x1]] = -1
                response[~np.isfinite(response)] = -1
                response[(response < -1) | (response > 1.0001)] = -1
                for _ in range(2):
                    _, score, _, (x, y) = cv2.minMaxLoc(response)
                    if score < self.MIN_SCORE:
                        break
                    best.append(Match(x0 + x, y0 + y, diameter, score, index))
                    cv2.circle(response, (x, y), self.SEPARATION, -1, -1)
        best.sort(key=lambda point: point.score, reverse=True)
        if not best:
            return None
        top = best[0]
        alternative = next((match for match in best[1:]
                            if match.distance(top) > self.SEPARATION), None)
        if alternative and top.score - alternative.score < self.MIN_GAP:
            return None
        return top

    def _sizes(self, radius):
        base = radius * 2 * self.width / self.world_width if radius else 160
        return sorted({self._diameter(round(base * ratio))
                       for ratio in (0.72, 0.86, 0.92, 0.96, 1, 1.04, 1.08, 1.16, 1.34)})

    def _diameter(self, value):
        return min(self.MAX_DIAMETER, max(self.minimum_diameter, value))

    def locate(self, minimap, radius):
        if min(minimap.shape[:2]) < 60 or max(minimap.shape[:2]) / min(minimap.shape[:2]) > 1.2:
            self.suspend()
            return None
        if radius != self.radius:
            self.reset()
            self.radius = radius
        occluded = None
        if minimap.ndim == 3:
            maximum = minimap.max(axis=2)
            minimum = minimap.min(axis=2)
            bright_icons = ((maximum >= 190) & (maximum - minimum >= 100)).astype(np.uint8)
            occluded = cv2.dilate(bright_icons, np.ones((5, 5), np.uint8))
            minimap = cv2.cvtColor(minimap, cv2.COLOR_BGR2GRAY)
        around = self.previous or self.pending
        found = None
        if around:
            sizes = sorted({self._diameter(around.diameter + offset) for offset in (-3, 0, 3)})
            found = self._search(minimap, sizes, around, occluded, None if self.centers else (around.layer,))
            if not self.centers and (not found or found.score < 0.62):
                found = self._search(minimap, sizes, around, occluded)
        elif self.anchor and monotonic() - self.anchor_time < 35:
            sizes = sorted({self._diameter(self.anchor.diameter + offset) for offset in (-6, -3, 0, 3, 6)})
            nearby = self._search(minimap, sizes, self.anchor, occluded)
            if nearby and nearby.score >= 0.58:
                found = nearby
        if found is None:
            found = self._search(minimap, self._sizes(radius), occluded=occluded)
        if found is None:
            self.suspend()
            return None
        if around is None or found.distance(around) > self.SEPARATION or self.centers and found.layer != around.layer:
            self.previous, self.pending = None, found
            return None
        self.previous, self.pending = found, None
        self.anchor, self.anchor_time = found, monotonic()
        return (found.x + 0.5) / self.width, (found.y + 0.5) / self.height
