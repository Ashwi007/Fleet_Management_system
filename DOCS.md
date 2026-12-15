# How the logger works

## The big picture

    sensors (GPS, accelerometer, voltmeter)
            |  read once a second
            v
    sampler thread in app.py  --->  fleet.db (SQLite file)  <---  your manual cost entries
            |                              |
            v                              v
    /api/live (latest reading)     /api/summary (per-bike figures)  --->  dashboard and, later, the game

Two things run at the same time inside `app.py`:
1. The **sampler** loops forever in the background: read sensors, save a row.
2. The **web server** answers requests from the dashboard (live readings, saving costs, summaries, downloads).

## Files

| File | What it does |
|---|---|
| `app.py` | The whole server: database setup, sampler, API, CSV export |
| `sensors.py` | One class per sensor. Each uses real hardware if it finds it and otherwise simulates |
| `static/index.html` | The dashboard page you see in the browser |
| `static/phone.html` | The page the Nokia opens to send GPS and motion readings |
| `static/fleet.html` | Fleet page: bikes, riders, roster, documents, change log |
| `static/game.html`, `game_stats.html` | The Fleet Manager game and its year statistics |
| `static/track.html` | Ride map (map tiles, live follow, GPX, PNG) |
| `phone_agent.py` | Termux sender: keeps sending with Chrome closed; saved fixes survive a restart |
| `VERSION` | The version shown in the page footer and in `/api/status` |
| `install.sh`, `update.sh` | First install and safe update (see `QUICKSTART.md`) |
| `deploy/` | Optional domain setup: Caddy on port 80 and the Cloudflare address updater |
| `PHONE_SETUP.md` | Two-phone and router setup |
| `wifi_add.sh` | Saves a Wi-Fi network on the Pi with a priority |
| `check_sensors.py` | Tests the GPS and accelerometer on their own |
| `fleet.db` | The database. Created automatically next to `app.py` the first time it runs |
| `requirements.txt` | Python packages to install |

## The database

`fleet.db` is a SQLite file. It is one ordinary file: copy it to back it up, delete it (while the app is stopped) to start fresh. It holds the tables below. Older databases are upgraded automatically on start (the old `profile`, `bike_details` and `game_runs` tables are migrated, and nothing is deleted).

### Fleet tables

| Table | Holds |
|---|---|
| `bikes` | One row per physical bike. Registration, chassis and engine numbers are unique. `version` rises with every change. `archived`, `archived_at`, `archive_reason` hide a bike without deleting it. A registration ending `-UNASSIGNED` is a placeholder that needs the real number |
| `riders` | One row per rider with licence number and expiry. `archived` hides a rider |
| `roster` | Who rides which bike on which day. The database allows one rider per bike per day and one bike per rider per day |
| `docs` | RC, insurance, PUC and other documents. One current RC, insurance and PUC per bike. Replaced documents have `superseded=1`, removed ones `removed=1`; the rows and files are kept. PUC rows also hold `puc_centre`, `puc_test_date`, `puc_co`, `puc_hc`, `puc_result` |
| `audit` | The change log: time, the name typed at the top of the fleet page, what changed, old to new values |
| `game_results` | One row per simulated game year |

Every fleet change needs a name (the "Your name" box on the fleet page). Edits carry the record's `version`; if someone else changed it first, the save is refused with "changed by someone else". The registration number can only be changed by the separate correction flow, which needs a reason.

### Table `samples`: what the sensors recorded

One row per second while moving, about one per 10 seconds while idle.

| Column | Meaning |
|---|---|
| `ts` | Time as Unix seconds (seconds since 1 Jan 1970) |
| `bike` | `fazer` or `passion`, whichever was selected on the dashboard |
| `lat`, `lon` | GPS position (empty if no fix) |
| `speed` | Speed in km/h from GPS |
| `km` | Distance covered since the previous sample: speed x seconds / 3600. Adding these up gives total distance |
| `vib` | Vibration in g: the spread (standard deviation) of the accelerometer's total reading over that second. Smooth riding gives small numbers, rough roads or a worn bike give bigger ones |
| `volt` | Battery voltage (empty if no voltmeter) |
| `src` | Where the position came from: `phone`, `module` (GPS module) or `simulated`. Summaries ignore `simulated` rows |
| `pvib` | Vibration measured by the phone, saved separately so it can be compared with `vib` |
| `harsh` | 1 if the accelerometer jumped more than 1.0 g (the default; set HARSH_G to change it) away from normal gravity in that second (hard braking, hard acceleration, a bump), otherwise 0 |

### Table `events`: costs you enter by hand

| Column | Meaning |
|---|---|
| `id` | Unique number for each entry |
| `ts` | When you saved it |
| `bike` | `fazer` or `passion` |
| `kind` | `fuel`, `service`, `repair` or `other` |
| `cost` | Amount in rupees |
| `litres` | Litres filled (fuel only) |
| `odo_km` | Odometer reading when it happened |
| `note` | Free text, up to 200 characters |

## How the summary numbers are calculated

`/api/summary` (the "Figures for the game" table) works per bike:

- **Real data only:** rows with `src` of `simulated` (or empty, from old test runs) are left out of every sensor figure.
- **Distance (km):** if you have two or more entries with an odometer reading, distance is the highest minus the lowest odometer value. Otherwise it is the sum of GPS `km`. The table says which one it used. Odometer is more reliable, since GPS misses distance when it loses signal.
- **Fuel, service, repair per km:** total rupees of that kind divided by distance. Shows a dash until there is at least 1 km.
- **Mileage (km/l):** distance divided by total litres from fuel entries.
- **Avg vibration:** average of `vib`, only counting samples faster than 5 km/h, so a parked bike running its engine does not distort it.
- **Harsh events per 100 km:** count of `harsh` rows divided by distance, times 100.
- **Avg phone vibration:** average of `pvib`, same rule as above.
- **Avg battery:** average of `volt`.

## Code walkthrough (`app.py`)

| Piece | What it does |
|---|---|
| `init()` | Creates the two tables if they do not exist |
| `sampler()` | The background loop. Reads GPS, then listens to the accelerometer for one second, reads voltage, works out distance and harsh flag, updates the live reading and inserts a row |
| `/api/live` | Returns the latest reading, which sensors are real or simulated, and the active bike |
| `/api/phone` | Receives the phone's reading each second |
| `/api/power` | Shut down or restart the Pi (needs passwordless sudo; optional `ADMIN_PIN`) |
| `/api/network` | The Pi's current addresses and the Chrome flag value |
| `/phone` | Serves the phone sensor page |
| `/api/bike` | Switches which bike new samples are tagged with |
| `/api/event` | Validates and saves a cost entry |
| `/api/events`, `DELETE /api/event/<id>` | Lists the last 50 entries, deletes one |
| `/api/summary` | Runs the calculations above |
| `/api/export.csv` | Downloads `samples`, `events`, `bikes`, `riders`, `roster`, `docs`, `game` or `audit` as a CSV |
| `GET /api/fleet` | All bikes with documents, status for the chosen day, riders, archived items |
| `POST /api/bikes` | Add a new bike only (an existing registration is refused) |
| `PUT /api/bikes/<id>` | Edit non-locked details (needs `version`) |
| `POST /api/bikes/<id>/registration` | Correct the registration number (needs a reason) |
| `POST /api/bikes/<id>/archive`, `/restore` | Archive or restore a bike (archive needs a reason) |
| `POST /api/riders`, `PUT /api/riders/<id>` | Add or edit a rider |
| `POST /api/riders/<id>/archive`, `/restore` | Archive or restore a rider |
| `POST /api/roster` | Set or clear the rider for a bike on a day |
| `POST /api/doc`, `DELETE /api/doc/<id>` | Add or replace a document (form upload); remove one (kept in history) |
| `GET /api/audit` | The change log |
| `GET /api/game_fleet` | Registered bikes and their document dates for the game |
| `GET /api/track` | Real GPS rides for the map, newest first (`live` is true while a ride is in progress) |

To change what counts as a harsh event, set `HARSH_G`. To log idle readings more or less often, edit `tick % 10` in `sampler()`.

## Looking inside the database yourself

Easiest: install the free **DB Browser for SQLite**, open `fleet.db` and click Browse Data. Or use Python:

    import sqlite3
    c = sqlite3.connect("fleet.db")
    for row in c.execute("SELECT datetime(ts,'unixepoch','localtime'), bike, kind, cost FROM events"):
        print(row)

Handy queries:

    -- total distance per bike from GPS
    SELECT bike, SUM(km) FROM samples GROUP BY bike;

    -- roughest rides: average vibration per day
    SELECT date(ts,'unixepoch','localtime') AS day, bike, AVG(vib) FROM samples WHERE speed>5 GROUP BY day, bike;

    -- spend by type
    SELECT bike, kind, SUM(cost) FROM events GROUP BY bike, kind;

## Known limits

- The database holds one sensor set per bike at a time: switch the bike on the dashboard before each ride, or samples are tagged to the wrong bike.
- GPS speed is noisy at very low speeds, so tiny distances are approximate.
- Vibration in g is only comparable on the same bike with the sensor mounted in the same spot. Use it to see change over time, not to compare the two bikes directly.
