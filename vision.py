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

    def art_position(self, u, v):
        xx, xy, x0, yx, yy, y0 = self.transform
        x, y = xx * u + xy * v + x0, yx * u + yy * v + y0
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None
        point = self.page.left + x * self.page.width, self.page.top + y * self.page.height
        return point if self.canvas.contains(*point) else None


def decode_layout(data):
    if len(data) != PAYLOAD_SIZE or data[0] != 1 or data[1:3] == b"\0\0" or data[3] == 0:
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
    for box in (canvas, minimap):
        if not (0 <= box.left < box.left + box.width <= 1.001
                and 0 <= box.top < box.top + box.height <= 1.001):
            return None
    if page.width <= 0 or page.height <= 0:
        return None
    return Layout(page, canvas, minimap, tuple(geometry[12:18]), values[-1] / 16,
                  int.from_bytes(data[1:3], "big"), data[3])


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
        return FloorMatcher(images[0], images[1:], info["world_width"])


def features(gray):
    image = np.asarray(gray, dtype=np.float32) / 255
    image = cv2.GaussianBlur(image, (0, 0), 0.9)
    dx = cv2.Sobel(image, cv2.CV_32F, 1, 0, scale=0.25)
    dy = cv2.Sobel(image, cv2.CV_32F, 0, 1, scale=0.25)
    return np.dstack((dx, dy))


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

    def __init__(self, reference, layers=(), world_width=WORLD_WIDTH):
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
        self.sizes = {}
        self.reset()

    def reset(self):
        self.anchor = None
        self.anchor_time = 0
        self.suspend()

    def suspend(self):
        self.previous = None
        self.pending = None

    def _template(self, minimap, occluded, diameter):
        # Cropping the outer ring before matching prevents the compass and mask
        # edge from posing as terrain. The native player arrow is always central.
        if diameter not in self.sizes:
            half = round(diameter * 0.39)
            ys, xs = np.ogrid[-half:half + 1, -half:half + 1]
            radius = np.hypot(xs, ys)
            mask = ((radius >= diameter * 0.11) & (radius <= diameter * 0.37)).astype(np.uint8)
            self.sizes[diameter] = (half, mask)
        half, mask = self.sizes[diameter]
        resized = cv2.resize(minimap, (diameter, diameter), interpolation=cv2.INTER_LINEAR)
        center = diameter // 2
        region = np.s_[center - half:center + half + 1, center - half:center + half + 1]
        template = features(resized)[region]
        if occluded is not None:
            covered = cv2.resize(occluded, (diameter, diameter), interpolation=cv2.INTER_NEAREST)
            mask = mask & (covered[region] == 0).astype(np.uint8)
        if mask.sum() < 80:
            return None, None
        if np.sqrt(np.mean(np.square(template[mask != 0]))) < 0.016:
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
                area = self.references[index][top + self.PAD - half:bottom + self.PAD + half,
                                              left + self.PAD - half:right + self.PAD + half]
                response = cv2.matchTemplate(area, template, cv2.TM_CCORR_NORMED, mask=mask)
                response[~np.isfinite(response)] = -1
                response[(response < -1) | (response > 1.0001)] = -1
                for _ in range(2):
                    _, score, _, (x, y) = cv2.minMaxLoc(response)
                    if score < self.MIN_SCORE:
                        break
                    best.append(Match(left + x, top + y, diameter, score, index))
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
        return sorted({min(350, max(35, round(base * ratio)))
                       for ratio in (0.72, 0.86, 0.92, 0.96, 1, 1.04, 1.08, 1.16, 1.34)})

    def locate(self, minimap, radius):
        if min(minimap.shape[:2]) < 60 or max(minimap.shape[:2]) / min(minimap.shape[:2]) > 1.2:
            self.suspend()
            return None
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
            sizes = sorted({max(35, min(350, around.diameter + offset)) for offset in (-3, 0, 3)})
            found = self._search(minimap, sizes, around, occluded, (around.layer,))
            if not found or found.score < 0.62:
                found = self._search(minimap, sizes, around, occluded)
        elif self.anchor and monotonic() - self.anchor_time < 35:
            sizes = sorted({max(35, min(350, self.anchor.diameter + offset)) for offset in (-6, -3, 0, 3, 6)})
            nearby = self._search(minimap, sizes, self.anchor, occluded)
            if nearby and nearby.score >= 0.58:
                found = nearby
        if found is None:
            found = self._search(minimap, self._sizes(radius), occluded=occluded)
        if found is None:
            self.suspend()
            return None
        if around is None or found.distance(around) > self.SEPARATION:
            self.previous, self.pending = None, found
            return None
        self.previous, self.pending = found, None
        self.anchor, self.anchor_time = found, monotonic()
        return (found.x + 0.5) / self.width, (found.y + 0.5) / self.height
