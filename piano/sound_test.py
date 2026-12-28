"""Sound test for the Disklavier's speakers and key strength. Run on the Pi:
    python3 /opt/piano-remote/sound_test.py
For each kind of sound-module reset it plays strings through the speakers (channel 2), then a soft
and a loud piano scale (channel 1), and says on screen which test is playing."""
import sys
import time

import rtmidi

RESETS = [
    ("no reset", None),
    ("General MIDI reset", [0xF0, 0x7E, 0x7F, 0x09, 0x01, 0xF7]),
    ("XG reset", [0xF0, 0x43, 0x10, 0x4C, 0x00, 0x00, 0x7E, 0x00, 0xF7]),
]

out = rtmidi.MidiOut()
ports = out.get_ports()
port = next((i for i, p in enumerate(ports) if "WIDI" in p or "Bluetooth" in p), None)
if port is None:
    sys.exit("The WIDI isn't connected. Ports: %s" % ports)
out.open_port(port, "Sound test")


def send(*m):
    out.send_message(list(m))


def scale(vel):
    for n in (60, 64, 67, 72):
        send(0x90, n, vel); time.sleep(0.35); send(0x80, n, 0); time.sleep(0.05)


for i, (name, reset) in enumerate(RESETS, 1):
    print("\nTest %d of %d: %s" % (i, len(RESETS), name), flush=True)
    if reset:
        send(*reset); time.sleep(0.5)
    send(0xB1, 7, 110); send(0xC1, 48)  # channel 2: strings, loud enough to hear
    print("   strings through the speakers...", flush=True)
    for n in (55, 59, 62):
        send(0x91, n, 90)
    time.sleep(2.5)
    for n in (55, 59, 62):
        send(0x81, n, 0)
    time.sleep(0.5)
    print("   piano, SOFT (strength 20)...", flush=True)
    scale(20); time.sleep(0.6)
    print("   piano, LOUD (strength 100)...", flush=True)
    scale(100); time.sleep(2)
print("\nDone.")
