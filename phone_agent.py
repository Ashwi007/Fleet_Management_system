#!/usr/bin/env python3
"""Background GPS sender for the Nokia. Runs in Termux, so it keeps sending with Chrome closed
and the screen off. Fixes are saved on the phone while the Pi is unreachable and sent when it returns.

    python phone_agent.py http://PI-ADDRESS:5000

The address can also be set once with the FLEET_URL environment variable. Fixes waiting to be sent
are kept in a file, so they survive Termux being closed or the phone restarting.
"""
import json, os, subprocess, sys, time, urllib.request

PI = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("FLEET_URL", "http://fleetpi.local:5000")).rstrip("/")
QFILE = os.path.expanduser("~/.fleet_queue.json")
extra, last_x = {}, 0


def load_q():
    try:
        with open(QFILE) as f:
            q = json.load(f)
        return q if isinstance(q, list) else []
    except Exception:
        return []


def save_q():
    try:
        with open(QFILE + ".tmp", "w") as f:
            json.dump(queue, f)
        os.replace(QFILE + ".tmp", QFILE)
    except Exception:
        pass


queue = load_q()


def tx(*cmd, t=20):
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=t).stdout or "{}")
    except Exception:
        return {}


def post(body):
    req = urllib.request.Request(PI + "/api/phone", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5).read()


subprocess.run(["termux-wake-lock"])
print("Sending to", PI, "(Ctrl+C to stop).", len(queue), "saved fixes waiting from before.")
while True:
    t0 = time.time()
    if t0 - last_x > 10:                                   # battery and Wi-Fi change slowly
        b, w = tx("termux-battery-status"), tx("termux-wifi-connectioninfo")
        extra = {"batt": b.get("percentage"), "chg": str(b.get("status")).upper() == "CHARGING",
                 "ssid": str(w.get("ssid", "")).strip('"') or None, "rssi": w.get("rssi")}
        last_x = t0
    loc = tx("termux-location", "-p", "gps", "-r", "once", t=15)
    fix = {"lat": loc.get("latitude"), "lon": loc.get("longitude"), "acc": loc.get("accuracy"),
           "speed": (loc.get("speed") or 0) * 3.6}          # Termux gives m/s
    body = dict(fix, ts=int(t0 * 1000), via="agent", queued=len(queue), **extra)
    try:
        sent = queue[:300]
        post(dict(body, batch=sent) if sent else body)
        del queue[:len(sent)]
        if sent:
            save_q()
        print(time.strftime("%H:%M:%S"), "sent", "fix" if fix["lat"] else "no fix", "| waiting:", len(queue))
    except Exception:
        if fix["lat"] is not None:
            queue.append(dict(fix, ts=body["ts"]))
        del queue[:-3600]
        save_q()
        print(time.strftime("%H:%M:%S"), "Pi unreachable, saved", len(queue))
    time.sleep(max(0, 1 - (time.time() - t0)))
