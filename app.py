"""Fleet Manager Pi logger.

Logs GPS, vibration and battery voltage while a bike is ridden, stores manual
fuel/service/repair entries, and serves summary figures the game can use to
calibrate its simulation.   Run:  python3 app.py   (then open http://<pi>:5000)
"""
import csv, io, json, os, shutil, socket, sqlite3, subprocess, threading, time, uuid
from datetime import date
from flask import Flask, Response, jsonify, request, send_from_directory
from sensors import GPS, IMU, Voltmeter

DB = os.environ.get("DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet.db"))
BIKES = {"fazer": "Yamaha Fazer (2010)", "passion": "Hero Passion Pro (2010)"}
KINDS = ("fuel", "service", "repair", "other")
ADMIN_PIN = os.environ.get("ADMIN_PIN", "")  # optional: require this PIN for shutdown and restart
PHONE_FRESH_S = float(os.environ.get("PHONE_FRESH_S", 8))  # phone data counts as live for this many seconds
DOMAIN = os.environ.get("FLEET_DOMAIN", "").strip().lower().replace("http://", "").replace("https://", "").strip("/")
try:
    VERSION = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")).read().strip()
except OSError:
    VERSION = "dev"
MAX_ACC = float(os.environ.get("PHONE_MAX_ACC", 50))  # ignore phone fixes worse than this many metres
HARSH_G = float(os.environ.get("HARSH_G", 1.0))  # deviation from 1g counted as a harsh event

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024   # largest document upload
UPLOADS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
DOC_KINDS = ("rc", "insurance", "puc", "other")
MUST_HAVE = ("rc", "insurance", "puc")          # a bike needs a current one of each to run
MODEL_TYPE = {"fazer": "geared", "passion": "geared"}   # the game vehicle type each model counts as
BIKE_FIELDS = ("reg_no", "chassis_no", "engine_no", "colour", "owner", "purchase_date", "notes")
DUPES = (("bikes.reg_no", "Another bike already has that registration number."),
         ("bikes.chassis_no", "Another bike already has that chassis number."),
         ("bikes.engine_no", "Another bike already has that engine number."),
         ("riders.licence_no", "Another rider already has that licence number."),
         ("docs.kind, docs.number", "That document number is already saved on another bike."),
         ("docs.bike_id", "This bike already has a current document of that type."),
         ("roster.day, roster.rider_id", "That rider is already on another bike that day."),
         ("roster.day, roster.bike_id", "That bike already has a rider that day."))
PROFILE_KEYS = ("reg_no", "owner", "rider", "contact", "colour", "chassis_no", "engine_no", "purchase_date", "notes")
state = {"bike": "fazer", "live": {}, "modes": {}, "phone": None}


def norm_reg(s):
    return " ".join(str(s or "").upper().split())[:20]


def squash(s):
    return str(s or "").upper().replace(" ", "").replace("-", "")


def dup_message(e):
    return next((m for k, m in DUPES if k in e), "That value is already in use.")


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS samples(ts REAL, bike TEXT, lat REAL, lon REAL,
            speed REAL, km REAL, vib REAL, volt REAL, harsh INTEGER, src TEXT, pvib REAL, peak REAL, bike_id INTEGER);
        CREATE INDEX IF NOT EXISTS s_bike ON samples(bike, ts);
        CREATE TABLE IF NOT EXISTS bikes(id INTEGER PRIMARY KEY, model TEXT NOT NULL, reg_no TEXT NOT NULL UNIQUE,
            chassis_no TEXT UNIQUE, engine_no TEXT UNIQUE, colour TEXT, owner TEXT, purchase_date TEXT,
            notes TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS riders(id INTEGER PRIMARY KEY, name TEXT NOT NULL, contact TEXT,
            licence_no TEXT UNIQUE, licence_expiry TEXT);
        CREATE TABLE IF NOT EXISTS roster(day TEXT NOT NULL, bike_id INTEGER NOT NULL, rider_id INTEGER NOT NULL,
            PRIMARY KEY(day, bike_id), UNIQUE(day, rider_id));
        CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, ts REAL, bike TEXT, kind TEXT,
            number TEXT, issued TEXT, expiry TEXT, note TEXT, file TEXT);
        CREATE TABLE IF NOT EXISTS game_results(id INTEGER PRIMARY KEY, ts REAL, start_year INTEGER,
            start_month INTEGER, months INTEGER, completed INTEGER, profit REAL, tco REAL, uptime REAL,
            cond REAL, cash REAL, maint REAL, repair REAL, fuel REAL, capex REAL, real_data INTEGER);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, bike TEXT,
            kind TEXT, cost REAL, litres REAL, odo_km REAL, note TEXT);
        """)
        for col in ("issuer TEXT", "amount REAL", "bike_id INTEGER", "superseded INTEGER DEFAULT 0", "tax_upto TEXT"):  # upgrade the documents table
            try:
                c.execute("ALTER TABLE docs ADD COLUMN " + col)
            except sqlite3.OperationalError:
                pass
        for col in ("src TEXT", "pvib REAL", "peak REAL", "bike_id INTEGER"):  # upgrade databases made by older versions
            try:
                c.execute("ALTER TABLE samples ADD COLUMN " + col)
            except sqlite3.OperationalError:
                pass
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "profile" in names:      # bike details saved as one JSON text by the previous version
            c.execute("CREATE TABLE IF NOT EXISTS bike_details(bike TEXT PRIMARY KEY, name TEXT, reg_no TEXT, owner TEXT, "
                      "rider TEXT, contact TEXT, colour TEXT, chassis_no TEXT, engine_no TEXT, purchase_date TEXT, "
                      "notes TEXT, updated REAL)")
            for r in c.execute("SELECT bike, data FROM profile").fetchall():
                d = json.loads(r["data"])
                c.execute("INSERT OR IGNORE INTO bike_details(bike,name,updated,%s) VALUES(?,?,?,%s)"
                          % (",".join(PROFILE_KEYS), ",".join("?" * len(PROFILE_KEYS))),
                          (r["bike"], BIKES.get(r["bike"]), time.time(), *[d.get(k, "") for k in PROFILE_KEYS]))
            c.execute("DROP TABLE profile")
        if "game_runs" in names:    # game results saved as JSON text by the previous version
            for r in c.execute("SELECT ts, data FROM game_runs ORDER BY id").fetchall():
                d = json.loads(r["data"])
                c.execute("INSERT INTO game_results(ts,start_year,start_month,months,completed,profit,tco,uptime,"
                          "cond,cash,maint,repair,fuel,capex,real_data) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (r["ts"], d["start_year"], d["start_month"], d["months"], int(d["completed"]), d["profit"],
                           d["tco"], d["uptime"], d["condition"], d["cash"], d["maint"], d["repair"], d["fuel"],
                           d["capex"], int(d["real_data"])))
            c.execute("DROP TABLE game_runs")
        for col in ("fleet_start INTEGER", "cash_start REAL", "pay_base REAL", "pay_incentive REAL",
                    "deliveries REAL", "km REAL", "comp_days REAL", "renewals REAL"):
            try:
                c.execute("ALTER TABLE game_results ADD COLUMN " + col)
            except sqlite3.OperationalError:
                pass
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for tbl, cols in (("bikes", ("version INTEGER DEFAULT 1", "updated REAL", "archived INTEGER DEFAULT 0", "archived_at REAL", "archive_reason TEXT")),
                          ("riders", ("version INTEGER DEFAULT 1", "archived INTEGER DEFAULT 0")),
                          ("docs", ("removed INTEGER DEFAULT 0", "puc_centre TEXT", "puc_test_date TEXT", "puc_co REAL", "puc_hc REAL", "puc_result TEXT"))):
            for col in cols:
                try:
                    c.execute(f"ALTER TABLE {tbl} ADD COLUMN {col}")
                except sqlite3.OperationalError:
                    pass
        c.execute("CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, actor TEXT, entity TEXT, entity_id INTEGER, "
                  "label TEXT, action TEXT, detail TEXT)")
        if "bike_details" in names:   # earlier versions kept one record per model: make each a real bike
            for r in c.execute("SELECT * FROM bike_details").fetchall():
                reg = norm_reg(r["reg_no"])
                if not reg:
                    continue
                note = "; ".join(x for x in (r["notes"], "Contact: " + r["contact"] if r["contact"] else "",
                                             "Earlier rider entry: " + r["rider"] if r["rider"] else "") if x)
                c.execute("INSERT OR IGNORE INTO bikes(model,reg_no,chassis_no,engine_no,colour,owner,purchase_date,notes,created) "
                          "VALUES(?,?,?,?,?,?,?,?,?)",
                          (r["bike"], reg, (r["chassis_no"] or "").upper().replace(" ", "") or None,
                           (r["engine_no"] or "").upper().replace(" ", "") or None, r["colour"], r["owner"],
                           r["purchase_date"], note, time.time()))
            c.execute("DROP TABLE bike_details")
        for r in c.execute("SELECT DISTINCT bike FROM docs WHERE bike_id IS NULL AND bike IS NOT NULL").fetchall():
            row = c.execute("SELECT id FROM bikes WHERE model=? ORDER BY id LIMIT 1", (r["bike"],)).fetchone()
            if not row and r["bike"] in BIKES:
                cur = c.execute("INSERT INTO bikes(model,reg_no,notes,created) VALUES(?,?,?,?)",
                                (r["bike"], r["bike"].upper() + "-UNASSIGNED",
                                 "Created to keep earlier documents. Enter the real registration number.", time.time()))
                row = {"id": cur.lastrowid}
            if row:
                c.execute("UPDATE docs SET bike_id=? WHERE bike=? AND bike_id IS NULL", (row["id"], r["bike"]))
        c.execute("UPDATE docs SET note=TRIM('Earlier type: ' || kind || ' ' || COALESCE(note, '')), kind='other' "
                  "WHERE kind IN ('licence','tax')")
        must = "kind IN ('rc','insurance','puc') AND superseded=0"   # keep the newest, the rest become history
        c.execute(f"UPDATE docs SET superseded=1 WHERE {must} AND id NOT IN "
                  f"(SELECT MAX(id) FROM docs WHERE {must} GROUP BY bike_id, kind)")
        c.execute(f"UPDATE docs SET superseded=1 WHERE {must} AND number<>'' AND id NOT IN "
                  f"(SELECT MAX(id) FROM docs WHERE {must} AND number<>'' GROUP BY kind, number)")
        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS docs_one ON docs(bike_id, kind) WHERE {must}")
        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS docs_num ON docs(kind, number) WHERE {must} AND number<>''")


def sampler():
    gps, imu, vm = GPS(), IMU(), Voltmeter()
    vsrc = "simulated" if vm.sim else "module"
    tick, last = 0, time.time()
    while True:
        p = state["phone"]
        pf = bool(p) and time.time() - p["ts"] < PHONE_FRESH_S  # phone data counts as live only while fresh
        g, gsrc = gps.read(), ("simulated" if gps.sim else "module")
        if pf and p["ok"]:
            g, gsrc = {"lat": p["lat"], "lon": p["lon"], "speed": p["speed"], "ok": True}, "phone"
        vib, peak = imu.window(g["speed"])  # takes about 1 second
        isrc = "simulated" if imu.sim else "module"
        if imu.sim and pf and p["vib"] is not None:
            vib, peak, isrc = p["vib"], p["peak"], "phone"
        volt = vm.read()
        now = time.time()
        km = g["speed"] * (now - last) / 3600 if g["ok"] else 0.0
        last = now
        harsh = 1 if peak > HARSH_G else 0
        state["modes"] = {"gps": gsrc, "imu": isrc, "voltage": vsrc,
                          "phone": "connected" if pf else "not connected"}
        real = bool(g["ok"]) and gsrc != "simulated"   # no real fix: show no position or speed
        state["live"] = {"ts": now, "bike": state["bike"], "bike_id": state.get("bike_id"), "gps_ok": real,
                         "lat": g["lat"] if real else None, "lon": g["lon"] if real else None,
                         "speed": round(g["speed"], 1) if real else None, "vib": None if isrc == "simulated" else round(vib, 3),
                         "volt": None if vsrc == "simulated" else volt, "harsh": harsh}
        # never store invented numbers next to real ones: simulated values become NULL
        keep = lambda v, src: None if (src == "simulated" and gsrc != "simulated") else v
        nogps = gsrc == "simulated" and isrc != "simulated"   # real vibration but no real position
        live_vib = isrc != "simulated"                        # log every second while it arrives, even parked
        if g["speed"] > 1 or harsh or tick % 10 == 0 or live_vib:
            with db() as c:
                c.execute("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (now, state["bike"], None if nogps else g["lat"], None if nogps else g["lon"],
                           None if nogps else g["speed"], 0.0 if nogps else km, keep(vib, isrc),
                           keep(volt, vsrc), keep(harsh, isrc), isrc if nogps else gsrc,
                           p["vib"] if pf else None, keep(peak, isrc), state.get("bike_id")))
        tick += 1


@app.after_request
def cors(r):  # lets the game page (opened from a laptop or phone) read the API on the LAN
    r.headers["Access-Control-Allow-Origin"] = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return r


@app.get("/")
def home():
    return send_from_directory("static", "index.html")


@app.after_request
def no_stale_pages(resp):
    """Pages and scripts must never come from the browser's old copy after an update."""
    if not request.path.startswith("/api/") and not request.path.startswith("/files/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/live")
def live():
    p = state["phone"]
    ph = {"age": round(time.time() - p["ts"], 1), "has_fix": p["lat"] is not None,
          "acc": p["acc"], "used": p["ok"], "batt": p.get("batt"), "chg": p.get("chg"),
          "net": p.get("net"), "wifi": p.get("wifi"), "rssi": p.get("rssi"),
          "via": p.get("via"), "queued": p.get("queued", 0), "vib": p.get("vib")} if p else None
    return jsonify(dict(state["live"], modes=state["modes"], bikes=BIKES, active=state["bike"],
                        phone=ph, max_acc=MAX_ACC, fresh_s=PHONE_FRESH_S, version=VERSION))


@app.post("/api/bike")
def set_bike():
    d = request.get_json(silent=True) or {}
    b, bid = d.get("bike"), None
    if d.get("bike_id"):       # a registered bike: ride data is saved against it, and its model
        with db() as c:
            row = c.execute("SELECT model FROM bikes WHERE id=?", (d["bike_id"],)).fetchone()
        if not row:
            return jsonify(error="unknown bike"), 404
        b, bid = row["model"], int(d["bike_id"])
    if b not in BIKES:
        return jsonify(error="bike must be one of: " + ", ".join(BIKES)), 400
    state["bike"], state["bike_id"] = b, bid
    return jsonify(active=b, bike_id=bid)


def lan_ips():
    """This machine's IPv4 addresses on whatever network it is currently joined to."""
    ips = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout.split()
        ips = [i for i in out if "." in i]
    except Exception:
        pass
    if not ips:
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.connect(("10.255.255.255", 1))
            ips = [sk.getsockname()[0]]
            sk.close()
        except Exception:
            pass
    return ips


def net_info():
    port, host, ips = int(os.environ.get("PORT", 5000)), socket.gethostname(), lan_ips()
    return {"hostname": host, "port": port, "ips": ips,
            "phone_urls": [f"http://{i}:{port}/phone" for i in ips],
            "dashboard_urls": [f"http://{i}:{port}/" for i in ips],
            "pin_required": bool(ADMIN_PIN), "domain": DOMAIN or None,
            "chrome_flag": ",".join(([f"http://{DOMAIN}", f"http://www.{DOMAIN.removeprefix('www.')}", f"http://{DOMAIN.removeprefix('www.')}"] if DOMAIN else [])
                                    + [f"http://{h}:{port}" for h in ips + [host + ".local"]])}


@app.get("/api/network")
def network():
    return jsonify(net_info())


def sh(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return ""


def wifi_info():
    ssid = sh("iwgetid", "-r")
    if not ssid:
        ssid = next((l[4:] for l in sh("nmcli", "-t", "-f", "active,ssid", "dev", "wifi").splitlines()
                     if l.startswith("yes:")), "")
    sig = None
    try:
        sig = float(open("/proc/net/wireless").read().splitlines()[2].split()[3].rstrip("."))
    except Exception:
        pass
    return {"ssid": ssid or None, "signal_dbm": sig}


@app.get("/api/status")
def status():
    """Health of the Pi itself, for the status strip on the phone and dashboard."""
    def rd(path, f):
        try:
            return f(open(path).read())
        except Exception:
            return None
    model = (rd("/proc/device-tree/model", lambda t: t.strip("\x00 \n")) or "")
    thr = sh("vcgencmd", "get_throttled")
    try:
        warn = bool(int(thr.split("=")[1], 16) & 0x7)   # under-voltage or throttled
    except Exception:
        warn = None
    return jsonify(version=VERSION, is_pi="Raspberry Pi" in model, model=model or None, host=socket.gethostname(),
                   cpu_c=rd("/sys/class/thermal/thermal_zone0/temp", lambda t: round(int(t) / 1000, 1)),
                   uptime_s=rd("/proc/uptime", lambda t: int(float(t.split()[0]))),
                   disk_free_gb=round(shutil.disk_usage("/").free / 1e9, 1),
                   power_warning=warn, wifi=wifi_info(), sensors=state["modes"], bike=state["bike"])


@app.post("/api/power")
def power():
    d = request.get_json(silent=True) or {}
    act = d.get("action")
    if act not in ("shutdown", "reboot"):
        return jsonify(error="action must be shutdown or reboot"), 400
    if ADMIN_PIN and str(d.get("pin", "")) != ADMIN_PIN:
        return jsonify(error="Wrong PIN."), 403
    cmd = ["sudo", "-n", "shutdown", "-h" if act == "shutdown" else "-r", "now"]
    if os.environ.get("POWER_DRY_RUN") == "1":  # for testing: print instead of acting
        print("DRY RUN:", " ".join(cmd))
        return jsonify(ok=True, dry_run=True)
    try:
        if subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode != 0:
            return jsonify(error="This user needs passwordless sudo to power off the Pi."), 500
    except Exception:
        return jsonify(error="Power control only works on the Pi."), 500
    threading.Timer(1.5, lambda: subprocess.run(cmd)).start()  # let this reply reach the browser first
    return jsonify(ok=True)


@app.get("/phone")
def phone_page():
    return send_from_directory("static", "phone.html")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _fix(d):
    lat, lon, acc = num(d.get("lat")), num(d.get("lon")), num(d.get("acc"))
    return lat, lon, acc, lat is not None and lon is not None and (acc is None or acc <= MAX_ACC)


def backfill(items, offset=0.0):
    """Store fixes the phone saved while it could not reach the Pi, with their own timestamps.
    Duplicates (same second already logged) and poor fixes are skipped."""
    n, now, last = 0, time.time(), None
    rows = [i for i in items[:600] if isinstance(i, dict) and num(i.get("ts")) is not None]
    with db() as c:
        for it in sorted(rows, key=lambda i: num(i["ts"])):
            ts = num(it["ts"])
            ts = (ts / 1000 if ts > 1e11 else ts) + offset  # seconds or milliseconds, moved onto the Pi clock
            lat, lon, acc, ok = _fix(it)
            if not ok or ts > now + 60 or c.execute(
                    "SELECT 1 FROM samples WHERE bike=? AND src='phone' AND ts BETWEEN ? AND ?",
                    (state["bike"], ts - 0.4, ts + 0.4)).fetchone():
                continue
            sp, vib = max(0.0, num(it.get("speed")) or 0.0), num(it.get("vib"))
            km = sp * min(ts - last, 3) / 3600 if last else 0.0   # never invent distance across a GPS gap
            last = ts
            c.execute("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (ts, state["bike"], lat, lon, sp, km, vib, None,
                       1 if (num(it.get("peak")) or 0) > HARSH_G else 0, "phone", vib, num(it.get("peak")),
                       state.get("bike_id")))
            n += 1
    return n


@app.post("/api/phone")
def phone_data():
    d = request.get_json(silent=True) or {}
    lat, lon, acc, ok = _fix(d)
    sent = num(d.get("ts"))     # the phone's own clock, so restored fixes can be moved onto the Pi's clock
    offset = time.time() - (sent / 1000 if sent and sent > 1e11 else sent) if sent else 0.0
    stored = backfill(d["batch"], offset) if isinstance(d.get("batch"), list) else 0
    state["phone"] = {"ts": time.time(), "ok": ok, "acc": acc, "lat": lat, "lon": lon,
                      "speed": max(0.0, num(d.get("speed")) or 0.0),
                      "vib": num(d.get("vib")), "peak": num(d.get("peak")) or 0.0,
                      "batt": num(d.get("batt")), "chg": bool(d.get("chg")),
                      "net": str(d.get("net") or "")[:20], "wifi": str(d.get("ssid") or "")[:40],
                      "rssi": num(d.get("rssi")), "via": str(d.get("via") or "page")[:10],
                      "queued": int(num(d.get("queued")) or 0)}
    return jsonify(ok=True, used_fix=ok, stored=stored)


@app.post("/api/event")
def add_event():
    d = request.get_json(silent=True) or {}
    bike, kind = d.get("bike", state["bike"]), d.get("kind")
    if bike not in BIKES or kind not in KINDS:
        return jsonify(error="bike or kind is invalid"), 400
    try:
        cost = float(d.get("cost") or 0)
        litres = float(d["litres"]) if d.get("litres") not in (None, "") else None
        odo = float(d["odo_km"]) if d.get("odo_km") not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify(error="cost, litres and odo_km must be numbers"), 400
    if cost < 0:
        return jsonify(error="cost cannot be negative"), 400
    with db() as c:
        c.execute("INSERT INTO events(ts,bike,kind,cost,litres,odo_km,note) VALUES(?,?,?,?,?,?,?)",
                  (time.time(), bike, kind, cost, litres, odo, str(d.get("note", ""))[:200]))
    return jsonify(ok=True)


@app.get("/api/events")
def events():
    with db() as c:
        rows = c.execute("SELECT * FROM events ORDER BY ts DESC LIMIT 50").fetchall()
    return jsonify([dict(r) for r in rows])


@app.delete("/api/event/<int:eid>")
def del_event(eid):
    with db() as c:
        c.execute("DELETE FROM events WHERE id=?", (eid,))
    return jsonify(ok=True)


def per(x, km):
    return round(x / km, 3) if km and km >= 1 else None


@app.get("/api/summary")
def summary():
    out = {}
    with db() as c:
        for b, name in BIKES.items():
            s = c.execute("""SELECT COALESCE(SUM(km),0) km, AVG(CASE WHEN speed>5 THEN vib END) vib,
                SUM(harsh) harsh, AVG(volt) volt, COUNT(*) n,
                AVG(CASE WHEN speed>5 THEN pvib END) pvib
                FROM samples WHERE bike=? AND src IS NOT NULL AND src!='simulated'""", (b,)).fetchone()
            ev = {r["kind"]: r for r in c.execute(
                "SELECT kind, SUM(cost) cost, COUNT(*) n, SUM(litres) litres FROM events WHERE bike=? GROUP BY kind", (b,))}
            odo = c.execute("SELECT MAX(odo_km)-MIN(odo_km) d FROM events WHERE bike=? AND odo_km IS NOT NULL", (b,)).fetchone()["d"]
            km, src = (odo, "odometer entries") if odo and odo >= 1 else (s["km"], "GPS")
            cost = lambda k: ev[k]["cost"] if k in ev else 0
            lit = ev["fuel"]["litres"] if "fuel" in ev and ev["fuel"]["litres"] else None
            out[b] = {
                "name": name, "km": round(km, 1), "km_source": src, "gps_km": round(s["km"], 1),
                "fuel_inr_per_km": per(cost("fuel"), km),
                "km_per_litre": round(km / lit, 1) if lit and km >= 1 else None,
                "service_inr_per_km": per(cost("service"), km),
                "repair_inr_per_km": per(cost("repair"), km),
                "repairs": ev["repair"]["n"] if "repair" in ev else 0,
                "total_inr": round(sum(cost(k) for k in KINDS), 2),
                "avg_vibration_g": round(s["vib"], 4) if s["vib"] is not None else None,
                "harsh_events_per_100km": round(100 * (s["harsh"] or 0) / km, 1) if km >= 1 else None,
                "avg_phone_vibration_g": round(s["pvib"], 4) if s["pvib"] is not None else None,
                "avg_battery_v": round(s["volt"], 2) if s["volt"] is not None else None,
                "samples": s["n"]}
    return jsonify(out)


GEARED_BIKES = ("fazer", "passion")   # the two real geared bikes
MIN_DAYS, MIN_KM = 3, 20              # need this much logging before any figure is trusted
FULL_OVER_BASIC = 3500 / 1500         # game's full-service / basic-service cost ratio (placeholder)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


@app.get("/api/game_params")
def game_params():
    """Real per-month figures for the game's geared bikes, averaged over the bikes that have data.
    Any figure without enough data is null, so the game keeps its placeholder for it."""
    s = summary().get_json()
    per_bike, used = {}, []
    with db() as c:
        for b in GEARED_BIKES:
            r = c.execute("SELECT MIN(ts) a, MAX(ts) z FROM samples WHERE bike=? AND src IS NOT NULL AND src!='simulated'", (b,)).fetchone()
            d, km = s[b], s[b]["km"]
            days = (r["z"] - r["a"]) / 86400 if r["a"] is not None else 0
            if days < MIN_DAYS or km < MIN_KM:
                continue
            kpm = km / days * 30
            used.append(d["name"])
            per_bike[b] = {
                "km_per_month": round(kpm, 1),
                "fuel": d["fuel_inr_per_km"] * kpm if d["fuel_inr_per_km"] else None,
                "service": d["service_inr_per_km"] * kpm if d["service_inr_per_km"] else None,
                "repair": (d["repair_inr_per_km"] * km / d["repairs"]) if d["repair_inr_per_km"] and d["repairs"] else None}
    vals = lambda k: [v[k] for v in per_bike.values()]
    svc = _mean(vals("service"))
    return jsonify(bikes_used=used, ts=time.time(), geared={
        "km_per_month": _mean(vals("km_per_month")), "fuel": _mean(vals("fuel")),
        "maint_basic": svc, "maint_full": round(svc * FULL_OVER_BASIC, 2) if svc else None,
        "repair": _mean(vals("repair"))})


RIDE_GAP_S = 600   # a pause longer than this starts a new ride


@app.get("/api/track")
def track():
    """Real GPS rides for one bike (simulated rows excluded), newest first, split at long pauses."""
    bike = request.args.get("bike", state["bike"])
    with db() as c:
        rows = c.execute("""SELECT ts, lat, lon, speed, harsh, km FROM samples
            WHERE bike=? AND lat IS NOT NULL AND lon IS NOT NULL AND src IS NOT NULL AND src!='simulated'
            ORDER BY ts""", (bike,)).fetchall()
    rides, cur = [], []
    for r in rows:
        if cur and r["ts"] - cur[-1]["ts"] > RIDE_GAP_S:
            rides.append(cur); cur = []
        cur.append(r)
    if cur:
        rides.append(cur)
    out = []
    for rd in rides:
        if len(rd) < 5:
            continue
        step = max(1, len(rd) // 1500)               # keep the page light on long rides
        pts = [[round(r["lat"], 6), round(r["lon"], 6), round(r["speed"] or 0, 1), int(r["harsh"] or 0), r["ts"]]
               for i, r in enumerate(rd) if i % step == 0 or r["harsh"]]
        out.append({"start": rd[0]["ts"], "end": rd[-1]["ts"], "points": pts,
                    "km": round(sum(r["km"] or 0 for r in rd), 2),
                    "max_speed": round(max(r["speed"] or 0 for r in rd), 1),
                    "harsh": int(sum(r["harsh"] or 0 for r in rd)),
                    "live": time.time() - rd[-1]["ts"] < 30})
    return jsonify(bike=bike, rides=out[::-1][:30])


@app.get("/track")
def track_page():
    return send_from_directory("static", "track.html")


def doc_status(expiry):
    try:
        left = (date.fromisoformat(expiry) - date.today()).days
    except (TypeError, ValueError):
        return "none", None
    return ("expired" if left < 0 else "due" if left <= 30 else "valid"), left


@app.get("/fleet")
def fleet_page():
    return send_from_directory("static", "fleet.html")


def days_left(expiry, day):
    try:
        return (date.fromisoformat(expiry) - date.fromisoformat(day)).days
    except (TypeError, ValueError):
        return None


EDITABLE = ("chassis_no", "engine_no", "colour", "owner", "purchase_date", "notes")
RIDER_KEYS = ("name", "contact", "licence_no", "licence_expiry")
NEED_NAME = "Enter your name at the top of the page first. It is recorded in the change log."
STALE = "This record was changed by someone else since you opened it. Reload the page and try again."


def who(d):
    return str((d or {}).get("actor") or "").strip()[:40]


def fail(msg, code=400, **extra):
    return jsonify(error=msg, **extra), code


def audit(c, actor, entity, eid, label, action, detail=""):
    c.execute("INSERT INTO audit(ts,actor,entity,entity_id,label,action,detail) VALUES(?,?,?,?,?,?,?)",
              (time.time(), actor, entity, eid, label, action, detail[:500]))


def diff(old, new, keys):
    return [(k, old[k] or "", new[k] or "") for k in keys if (old[k] or "") != (new[k] or "")]


def diff_text(ch):
    return "; ".join(f"{k}: {a or '-'} -> {b or '-'}" for k, a, b in ch)


def clean_bike(d):
    v = {k: str(d.get(k) or "").strip()[:100] for k in BIKE_FIELDS}
    v["reg_no"] = norm_reg(v["reg_no"])
    for k in ("chassis_no", "engine_no"):
        v[k] = v[k].upper().replace(" ", "") or None
    return v


def clean_rider(d):
    exp = str(d.get("licence_expiry") or "").strip()[:10]
    if exp and days_left(exp, "2000-01-01") is None:
        return None, "The licence expiry date is not a valid date."
    name = str(d.get("name") or "").strip()[:80]
    if not name:
        return None, "The rider's name is required."
    return {"name": name, "contact": str(d.get("contact") or "").strip()[:40],
            "licence_no": str(d.get("licence_no") or "").upper().replace(" ", "")[:30] or None, "licence_expiry": exp}, None


def check(docs, rider, day):
    """Can this bike run on `day`? Needs a current RC, insurance and PUC, and a rider with a valid licence."""
    off, warn = [], []

    def look(label, expiry, need):
        left = days_left(expiry, day)
        if left is None:
            if need:
                off.append(f"{label} has no expiry date")
        elif left < 0:
            off.append(f"{label} expired on {expiry}")
        elif left <= 30:
            warn.append(f"{label} expires in {left} days")
    for kind, label, need in (("rc", "RC", False), ("insurance", "Insurance", True), ("puc", "Pollution certificate", True)):
        d = docs.get(kind)
        if d:
            look(label, d["expiry"], need)
        else:
            off.append(f"No {label if kind == 'rc' else label.lower()} on file")
    if docs.get("puc") and docs["puc"].get("puc_result") == "fail":
        off.append("Pollution test failed")
    if docs.get("rc") and docs["rc"].get("tax_upto"):
        look("Road tax", docs["rc"]["tax_upto"], False)
    if not rider:
        off.append("No rider assigned")
    else:
        look("Rider's licence", rider["licence_expiry"], True)
    return {"status": "off" if off else "warn" if warn else "ok", "reasons": off, "warnings": warn}


def load_docs(c, bike_id):
    docs, other, hist = {}, [], []
    for r in c.execute("SELECT * FROM docs WHERE bike_id=? ORDER BY ts DESC", (bike_id,)):
        d = dict(r)
        d["status"], d["days_left"] = doc_status(d["expiry"])
        if d["superseded"] or d["removed"]:
            hist.append(d)
        elif d["kind"] in MUST_HAVE:
            docs.setdefault(d["kind"], d)
        else:
            other.append(d)
    return docs, other, hist


@app.get("/api/fleet")
def fleet():
    day = request.args.get("day") or date.today().isoformat()
    with db() as c:
        allr = [dict(r) for r in c.execute("SELECT * FROM riders ORDER BY name")]
        riders = [r for r in allr if not r["archived"]]
        rmap = {r["id"]: r for r in riders}
        today = {r["bike_id"]: r["rider_id"] for r in c.execute("SELECT * FROM roster WHERE day=?", (day,))}
        bikes, gone = [], []
        for b in c.execute("SELECT * FROM bikes ORDER BY model, reg_no"):
            b = dict(b)
            if b["archived"]:
                gone.append({"id": b["id"], "reg_no": b["reg_no"], "model_name": BIKES.get(b["model"], b["model"]),
                             "archived_at": b["archived_at"], "archive_reason": b["archive_reason"]})
                continue
            docs, other, hist = load_docs(c, b["id"])
            rider = rmap.get(today.get(b["id"]))
            b.update(model_name=BIKES.get(b["model"], b["model"]), docs=docs, other=other, history=hist,
                     needs_reg=b["reg_no"].endswith("-UNASSIGNED"),
                     rider_id=rider["id"] if rider else None, rider_name=rider["name"] if rider else None,
                     **check(docs, rider, day))
            bikes.append(b)
    for r in allr:
        r["licence_days"] = days_left(r["licence_expiry"], day)
    return jsonify(day=day, models=BIKES, bikes=bikes, riders=riders, archived_bikes=gone,
                   archived_riders=[r for r in allr if r["archived"]], version=VERSION)


@app.post("/api/bikes")
def add_bike():
    """Add a NEW bike. An existing registration number is refused, never overwritten."""
    d = request.get_json(silent=True) or {}
    actor = who(d)
    if not actor:
        return fail(NEED_NAME)
    if d.get("model") not in BIKES:
        return fail("Choose the bike model.")
    v = clean_bike(d)
    if not v["reg_no"]:
        return fail("The registration number is required.")
    with db() as c:
        ex = c.execute("SELECT model, archived FROM bikes WHERE REPLACE(REPLACE(reg_no,' ',''),'-','')=?", (squash(v["reg_no"]),)).fetchone()
        if ex:
            return fail(f"{v['reg_no']} already exists ({BIKES.get(ex['model'], ex['model'])}{', archived' if ex['archived'] else ''}). "
                        + ("Restore it instead." if ex["archived"] else "Open that bike and use Edit to change it."), 409)
        try:
            bid = c.execute("INSERT INTO bikes(model,reg_no,chassis_no,engine_no,colour,owner,purchase_date,notes,created,updated,version) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                            (d["model"], *[v[k] for k in BIKE_FIELDS], time.time(), time.time())).lastrowid
        except sqlite3.IntegrityError as e:
            return fail(dup_message(str(e)), 409)
        audit(c, actor, "bike", bid, v["reg_no"], "added", BIKES[d["model"]])
    return jsonify(ok=True, id=bid, name=BIKES[d["model"]], reg_no=v["reg_no"])


@app.put("/api/bikes/<int:bid>")
def edit_bike(bid):
    """Edit an existing bike. The registration number and model are locked here, and a stale page is refused."""
    d = request.get_json(silent=True) or {}
    actor = who(d)
    if not actor:
        return fail(NEED_NAME)
    v = clean_bike(d)
    try:
        with db() as c:
            old = c.execute("SELECT * FROM bikes WHERE id=?", (bid,)).fetchone()
            if not old:
                return fail("unknown bike", 404)
            if old["archived"]:
                return fail("This bike is archived. Restore it before editing.", 409)
            if int(num(d.get("version")) or 0) != (old["version"] or 1):
                return fail(STALE, 409, stale=True)
            ch = diff(old, v, EDITABLE)
            if not ch:
                return jsonify(ok=True, changed=0, reg_no=old["reg_no"])
            c.execute("UPDATE bikes SET " + ",".join(f"{k}=?" for k, _, _ in ch) + ", version=version+1, updated=? WHERE id=?",
                      [v[k] for k, _, _ in ch] + [time.time(), bid])
            audit(c, actor, "bike", bid, old["reg_no"], "edited", diff_text(ch))
    except sqlite3.IntegrityError as e:
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True, changed=len(ch), reg_no=old["reg_no"])


@app.post("/api/bikes/<int:bid>/registration")
def fix_registration(bid):
    d = request.get_json(silent=True) or {}
    actor, reg, reason = who(d), norm_reg(d.get("reg_no")), str(d.get("reason") or "").strip()[:200]
    if not actor:
        return fail(NEED_NAME)
    if not reg or len(reason) < 3:
        return fail("Enter the corrected registration number and the reason for the correction.")
    try:
        with db() as c:
            old = c.execute("SELECT * FROM bikes WHERE id=?", (bid,)).fetchone()
            if not old:
                return fail("unknown bike", 404)
            if int(num(d.get("version")) or 0) != (old["version"] or 1):
                return fail(STALE, 409, stale=True)
            if reg == old["reg_no"]:
                return fail("That is already this bike's registration number.")
            if c.execute("SELECT 1 FROM bikes WHERE id<>? AND REPLACE(REPLACE(reg_no,' ',''),'-','')=?", (bid, squash(reg))).fetchone():
                return fail("Another bike already has that registration number.", 409)
            c.execute("UPDATE bikes SET reg_no=?, version=version+1, updated=? WHERE id=?", (reg, time.time(), bid))
            audit(c, actor, "bike", bid, reg, "registration corrected", f"{old['reg_no']} -> {reg}. Reason: {reason}")
    except sqlite3.IntegrityError as e:
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True, reg_no=reg)


def set_archived(kind, rid, flag):
    d = request.get_json(silent=True) or {}
    actor, reason = who(d), str(d.get("reason") or "").strip()[:200]
    if not actor:
        return fail(NEED_NAME)
    if flag and len(reason) < 3:
        return fail("Give a reason for archiving.")
    table, label = ("bikes", "reg_no") if kind == "bike" else ("riders", "name")
    with db() as c:
        row = c.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone()
        if not row:
            return fail("not found", 404)
        if kind == "bike":
            c.execute("UPDATE bikes SET archived=?, archived_at=?, archive_reason=?, version=COALESCE(version,1)+1 WHERE id=?",
                      (1 if flag else 0, time.time() if flag else None, reason if flag else None, rid))
        else:
            c.execute("UPDATE riders SET archived=?, version=COALESCE(version,1)+1 WHERE id=?", (1 if flag else 0, rid))
        audit(c, actor, kind, rid, row[label], "archived" if flag else "restored", reason)
    return jsonify(ok=True)


@app.post("/api/bikes/<int:bid>/archive")
def archive_bike(bid):
    return set_archived("bike", bid, True)


@app.post("/api/bikes/<int:bid>/restore")
def restore_bike(bid):
    return set_archived("bike", bid, False)


@app.post("/api/riders")
def add_rider():
    d = request.get_json(silent=True) or {}
    actor = who(d)
    if not actor:
        return fail(NEED_NAME)
    row, err = clean_rider(d)
    if err:
        return fail(err)
    try:
        with db() as c:
            rid = c.execute("INSERT INTO riders(name,contact,licence_no,licence_expiry,version) VALUES(?,?,?,?,1)",
                            tuple(row[k] for k in RIDER_KEYS)).lastrowid
            audit(c, actor, "rider", rid, row["name"], "added", "")
    except sqlite3.IntegrityError as e:
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True, id=rid, name=row["name"])


@app.put("/api/riders/<int:rid>")
def edit_rider(rid):
    d = request.get_json(silent=True) or {}
    actor = who(d)
    if not actor:
        return fail(NEED_NAME)
    row, err = clean_rider(d)
    if err:
        return fail(err)
    try:
        with db() as c:
            old = c.execute("SELECT * FROM riders WHERE id=?", (rid,)).fetchone()
            if not old:
                return fail("unknown rider", 404)
            if int(num(d.get("version")) or 0) != (old["version"] or 1):
                return fail(STALE, 409, stale=True)
            ch = diff(old, row, RIDER_KEYS)
            if not ch:
                return jsonify(ok=True, changed=0, name=old["name"])
            c.execute("UPDATE riders SET " + ",".join(f"{k}=?" for k, _, _ in ch) + ", version=version+1 WHERE id=?",
                      [row[k] for k, _, _ in ch] + [rid])
            audit(c, actor, "rider", rid, old["name"], "edited", diff_text(ch))
    except sqlite3.IntegrityError as e:
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True, changed=len(ch), name=old["name"])


@app.post("/api/riders/<int:rid>/archive")
def archive_rider(rid):
    return set_archived("rider", rid, True)


@app.post("/api/riders/<int:rid>/restore")
def restore_rider(rid):
    return set_archived("rider", rid, False)


@app.post("/api/roster")
def set_roster():
    """One rider per bike per day, and one bike per rider per day (enforced by the database)."""
    d = request.get_json(silent=True) or {}
    actor, day, bid, rid = who(d), d.get("day") or date.today().isoformat(), d.get("bike_id"), d.get("rider_id")
    if not actor:
        return fail(NEED_NAME)
    if days_left(day, "2000-01-01") is None or not bid:
        return fail("A valid day and bike are needed.")
    try:
        with db() as c:
            bike = c.execute("SELECT * FROM bikes WHERE id=? AND archived=0", (bid,)).fetchone()
            if not bike:
                return fail("unknown bike", 404)
            r = None
            if rid:
                r = c.execute("SELECT * FROM riders WHERE id=? AND archived=0", (rid,)).fetchone()
                if not r:
                    return fail("unknown rider", 404)
                left = days_left(r["licence_expiry"], day)
                if left is None or left < 0:
                    why = "has no licence expiry date" if left is None else "has a licence that expired on " + r["licence_expiry"]
                    return fail(f"{r['name']} {why}, so cannot be assigned.")
            c.execute("DELETE FROM roster WHERE day=? AND bike_id=?", (day, bid))
            if rid:
                c.execute("INSERT INTO roster VALUES(?,?,?)", (day, bid, rid))
            audit(c, actor, "roster", bid, bike["reg_no"], "rider set" if rid else "rider cleared", f"{day}: {r['name'] if r else 'no rider'}")
    except sqlite3.IntegrityError as e:
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True)


@app.get("/api/game_fleet")
def game_fleet():
    """Registered bikes with the dates the game needs to check compliance as simulated months pass.
    A null date means the document is missing; an empty one means it is on file without an expiry date."""
    with db() as c:
        usual = {r["bike_id"]: r["rider_id"] for r in c.execute("SELECT bike_id, rider_id FROM roster ORDER BY day")}
        riders = {r["id"]: r for r in c.execute("SELECT * FROM riders WHERE archived=0")}
        out = []
        for b in c.execute("SELECT * FROM bikes WHERE archived=0 ORDER BY model, reg_no"):
            docs, _, _ = load_docs(c, b["id"])
            ex = lambda k: None if k not in docs else (docs[k]["expiry"] or "")
            rd = riders.get(usual.get(b["id"]))
            puc_fail = bool(docs.get("puc") and docs["puc"].get("puc_result") == "fail")
            out.append({"id": b["id"], "reg_no": b["reg_no"], "name": BIKES.get(b["model"], b["model"]),
                        "type": MODEL_TYPE.get(b["model"], "geared"), "rider": rd["name"] if rd else None,
                        "exp": {"rc": ex("rc"), "insurance": ex("insurance"), "puc": None if puc_fail else ex("puc"),
                                "tax": (docs.get("rc") or {}).get("tax_upto") or None,
                                "licence": None if not rd else (rd["licence_expiry"] or "")}})
    return jsonify(out)


@app.post("/api/doc")
def add_doc():
    f, fm = request.files.get("file"), request.form
    try:
        bid = int(fm.get("bike_id"))
    except (TypeError, ValueError):
        bid = None
    actor, kind, replace = who(fm), fm.get("kind"), fm.get("replace") == "1"
    form = lambda k, n: (fm.get(k) or "").strip()[:n]
    if not actor:
        return fail(NEED_NAME)
    if kind not in DOC_KINDS:
        return fail("Choose a document type.")
    if f and f.filename:
        if os.path.splitext(f.filename)[1].lower() not in (".jpg", ".jpeg", ".png", ".webp", ".pdf"):
            return fail("The file must be a photo (jpg, png, webp) or a PDF.")
        if not (form("number", 60) or form("issuer", 80) or form("expiry", 10)):
            return fail("Enter the number, insurer or expiry date before attaching a file.")
    amt, name, puc = num(fm.get("amount")), None, kind == "puc"
    co, hc = (num(fm.get("puc_co")), num(fm.get("puc_hc"))) if puc else (None, None)
    result = (form("puc_result", 4) if puc and form("puc_result", 4) in ("pass", "fail") else ("pass" if puc else None))
    try:
        with db() as c:
            bike = c.execute("SELECT * FROM bikes WHERE id=? AND archived=0", (bid,)).fetchone()
            if not bike:
                return fail("Choose the bike first.")
            old = c.execute("SELECT * FROM docs WHERE bike_id=? AND kind=? AND superseded=0 AND removed=0", (bid, kind)).fetchone() \
                if kind in MUST_HAVE else None
            if old and not replace:
                nice = "RC" if kind == "rc" else "pollution certificate" if puc else "insurance"
                return fail(f"{bike['reg_no']} already has a current {nice} ({old['number'] or 'no number'}, "
                            f"expires {old['expiry'] or 'no expiry date'}). Replace it?", 409, needs_replace=True)
            if f and f.filename:
                os.makedirs(UPLOADS, exist_ok=True)
                name = uuid.uuid4().hex + os.path.splitext(f.filename)[1].lower()
                f.save(os.path.join(UPLOADS, name))
            if old:
                c.execute("UPDATE docs SET superseded=1 WHERE id=?", (old["id"],))
            did = c.execute("INSERT INTO docs(ts,bike,bike_id,kind,number,issued,expiry,note,file,issuer,amount,tax_upto,"
                            "puc_centre,puc_test_date,puc_co,puc_hc,puc_result) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (time.time(), bike["model"], bid, kind, form("number", 60), form("issued", 10), form("expiry", 10),
                             form("note", 200), name, form("issuer", 80), amt if amt is not None and amt >= 0 else None,
                             form("tax_upto", 10) if kind == "rc" else "", form("puc_centre", 80) if puc else None,
                             form("puc_test_date", 10) if puc else None, co, hc, result)).lastrowid
            audit(c, actor, "document", did, bike["reg_no"], "replaced" if old else "added",
                  f"{kind} {form('number', 60) or '(no number)'}, expires {form('expiry', 10) or 'no expiry date'}")
    except sqlite3.IntegrityError as e:
        if name:
            try:
                os.remove(os.path.join(UPLOADS, name))
            except OSError:
                pass
        return fail(dup_message(str(e)), 409)
    return jsonify(ok=True, id=bid, name=bike["reg_no"] + " · " + BIKES.get(bike["model"], bike["model"]))


@app.delete("/api/doc/<int:did>")
def del_doc(did):
    """Removing a document keeps the record and its file, so the history stays complete."""
    actor = who(request.args)
    if not actor:
        return fail(NEED_NAME)
    with db() as c:
        r = c.execute("SELECT d.*, b.reg_no AS reg FROM docs d LEFT JOIN bikes b ON b.id=d.bike_id WHERE d.id=?", (did,)).fetchone()
        if not r:
            return fail("not found", 404)
        c.execute("UPDATE docs SET removed=1, superseded=1 WHERE id=?", (did,))
        audit(c, actor, "document", did, r["reg"] or "", "removed", f"{r['kind']} {r['number'] or '(no number)'}")
    return jsonify(ok=True)


@app.get("/api/audit")
def audit_log():
    n = int(min(max(num(request.args.get("limit")) or 100, 1), 500))
    with db() as c:
        rows = c.execute("SELECT * FROM audit ORDER BY ts DESC, id DESC LIMIT ?", (n,)).fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/files/<name>")
def doc_file(name):
    return send_from_directory(UPLOADS, name)


@app.post("/api/game_run")
def add_run():
    """Record one finished game year (completed or closed early)."""
    d = request.get_json(silent=True) or {}
    keys = ("start_year", "start_month", "months", "profit", "tco", "uptime", "condition",
            "cash", "maint", "repair", "fuel", "capex")
    r = {k: num(d.get(k)) for k in keys}
    if None in r.values() or not (1990 <= r["start_year"] <= 2100 and 0 <= r["start_month"] <= 11
                                  and 1 <= r["months"] <= 12):
        return jsonify(error="invalid game result"), 400
    for k in ("start_year", "start_month", "months"):
        r[k] = int(r[k])
    r["completed"], r["real_data"] = bool(d.get("completed")), bool(d.get("real_data"))
    extra = [num(d.get(k)) or 0 for k in ("fleet_start", "cash_start", "pay_base", "pay_incentive",
                                         "deliveries", "km", "comp_days", "renewals")]
    with db() as c:
        c.execute("INSERT INTO game_results(ts,start_year,start_month,months,completed,profit,tco,uptime,cond,"
                  "cash,maint,repair,fuel,capex,real_data,fleet_start,cash_start,pay_base,pay_incentive,deliveries,km,comp_days,renewals) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (time.time(), r["start_year"], r["start_month"], r["months"], int(r["completed"]), r["profit"],
                   r["tco"], r["uptime"], r["condition"], r["cash"], r["maint"], r["repair"], r["fuel"],
                   r["capex"], int(r["real_data"]), *extra))
    return jsonify(ok=True)


@app.get("/api/game_runs")
def game_runs():
    with db() as c:
        rows = c.execute("SELECT * FROM game_results ORDER BY ts DESC LIMIT 50").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["condition"], d["completed"], d["real_data"] = d.pop("cond"), bool(d["completed"]), bool(d["real_data"])
        out.append(d)
    return jsonify(out)


@app.get("/game/stats")
def game_stats_page():
    return send_from_directory("static", "game_stats.html")


@app.get("/game")
def game():
    return send_from_directory("static", "game.html")


@app.get("/api/export.csv")
def export():
    t = request.args.get("table", "events")
    t = {"game": "game_results"}.get(t, t)
    if t not in ("events", "samples", "docs", "bikes", "riders", "roster", "audit", "game_results"):
        return jsonify(error="table must be events, samples, docs, bikes, riders, roster, audit or game"), 400
    with db() as c:
        cur = c.execute(f"SELECT * FROM {t} ORDER BY " + {"bikes": "id", "riders": "id", "roster": "day"}.get(t, "ts"))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([d[0] for d in cur.description])
        w.writerows(cur)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={t}.csv"})


if __name__ == "__main__":
    init()
    threading.Thread(target=sampler, daemon=True).start()
    n = net_info()
    print("\n=== Fleet logger is running ===")
    for u in n["dashboard_urls"]:
        print("Dashboard (laptop):   ", u)
    for u in n["phone_urls"]:
        print("Sensor page (Nokia):  ", u)
    print("Chrome flag value:    ", n["chrome_flag"], "\n")
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
