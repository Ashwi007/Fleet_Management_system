# Two-phone setup: Moto G54 = network, Nokia 6.1 = sensor (Jio router as backup)

The Pi has no GPS of its own, so the Nokia supplies position, speed and vibration. The Moto G54 only provides the Wi-Fi network, so its battery drain never affects the sensor phone. If the Moto fails, the Jio router takes over the same job with no code changes.

    Network provider (Moto hotspot OR Jio router)
        |  Wi-Fi          |  Wi-Fi
    Raspberry Pi      Nokia 6.1  --- sends readings to --->  http://PI_ADDRESS:5000/phone

The logger never hardcodes an address, so any network works. Only one network should be switched on at a time, so the Pi and the Nokia always join the same one.

## 1. Teach the Pi both networks
On the Pi, in the `fleet_pi` folder (the Pi must be able to see each network when you run its line, so turn that network on first):

    ./wifi_add.sh "MOTO-HOTSPOT-NAME" "hotspot-password" 20
    ./wifi_add.sh "JIO-ROUTER-NAME" "router-password" 10

The number is the priority. The Pi joins the highest-priority network that is in range. Use your real names and passwords, with the quotes. If the Moto's network does not show up on the Pi, set the hotspot band to 2.4 GHz in the Moto's hotspot settings.

## 2. Moto G54 hotspot
Settings > Network and internet > Hotspot and tethering > Wi-Fi hotspot. Note the name and password. Keep it charging from a power bank. It should work without mobile data. If it will not switch on, turn mobile data on.

## 3. Jio router (backup)
Power it on and note the Wi-Fi name and password from its label or screen. It does not need to be used unless the Moto fails.

## 4. Start the logger
On the Pi:

    cd ~/fleet_pi
    source venv/bin/activate
    python app.py

It prints the addresses for whichever network it is on:

    Dashboard (laptop):    http://192.168.x.x:5000/
    Sensor page (Nokia):   http://192.168.x.x:5000/phone
    Chrome flag value:     http://192.168.x.x:5000,http://yourpiname.local:5000

The same details appear on the dashboard under "How to reach this logger".

## 5. Let the Nokia's Chrome use GPS and motion over plain http
Chrome only allows GPS and motion on secure pages, so tell it to trust your Pi:
1. On the Nokia, open Chrome and go to `chrome://flags/#unsafely-treat-insecure-origin-as-secure`
2. Paste the **Chrome flag value** from step 4 into the box. It accepts several addresses separated by commas.
3. Set Enabled, then Relaunch.

Try this first: on the Nokia, open `http://YOURPINAME.local:5000/phone` (your Pi's name, for example `AshwinRasPi`). If it loads, put the `.local` form in the flag and the Pi's IP address no longer matters on any network. If it does not load, which is common on Android, use the IP address.

## 6. Connect the Nokia and start sending
1. Join the Nokia to the same network as the Pi (the Moto hotspot, or the Jio router).
2. Open the sensor page from step 4. Tap **Start sending** and allow precise location.
3. On a laptop joined to the same network, open the dashboard. The sensors line should read `gps phone, imu phone, phone connected`.

## Switching to the Jio router if the Moto fails
1. Switch the Moto hotspot off and the Jio router on.
2. Wait a minute. The Pi rejoins by itself. Confirm with `hostname -I` on the Pi.
3. Join the Nokia to the Jio network.
4. Restart the logger (or reboot the Pi). Note its new address from the banner or the dashboard.
5. If that address is new to the Nokia's Chrome, add it to the flag (separate with a comma, so you keep the old one) and relaunch Chrome. After you have done this once per network, switching needs no edits.

To keep the Pi's address the same every time, look in the router's admin page for a way to reserve an address for the Pi. Not every router offers this, so check yours. Phone hotspots may change their address range each time they restart, so check whether the Moto's is stable by turning it off and on and comparing `hostname -I`.

If the Pi and Nokia cannot see each other on the router, it may have client isolation turned on. Look for that in its settings.

## Before every ride
1. One network on, Pi powered and joined, logger running.
2. Pick the bike on the dashboard. Rows are tagged to whichever is selected.
3. Open the sensor page on the Nokia and tap Start sending. Wait until GPS accuracy shows under about 20 m.
4. Mount the phone, then ride. Afterwards, tap Stop sending and shut down the Pi with `sudo shutdown now`.

## Keeping the Nokia reliable
- **The page must stay open with the screen on.** Android slows sensors in the background. If the page says it could not keep the screen awake, set Settings > Display > Sleep to the longest option.
- **Turn off battery saving for Chrome:** Settings > Apps > Chrome > Battery > Unrestricted, and turn off Battery Saver.
- **Power it separately** from the Pi's power bank, so the Pi does not show the low-power warning.
- **Mount it rigidly** in a fixed position and orientation. Vibration values only compare fairly if the mounting stays the same.
- Do not touch anything while riding.

## Data notes
- The Pi only uses the phone's reading if it is under 5 seconds old and its GPS accuracy is better than 50 m. Otherwise those rows count as simulated and are left out of the summary figures.
- Simulated numbers are never stored next to real ones.
- Phone vibration is saved in its own column (`pvib`) and shows in the dashboard table, so you can compare it with a Pi-mounted accelerometer later. Compare trends, not exact values.
- Location trails are personal data. Do not show real routes in the demo video.

## Sending GPS with Chrome closed (background sender)
A web page cannot do this: Android freezes Chrome pages in the background, and web pages cannot read GPS without being open. The fix is a small script in Termux, which is allowed to run in the background.

1. Install **Termux** and **Termux:API** from F-Droid (the Play Store versions are out of date). Use the same source for both.
2. In Termux: `pkg install python termux-api`. Allow Location when asked (Android Settings > Apps > Termux:API > Permissions > Location > Allow all the time).
3. Settings > Apps > Termux > Battery > Unrestricted.
4. Copy `phone_agent.py` to the phone, then run: `python phone_agent.py http://PI-ADDRESS:5000`
5. Check the dashboard strip: Nokia should say `sending via agent`.

Run either the agent or the browser page, not both. If the Pi is out of reach, the agent keeps the fixes on the phone and sends them when it reconnects. Vibration is not sent by the agent yet, only by the browser page. Keep the phone on the Moto/Jio network the Pi is on.

Fixes that could not be sent (the Pi was off or out of range) are saved on the phone in `~/.fleet_queue.json` and sent when the Pi is back, even after Termux is closed. If you set up a domain (`QUICKSTART.md`, step 4), add `http://www.your-domain` to the Chrome flag too; the dashboard shows the exact value.
