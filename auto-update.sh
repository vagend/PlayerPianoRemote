#!/bin/bash
# Piano Remote's updates. Runs as root when "Check for updates now" is tapped in the remote
# (piano-update-now.service). It gets the newest version from GitHub into this folder (a git clone
# set up once, see README.md) and installs it. It never touches the songs on the Pi: new songs from
# GitHub come in only with the remote's "Get new songs from GitHub" button.
set -uo pipefail

REPO="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
OWNER="$(stat -c %U "$REPO")"
DATA="${PIANO_HOME:-$(getent passwd "$OWNER" | cut -d: -f6)}/piano"
APP="${PIANO_APP:-/opt/piano-remote}"

note() {
  echo "$(date '+%Y-%m-%d %H:%M:%S')  Update: $*" >> "$DATA/log.txt"
  echo "$(date '+%b %-d, %-I:%M %p'): $*" > "$DATA/update-status.txt"
  chown "$OWNER:$OWNER" "$DATA/update-status.txt" "$DATA/log.txt" 2>/dev/null || true
  echo "$*"
}
OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
# As the folder's owner, with the owner's home folder: that's where the GitHub key is (~/.ssh).
as_owner() { runuser -u "$OWNER" -- env HOME="$OWNER_HOME" USER="$OWNER" "$@"; }
# Every git command runs as the folder's owner: as root, git refuses a folder owned by someone else.
g() { as_owner git -C "$REPO" "$@"; }
playing() {
  python3 -c 'import json,urllib.request; print(json.load(urllib.request.urlopen("http://localhost/api/status", timeout=5)).get("state", ""))' 2>/dev/null | grep -qx playing
}

cd "$REPO" || exit 1
if [ "$(g rev-parse --is-shallow-repository)" = "true" ]; then
  g fetch -q --unshallow origin main || true   # full history, so versions can be numbered
fi
if ! err="$(g fetch -q origin main 2>&1)"; then
  note "couldn't reach GitHub: $(echo "$err" | tail -1)"; exit 1
fi
before="$(g rev-parse HEAD)"; after="$(g rev-parse origin/main)"
if [ -z "$before" ] || [ -z "$after" ]; then
  note "couldn't read the version on the Pi."; exit 1
fi
installed="$(cat "$APP/VERSION" 2>/dev/null)"
if [ "$before" = "$after" ] && [ "$installed" = "$(g rev-list --count HEAD)" ]; then
  note "checked, already up to date."; exit 0
fi

if [ "$before" != "$after" ] && ! g merge -q --ff-only origin/main; then
  note "couldn't apply the update (the copy on the Pi was changed)."; exit 1
fi
if g diff --name-only "$before" "$after" | grep -qx "install.sh"; then
  # The installer itself changed (for example new system packages): run all of it.
  if ! bash "$REPO/install.sh" > "$DATA/install-log.txt" 2>&1; then
    note "the installer failed. Details are in install-log.txt."; exit 1
  fi
else
  cp -r "$REPO/piano/." "$APP/"
  find "$APP" -name '__pycache__' -prune -exec rm -rf {} +
  g rev-list --count HEAD > "$APP/VERSION"   # the version actually installed, shown in the remote
  chown -R root:root "$APP"
  systemctl restart piano-remote
fi

note "installed version $(g rev-list --count HEAD)."
