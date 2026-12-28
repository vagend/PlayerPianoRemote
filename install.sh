#!/bin/bash
# Piano Remote installer for Raspberry Pi OS Lite (Pi Zero W, Pi Zero 2 W and other Pis).
#
# Run it on the Pi from the folder it came in:
#     sudo bash /boot/firmware/piano-setup/install.sh
# Running it again later updates the program and keeps your songs and settings.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run it with sudo:  sudo bash $0"; exit 1
fi

SRC="$(cd "$(dirname "$0")" && pwd)/piano"
APP=/opt/piano-remote
USER_NAME="${SUDO_USER:-$(id -nu 1000 2>/dev/null || true)}"
if [ -z "$USER_NAME" ] || [ "$USER_NAME" = "root" ]; then
  echo "Couldn't tell which user to run as. Log in as your normal user and use sudo."; exit 1
fi
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
DATA="$USER_HOME/piano"

[ -f "$SRC/server.py" ] || { echo "Can't find the program next to this script ($SRC)."; exit 1; }

step() { echo; echo "==> $*"; }

step "Installing what the program needs (this is the slow part on a Pi Zero W)..."
apt-get update
export DEBIAN_FRONTEND=noninteractive
apt-get install -y python3 bluez iw alsa-utils git
# The MIDI libraries: from Raspberry Pi OS if it has them...
for pkg in python3-mido python3-rtmidi; do
  apt-get install -y "$pkg" || echo "($pkg isn't in Raspberry Pi OS; getting it another way below.)"
done
# ...otherwise from piwheels, the Python library store Raspberry Pi OS is set up to use.
if ! python3 -c "import mido, rtmidi" 2>/dev/null; then
  step "Getting the MIDI libraries from piwheels..."
  apt-get install -y python3-pip python3-dev libasound2-dev build-essential
  pip3 install --break-system-packages mido python-rtmidi || true
fi
python3 -c "import mido, rtmidi" 2>/dev/null || {
  echo "Couldn't install the MIDI libraries (mido and rtmidi). Check the Pi is online and run this script again."; exit 1; }

if grep -qs "^# piano-remote: Bluetooth off" /boot/firmware/config.txt /boot/config.txt; then
  step "Bluetooth is switched off in the remote: leaving it off."
else
  step "Turning Bluetooth on..."
  rfkill unblock bluetooth 2>/dev/null || true
  systemctl enable --now bluetooth
fi
echo snd-seq > /etc/modules-load.d/piano-remote.conf   # the MIDI system Bluetooth MIDI devices appear in
modprobe snd-seq 2>/dev/null || true

step "Copying the program to $APP..."
mkdir -p "$APP"
cp -r "$SRC"/. "$APP"/
find "$APP" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$APP"
mkdir -p "$DATA/songs"

if [ -z "$(find "$DATA/songs" -type f -print -quit)" ]; then
  step "Copying the song collection (first install; exact copies are skipped)..."
  python3 "$APP/import_songs.py" "$(dirname "$SRC")" "$DATA/songs"
else
  step "Songs already on the Pi are kept as they are (new ones: the remote's Songs card)."
fi
chown -R "$USER_NAME:$USER_NAME" "$DATA"

step "Letting the program use Bluetooth and MIDI..."
usermod -aG audio,bluetooth "$USER_NAME"
SUDOERS=/etc/sudoers.d/piano-remote
{ echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/bluetoothctl"
  echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block piano-update-now.service"
  echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block piano-bluetooth@off.service"
  echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block piano-bluetooth@on.service"
} > "$SUDOERS.tmp"
chmod 440 "$SUDOERS.tmp"
visudo -cf "$SUDOERS.tmp" >/dev/null && mv "$SUDOERS.tmp" "$SUDOERS"

step "Setting it to start by itself..."
cat > /etc/systemd/system/piano-remote.service <<UNIT
[Unit]
Description=Piano Remote (plays MIDI files on the player piano)
After=network-online.target bluetooth.service sound.target
Wants=network-online.target bluetooth.service

[Service]
User=$USER_NAME
Environment=PIANO_DATA=$DATA
Environment=PIANO_PORT=80
Environment=PIANO_REPO=$(dirname "$SRC")
ExecStart=/usr/bin/python3 $APP/server.py
Restart=always
RestartSec=5
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
UNIT

# The remote's Bluetooth switch: turns the chip off or on, then restarts the Pi.
cat > /etc/systemd/system/piano-bluetooth@.service <<UNIT
[Unit]
Description=Piano Remote: Bluetooth %i, then restart

[Service]
Type=oneshot
ExecStart=/bin/bash $APP/bt_power.sh %i
UNIT

# Wi-Fi power saving makes the Wi-Fi chip nap and answer late. Same fix as on the music Pis.
IW="$(command -v iw)"
cat > /etc/systemd/system/wifi-powersave-off.service <<UNIT
[Unit]
Description=Turn off Wi-Fi power saving
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'sleep 10; $IW dev wlan0 set power_save off'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT

REPO="$(dirname "$SRC")"
if [ -d "$REPO/.git" ]; then
  step "Setting up updates from GitHub (the remote's \"Check for updates now\" button)..."
  runuser -u "$(stat -c %U "$REPO")" -- git -C "$REPO" rev-list --count HEAD > "$APP/VERSION" 2>/dev/null || true
  cat > /etc/systemd/system/piano-update-now.service <<UNIT
[Unit]
Description=Piano Remote update from GitHub
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash $REPO/auto-update.sh
UNIT
  # Earlier versions also checked every night: no longer.
  systemctl disable --now piano-update.timer 2>/dev/null || true
  rm -f /etc/systemd/system/piano-update.timer /etc/systemd/system/piano-update.service
  systemctl daemon-reload
fi

systemctl daemon-reload
systemctl enable wifi-powersave-off.service piano-remote.service
systemctl restart wifi-powersave-off.service || true
systemctl restart piano-remote.service

sleep 4
step "Done."
if systemctl is-active --quiet piano-remote; then
  echo "Piano Remote is running."
else
  echo "Piano Remote didn't start. Show what went wrong with:  journalctl -u piano-remote -n 40"
fi
echo
echo "On a phone, tablet or computer (same Wi-Fi), open:   http://$(hostname).local"
for ip in $(hostname -I); do case "$ip" in *:*) ;; *) echo "                       or:   http://$ip" ;; esac; done
echo
echo "Then on the Piano tab: with a USB MIDI cable, check it's connected; with a Bluetooth adapter,"
echo "tap Find Bluetooth MIDI devices > Use this. Then Play a test scale."
