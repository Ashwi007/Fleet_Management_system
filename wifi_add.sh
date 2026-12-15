#!/bin/bash
# Save a Wi-Fi network on the Pi. Higher priority number wins when several are in range.
#   ./wifi_add.sh "MotoG54-hotspot" "password" 20
#   ./wifi_add.sh "JioFi-name" "password" 10
set -e
[ $# -eq 3 ] || { echo 'usage: ./wifi_add.sh "SSID" "password" priority'; exit 1; }
sudo nmcli connection delete "$1" 2>/dev/null || true
sudo nmcli connection add type wifi con-name "$1" ifname wlan0 ssid "$1" \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$2" \
  connection.autoconnect yes connection.autoconnect-priority "$3"
echo "Saved. Known networks and priorities:"
nmcli -f NAME,AUTOCONNECT-PRIORITY connection show
