#!/bin/bash
# Turns the Pi's Bluetooth chip off or on, then restarts the Pi (the chip setting only takes
# effect at start-up). Run as root by piano-bluetooth@off.service / piano-bluetooth@on.service,
# which the remote's Bluetooth switch starts. Off frees the Pi's single radio for Wi-Fi when
# the piano is connected with a USB MIDI cable.
#     bash bt_power.sh off|on
set -uo pipefail

MARK="# piano-remote: Bluetooth off (the remote's Bluetooth switch; switch it on there to undo)"
CONFIG="${PIANO_BOOT_CONFIG:-}"
if [ -z "$CONFIG" ]; then
  for c in /boot/firmware/config.txt /boot/config.txt; do
    [ -f "$c" ] && { CONFIG="$c"; break; }
  done
fi
[ -n "$CONFIG" ] && [ -f "$CONFIG" ] || { echo "Can't find the Pi's config.txt."; exit 1; }

# Take out our block (the marker line and the two lines after it), if it's there.
remove_block() {
  awk -v mark="$MARK" '$0 == mark { skip = 3 } skip > 0 { skip--; next } { print }' "$CONFIG" > "$CONFIG.piano-tmp" \
    && cat "$CONFIG.piano-tmp" > "$CONFIG" && rm -f "$CONFIG.piano-tmp"
}

case "${1:-}" in
  off)
    remove_block
    [ -n "$(tail -c1 "$CONFIG")" ] && echo >> "$CONFIG"   # the file's last line needs its line end
    printf '%s\n[all]\ndtoverlay=disable-bt\n' "$MARK" >> "$CONFIG"
    if [ -z "${PIANO_NO_REBOOT:-}" ]; then
      systemctl disable hciuart.service bluetooth.service 2>/dev/null || true
    fi
    ;;
  on)
    remove_block
    if [ -z "${PIANO_NO_REBOOT:-}" ]; then
      systemctl enable hciuart.service bluetooth.service 2>/dev/null || true
    fi
    ;;
  *)
    echo "usage: bash bt_power.sh off|on"; exit 1 ;;
esac
sync
[ -n "${PIANO_NO_REBOOT:-}" ] || systemctl reboot
