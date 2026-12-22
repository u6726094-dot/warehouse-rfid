"""Warehouse floor as a grid. Edit layout.json to match your building.

Each rack is 2 cells deep. Every bay gets a code such as A-L-03 (rack A, left
face, bay 3) and an aisle cell where a person stands to reach it.
"""
import json
from pathlib import Path


class Layout:
    def __init__(self, path=Path(__file__).with_name("layout.json")):
        cfg = json.loads(Path(path).read_text())
        self.width, self.height = cfg["width"], cfg["height"]
        self.cell_m = cfg["cell_m"]
        self.dock = tuple(cfg["dock"])
        self.racks = cfg["racks"]
        self.blocked = {
            (x, y)
            for r in self.racks
            for x in range(r["x"], r["x"] + r["w"])
            for y in range(r["y"], r["y"] + r["h"])
        }
        self.locations = {}
        for r in self.racks:
            for i in range(r["h"]):
                y = r["y"] + i
                self.locations[f"{r['id']}-L-{i+1:02d}"] = (r["x"] - 1, y)
                self.locations[f"{r['id']}-R-{i+1:02d}"] = (r["x"] + r["w"], y)

    def walkable(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height and (x, y) not in self.blocked

    def as_dict(self):
        return {"width": self.width, "height": self.height, "dock": self.dock,
                "racks": self.racks, "locations": self.locations}
