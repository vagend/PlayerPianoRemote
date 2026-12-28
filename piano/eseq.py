"""Convert Yamaha Disklavier floppy songs (E-SEQ, ".FIL" files) to Standard MIDI Files.

Worked out from the files in this collection (checked against MIDI files Yamaha made
from the same disks):

  header   "COM-ESEQ" at byte 7; total length in ticks at 0x37 (3 bytes, low first,
           0 on some disks); the offset of the song data at 0x44; the title at 0x57
           (32 characters, two lines of 16, padded with zero bytes).
  data     F1 00               start of song
           F3 n                wait n ticks
           F4 lo hi            wait lo + hi*128 ticks
           F0 ... F7           system exclusive (sound module setup)
           F2                  end of song
           anything else       ordinary MIDI messages (running status allowed)
  timing   fixed: 384 ticks per beat at 117 beats per minute (about 1.335 ms per tick).

    python3 eseq.py SONG.FIL [OUT.mid]
"""
import os
import re
import sys

TICKS_PER_BEAT = 384
TEMPO = 512820  # microseconds per beat
DATA_LENGTH = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}


class NotESeq(ValueError):
    pass


def is_eseq(data):
    return len(data) > 0x80 and data[7:15] == b"COM-ESEQ"


def title_of(data):
    raw = data[0x57:0x77].split(b"\0")[0].decode("latin-1")
    # Two 16-character lines. A word that runs onto the second line continues it
    # ("Sen" + "timental"); a capital after a lowercase letter starts a new word
    # ("My" + "Two Front Teeth").
    if len(raw) > 16 and raw[15] != " " and raw[16] != " " and raw[15].islower() and raw[16].isupper():
        raw = raw[:16] + " " + raw[16:]
    return re.sub(r"\s+", " ", raw).strip()


def _vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def events(data):
    """Yield (absolute tick, MIDI message bytes)."""
    if not is_eseq(data):
        raise NotESeq("not a Yamaha E-SEQ file")
    i = data[0x44]
    if data[i] != 0xF1:
        raise NotESeq("song data not found")
    i += 2
    tick, status = 0, None
    while i < len(data):
        b = data[i]
        if b == 0xF3:
            tick += data[i + 1]
            i += 2
        elif b == 0xF4:
            tick += data[i + 1] + (data[i + 2] << 7)
            i += 3
        elif b == 0xF2:
            return
        elif b == 0xF0:
            j = data.index(0xF7, i)
            yield tick, data[i:j + 1]
            i = j + 1
        elif b > 0xF0:
            raise NotESeq("unknown code %02X at byte %d" % (b, i))
        else:
            if b & 0x80:
                status = b
                i += 1
            elif status is None:
                raise NotESeq("data before the first message at byte %d" % i)
            n = DATA_LENGTH[status & 0xF0]
            yield tick, bytes([status]) + data[i:i + n]
            i += n
    raise NotESeq("the song has no end marker (file cut short?)")


def to_midi(data):
    """Return (title, Standard MIDI File bytes, type 0)."""
    title = title_of(data)
    track = bytearray()
    name = title.encode("latin-1", "replace")
    track += b"\0\xFF\x03" + _vlq(len(name)) + name
    track += b"\0\xFF\x51\x03" + TEMPO.to_bytes(3, "big")
    last = 0
    for tick, msg in events(data):
        track += _vlq(tick - last)
        last = tick
        if msg[0] == 0xF0:
            track += b"\xF0" + _vlq(len(msg) - 1) + msg[1:]
        else:
            track += msg
    track += b"\0\xFF\x2F\0"
    header = b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big") + (1).to_bytes(2, "big") \
        + TICKS_PER_BEAT.to_bytes(2, "big")
    return title, header + b"MTrk" + len(track).to_bytes(4, "big") + bytes(track)


def safe_name(title, fallback):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", title).strip(" .")
    return (name or fallback)[:80] + ".mid"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    src = sys.argv[1]
    with open(src, "rb") as f:
        title, midi = to_midi(f.read())
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(src), safe_name(title, os.path.splitext(os.path.basename(src))[0]))
    with open(out, "wb") as f:
        f.write(midi)
    print("%s -> %s" % (title, out))
