"""Pretend to be the handheld so you can try the system with no hardware.

  python tools/simulate.py            # load demo stock, then keep "scanning"
"""
import json
import os
import random
import sys
import time
import urllib.request

URL = os.environ.get("RFID_URL", "http://127.0.0.1:8000")
KEY = os.environ.get("RFID_API_KEY", "dev-key-change-me")
NAMES = ["XLR cable 10m", "Power cable 5m", "DMX cable 20m", "Marble slab", "LED par light",
         "Flight case", "Speaker stand", "HDMI cable 3m"]


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-Api-Key": KEY})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def seed(count=40, rng=random.Random(7)):
    bays = [f"{r}-{s}-{b:02d}" for r in "ABCD" for s in "LR" for b in (2, 5, 8, 11)]
    stock = {}
    for i in range(count):
        epc, loc = f"E2000000{i:016X}", rng.choice(bays)
        post("/api/items", {"epc": epc, "sku": f"SKU-{i:03d}",
                            "name": f"{NAMES[i % len(NAMES)]} #{i}", "location": loc})
        stock.setdefault(loc, []).append(epc)
    for n, loc in enumerate(bays):
        post("/api/location-tags", {"epc": f"AA000000{n:016X}", "location": loc})
    return bays, stock


def get(path):
    req = urllib.request.Request(URL + path, headers={"X-Api-Key": KEY})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def dock_scan():
    """Read every tag on every open order, as if you swept the loading dock."""
    for order in get("/api/orders"):
        if order["status"] == "open":
            lines = get(f"/api/orders/{order['id']}")["lines"]
            post("/api/reads", {"device": "handheld-1",
                                "reads": [{"epc": l["epc"], "rssi": -50} for l in lines]})
            print(order["ref"], "scanned", len(lines), "tags")


if __name__ == "__main__":
    if "--dock" in sys.argv:
        dock_scan()
        sys.exit()
    bays, stock = seed()
    print(f"Loaded demo stock into {URL}. Ctrl+C to stop.")
    if "--once" in sys.argv:
        sys.exit()
    step = 0
    while True:
        req = urllib.request.Request(URL + "/api/devices/handheld-1/target",
                                     headers={"X-Api-Key": KEY})
        with urllib.request.urlopen(req, timeout=10) as r:
            target = json.load(r)["epc"]
        if target:  # signal rises from faint to very close, then starts again
            step = (step + 1) % 12
            post("/api/reads", {"device": "handheld-1",
                                "reads": [{"epc": target, "rssi": -72 + 3 * step}]})
            time.sleep(1)
            continue
        step = 0
        loc = random.choice(list(stock))
        reads = [{"epc": f"AA000000{bays.index(loc):016X}", "rssi": -45}]
        reads += [{"epc": e, "rssi": random.randint(-70, -45)} for e in stock[loc]]
        print(loc, post("/api/reads", {"device": "handheld-1", "reads": reads}))
        time.sleep(2)
