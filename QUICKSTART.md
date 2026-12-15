# Quick start

## 1. Install on the Raspberry Pi (first time)
1. Copy the `fleet_pi` folder to the Pi (for example `scp -r fleet_pi yourname@fleetpi.local:~/`). Do not copy a `venv` folder or a `fleet.db` from another computer.
2. On the Pi:

       cd ~/fleet_pi
       sudo bash install.sh

3. Open `http://fleetpi.local:5000` or `http://<pi address>:5000` from any phone or laptop on the same Wi-Fi.

It starts again by itself after every power-up.

## 2. Update to a newer version
1. Unzip the new version into a different folder on the Pi, for example `~/fleet_pi_new`.
2. Run:

       cd ~/fleet_pi_new
       bash update.sh ~/fleet_pi

   It first saves `fleet.db` and `uploads` in a `fleet_backup_...` folder next to your install, then copies the new code. It never touches `venv`, `fleet.db` or `uploads`.
3. Press **Ctrl+F5** in the browser. The version number shows at the bottom of the page.

## 3. The phone (Nokia)
Follow `PHONE_SETUP.md`. For GPS with Chrome closed, run `phone_agent.py` in Termux.

## 4. Your own web address (optional)
The address `http://www.ashwin-ras-pi-fleet-management.com` works only after you register that domain. Until then use the Pi's address above.

What you do once:
1. Register the domain.
2. Put it on a free Cloudflare account (change the domain's name servers to Cloudflare's).
3. In Cloudflare create an API token with **Zone, DNS, Edit** for that domain, and note the **Zone ID** (domain overview page).
4. On the Pi:

       sudo bash deploy/domain.sh www.ashwin-ras-pi-fleet-management.com YOUR_TOKEN YOUR_ZONE_ID

   This serves the logger on port 80 (no `:5000` needed) and keeps the domain pointing at the Pi's current address. The Pi's address changes between your phone hotspot and the Jio router, so the address is refreshed whenever the Pi joins a network and every 10 minutes.
5. On the Nokia, the Chrome flag value shown on the dashboard now includes the domain. Add it there too.

Good to know:
- The domain points to a private address (for example 192.168.x.x). It only opens for people on the same network as the Pi. Nobody outside can reach it.
- Some routers block public names that point to private addresses ("DNS rebinding protection"). If the name does not open on one network but the IP does, turn that router option off or use the IP.
- It is `http`, not `https`. The Nokia's motion sensor needs the Chrome flag for that reason (see `PHONE_SETUP.md`).

## 5. Before real documents
There is no login yet. Before you load real licences or insurance papers, add one, and keep the Pi on a network you control.

## If something is wrong
- Service log: `journalctl -u fleet -n 40 --no-pager`
- Restart: `sudo systemctl restart fleet`
- Check the new code is running: `curl -s localhost:5000/api/status` (shows the version)
