#!/usr/bin/env python3
"""Load a ride CSV (the samples export from the dashboard) into a logger database,
so the ride map, summary and game can use it as sample data.

    python import_csv.py samples.csv --db sample.db
    DB=sample.db python app.py          (Windows PowerShell:  $env:DB="sample.db"; python app.py)

Use a separate --db file for sample data so it never mixes with real rides.
Options: --bike fazer|passion (when the CSV has no bike column), --dry-run (check only).
"""
import argparse, csv, os, sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--bike", choices=("fazer", "passion"))
ap.add_argument("--db", default=os.environ.get("DB", os.path.join(HERE, "fleet.db")))
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def when(x):
    n = num(x)
    if n is not None:
        return n / 1000 if n > 1e11 else n          # seconds or milliseconds
    try:
        return datetime.fromisoformat(str(x).strip()).timestamp()
    except ValueError:
        return None


with open(a.csv, newline="", encoding="utf-8-sig") as f:
    rows = [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(f)]
pick = lambda r, *names: next((r[n] for n in names if r.get(n) not in (None, "")), None)

db = sqlite3.connect(a.db)
db.execute("""CREATE TABLE IF NOT EXISTS samples(ts REAL, bike TEXT, lat REAL, lon REAL, speed REAL, km REAL,
    vib REAL, volt REAL, harsh INTEGER, src TEXT, pvib REAL, peak REAL)""")
db.execute("CREATE INDEX IF NOT EXISTS s_bike ON samples(bike, ts)")
for col in ("src TEXT", "pvib REAL", "peak REAL"):
    try:
        db.execute("ALTER TABLE samples ADD COLUMN " + col)
    except sqlite3.OperationalError:
        pass

added = dup = bad = 0
last, span, km_total, with_gps = {}, [None, None], 0.0, 0
for r in sorted(rows, key=lambda r: when(pick(r, "ts", "time", "timestamp")) or 0):
    ts, bike = when(pick(r, "ts", "time", "timestamp")), a.bike or pick(r, "bike") or "fazer"
    if ts is None or bike not in ("fazer", "passion"):
        bad += 1
        continue
    if db.execute("SELECT 1 FROM samples WHERE bike=? AND ts BETWEEN ? AND ?", (bike, ts - .001, ts + .001)).fetchone():
        dup += 1
        continue
    lat, lon = num(pick(r, "lat", "latitude")), num(pick(r, "lon", "lng", "longitude"))
    speed, km = num(pick(r, "speed")), num(pick(r, "km"))
    if km is None:                                   # work distance out from speed and time
        km = (speed or 0) * min(ts - last[bike], 3) / 3600 if bike in last else 0.0
    last[bike] = ts
    harsh = num(pick(r, "harsh"))
    db.execute("INSERT INTO samples(ts,bike,lat,lon,speed,km,vib,volt,harsh,src,pvib,peak) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (ts, bike, lat, lon, speed, km, num(pick(r, "vib")), num(pick(r, "volt")),
                int(harsh) if harsh is not None else None, pick(r, "src") or "imported",
                num(pick(r, "pvib")), num(pick(r, "peak"))))
    added += 1
    km_total += km or 0
    with_gps += lat is not None and lon is not None
    span = [min(span[0] or ts, ts), max(span[1] or ts, ts)]

if a.dry_run:
    db.rollback()
else:
    db.commit()
fmt = lambda t: datetime.fromtimestamp(t).strftime("%d %b %Y %H:%M") if t else "-"
print(f"{'Would add' if a.dry_run else 'Added'} {added} rows ({with_gps} with GPS, {km_total:.1f} km) "
      f"from {fmt(span[0])} to {fmt(span[1])}. Skipped {dup} already present and {bad} unreadable.")
print("Database:", a.db)
