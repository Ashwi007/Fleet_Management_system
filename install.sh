#!/usr/bin/env bash
# First-time install on the Raspberry Pi. Run from inside the unzipped fleet_pi folder:
#     sudo bash install.sh
# It sets up the Python environment and a service that starts the logger at boot.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo:  sudo bash install.sh"; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$(stat -c %U "$DIR")}"
cd "$DIR"
echo "Installing Fleet logger $(cat VERSION 2>/dev/null) in $DIR as user $USER_NAME"

if [ ! -d venv ]; then
  sudo -u "$USER_NAME" python3 -m venv --system-site-packages venv
fi
sudo -u "$USER_NAME" venv/bin/pip install -q -r requirements.txt

[ -f /etc/fleet.env ] || cat > /etc/fleet.env <<ENV
# Settings for the Fleet logger. Edit, then run: sudo systemctl restart fleet
# Set this after you register your domain (see QUICKSTART.md). Leave empty until then.
FLEET_DOMAIN=
ENV

cat > /etc/systemd/system/fleet.service <<UNIT
[Unit]
Description=Fleet logger
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
EnvironmentFile=-/etc/fleet.env
ExecStart=$DIR/venv/bin/python $DIR/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now fleet
sleep 3
if curl -fs localhost:5000/api/status >/dev/null; then
  echo "Running. Open  http://$(hostname).local:5000  or  http://$(hostname -I | awk '{print $1}'):5000"
else
  echo "The service did not answer. See:  journalctl -u fleet -n 40 --no-pager"; exit 1
fi
