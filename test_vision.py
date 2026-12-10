import struct
import unittest

import cv2
import numpy as np

from vision import (
    GRID_COLUMNS, GRID_ROWS, HEADER_COLORS, HEIGHT, WIDTH, WORLD_WIDTH,
    FloorFallback, FloorMatcher, LayoutReader, ReferenceCatalog, load_hall_references, surveyed_layer, surveyed_position,
)
from PIL import Image


RADIUS = 140


def game_grid(scale, left, top, instance=3065, floor=1, background=HEADER_COLORS[0], version=1, step=0):
    data = bytearray(struct.pack(">BHB", version, instance, floor))
    page = (0, step, 0, 0) if step else (0.12, 0.16, 0.60, 0.57)
    ui_numbers = page + (0.11, 0.14, 0.64, 0.60, 0.76, 0.21, 0.14, 0.20)
    transform = (0.8, 0.1, 0.05, 0, 0.9, 0.05)
    for number in ui_numbers + transform:
        data.extend(struct.pack(">H", round(number * 4096) + 32768))
    data.extend(struct.pack(">H", RADIUS * 16))
    a = b = 0
    for value in data:
        a, b = (a + value) % 255, (b + a + value) % 255
    data.extend((a, b))
    colors = np.zeros((GRID_ROWS, GRID_COLUMNS), dtype=int)
    colors[0] = 4 + np.arange(GRID_COLUMNS) % 2
    colors[:, 0] = 4 + np.arange(GRID_ROWS) % 2
    colors[1:, 1:] = np.array([(value >> shift) & 3 for value in data
                               for shift in (6, 4, 2, 0)]).reshape(GRID_ROWS - 1, GRID_COLUMNS - 1)
    image = np.zeros((530, 840, 3), dtype=np.uint8)
    image[:] = background
    for row in range(GRID_ROWS):
        y0, y1 = (round(top + scale * 2 * edge) for edge in (row, row + 1))
        for column in range(GRID_COLUMNS):
            x0, x1 = (round(left + scale * 3 * edge) for edge in (column, column + 1))
            image[y0:y1, x0:x1] = HEADER_COLORS[colors[row, column]]
    return image


def render_sample(reference, x, y, seed, world_width=WORLD_WIDTH, radius=RADIUS):
    size = 194
    pixels_per_sample = 2 * radius * WIDTH / world_width / size
    mid = (size - 1) / 2
    affine = np.float32([[pixels_per_sample, 0, x - mid * pixels_per_sample],
                         [0, pixels_per_sample, y - mid * pixels_per_sample]])
    sample = cv2.warpAffine(reference, affine, (size, size), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=int(reference[0, 0]))
    rng = np.random.default_rng(seed)
    sample = (np.clip(sample.astype(float) * 0.65 + 10 + rng.normal(0, 2.3, sample.shape),
                      0, 255)).astype(np.uint8)
    sample = cv2.cvtColor(sample, cv2.COLOR_GRAY2BGR)
    yy, xx = np.ogrid[:size, :size]
    sample[np.hypot(yy - mid, xx - mid) >= size * 0.47] = (2, 16, 25)
    cv2.fillConvexPoly(sample, np.array([[97, 87], [88, 105], [102, 101]], np.int32), (255, 240, 240))
    for ox, oy in ((-34, -20), (36, 19), (-20, 31), (29, -28)):
        cv2.circle(sample, (97 + ox, 97 + oy), 3, (4, 214, 247), -1)
    return sample


class VisionTests(unittest.TestCase):
    def test_screen_protocol_across_ui_scales(self):
        reader = LayoutReader()
        for left, top, scale in ((450.3, 41.0, 1), (503.1, 110.3, 0.56), (490.4, 120.2, 0.75),
                                 (491.7, 91.3, 1.20), (471.9, 85.1, 1.48), (419.8 + 31, 40.4, 2)):
            capture = game_grid(scale, left, top)
            capture = (capture.astype(np.int16) + [2, -1, 2]).astype(np.uint8)
            layout = reader.read(capture)
            self.assertIsNotNone(layout, (left, top, scale))
            self.assertEqual(layout.radius, RADIUS)
            self.assertAlmostEqual(layout.minimap.left, 0.76, places=3)
            x, y = layout.art_position(0.5, 0.5)
            self.assertAlmostEqual(x, 0.42, places=3)
            self.assertAlmostEqual(y, 0.445, places=3)
        self.assertIsNone(reader.read(np.zeros((800, 1200, 3), np.uint8)))

    def test_switches_instance_and_floor_in_same_header(self):
        reader = LayoutReader()
        for instance, floor in ((3065, 1), (36, 1), (36, 2), (2974, 6), (43, 1)):
            layout = reader.read(game_grid(1, 455, 96, instance, floor))
            self.assertEqual((layout.instance, layout.floor), (instance, floor))

    def test_finder_is_separate_from_the_parchment_header(self):
        reader = LayoutReader()
        # Observed background in the Hall of Thanes header, in BGR order.
        parchment = (24, 29, 37)
        capture = game_grid(1.19, 486.3, 91.2, background=parchment)
        layout = reader.read(capture)
        self.assertIsNotNone(layout)
        self.assertEqual((layout.instance, layout.floor, layout.radius), (3065, 1, RADIUS))

    def test_blackrock_depths_projects_to_both_views(self):
        reader = LayoutReader()
        areas = [{"page": 1, "level": 1, "name": "Detention Block"},
                 {"page": 2, "level": 3, "name": "Shadowforge City"}]
        flat = reader.read(game_grid(1, 455, 96, 230, 2, version=2))
        self.assertTrue(flat.surveyed)
        self.assertEqual(surveyed_position(flat, (.5, .5), 1, areas)[0], flat.art_position(.5, .5))
        self.assertIn("Floor 1", surveyed_position(flat, (.5, .5), 0, areas)[1])
        tilted = reader.read(game_grid(1, 455, 96, 230, 128 + 64 + 1, version=2, step=.05))
        self.assertEqual(tilted.page, tilted.canvas)
        expected_x, on_selected = tilted.art_position(.5, .5)
        x, y = surveyed_position(tilted, (.5, .5), 1, areas)[0]
        self.assertAlmostEqual(x, expected_x)
        self.assertAlmostEqual(y, on_selected - tilted.canvas.height * tilted.level_spacing * 2)
        hidden = reader.read(game_grid(1, 455, 96, 230, 128 + 1, version=2, step=.05))
        self.assertIn("Area 2", surveyed_position(hidden, (.5, .5), 1, areas)[1])

    def test_blackrock_depths_matches_each_area_and_reacquires_a_floor_change(self):
        catalog = ReferenceCatalog()
        matcher, areas = catalog.survey(230)
        points = ((384, 572), (286, 445), (450, 482), (447, 478), (431, 471), (494, 379), (517, 353),
                  (533, 310), (421, 396), (349, 382), (439, 333), (462, 194), (556, 172), (577, 152),
                  (610, 215), (597, 68))
        self.assertEqual(len(points), len(areas))
        for index, (x, y) in enumerate(points):
            with self.subTest(area=areas[index]["name"]):
                if index != 3:
                    matcher.reset()
                with Image.open(catalog.folder / areas[index]["file"]) as image:
                    sample = render_sample(np.asarray(image), x, y, index, matcher.world_width, 120)
                self.assertIsNone(matcher.locate(sample, 120))
                position = matcher.locate(sample, 120)
                self.assertIsNotNone(position)
                self.assertEqual(matcher.previous.layer, index)
                self.assertLess(np.hypot(position[0] * WIDTH - x, position[1] * HEIGHT - y), 7)

    def test_recovers_position_on_different_dungeons_and_floors(self):
        catalog = ReferenceCatalog()
        for instance, floor, x, y in ((43, 1, 437, 267), (36, 1, 397, 263),
                                      (36, 2, 138, 485), (2994, 2, 387, 435),
                                      (289, 1, 391, 418), (289, 2, 334, 401),
                                      (289, 3, 725, 293), (289, 4, 551, 301)):
            with self.subTest(instance=instance, floor=floor):
                info = catalog.floor(instance, floor)
                with Image.open(catalog.folder / info["files"][0]) as image:
                    reference = np.asarray(image.convert("L"))
                matcher = catalog.matcher(instance, floor)
                radius = min(RADIUS, info["world_width"] * 0.20)
                sample = render_sample(reference, x, y, 15, info["world_width"], radius)
                self.assertIsNone(matcher.locate(sample, radius))
                point = matcher.locate(sample, radius)
                self.assertIsNotNone(point)
                self.assertLess(np.hypot(point[0] * WIDTH - x, point[1] * HEIGHT - y), 7)

    def test_wide_zoom_and_zoom_change_on_shadowfang_keep(self):
        catalog = ReferenceCatalog()
        info = catalog.floor(33, 1)
        with Image.open(catalog.folder / info["files"][0]) as image:
            reference = np.asarray(image.convert("L"))
        matcher = catalog.matcher(33, 1)
        x, y = 301, 443
        for radius in (90, 150, 500 / 3, 700 / 3):
            sample = render_sample(reference, x, y, 15, matcher.world_width, radius)
            self.assertIsNone(matcher.locate(sample, radius))
            point = matcher.locate(sample, radius)
            self.assertIsNotNone(point)
            self.assertLess(np.hypot(point[0] * WIDTH - x, point[1] * HEIGHT - y), 7)

    def test_scholomance_entrance_matches_adjoining_terrain_on_floor_one(self):
        catalog = ReferenceCatalog()
        matcher = catalog.matcher(289, 1)
        with Image.open(catalog.folder / "289-1-adjoining.png") as image:
            reference = np.asarray(image.convert("L"))
        x, y = 388, 384
        sample = render_sample(reference, x, y, 15, matcher.world_width, 150)
        self.assertIsNone(matcher.locate(sample, 150))
        point = matcher.locate(sample, 150)
        self.assertIsNotNone(point)
        self.assertEqual(matcher.previous.layer, 1)
        self.assertLess(np.hypot(point[0] * WIDTH - x, point[1] * HEIGHT - y), 7)

    def test_fallback_suggests_the_floor_with_matching_terrain(self):
        catalog = ReferenceCatalog()
        fallback = FloorFallback(catalog, 33, 1)
        info = catalog.floor(33, 2)
        with Image.open(catalog.folder / info["files"][0]) as image:
            reference = np.asarray(image.convert("L"))
        sample = render_sample(reference, 467, 190, 15, info["world_width"], 90)
        for _ in range(3):
            self.assertIsNone(fallback.locate(sample, 90))
        self.assertEqual(fallback.locate(sample, 90), 2)

    def test_survey_protocol_projects_spire_and_temple_floors(self):
        catalog = ReferenceCatalog()
        for instance, floor, step in ((229, 3, .05), (109, 3, .05)):
            with self.subTest(instance=instance):
                _, areas = catalog.survey(instance)
                self.assertEqual(len(areas), {229: 12, 109: 6}[instance])
                flat = LayoutReader().read(game_grid(1, 455, 96, instance, areas[floor - 1]["page"], version=2))
                stack = LayoutReader().read(game_grid(1, 455, 96, instance, 128 + 64 + floor, version=2, step=step))
                for layout in (flat, stack):
                    self.assertTrue(layout.surveyed)
                    self.assertEqual(surveyed_position(layout, (.5, .5), floor - 1, areas)[0],
                                     layout.art_position(.5, .5))
                if instance == 229:
                    opposite = next(i for i, area in enumerate(areas) if area.get("wing") == "lower")
                    self.assertIsNone(surveyed_position(stack, (.5, .5), opposite, areas)[0])

    def test_spire_descent_projects_a_match_from_overlapping_upper_terrain(self):
        _, areas = ReferenceCatalog().survey(229)
        # The terrain in the player's Hordemar minimap matches the upper
        # stadium at this XY. The walkable surface is the Lower descent.
        position = (0.4434276206, 0.4226932668)
        self.assertEqual(surveyed_layer(position, 4, areas), 5)
        selected = LayoutReader().read(game_grid(1, 455, 96, 229, 128 + 64 + 7, version=2, step=.11))
        layer = surveyed_layer(position, 4, areas)
        self.assertIsNotNone(surveyed_position(selected, position, layer, areas)[0])
        flat = LayoutReader().read(game_grid(1, 455, 96, 229, 4, version=2))
        self.assertIsNotNone(surveyed_position(flat, position, layer, areas)[0])

    def test_hall_samples_with_minimap_icons(self):
        reference, _ = load_hall_references()
        matcher = FloorMatcher(reference)
        for index, (x, y) in enumerate(((434, 595), (437, 521), (433, 424), (436, 249),
                                         (567, 388), (282, 307), (597, 187))):
            matcher.reset()
            sample = render_sample(reference, x, y, index)
            self.assertIsNone(matcher.locate(sample, RADIUS), "Require a second observation")
            result = matcher.locate(sample, RADIUS)
            self.assertIsNotNone(result, (x, y))
            u, v = result
            self.assertLess(np.hypot(u * WIDTH - x, v * HEIGHT - y), 5, (x, y, u, v))
            moved = render_sample(reference, x + 7, y - 5, index)
            u, v = matcher.locate(moved, RADIUS)
            self.assertLess(np.hypot(u * WIDTH - x - 7, v * HEIGHT - y + 5), 5)
        for _ in range(2):
            self.assertIsNone(matcher.locate(np.zeros((194, 194, 3), np.uint8), RADIUS))
        low_detail = render_sample(reference, 589, 137, 6)
        for _ in range(2):
            result = matcher.locate(low_detail, RADIUS)
            if result is not None:
                u, v = result
                self.assertLess(np.hypot(u * WIDTH - 589, v * HEIGHT - 137), 5)

    def test_reopens_on_another_terrain_layer(self):
        reference, (lower, caves) = load_hall_references()
        matcher = FloorMatcher(reference, (lower, caves))
        first = render_sample(reference, 437, 521, 91)
        second = render_sample(lower, 411, 479, 92)
        self.assertIsNone(matcher.locate(first, RADIUS))
        self.assertIsNotNone(matcher.locate(first, RADIUS))
        matcher.suspend()
        self.assertIsNone(matcher.locate(second, RADIUS), "A saved position is only a search hint")
        x, y = matcher.locate(second, RADIUS)
        self.assertLess(np.hypot(x * WIDTH - 411, y * HEIGHT - 479), 5)
        matcher.reset()
        self.assertIsNone(matcher.locate(second, RADIUS))
        x, y = matcher.locate(second, RADIUS)
        self.assertLess(np.hypot(x * WIDTH - 411, y * HEIGHT - 479), 5)

if __name__ == "__main__":
    unittest.main()
