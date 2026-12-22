"""Warehouse RFID server.  Run:  uvicorn server.app:app --host 0.0.0.0 --port 8000"""
import csv
import io
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .layout import Layout
from .route import plan

API_KEY = os.environ.get("RFID_API_KEY", "dev-key-change-me")
DB_PATH = os.environ.get("RFID_DB", "warehouse.db")
LOC_MIN_RSSI = -65  # a shelf tag must be at least this strong to set location

layout = Layout()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  epc TEXT PRIMARY KEY, sku TEXT NOT NULL, name TEXT NOT NULL,
  location TEXT, last_seen REAL, last_rssi INTEGER);
CREATE TABLE IF NOT EXISTS location_tags(epc TEXT PRIMARY KEY, location TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reads(
  id INTEGER PRIMARY KEY, ts REAL, device TEXT, epc TEXT, rssi INTEGER, location TEXT);
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, location TEXT, location_ts REAL, target TEXT);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, ref TEXT NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', created REAL);
CREATE TABLE IF NOT EXISTS order_lines(
  order_id INTEGER, epc TEXT, seen REAL, PRIMARY KEY(order_id, epc));
CREATE INDEX IF NOT EXISTS reads_ts ON reads(ts);
CREATE TABLE IF NOT EXISTS inventory_events(
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  epc TEXT NOT NULL,
  event_type TEXT NOT NULL,
  from_location TEXT,
  to_location TEXT,
  from_status TEXT,
  to_status TEXT,
  device TEXT,
  reason TEXT
);
"""


@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()
    
def record_event(con, epc, event_type, from_location=None, to_location=None,
                 from_status=None, to_status=None, device=None, reason=None):
    con.execute(
        "INSERT INTO inventory_events("
        "ts, epc, event_type, from_location, to_location, "
        "from_status, to_status, device, reason"
        ") VALUES(?,?,?,?,?,?,?,?,?)",
        (
            time.time(), epc, event_type, from_location, to_location,
            from_status, to_status, device, reason,
        ),
    )


with db() as con:
    con.executescript(SCHEMA)
    # status: expected (on its way) | in_stock | shipped
    if "status" not in [c["name"] for c in con.execute("PRAGMA table_info(items)")]:
        con.execute("ALTER TABLE items ADD COLUMN status TEXT NOT NULL DEFAULT 'in_stock'")

app = FastAPI(title="Warehouse RFID")


def auth(x_api_key: str = Header(default="")):
    if x_api_key != API_KEY:
        raise HTTPException(401, "bad or missing X-Api-Key")


EPC = Field(pattern=r"^[0-9A-F]{8,62}$")


class Item(BaseModel):
    epc: str = EPC
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    location: str | None = None


class LocationTag(BaseModel):
    epc: str = EPC
    location: str


class Read(BaseModel):
    epc: str = EPC
    rssi: int = Field(ge=-120, le=0)


class Batch(BaseModel):
    device: str = Field(min_length=1, max_length=32)
    reads: list[Read] = Field(max_length=500)


class Epcs(BaseModel):
    epcs: list[str] = Field(max_length=2000)


class CountRequest(BaseModel):
    location: str
    since_seconds: int = Field(default=60, ge=1, le=86400)


class Target(BaseModel):
    epc: str | None = None


def check_location(code):
    if code is not None and code not in layout.locations:
        raise HTTPException(422, f"unknown location {code}")


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/layout")
def get_layout():
    return layout.as_dict()


@app.post("/api/items", dependencies=[Depends(auth)])
def upsert_item(item: Item):
    check_location(item.location)
    with db() as con:
        con.execute(
            "INSERT INTO items(epc,sku,name,location) VALUES(?,?,?,?) "
            "ON CONFLICT(epc) DO UPDATE SET sku=excluded.sku, name=excluded.name, "
            "location=COALESCE(excluded.location, items.location)",
            (item.epc, item.sku, item.name, item.location))
    return {"ok": True}


@app.post("/api/location-tags", dependencies=[Depends(auth)])
def upsert_location_tag(tag: LocationTag):
    check_location(tag.location)
    with db() as con:
        con.execute("INSERT OR REPLACE INTO location_tags VALUES(?,?)", (tag.epc, tag.location))
    return {"ok": True}


@app.get("/api/items", dependencies=[Depends(auth)])
def list_items():
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM items ORDER BY sku, epc")]


@app.post("/api/reads", dependencies=[Depends(auth)])
def ingest(batch: Batch):
    """Store reads. The strongest shelf tag heard tells us where the reader is;
    items heard together with it (or shortly after) are moved there."""
    now, unknown = time.time(), 0
    with db() as con:
        shelf = {r["epc"]: r["location"] for r in con.execute("SELECT * FROM location_tags")}
        dev = con.execute("SELECT * FROM devices WHERE id=?", (batch.device,)).fetchone()
        here = None
        if dev and dev["location_ts"] and now - dev["location_ts"] < 15:
            here = dev["location"]
        marks = [r for r in batch.reads if r.epc in shelf and r.rssi >= LOC_MIN_RSSI]
        stamp = dev["location_ts"] if dev else None
        if marks:
            here, stamp = shelf[max(marks, key=lambda r: r.rssi).epc], now
        con.execute(
            "INSERT INTO devices(id,location,location_ts) VALUES(?,?,?) ON CONFLICT(id) "
            "DO UPDATE SET location=excluded.location, location_ts=excluded.location_ts",
            (batch.device, here, stamp))
        for r in batch.reads:
            if r.epc in shelf:
                continue
            # hunting an item must not move it to a shelf the handheld has walked past
            bay = None if dev and r.epc == dev["target"] and not marks else here
            before = con.execute(
                "SELECT location, status FROM items WHERE epc=?", (r.epc,)
            ).fetchone()
            cur = con.execute(
                "UPDATE items SET last_seen=?, last_rssi=?, "
                "location=CASE WHEN status='shipped' THEN NULL ELSE COALESCE(?,location) END, "
                "status=CASE WHEN status='expected' AND ? IS NOT NULL THEN 'in_stock' ELSE status END "
                "WHERE epc=?", (now, r.rssi, bay, bay, r.epc))
            unknown += cur.rowcount == 0
            if (before and before["status"] != "shipped" and bay
                    and (before["location"] != bay or before["status"] == "expected")):
                record_event(
                    con, r.epc,
                    "receive" if before["status"] == "expected" else "rfid_move",
                    from_location=before["location"],
                    to_location=bay,
                    from_status=before["status"],
                    to_status="in_stock" if before["status"] == "expected" else before["status"],
                    device=batch.device,
                    reason="RFID shelf scan",
                )
            con.execute("INSERT INTO reads(ts,device,epc,rssi,location) VALUES(?,?,?,?,?)",
                        (now, batch.device, r.epc, r.rssi, bay))
    return {"accepted": len(batch.reads), "unknown": unknown, "location": here}


@app.get("/api/reads", dependencies=[Depends(auth)])
def recent_reads(limit: int = 30):
    with db() as con:
        rows = con.execute(
            "SELECT r.ts, r.device, r.epc, r.rssi, r.location, i.name FROM reads r "
            "LEFT JOIN items i USING(epc) ORDER BY r.id DESC LIMIT ?", (min(max(limit, 1), 200),))
        return [dict(r) for r in rows]


@app.post("/api/route", dependencies=[Depends(auth)])
def route(req: Epcs):
    if not req.epcs:
        raise HTTPException(422, "pick at least one item")
    with db() as con:
        found = {r["epc"]: dict(r) for r in con.execute(
            f"SELECT * FROM items WHERE epc IN ({','.join('?' * len(req.epcs))})", req.epcs)}
    picks = [found[e] for e in dict.fromkeys(req.epcs) if e in found and found[e]["location"]]
    missing = [e for e in req.epcs if e not in found or not found[e]["location"]]
    result = plan(layout, [p["location"] for p in picks])
    rank = {code: n for n, code in enumerate(result["order"])}
    result["picks"] = sorted(picks, key=lambda p: rank[p["location"]])
    result["missing"] = missing
    return result


@app.post("/api/count", dependencies=[Depends(auth)])
def count(req: CountRequest):
    """Compare what should be at a location with what was read recently."""
    check_location(req.location)
    since = time.time() - req.since_seconds
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM items WHERE location=?", (req.location,))]
    present = [r for r in rows if (r["last_seen"] or 0) >= since]
    missing = [r for r in rows if (r["last_seen"] or 0) < since]
    return {"expected": len(rows), "found": len(present), "missing": missing}


@app.get("/api/devices", dependencies=[Depends(auth)])
def list_devices():
    with db() as con:
        return [r["device"] for r in con.execute("SELECT DISTINCT device FROM reads ORDER BY device")]

@app.get("/api/items/{epc}/history", dependencies=[Depends(auth)])
def item_history(epc: str):
    with db() as con:
        rows = con.execute(
            "SELECT * FROM inventory_events WHERE epc=? ORDER BY id DESC",
            (epc,),
        )
        return [dict(row) for row in rows]


@app.get("/api/devices/{device}/radar", dependencies=[Depends(auth)])
def radar(device: str):
    """Signal of the item this handheld is hunting, from the last 4 seconds."""
    with db() as con:
        item = con.execute(
            "SELECT i.epc, i.name, i.location FROM devices d JOIN items i ON i.epc=d.target "
            "WHERE d.id=?", (device,)).fetchone()
        if not item:
            return {"epc": "", "rssi": None}
        read = con.execute(
            "SELECT rssi FROM reads WHERE device=? AND epc=? AND ts>=? ORDER BY id DESC LIMIT 1",
            (device, item["epc"], time.time() - 4)).fetchone()
    return {**dict(item), "rssi": read["rssi"] if read else None}


@app.put("/api/devices/{device}/target", dependencies=[Depends(auth)])
def set_target(device: str, t: Target):
    with db() as con:
        con.execute("INSERT INTO devices(id,target) VALUES(?,?) ON CONFLICT(id) "
                    "DO UPDATE SET target=excluded.target", (device, t.epc))
    return {"ok": True}


@app.get("/api/devices/{device}/target", dependencies=[Depends(auth)])
def get_target(device: str):
    with db() as con:
        row = con.execute("SELECT target FROM devices WHERE id=?", (device,)).fetchone()
    return {"epc": (row["target"] if row else None) or ""}


# ---- logistics: bulk import, inbound and outbound orders --------------------

class CsvText(BaseModel):
    csv: str = Field(max_length=500_000)


class Order(BaseModel):
    ref: str = Field(min_length=1, max_length=64)
    kind: str = Field(pattern="^(inbound|outbound)$")
    epcs: list[str] = Field(min_length=1, max_length=2000)


class Verify(BaseModel):
    device: str = Field(min_length=1, max_length=32)
    since_seconds: int = Field(default=60, ge=1, le=3600)


@app.post("/api/items/import", dependencies=[Depends(auth)])
def import_items(body: CsvText):
    """CSV with a header row: epc,sku,name. All rows load, or none do."""
    rows = []
    reader = csv.DictReader(io.StringIO(body.csv.lstrip("\ufeff").strip()))
    if not reader.fieldnames or not {"epc", "sku", "name"} <= set(reader.fieldnames):
        raise HTTPException(422, "the header row must contain epc,sku,name")
    for line, r in enumerate(reader, start=2):
        epc = (r["epc"] or "").strip().upper()
        sku, name = (r["sku"] or "").strip(), (r["name"] or "").strip()
        if not re.fullmatch(r"[0-9A-F]{8,62}", epc) or not sku or not name:
            raise HTTPException(422, f"bad row at line {line}")
        rows.append((epc, sku[:64], name[:128]))
    with db() as con:
        con.executemany(
            "INSERT INTO items(epc,sku,name,status) VALUES(?,?,?,'expected') "
            "ON CONFLICT(epc) DO UPDATE SET sku=excluded.sku, name=excluded.name", rows)
    return {"imported": len(rows)}


def load_order(con, order_id):
    order = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        raise HTTPException(404, "no such order")
    lines = [dict(r) for r in con.execute(
        "SELECT l.epc, l.seen, i.name, i.location, i.status FROM order_lines l "
        "JOIN items i USING(epc) WHERE order_id=?", (order_id,))]
    return dict(order), lines


@app.post("/api/orders", dependencies=[Depends(auth)])
def create_order(order: Order):
    epcs = list(dict.fromkeys(order.epcs))
    want = "in_stock" if order.kind == "outbound" else "expected"
    with db() as con:
        for epc in epcs:
            row = con.execute("SELECT status FROM items WHERE epc=?", (epc,)).fetchone()
            busy = con.execute(
                "SELECT 1 FROM order_lines l JOIN orders o ON o.id=l.order_id "
                "WHERE l.epc=? AND o.status='open'", (epc,)).fetchone()
            if not row or row["status"] != want or busy:
                raise HTTPException(409, f"{epc} is not free and '{want}'")
        oid = con.execute("INSERT INTO orders(ref,kind,created) VALUES(?,?,?)",
                          (order.ref, order.kind, time.time())).lastrowid
        con.executemany("INSERT INTO order_lines(order_id,epc) VALUES(?,?)",
                        [(oid, e) for e in epcs])
    return {"id": oid}


@app.get("/api/orders", dependencies=[Depends(auth)])
def list_orders():
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT o.*, COUNT(l.epc) AS total, COUNT(l.seen) AS checked FROM orders o "
            "JOIN order_lines l ON l.order_id=o.id GROUP BY o.id ORDER BY o.id DESC")]


@app.get("/api/orders/{order_id}", dependencies=[Depends(auth)])
def get_order(order_id: int):
    with db() as con:
        order, lines = load_order(con, order_id)
    return {**order, "lines": lines}


@app.get("/api/orders/{order_id}/route", dependencies=[Depends(auth)])
def order_route(order_id: int):
    with db() as con:
        _, lines = load_order(con, order_id)
    return route(Epcs(epcs=[l["epc"] for l in lines]))


@app.post("/api/orders/{order_id}/verify", dependencies=[Depends(auth)])
def verify_order(order_id: int, req: Verify):
    """Dock check: what has this handheld just read, compared with the order?
    Ticks build up, so several sweeps of a big load add together."""
    with db() as con:
        order, lines = load_order(con, order_id)
        if order["status"] != "open":
            raise HTTPException(409, "order is already closed")
        since = max(time.time() - req.since_seconds, order["created"])
        heard = {r["epc"] for r in con.execute(
            "SELECT DISTINCT epc FROM reads WHERE device=? AND ts>=?", (req.device, since))}
        for l in lines:
            if l["epc"] in heard:
                l["seen"] = l["seen"] or time.time()
                con.execute("UPDATE order_lines SET seen=? WHERE order_id=? AND epc=?",
                            (l["seen"], order_id, l["epc"]))
        wanted = {l["epc"] for l in lines}
        extra = [dict(r) for e in sorted(heard - wanted) for r in con.execute(
            "SELECT epc, name FROM items WHERE epc=?", (e,))]
    return {"total": len(lines), "checked": sum(l["seen"] is not None for l in lines),
            "missing": [l for l in lines if l["seen"] is None], "unexpected": extra}


@app.post("/api/orders/{order_id}/close", dependencies=[Depends(auth)])
def close_order(order_id: int):
    """Only a fully checked order can be closed."""
    with db() as con:
        order, lines = load_order(con, order_id)
        if order["status"] != "open" or any(l["seen"] is None for l in lines):
            raise HTTPException(409, "every item must be checked first")
        if order["kind"] == "outbound":
            sql = "UPDATE items SET status='shipped', location=NULL WHERE epc=?"
        else:
            sql = "UPDATE items SET status='in_stock' WHERE epc=?"
        con.executemany(sql, [(l["epc"],) for l in lines])
        for line in lines:
            if order["kind"] == "outbound":
                record_event(
                    con, line["epc"], "ship",
                    from_location=line["location"],
                    from_status=line["status"],
                    to_status="shipped",
                    reason=f"Outbound order {order['ref']}",
                )
            elif line["status"] == "expected":
                record_event(
                    con, line["epc"], "receive",
                    to_location=line["location"],
                    from_status="expected",
                    to_status="in_stock",
                    reason=f"Inbound order {order['ref']}",
                )

        con.execute("UPDATE orders SET status='done' WHERE id=?", (order_id,))
    return {"ok": True}
