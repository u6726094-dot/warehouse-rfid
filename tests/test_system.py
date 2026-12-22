import itertools
import os
import random
import tempfile

os.environ["RFID_DB"] = tempfile.mktemp(suffix=".db")

from fastapi.testclient import TestClient

from server.app import API_KEY, app, layout
from server.route import bfs, plan

client = TestClient(app)
H = {"X-Api-Key": API_KEY}
ITEM, ITEM2 = "E20000000000000000000001", "E20000000000000000000002"
SHELF = "AA0000000000000000000001"


def test_every_location_reachable_and_walkable():
    dist, _ = bfs(layout, layout.dock)
    assert all(p in dist and layout.walkable(*p) for p in layout.locations.values())


def test_route_is_optimal_and_path_is_legal():
    rng = random.Random(1)
    for _ in range(25):
        codes = rng.sample(sorted(layout.locations), 6)
        res = plan(layout, codes)
        pts = {c: layout.locations[c] for c in codes}
        d = {p: bfs(layout, p)[0] for p in [layout.dock, *pts.values()]}
        def length(order):
            seq = [layout.dock, *(pts[c] for c in order), layout.dock]
            return sum(d[a][b] for a, b in zip(seq, seq[1:]))
        assert res["distance_m"] == min(map(length, itertools.permutations(codes)))
        assert len(res["path"]) - 1 == res["distance_m"]
        for a, b in zip(res["path"], res["path"][1:]):
            assert abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 and layout.walkable(*b)


def test_large_route_visits_everything():
    codes = random.Random(2).sample(sorted(layout.locations), 30)
    res = plan(layout, codes)
    assert not res["exact"] and sorted(res["order"]) == sorted(codes)
    assert res["distance_m"] <= res["unoptimised_m"]


def test_api_flow():
    assert client.get("/api/items").status_code == 401
    for epc in (ITEM, ITEM2):
        assert client.post("/api/items", headers=H, json={
            "epc": epc, "sku": "S", "name": "Cable", "location": "A-L-01"}).status_code == 200
    client.post("/api/location-tags", headers=H, json={"epc": SHELF, "location": "C-R-05"})
    r = client.post("/api/reads", headers=H, json={"device": "d1", "reads": [
        {"epc": SHELF, "rssi": -40}, {"epc": ITEM, "rssi": -55}]}).json()
    assert r["location"] == "C-R-05"
    locs = {i["epc"]: i["location"] for i in client.get("/api/items", headers=H).json()}
    assert locs == {ITEM: "C-R-05", ITEM2: "A-L-01"}
    c = client.post("/api/count", headers=H, json={"location": "A-L-01"}).json()
    assert (c["expected"], c["found"]) == (1, 0)
    route = client.post("/api/route", headers=H, json={"epcs": [ITEM, ITEM2, "FFFFFFFF"]}).json()
    assert len(route["picks"]) == 2 and route["missing"] == ["FFFFFFFF"]
    client.put("/api/devices/d1/target", headers=H, json={"epc": ITEM})
    assert client.get("/api/devices/d1/target", headers=H).json() == {"epc": ITEM}


def test_receive_then_dispatch():
    a, b, stray = "BB0000000000000000000001", "BB0000000000000000000002", "BB0000000000000000000003"
    text = f"epc,sku,name\n{a},K1,Carton\n{b},K2,Drum\n{stray},K3,Pallet\n"
    assert client.post("/api/items/import", headers=H, json={"csv": text}).json() == {"imported": 3}
    bad = client.post("/api/items/import", headers=H, json={"csv": "epc,sku,name\nzz,1,x"})
    assert bad.status_code == 422

    def order(kind, epcs):
        return client.post("/api/orders", headers=H, json={"ref": "R", "kind": kind, "epcs": epcs})

    def scan(*epcs):
        client.post("/api/reads", headers=H, json={"device": "dock", "reads": [
            {"epc": e, "rssi": -50} for e in epcs]})

    def verify(oid):
        return client.post(f"/api/orders/{oid}/verify", headers=H, json={"device": "dock"}).json()

    def close(oid):
        return client.post(f"/api/orders/{oid}/close", headers=H).status_code

    assert order("outbound", [a]).status_code == 409  # not received yet
    inbound = order("inbound", [a, b]).json()["id"]
    assert order("inbound", [a]).status_code == 409  # already on an open order
    scan(a)
    assert verify(inbound)["checked"] == 1 and close(inbound) == 409
    scan(b, stray)
    v = verify(inbound)
    assert v["checked"] == 2 and [x["epc"] for x in v["unexpected"]] == [stray]
    assert close(inbound) == 200
    assert len(client.get(f"/api/orders/{inbound}", headers=H).json()["lines"]) == 2

    out = order("outbound", [a, b]).json()["id"]
    assert verify(out)["checked"] == 0  # old reads do not count for a new order
    scan(a, b)
    assert verify(out)["checked"] == 2 and close(out) == 200
    scan(a)
    item = {i["epc"]: i for i in client.get("/api/items", headers=H).json()}[a]
    assert item["status"] == "shipped" and item["location"] is None


def test_radar_shows_only_the_target():
    epc = "CC00000000000000000000AA"
    client.post("/api/items", headers=H, json={"epc": epc, "sku": "R", "name": "Box"})
    get = lambda: client.get("/api/devices/radar1/radar", headers=H).json()
    assert get()["epc"] == ""
    client.put("/api/devices/radar1/target", headers=H, json={"epc": epc})
    assert get()["rssi"] is None
    client.post("/api/reads", headers=H, json={"device": "radar1", "reads": [{"epc": epc, "rssi": -48}]})
    assert get()["rssi"] == -48 and "radar1" in client.get("/api/devices", headers=H).json()


def test_hunting_does_not_move_the_item():
    epc, shelf = "DD00000000000000000000AA", "AA00000000000000000000BB"
    client.post("/api/items", headers=H, json={"epc": epc, "sku": "H", "name": "Box", "location": "A-L-02"})
    client.post("/api/location-tags", headers=H, json={"epc": shelf, "location": "D-R-03"})
    send = lambda e: client.post("/api/reads", headers=H, json={"device": "h2", "reads": [{"epc": e, "rssi": -45}]})
    where = lambda: {i["epc"]: i["location"] for i in client.get("/api/items", headers=H).json()}[epc]
    send(shelf)
    client.put("/api/devices/h2/target", headers=H, json={"epc": epc})
    send(epc)
    assert where() == "A-L-02"

def test_item_history_records_rfid_move():
    epc = "F10000000000000000000001"
    shelf = "AB10000000000000000000001"

    client.post("/api/items", headers=H, json={
        "epc": epc,
        "sku": "HISTORY-1",
        "name": "History test box",
        "location": "A-L-01",
    })
    client.post("/api/location-tags", headers=H, json={
        "epc": shelf,
        "location": "C-R-05",
    })
    client.post("/api/reads", headers=H, json={
        "device": "history-reader",
        "reads": [
            {"epc": shelf, "rssi": -40},
            {"epc": epc, "rssi": -50},
        ],
    })

    history = client.get(
        f"/api/items/{epc}/history", headers=H
    ).json()

    assert len(history) == 1
    assert history[0]["event_type"] == "rfid_move"
    assert history[0]["from_location"] == "A-L-01"
    assert history[0]["to_location"] == "C-R-05"
    assert history[0]["device"] == "history-reader"

def test_order_close_records_receive_and_ship_history():
    epc = "F20000000000000000000001"

    client.post("/api/items/import", headers=H, json={
        "csv": f"epc,sku,name\n{epc},ORDER-HISTORY,Order history box\n"
    })

    inbound = client.post("/api/orders", headers=H, json={
        "ref": "PO-HISTORY",
        "kind": "inbound",
        "epcs": [epc],
    }).json()["id"]

    client.post("/api/reads", headers=H, json={
        "device": "dock-history",
        "reads": [{"epc": epc, "rssi": -50}],
    })
    client.post(
        f"/api/orders/{inbound}/verify",
        headers=H,
        json={"device": "dock-history"},
    )
    assert client.post(
        f"/api/orders/{inbound}/close", headers=H
    ).status_code == 200

    outbound = client.post("/api/orders", headers=H, json={
        "ref": "SO-HISTORY",
        "kind": "outbound",
        "epcs": [epc],
    }).json()["id"]

    client.post("/api/reads", headers=H, json={
        "device": "dock-history",
        "reads": [{"epc": epc, "rssi": -50}],
    })
    client.post(
        f"/api/orders/{outbound}/verify",
        headers=H,
        json={"device": "dock-history"},
    )
    assert client.post(
        f"/api/orders/{outbound}/close", headers=H
    ).status_code == 200

    history = client.get(
        f"/api/items/{epc}/history", headers=H
    ).json()

    assert [event["event_type"] for event in history] == ["ship", "receive"]