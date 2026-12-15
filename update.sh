#!/usr/bin/env bash
# Update an installed Fleet logger from a newly unzipped copy. Run from the NEW folder:
#     bash update.sh /home/pi/fleet_pi          (the folder that is installed now)
# It backs up fleet.db and uploads first, copies the new code over, and never touches
# venv, fleet.db or uploads. Then it restarts the service.
set -euo pipefail
NEW="$(cd "$(dirname "$0")" && pwd)"
OLD="${1:-}"
[ -n "$OLD" ] && [ -f "$OLD/app.py" ] || { echo "Usage: bash update.sh /path/to/installed/fleet_pi"; exit 1; }
OLD="$(cd "$OLD" && pwd)"
[ "$NEW" != "$OLD" ] || { echo "Run this from the NEW unzipped folder, not the installed one."; exit 1; }
STAMP="$(date +%Y%m%d-%H%M%S)"
BK="$OLD/../fleet_backup_$STAMP"
mkdir -p "$BK"
[ -f "$OLD/fleet.db" ] && cp -a "$OLD/fleet.db" "$BK/"
[ -d "$OLD/uploads" ] && cp -a "$OLD/uploads" "$BK/"
echo "Backup saved in $(cd "$BK" && pwd)"
echo "Updating $(cat "$OLD/VERSION" 2>/dev/null || echo old) -> $(cat "$NEW/VERSION")"
tar -C "$NEW" --exclude=venv --exclude=fleet.db --exclude=uploads --exclude=__pycache__ --exclude='*.db' -cf - . | tar -C "$OLD" -xf -
if [ -x "$OLD/venv/bin/pip" ]; then "$OLD/venv/bin/pip" install -q -r "$OLD/requirements.txt"; fi
if systemctl list-unit-files fleet.service >/dev/null 2>&1 && systemctl cat fleet >/dev/null 2>&1; then
  sudo systemctl restart fleet
  sleep 3
  curl -fs localhost:5000/api/game_fleet >/dev/null && echo "Updated and running (version $(curl -s localhost:5000/api/status | python3 -c 'import sys,json;print(json.load(sys.stdin).get("version"))'))." || { echo "Restarted but the check failed. See: journalctl -u fleet -n 40 --no-pager"; exit 1; }
else
  echo "Files updated. Restart the logger yourself (no 'fleet' service was found)."
fi
echo "Now press Ctrl+F5 in the browser."
