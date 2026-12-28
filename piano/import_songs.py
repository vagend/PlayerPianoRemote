#!/usr/bin/env python3
"""Copy MIDI songs from a folder into the remote's songs folder, skipping exact copies.
Yamaha floppy songs (.FIL, E-SEQ) are converted to MIDI on the way.

    python3 /opt/piano-remote/import_songs.py <from folder> [<songs folder>]

- Keeps the folder structure (the remote shows the folder under each song name).
- A file whose contents are identical to one already copied, or already in the songs
  folder, is skipped, whatever its name. The first copy found (alphabetically) is kept.
- Yamaha floppy songs (.FIL) are converted to .mid, named after the song's title. A floppy
  song whose notes are identical to a MIDI file already copied is skipped.
- Other files (.mng album files, pictures...) are left out.
- Safe to run again: songs already there are skipped.
- Songs deleted in the remote (listed in deleted.json next to the songs folder) are never copied
  again, and neither is any exact copy of them.
"""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eseq  # noqa: E402

EXTENSIONS = (".mid", ".midi", ".kar", ".smf")
SKIP_DIRS = {"piano", ".git", "__pycache__"}


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def _key(name):
    """Song name reduced to letters, without a leading track number."""
    base = os.path.splitext(os.path.basename(name))[0]
    return re.sub(r"[^a-z]", "", re.sub(r"^\d+[_\s.-]*", "", base).lower())


def _notes(msgs, limit=400):
    return [tuple(m[1:3]) for m in msgs if m[0] & 0xF0 == 0x90 and m[2] > 0][:limit]


def _same_music(fil_data, mid_path):
    """True when a MIDI file plays the same notes as a floppy song (e.g. Yamaha's own conversion)."""
    try:
        import mido
        midi = mido.MidiFile(mid_path, clip=True)
        mine = _notes([m for _, m in eseq.events(fil_data)])
        theirs = _notes([m.bytes() for m in midi if not m.is_meta and m.type == "note_on"])
        return len(mine) > 20 and mine == theirs
    except Exception:
        return False


def _copy(data, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    base, ext = os.path.splitext(target)
    n = 2
    while os.path.exists(target):  # same name, different music: keep both
        target = "%s (%d)%s" % (base, n, ext)
        n += 1
    with open(target, "wb") as f:
        f.write(data)
    return target


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    src = os.path.realpath(sys.argv[1])
    dest = os.path.realpath(sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/piano/songs"))
    os.makedirs(dest, exist_ok=True)

    seen = set()
    deleted_file = os.path.join(os.path.dirname(dest), "deleted.json")
    try:
        with open(deleted_file, encoding="utf-8") as f:
            blocked = set(json.load(f))
    except (OSError, ValueError):
        blocked = set()
    removed = 0
    for root, _, files in os.walk(dest):
        for f in files:
            if f.lower().endswith(EXTENSIONS):
                seen.add(digest(os.path.join(root, f)))

    copied = dupes = skipped = converted = same = 0
    floppy = []
    by_name = {}  # song name -> MIDI files, to find a floppy song's MIDI twin
    for root, _, files in os.walk(dest):
        for f in files:
            if f.lower().endswith(EXTENSIONS):
                by_name.setdefault(_key(f), []).append(os.path.join(root, f))

    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
                         and os.path.realpath(os.path.join(root, d)) != dest)
        for f in sorted(files, key=str.lower):
            path = os.path.join(root, f)
            if f.lower().endswith(".fil"):
                floppy.append(path)
                continue
            if not f.lower().endswith(EXTENSIONS):
                skipped += 1
                continue
            with open(path, "rb") as fh:
                data = fh.read()
            if data[:4] != b"MThd":
                skipped += 1
                continue
            h = hashlib.sha1(data).hexdigest()
            if h in blocked:
                removed += 1
                continue
            if h in seen:
                dupes += 1
                continue
            seen.add(h)
            target = _copy(data, os.path.join(dest, os.path.relpath(path, src)))
            by_name.setdefault(_key(f), []).append(target)
            copied += 1

    # Floppy songs last, so they can be compared with the MIDI files.
    for path in floppy:
        with open(path, "rb") as fh:
            raw = fh.read()
        if not eseq.is_eseq(raw):
            skipped += 1
            continue
        try:
            title, data = eseq.to_midi(raw)
        except ValueError as e:
            print("Couldn't convert %s: %s" % (path, e))
            skipped += 1
            continue
        h = hashlib.sha1(data).hexdigest()
        if h in blocked:
            removed += 1
            continue
        if h in seen:
            dupes += 1
            continue
        seen.add(h)
        k = _key(title)
        twins = [p for name, paths in by_name.items() if k and name and
                 (name.startswith(k[:10]) or k.startswith(name[:10])) for p in paths]
        if any(_same_music(raw, p) for p in twins):
            same += 1
            continue
        rel_dir = os.path.dirname(os.path.relpath(path, src))
        stem = os.path.splitext(os.path.basename(path))[0]
        target = _copy(data, os.path.join(dest, rel_dir, eseq.safe_name(title, stem)))
        by_name.setdefault(k, []).append(target)
        converted += 1

    print("MIDI songs copied: %d   floppy songs converted: %d" % (copied, converted))
    print("Skipped: %d exact copies, %d floppy songs already there as MIDI, %d other files"
          % (dupes, same, skipped))
    print("Not copied because you deleted them: %d" % removed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
