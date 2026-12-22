# Warehouse RFID: find, count and pick-route

## Run without hardware
    pip install -r requirements.txt
    uvicorn server.app:app --host 0.0.0.0 --port 8000
    python tools/simulate.py          # second terminal: demo stock + fake reads
Open http://localhost:8000 and enter the key `dev-key-change-me`.
Set `RFID_API_KEY` to your own secret before real use. Plain HTTP: private Wi-Fi only.

## Try a dock check without hardware
Create an order in the dashboard, run `python tools/simulate.py --dock`, then press Check scan.

## Test
    pip install -r requirements-dev.txt && python -m pytest
    cd firmware/handheld && g++ -Iinclude test/test_parser.cpp -o parser_test && ./parser_test

## Flash the handheld (ESP32 + YRM100)
    cd firmware/handheld
    cp include/config.example.h include/config.h   # edit Wi-Fi, server IP, key
    pio run -t upload && pio device monitor
NOTE: the packet parser is tested on a PC, but the full sketch has not yet been
compiled or run on hardware. Expect to fix small things on first build.

Wiring: GPIO16<-module TX, GPIO17->module RX, GPIO4->EN, GPIO32 trigger->GND,
GPIO33 mode->GND, GPIO25 buzzer, common ground. Power the module from a 5 V
(2 A+) supply after checking its datasheet for voltage and logic level.

## Set up your warehouse
1. Edit `server/layout.json` (1 cell = 1 m by default).
2. Register each shelf tag: POST /api/location-tags {"epc": "...", "location": "A-L-03"}
3. Register each item: POST /api/items {"epc": "...", "sku": "...", "name": "..."}
   (all requests need the X-Api-Key header). Unregistered tags show up in Live reads
   by their EPC, so scan a new tag to learn its number.

## Daily logistics flow
1. Receive: import the shipment CSV (epc,sku,name), tick the items, create an Inbound order.
   At the dock hold the trigger, press "Check scan", then "Receive order" when all are checked.
2. Put away: scan the shelf tag and the goods together; they take that bay.
3. Dispatch: tick stock, create an Outbound order, press "Show route" and pick.
   Scan at the dock, "Check scan", then "Ship order". Extra items are flagged.

## Floor plan
    python tools/make_layout.py --racks 6 --bays 20 --aisle 3
Uses your building's size; overwrites server/layout.json. Restart the server afterwards.
