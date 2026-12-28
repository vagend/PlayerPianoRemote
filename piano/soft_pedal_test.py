"""Soft pedal test. Run on the Pi:   python3 /opt/piano-remote/soft_pedal_test.py
Plays the same soft scale twice: first normally, then with the soft (left) pedal held down."""
import sys
import time

import rtmidi

out = rtmidi.MidiOut()
ports = out.get_ports()
port = next((i for i, p in enumerate(ports) if "WIDI" in p or "Bluetooth" in p), None)
if port is None:
    sys.exit("The WIDI isn't connected. Ports: %s" % ports)
out.open_port(port, "Soft pedal test")


def scale(vel):
    for n in (60, 62, 64, 65, 67, 69, 71, 72):
        out.send_message([0x90, n, vel]); time.sleep(0.3); out.send_message([0x80, n, 0]); time.sleep(0.05)


for name, pedal in (("1 of 2: normal", 0), ("2 of 2: soft pedal DOWN", 127)):
    print("Scale %s..." % name, flush=True)
    out.send_message([0xB0, 67, pedal]); time.sleep(1.0)  # 67 = soft pedal
    scale(20); time.sleep(1.5)
out.send_message([0xB0, 67, 0])
print("Done.")
