"""Make server/layout.json for your building (1 cell = 1 m).

  python tools/make_layout.py --racks 6 --bays 20 --aisle 3
Back up the old file first: this overwrites it.
"""
import argparse
import json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--racks", type=int, default=4, choices=range(1, 27), metavar="1-26")
ap.add_argument("--bays", type=int, default=11, help="bays per rack face, 1 m each")
ap.add_argument("--aisle", type=int, default=3, help="aisle width in metres")
a = ap.parse_args()
if a.bays < 1 or a.aisle < 1:
    ap.error("--bays and --aisle must be at least 1")

step = 2 + a.aisle
layout = {
    "width": a.aisle + a.racks * step, "height": a.bays + 5, "cell_m": 1.0,
    "dock": [0, a.bays + 4],
    "racks": [{"id": chr(65 + i), "x": a.aisle + i * step, "y": 2, "w": 2, "h": a.bays}
              for i in range(a.racks)],
}
out = Path(__file__).resolve().parent.parent / "server" / "layout.json"
out.write_text(json.dumps(layout, indent=2) + "\n")
print(f"wrote {out}: {a.racks} racks, {a.racks * a.bays * 2} bay locations")
