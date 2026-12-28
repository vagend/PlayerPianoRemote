"""Connecting to a Bluetooth MIDI adapter (such as a CME WIDI) with BlueZ's bluetoothctl.

Raspberry Pi OS's BlueZ is built with MIDI support: once the adapter is connected,
it appears as an ALSA MIDI port, which midi_out.py then uses.
"""
import re
import subprocess

import log

MIDI_SERVICE = "03b80e5a-ede8-4b33-a751-6ce34ec4c700"  # the Bluetooth MIDI service ID


def _ctl(*args, timeout=20):
    """Run bluetoothctl (through sudo, as the install script allows) and return its output."""
    cmd = ["sudo", "-n", "/usr/bin/bluetoothctl"] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return ""
    except OSError as e:
        log.write("bluetoothctl unavailable: %s" % e)
        return ""


def _clean(text):
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]|\x01|\x02", "", text)


def scan(seconds=10):
    """Look for nearby Bluetooth devices; MIDI devices first."""
    _ctl("power", "on", timeout=10)
    _ctl("--timeout", str(seconds), "scan", "on", timeout=seconds + 10)
    found = []
    for line in _clean(_ctl("devices")).splitlines():
        m = re.match(r"\s*Device\s+([0-9A-F:]{17})\s+(.*)$", line.strip(), re.I)
        if not m:
            continue
        addr, name = m.group(1).upper(), m.group(2).strip()
        info = _clean(_ctl("info", addr, timeout=10)).lower()
        found.append({
            "address": addr,
            "name": name,
            "midi": MIDI_SERVICE in info,
            "connected": "connected: yes" in info,
        })
    found.sort(key=lambda d: (not d["midi"], d["name"].lower()))
    return found


def is_connected(address):
    return "connected: yes" in _clean(_ctl("info", address, timeout=10)).lower()


def is_paired(address):
    return "paired: yes" in _clean(_ctl("info", address, timeout=10)).lower()


def connect(address):
    """Pair (once, like a phone does), trust (so BlueZ reconnects it later) and connect.
    Returns True when connected. The WIDI accepts a connection without pairing but then
    silently ignores the notes. Pairing needs the Pi to be "pairable" (allowed to keep the
    pairing), or the adapter refuses it."""
    _ctl("power", "on", timeout=10)
    if not is_paired(address):
        _ctl("pairable", "on", timeout=10)
        out = _clean(_ctl("--timeout", "25", "pair", address, timeout=35))
        lines = [l for l in out.strip().splitlines() if "pair" in l.lower()]
        log.write("Bluetooth pairing with %s: %s" % (address, lines[-1] if lines else "no answer"))
    _ctl("trust", address, timeout=10)
    out = _clean(_ctl("connect", address, timeout=25))
    ok = "successful" in out.lower() or is_connected(address)
    if not ok:
        log.write("Bluetooth connect to %s failed: %s" % (address, out.strip()[-200:]))
    return ok


def disconnect(address):
    _ctl("disconnect", address, timeout=15)
