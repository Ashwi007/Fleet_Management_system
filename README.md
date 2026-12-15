# Fleet Manager: Pi logger

Logs GPS, vibration and battery voltage from a bike, stores fuel, service and repair costs, and serves per-bike figures the game can use to calibrate its simulation.

Bikes: Yamaha Fazer (2010) and Hero Passion Pro (2010). Both are carbureted with no ECU, so all data comes from external sensors and manual entries.

## Try it now (no hardware)

    pip install flask
    SIM=1 python3 app.py

Open http://localhost:5000. Sensors show as "simulated".

## On the Pi

    sudo raspi-config        # Interface Options: enable I2C, enable Serial port (no login shell)
    pip install -r requirements.txt
    python3 app.py

Open http://<pi-address>:5000 from a phone on the same Wi-Fi. Each sensor falls back to simulation on its own if it is not connected, and the page shows which are real.

## Wiring

| Sensor | Pi pins |
|---|---|
| GPS module (NMEA, 9600 baud) | TX to GPIO15 (RXD), RX to GPIO14 (TXD), 3.3V, GND |
| MPU-6050 accelerometer | SDA to GPIO2, SCL to GPIO3, 3.3V, GND (address 0x68) |
| ADS1115 voltage reader | SDA and SCL shared with the MPU-6050, 3.3V, GND (address 0x48) |

Battery voltage: the ADS1115 input must never see the raw 12V. Wire a divider from battery positive: 56k to the AIN0 pin, then 15k from AIN0 to ground. This keeps the input under 3.3V up to about 15.6V. If you use other resistors, set `DIVIDER=(R1+R2)/R2`.

Power: use a 12V to 5V buck converter (3A) from the bike battery, fused near the battery. Mount the Pi in a closed case on foam to damp vibration, and fix the accelerometer rigidly to the frame so it reads the bike and not the case.

## Using it

1. Pick the bike you are logging on the dashboard before each ride.
2. Log every fill-up (cost, litres, odometer), service and repair. These costs are the most valuable data for the game.
3. The "Figures for the game" table gives cost per km, mileage, vibration and harsh events per 100 km for each bike.

## API

| Endpoint | Purpose |
|---|---|
| GET /api/live | Latest sensor reading and sensor modes |
| POST /api/bike | `{"bike":"fazer"}` or `"passion"` |
| POST /api/event | `{"kind":"fuel","cost":500,"litres":5,"odo_km":12000,"note":""}` |
| GET /api/events, DELETE /api/event/<id> | List or remove cost entries |
| GET /api/status | Pi health: CPU temperature, uptime, Wi-Fi name and signal, low-power warning |
| GET /api/summary | Per-bike figures for game calibration |
| GET /api/export.csv?table=events or samples | Download raw data |

## Notes

- Harsh event: acceleration deviating more than 1.0 g from 1 g (default). Adjust with `HARSH_G`. Tune it on your own bikes.
- Idle readings are logged only every 10 seconds to keep the database small.
- Do not interact with the Pi while riding.
- GPS trails are personal data. Do not show real routes in the demo video.
- The API allows any origin so the game can read it over your Wi-Fi. Keep the Pi on a private network.
- Start on boot and updates: use `install.sh` and `update.sh`. See `QUICKSTART.md`.
- There is no login. Add one before you load real licence or insurance documents, and keep the Pi on a private network.

## Fleet Manager game

Open `http://<pi-address>:5000/game` (linked from the dashboard). For the geared bike, the game replaces its placeholder fuel, basic-service and repair costs with real per-month figures from the Fazer and Passion Pro (`/api/game_params`). A bike counts only after 3+ days of logging and 20+ km. Full-service cost is set at 3.5x basic service, because only one service figure is logged. Scooters and electric scooters stay on placeholders until you have data for them.

The game also uses Indian seasons: summer heat and thunderstorms, monsoon rain and flooding, post-monsoon cyclones, and winter fog and cold. You choose the starting month, and each month's weather depends on the season (about 65% weather, 35% market events). Effects are placeholder values for teaching.

## Ride map

Open `http://<pi-address>:5000/track` (linked from the dashboard). It draws each real GPS ride (simulated rows are excluded) on a map (map tiles load from OpenStreetMap in your browser, so they need internet on that screen; without it the path is drawn alone) coloured by speed. It can follow a ride live, download a GPX file and save a PNG picture. The path is coloured by speed, with harsh events as red dots, and shows distance, time, top speed and harsh-event count. A pause of more than 10 minutes starts a new ride. It works offline: there are no map tiles, just the path.

## Using a ride CSV as sample data
Export the ride from the dashboard (samples CSV), then load it into a separate database so it never mixes with real rides:

    python import_csv.py samples.csv --db sample.db
    DB=sample.db python app.py

On Windows PowerShell: `$env:DB="sample.db"; python app.py`. The ride map, summary and the game then use that ride. `--dry-run` checks the file without saving.

## Fleet, riders and compliance
- **Bikes:** every physical bike is its own entry (model, registration number, chassis, engine). Registration, chassis and engine numbers must be unique. Add them on the fleet page (`/fleet`). Adding never overwrites: an existing registration is refused. Editing is separate, the registration number is locked (there is a correction flow with a reason), and every change is recorded with your name in the change log. Bikes and riders are archived, never deleted.
- **Documents:** each bike has one current RC, one insurance and one pollution certificate (PUC) with test centre, test date, CO, HC and result. A failed test grounds the bike. Saving a new one asks to replace the old; the old is kept under "Earlier versions". A document number cannot be saved on two bikes.
- **Riders and roster:** riders are stored once with their licence. Each day a bike has at most one rider and a rider at most one bike. A rider with an expired licence cannot be assigned.
- **Off the road:** a bike can run only with a valid RC, insurance, PUC and a rider with a valid licence. Anything missing or expired grounds it.
- **Rides:** pick the registered bike on the dashboard so rides are saved against it.
- **Game:** the game start screen sets the fleet (default 0), starting cash and rider pay. Your registered bikes appear in the game with their status as simulated months pass.
