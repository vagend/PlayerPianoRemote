"""Sending MIDI to the piano.

Uses the ALSA MIDI system through python-rtmidi. A Bluetooth MIDI adapter (WIDI)
connected with bluetoothctl shows up there as a MIDI port, and so does a USB-MIDI
cable, so both work the same way.
"""
import bisect
import os
import queue
import re
import threading
import time

import log

try:
    import rtmidi  # Debian/Raspberry Pi OS package: python3-rtmidi
except ImportError:  # lets the rest of the program run (and be tested) without it
    rtmidi = None

LOWEST_KEY, HIGHEST_KEY = 21, 108  # A0 .. C8, the 88 keys


def _delete(midi):
    """Close a python-rtmidi object's MIDI client right away (dropping it is not enough)."""
    if midi is not None:
        try:
            midi.delete()
        except Exception:
            pass
    return None


def clean_port_name(name):
    """'WIDI Master:WIDI Master Bluetooth 128:0' -> 'WIDI Master:WIDI Master Bluetooth'.
    The numbers at the end change every time the device reconnects."""
    return re.sub(r"\s+\d+:\d+$", "", name).strip()


class PianoOutput:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.port = None
        self.port_name = None
        self.sounding = set()  # (channel, note) pairs we turned on and haven't turned off
        self.cut = 0           # counts "all notes off": a note picked before one is not sent after it
        self.channel_volume = [100] * 16  # each part's own volume (CC 7) as the song set it
        self.part_peak = 100              # the loudest speaker part's volume in the song playing
        self.silent_parts = set()         # parts of the song playing that never play a note
        self.extra_piano, self.extra_pedals = set(), False  # part 2 piano hands moved onto the keys
        self.quiet_now = lambda: False    # set by the server: is quiet mode on right now?
        self.soft_down = False            # is the soft (left) pedal held down by us?
        self._probe = None                # the one MIDI client used to list ports
        self.probe_lock = threading.Lock()
        # Everything for the piano goes through this queue, sent in order by its own thread:
        # Bluetooth is slow, and a tap on the remote must never wait for it.
        self.outbox = queue.Queue()
        threading.Thread(target=self._sender, daemon=True).start()
        # Safety net for releases lost on the way to the piano (a speaker note that rings on):
        self.retry = []                   # (when, channel, note): send this release once more
        self.part_busy = [0.0] * 16       # when each part last started or released a note
        self.part_swept = [True] * 16     # "all notes off" already sent since that part went quiet
        threading.Thread(target=self._safety_net, daemon=True).start()

    # ---- ports -------------------------------------------------------------
    def list_ports(self):
        if rtmidi is None:
            return []
        try:
            # One MIDI client kept for listing. Creating a new one each time and only dropping it
            # does not close it (python-rtmidi needs .delete()), and ALSA allows only a few dozen
            # clients: after a few minutes nothing, not even the Bluetooth MIDI adapter, could connect.
            with self.probe_lock:
                if self._probe is None:
                    self._probe = rtmidi.MidiOut()
                names = [clean_port_name(p) for p in self._probe.get_ports()]
        except Exception as e:  # ALSA not ready yet, etc.
            with self.probe_lock:
                self._probe = _delete(self._probe)
            self.port_failures = getattr(self, "port_failures", 0) + 1
            if self.port_failures == 1 or self.port_failures % 15 == 0:
                log.write("Can't list MIDI ports: %s" % e)
            if self.port_failures >= 15:
                # If MIDI stays unavailable, exit after about a minute; the system service
                # starts the program again with a clean slate.
                log.write("MIDI still unavailable after a minute: restarting the program.")
                os._exit(3)
            return []
        self.port_failures = 0
        return [n for n in names if "Midi Through" not in n]

    @property
    def connected(self):
        with self.lock:
            return self.port is not None

    def pick_port(self, ports):
        wanted = self.settings.get("device") or ""
        if wanted:
            return wanted if wanted in ports else None
        return ports[0] if ports else None  # automatic: first real MIDI port

    def maintain(self):
        """Called every few seconds: open the chosen port, notice when it disappears."""
        ports = self.list_ports()
        with self.lock:
            if self.port is not None and self.port_name not in ports:
                log.write("MIDI port '%s' went away (piano or adapter off?)." % self.port_name)
                self._close()
            if self.port is None:
                target = self.pick_port(ports)
                if target:
                    self._open(target)

    def _open(self, name):
        out = None
        try:
            out = rtmidi.MidiOut()
            for i, p in enumerate(out.get_ports()):
                if clean_port_name(p) == name:
                    out.open_port(i, "Piano Remote")
                    self.port, self.port_name = out, name
                    self.sounding.clear()
                    log.write("Connected to MIDI port '%s'." % name)
                    return
        except Exception as e:
            log.write("Opening '%s' failed: %s" % (name, e))
        _delete(out)  # not used: close its MIDI client now

    def _close(self):
        try:
            if self.port is not None:
                self.port.close_port()
        except Exception:
            pass
        _delete(self.port)
        self.port, self.port_name = None, None
        self.sounding.clear()

    def reconnect(self):
        with self.lock:
            self._close()
        self.maintain()

    # ---- sending -----------------------------------------------------------
    def send_raw(self, data):
        """Queue one MIDI message for the piano. False if no piano is connected."""
        with self.lock:
            if self.port is None:
                return False
            self.outbox.put(list(data))
            return True

    def pause(self, seconds):
        """A gap between queued messages (Bluetooth can lose messages sent in a burst)."""
        self.outbox.put(float(seconds))

    GAP = 0.004       # at least this long between messages over Bluetooth, which drops messages sent in a burst
    CABLE_GAP = 0.001  # over a MIDI cable: one message takes about 1 ms to send at MIDI's speed

    def _sender(self):
        last = 0.0
        while True:
            item = self.outbox.get()
            if isinstance(item, float):
                time.sleep(item)
                continue
            with self.lock:
                port, name = self.port, self.port_name or ""
            if port is None:
                continue
            gap = self.GAP if "bluetooth" in name.lower() else self.CABLE_GAP
            wait = last + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            last = time.monotonic()
            try:
                port.send_message(item)
            except Exception as e:
                log.write("Send failed, dropping connection: %s" % e)
                with self.lock:
                    if self.port is port:
                        self._close()

    def soft_wanted(self):
        """Hold the soft (left) pedal down: the Soft pedal switch, or quiet mode."""
        return bool(self.settings.get("softPedal")) or self.quiet_now()

    def send_event(self, data, cut=None):
        """Send one MIDI message from a song, after applying the user's options. With cut (the
        count when the player picked the message), nothing is sent if notes were silenced since."""
        with self.lock:
            if cut is None or cut == self.cut:
                self._send_event(data)

    def _send_event(self, data):
        out = self.translate(data)
        if not out:
            return
        piano_ch = int(self.settings.get("pianoChannel", 1)) - 1
        kind, ch = out[0] & 0xF0, out[0] & 15
        if kind in (0x80, 0x90) and ch != piano_ch:
            with self.lock:
                self.part_busy[ch] = time.monotonic()
                self.part_swept[ch] = False
            if kind == 0x80:
                # A speaker note's release: sent now, and once more a moment later (not right
                # behind it: messages lost over Bluetooth tend to go missing together).
                with self.lock:
                    self.retry.append((time.monotonic() + 0.4, ch, out[1]))
                self.send_raw(out)
                return
        if out[0] & 0xF0 == 0x80 or (out[0] & 0xF0 == 0xB0 and out[1] in (64, 66) and out[2] == 0):
            # A release (note off, or sustain pedal up): sent twice. Bluetooth sometimes drops a
            # message, and a dropped release is a note that rings on and on. A second release of
            # a note that already stopped does nothing.
            self.send_raw(out)
            self.send_raw(out)
            return
        if out[0] == 0x90 | piano_ch and out[2] > 0 and self.soft_wanted() != self.soft_down:
            # Press or lift the soft pedal before the next key, so the switch works mid-song too.
            self.soft_down = self.soft_wanted()
            self.send_raw([0xB0 | piano_ch, 67, 127 if self.soft_down else 0])
        self.send_raw(out)

    def translate(self, data):
        s = self.settings
        status = data[0]
        if status == 0xF0:
            # The song's sound setup (XG instruments, reverb, chorus) for the speakers. Left out:
            # setup aimed at the piano's own part (XG "multi part" messages for that part can set
            # how hard the keys strike), and all of it when everything plays on the keys.
            if s.get("allPartsOnPiano") or not s.get("songSounds", True):
                return None
            piano_ch = int(s.get("pianoChannel", 1)) - 1
            if len(data) > 4 and data[1:3] == [0x7E, 0x7F] and data[3] == 0x09:
                return list(data)  # General MIDI on/off: resets the speaker sounds
            if len(data) > 5 and data[1] == 0x43 and (data[2] & 0xF0) == 0x10 and data[3] == 0x4C:
                if data[4] == 0x08 and data[5] == piano_ch:
                    return None  # XG setup for the piano's own part: can change how hard keys strike
                return list(data)  # XG: instruments, reverb, chorus for the speakers
            # Anything else (Disklavier commands, other makers' messages) could reach the keys.
            return None
        kind, ch = status & 0xF0, status & 0x0F
        if s.get("skipDrums") and ch == 9:  # channel 10 = drums in General MIDI files
            return None
        merge = s.get("allPartsOnPiano")
        moved = ch in self.extra_piano and not merge  # a piano hand on part 2: onto the keys
        out_ch = (int(s.get("pianoChannel", 1)) - 1) if (merge or moved) else ch
        if moved and status & 0xF0 not in (0x80, 0x90):
            if status & 0xF0 == 0xB0 and self.extra_pedals and len(data) == 3 and data[1] in (64, 66, 67):
                ch = out_ch  # part 1 has no piano: take part 2's pedal
            else:
                return None  # part 1 carries the pedal; nothing else of part 2 may reach the keys

        piano_part = merge or moved or ch == int(s.get("pianoChannel", 1)) - 1
        if kind in (0x80, 0x90):
            note = data[1] + int(s.get("transpose", 0))
            if note < LOWEST_KEY or note > HIGHEST_KEY:
                return None  # no such key on the piano
            vel = data[2]
            if kind == 0x90 and vel > 0:
                # The piano's part: Piano volume and quiet mode (how hard the keys strike).
                # The other parts play through the speakers: only the Speakers slider changes them
                # (a part's volume message alone isn't enough: many songs never send one).
                if piano_part:
                    vel = self.key_strength(vel)
                else:
                    sp = int(s.get("speakers", 100))
                    if sp <= 0:
                        return None
                    if sp < 100:  # softer: strike softer too. Louder: part volumes only (see speaker_factor)
                        vel = max(1, round(vel * sp / 100.0))
                with self.lock:
                    self.sounding.add((out_ch, note))
                return [0x90 | out_ch, note, vel]
            with self.lock:
                self.sounding.discard((out_ch, note))
            return [0x80 | out_ch, note, 64]
        if kind == 0xB0 and ch in self.silent_parts and data[1] in (64, 66, 67):
            # Pedal moves on a part that plays no notes (except part 3, the Disklavier's half-pedal
            # part): nothing would hear them.
            return None
        if kind == 0xB0:
            # When everything is merged onto the piano, only the pedals get through:
            # sustain 64, sostenuto 66, soft 67.
            # The piano's own channel (and everything, when merged onto the keys) gets only these:
            # its other controllers (volume, expression, Disklavier settings) can override how
            # hard the keys strike.
            if piano_part and data[1] not in (64, 66, 67):
                return None
            if piano_part and data[1] == 67:
                if self.soft_wanted():
                    return None  # we hold the soft pedal down: the song may not lift it
                self.soft_down = data[2] >= 64
            if data[1] == 7 and not piano_part:  # the part's volume: scale by the Speakers slider
                self.channel_volume[ch] = data[2]
                return [0xB0 | out_ch, 7, self.speaker_level(data[2])]
            return [0xB0 | out_ch, data[1], data[2]]
        if kind == 0xC0:
            return None if piano_part else [0xC0 | out_ch, data[1]]
        if kind in (0xE0, 0xA0):
            return None if piano_part else [kind | out_ch, data[1], data[2]]
        if kind == 0xD0:
            return None if piano_part else [0xD0 | out_ch, data[1]]
        return None

    def _safety_net(self):
        """Re-send speaker releases a moment later, and silence a speaker part once it has
        nothing left to play. Both do nothing to a note that really should be sounding."""
        while True:
            time.sleep(0.1)
            now = time.monotonic()
            send = []
            with self.lock:
                if self.port is None:
                    self.retry = []
                    continue
                due = [r for r in self.retry if r[0] <= now]
                self.retry = [r for r in self.retry if r[0] > now]
                for _, ch, note in due:
                    if (ch, note) not in self.sounding:  # not struck again since
                        send.append([0x80 | ch, note, 64])
                quiet_parts = {ch for ch in range(16)} - {c for c, _ in self.sounding}
                piano_ch = int(self.settings.get("pianoChannel", 1)) - 1
                for ch in quiet_parts - {piano_ch}:
                    if not self.part_swept[ch] and now - self.part_busy[ch] > 1.5:
                        self.part_swept[ch] = True
                        send.append([0xB0 | ch, 123, 0])  # all notes off, on that part only
            for m in send:
                self.send_raw(m)

    def all_notes_off(self, every_key=False):
        """Lift every key and pedal we may have left down, and silence the speakers.
        Sent slowly and twice: a burst over Bluetooth can lose messages, and one lost message is
        a note that never stops."""
        with self.lock:
            self.cut += 1
            sounding, self.sounding = list(self.sounding), set()
        self.soft_down = False  # lifted below with the other pedals
        for ch, note in sounding:
            self.send_raw([0x80 | ch, note, 64])
            self.pause(0.003)
        for attempt in range(2):
            for ch in range(16):
                # pedals up, "all sound off" (stops the speakers at once), "all notes off"
                for cc in (64, 66, 67, 120, 123):
                    self.send_raw([0xB0 | ch, cc, 0])
                self.pause(0.01)
            self.pause(0.15)
        if every_key:
            # Some older player systems ignore "all notes off", so release each key too.
            ch = int(self.settings.get("pianoChannel", 1)) - 1
            for note in range(LOWEST_KEY, HIGHEST_KEY + 1):
                self.send_raw([0x80 | ch, note, 64])
                self.pause(0.002)

    def key_strength(self, vel):
        """How hard to strike a key: the Piano volume, then quiet mode, never below the
        softest strike that still sounds (set in "Soft playing setup")."""
        s = self.settings
        v = vel * int(s.get("volume", 100)) / 100.0
        floor = int(s.get("softFloor", 10))
        if self.quiet_now():
            cap = max(floor + 5, int(s.get("quietMax", 70)))
            # Squeeze every note into floor..cap, keeping soft and loud apart.
            v = floor + (min(127.0, v) - 1) * (cap - floor) / 126.0
        elif int(s.get("volume", 100)) < 100:
            v = max(floor, v)
        return max(1, min(127, round(v)))

    def speaker_factor(self):
        """How much to scale every speaker part's volume. Above 100 %, all parts go up by the
        same amount, only until the loudest one is at full volume: going further would push the
        quiet parts (often the bass) up to the loud ones and flatten the song's mix."""
        sp = int(self.settings.get("speakers", 100)) / 100.0
        return sp if sp <= 1 else min(sp, 127.0 / max(1, self.part_peak))

    def prepare_song(self, events):
        """Before a song: find its loudest speaker part, for speaker_factor()."""
        piano = int(self.settings.get("pianoChannel", 1)) - 1
        vols, playing = {}, set()
        for _, d in events:
            if len(d) == 3 and d[0] & 0x0F != piano:
                if d[0] & 0xF0 == 0xB0 and d[1] == 7:
                    vols[d[0] & 0x0F] = max(vols.get(d[0] & 0x0F, 0), d[2])
                elif d[0] & 0xF0 == 0x90 and d[2] > 0:
                    playing.add(d[0] & 0x0F)
        peaks = [vols.get(ch, 100) for ch in playing]  # a part that never sets a volume plays at 100
        self.part_peak = max(peaks) if peaks else 100
        # Part 3 is left alone even without notes: Disklavier songs carry the piano's half-pedal
        # (in-between sustain levels) there, and the piano reads it from part 3.
        self.silent_parts = set(range(16)) - playing - {piano, 2}
        # Some Disklavier songs put a piano hand on part 2 (left hand, a second piano, or the only
        # piano). The DKC100XG plays only part 1 on the keys, so such a part 2 is moved onto
        # part 1. Not when part 2 is a note-for-note copy of part 1: that's a layer for the speakers.
        self.extra_piano, self.extra_pedals = set(), False
        if piano == 0:
            prog, notes = {}, {0: [], 1: []}
            for t, d in events:
                k, c = d[0] & 0xF0, d[0] & 0x0F
                if k == 0xC0 and c == 1 and len(d) > 1:
                    prog.setdefault(1, d[1])
                elif k == 0x90 and len(d) == 3 and d[2] > 0 and c in (0, 1):
                    notes[c].append((t, d[1]))
            # A copy: nearly every part-2 note has the same key in part 1 within 30 ms.
            first = {}
            for t, n in notes[0]:
                first.setdefault(n, []).append(t)
            for ts in first.values():
                ts.sort()
            def matched(t, n):
                ts = first.get(n, [])
                i = bisect.bisect_left(ts, t - 0.03)
                return i < len(ts) and ts[i] <= t + 0.03
            same = sum(1 for t, n in notes[1] if matched(t, n))
            copy = notes[1] and same >= 0.9 * len(notes[1])
            if notes[1] and prog.get(1, 0) < 8 and not copy:
                self.extra_piano = {1}
                self.extra_pedals = not notes[0]  # part 1 silent: part 2's pedal is the piano's

    def speaker_level(self, value):
        return max(0, min(127, round(value * self.speaker_factor())))

    def apply_speakers(self):
        """The Speakers slider moved: resend every other part's volume, scaled."""
        if self.settings.get("allPartsOnPiano"):
            return
        piano = int(self.settings.get("pianoChannel", 1)) - 1
        for ch in range(16):
            if ch != piano:
                self.send_raw([0xB0 | ch, 7, self.speaker_level(self.channel_volume[ch])])

    def reset_instruments(self):
        """Before each song: reset the other parts' controllers and put their volume back to the
        standard level. Instruments are left alone: the song sets its own, and a part switched to
        the grand piano sound can end up played on the keys (the DKC100XG did this with bass and
        drum parts). The piano's own channel is left alone."""
        if self.settings.get("allPartsOnPiano"):
            return
        self.channel_volume = [100] * 16  # General MIDI's standard part volume
        piano = int(self.settings.get("pianoChannel", 1)) - 1
        for ch in range(16):
            if ch == piano:
                continue
            for msg in ([0xB0 | ch, 121, 0], [0xB0 | ch, 7, self.speaker_level(100)]):
                if not self.send_raw(msg):
                    return
