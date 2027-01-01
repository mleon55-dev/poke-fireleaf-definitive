"""Map grids and button routes for the follow-up tests, read from the source data.

Coordinates are local map coordinates: x from the left, y from the top, without
the 7-tile border that the engine adds (MAP_OFFSET).
"""
import json
import re
import struct
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DIRS = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}
MB_ICE, MB_LADDER, MB_THIN_ICE = 0x23, 0x61, 0x26


class Grid:
    def __init__(self, map_name):
        folder = REPO / "data" / "maps" / map_name
        info = json.loads((folder / "map.json").read_text())
        layouts = json.loads((REPO / "data/layouts/layouts.json").read_text())["layouts"]
        layout = next(e for e in layouts if e.get("id") == info["layout"])
        self.width, self.height = layout["width"], layout["height"]
        attributes = [_attributes(layout["primary_tileset"]), _attributes(layout["secondary_tileset"])]
        values = [v for (v,) in struct.iter_unpack("<H", (REPO / layout["blockdata_filepath"]).read_bytes())]
        self.collision = [(v >> 10) & 3 or v >> 12 == 1 for v in values]
        self.behavior = [(attributes[0][v & 0x3FF] if v & 0x3FF < 640 else attributes[1][(v & 0x3FF) - 640]) & 0x1FF
                         for v in values]
        self.warps = [(w["x"], w["y"]) for w in info["warp_events"]]
        self.objects = {(o["x"], o["y"]) for o in info["object_events"]}

    def kind(self, tile):
        x, y = tile
        return self.behavior[y * self.width + x]

    def open(self, tile):
        x, y = tile
        return (0 <= x < self.width and 0 <= y < self.height
                and not self.collision[y * self.width + x] and tile not in self.objects)

    def move(self, tile, key):
        """Where one press of key leaves the player, sliding on ice; None if blocked."""
        dx, dy = DIRS[key]
        step = (tile[0] + dx, tile[1] + dy)
        if not self.open(step):
            return None
        passed = [step]
        while self.kind(step) == MB_ICE:
            beyond = (step[0] + dx, step[1] + dy)
            if not self.open(beyond):
                break
            step = beyond
            passed.append(step)
        return step, passed

    def route(self, start, goal, avoid=()):
        """Shortest list of (key, x, y) from start to goal. No warp other than the
        goal is touched and no tile in avoid is entered. None if there is none."""
        queue, came = [start], {start: None}
        for tile in queue:
            if tile == goal:
                break
            for key in "UDLR":
                moved = self.move(tile, key)
                if not moved:
                    continue
                end, passed = moved
                if end in came or any(t in avoid or (t in self.warps and t != goal) for t in passed):
                    continue
                came[end] = (tile, key)
                queue.append(end)
        if goal not in came:
            return None
        steps, tile = [], goal
        while came[tile]:
            previous, key = came[tile]
            steps.append((key, tile[0], tile[1]))
            tile = previous
        return steps[::-1]


def _attributes(tileset):
    headers = (REPO / "src/data/tilesets/headers.h").read_text()
    body = re.search(rf"const struct Tileset {tileset} =\s*\{{(.*?)\}};", headers, re.S)[1]
    symbol = re.search(r"\.metatileAttributes = (\w+)", body)[1]
    text = (REPO / "src/data/tilesets/metatiles.h").read_text()
    path = re.search(rf'{symbol}\[\] = INCBIN_U32\("([^"]+)"\)', text)[1]
    return [v for (v,) in struct.iter_unpack("<I", (REPO / path).read_bytes())]
