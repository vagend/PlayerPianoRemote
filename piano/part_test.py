"""Play one song's parts one at a time, to hear each and see whether any moves the keys.
Run on the Pi (stop any song in the remote first):
    python3 /opt/piano-remote/part_test.py "Most Wonderful"
It plays 20 seconds of each part alone: first the piano part, then each speaker part."""
import glob, os, sys, time

import mido
import rtmidi

NAMES = {0: "piano", 9: "glockenspiel", 26: "jazz guitar", 32: "acoustic bass", 33: "bass", 48: "strings"}
words = " ".join(sys.argv[1:]).lower().split() or ["most", "wonderful"]
songs = os.path.expanduser("~/piano/songs")


def fold(t):
    return "".join(c if c.isalnum() else " " for c in t.lower())


# Look the song up by its title, as the remote shows it (file names are often cut short).
matches = []
try:
    import json
    import urllib.request
    lib = json.load(urllib.request.urlopen("http://localhost/api/library", timeout=10))
    matches = [s["id"] for s in lib["songs"] if all(w in fold(s.get("title", "")).split() or w in fold(s.get("title", "")) for w in words)]
except Exception:
    pass
if not matches:  # the remote isn't running: try file names
    matches = [os.path.relpath(f, songs) for f in glob.glob(songs + "/**/*", recursive=True)
               if f.lower().endswith((".mid", ".midi")) and all(w in fold(f) for w in words)]
if not matches:
    sys.exit("No song with '%s' in its title." % " ".join(words))
if len(matches) > 1:
    print("%d songs match; testing the first. To pick another, add more words." % len(matches))
    for m in matches[:8]:
        print("   ", m)
path = os.path.join(songs, matches[0])
print("Song:", os.path.relpath(path, songs))

out = rtmidi.MidiOut()
port = next((i for i, p in enumerate(out.get_ports()) if "WIDI" in p), None)
if port is None:
    sys.exit("The WIDI isn't connected.")
out.open_port(port, "Part test")

tempo_file = mido.MidiFile(path)
setup = [m for m in tempo_file if not m.is_meta and m.type != "note_on" and m.type != "note_off"]
parts = sorted({m.channel for m in tempo_file if m.type == "note_on" and m.velocity})
programs = {m.channel: m.program for m in tempo_file if m.type == "program_change"}


def silence():
    for ch in range(16):
        for cc in (64, 120, 123):
            out.send_message([0xB0 | ch, cc, 0])
        time.sleep(0.01)


for ch in parts:
    kind = "drums" if ch == 9 else NAMES.get(programs.get(ch, 0), "instrument %d" % programs.get(ch, 0))
    print("\nPart %d (%s) alone, 20 seconds%s ..." % (ch + 1, kind, ": this one is meant for the KEYS" if ch == 0 else ""))
    for m in setup:  # every part's instrument and volume, as the song sets them
        if m.type != "sysex" and getattr(m, "channel", ch) == ch and ch != 0:
            out.send_message(m.bytes())
    # From the part's own first note (some parts only come in late in the song).
    t, begun, start = 0.0, None, None
    for m in tempo_file:
        t += m.time
        if m.is_meta or m.type not in ("note_on", "note_off") or m.channel != ch:
            continue
        if begun is None:
            if m.type != "note_on" or not m.velocity:
                continue
            begun, start = t, time.monotonic()
            print("   (starts %d seconds into the song)" % t)
        if t - begun > float(os.environ.get("PART_SECONDS", 20)):
            break
        wait = start + (t - begun) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        out.send_message(m.bytes())
    silence()
    time.sleep(2)
print("\nDone.")
