"""Plays Standard MIDI Files on the piano with exact timing, in its own thread."""
import bisect
import os
import random
import threading
import time

import mido  # Debian/Raspberry Pi OS package: python3-mido

import log

EXTENSIONS = (".mid", ".midi", ".kar", ".smf")
SENT_TYPES = ("note_on", "note_off", "control_change", "program_change", "pitchwheel",
              "aftertouch", "polytouch", "sysex")
MAX_GAP = 30.0       # a longer silence inside a song is a damaged file, not music
MAX_LEAD_IN = 1.0    # silence before the first note (some files wait 10 s for a CD track)


def _tolerate_bad_key_signatures():
    """Some Disklavier files have a garbled key-signature marker. It only labels the
    sheet music, so read it as C major instead of refusing the whole song."""
    try:
        from mido.midifiles import meta
        spec = meta.MetaSpec_key_signature
        original = spec.decode

        def decode(self, message, data):
            try:
                original(self, message, data)
            except Exception:
                message.key = "C"
        spec.decode = decode
    except (ImportError, AttributeError):
        pass


_tolerate_bad_key_signatures()


def load_events(path):
    """Read a MIDI file into a list of (seconds, bytes), tempo changes already applied.

    Also repairs two kinds of damage found in real collections: a corrupted time stamp
    that pushes the rest of the song months into the future (gaps over MAX_GAP become
    2 seconds), and long silence before the first note (shortened to MAX_LEAD_IN)."""
    mid = mido.MidiFile(path, clip=True)
    events, t, last, shift = [], 0.0, None, 0.0
    first_note = None
    for msg in mid:  # merges all tracks, msg.time = seconds since the previous message
        t += msg.time
        if msg.is_meta or msg.type not in SENT_TYPES:
            continue
        if last is not None and t - shift - last > MAX_GAP:
            log.write("'%s': skipped a damaged %d-second gap." % (os.path.basename(path), t - shift - last))
            shift = t - last - 2.0
        at = t - shift
        if first_note is None and msg.type == "note_on" and msg.velocity > 0:
            first_note = at
        events.append((at, bytes(msg.bytes())))
        last = at
    if first_note and first_note > MAX_LEAD_IN:
        # Keep pedal and setup messages at the start, move everything up.
        cut = first_note - MAX_LEAD_IN
        events = [(max(0.0, at - cut), data) for at, data in events]
    duration = (events[-1][0] + 0.5) if events else 0.0
    return events, duration


class Player:
    def __init__(self, settings, output, songs_dir):
        self.settings = settings
        self.output = output
        self.songs_dir = os.path.realpath(songs_dir)
        os.makedirs(self.songs_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.events, self.times = [], []
        self.duration = 0.0
        self.current = None
        self.state = "stopped"      # stopped | playing | paused
        self.idx = 0                # next event to send
        self.base_pos = 0.0         # song position when the clock last started
        self.base_clock = 0.0       # time.monotonic() then
        self.history = []
        self.queue = None           # songs "next" moves through (a genre, playlist...); None = all
        self.queue_name = ""
        self.manual = []            # songs the user queued ("Play next", "Add to queue"): they play first
        self.ctx_current = None     # where Next continues in the queue above (manual songs don't move it)
        self.shuffle_order = None   # the queue's songs in shuffled order, so the upcoming ones can be shown
        self.shuffle_key = None
        self.queue_version = 0      # goes up whenever what's coming next changes
        self.undo = []              # the queue before each of the last edits, for Undo
        self.is_disliked = lambda name: False  # the server swaps in the library's "don't like" marks
        self.list_all = self.list_songs  # the server swaps in the library's order (by title)
        self.on_play = None         # called with each song that starts
        self.generation = 0         # bumps whenever a new song starts or playback stops
        threading.Thread(target=self._run, name="player", daemon=True).start()

    # ---- library -------------------------------------------------------------
    def list_songs(self):
        out = []
        for root, _, files in os.walk(self.songs_dir):
            for f in files:
                if f.lower().endswith(EXTENSIONS):
                    rel = os.path.relpath(os.path.join(root, f), self.songs_dir)
                    out.append(rel.replace(os.sep, "/"))
        return sorted(out, key=str.lower)

    def resolve(self, name):
        """Full path of a song, refusing anything outside the songs folder."""
        full = os.path.realpath(os.path.join(self.songs_dir, name))
        if not full.startswith(self.songs_dir + os.sep) or not os.path.isfile(full):
            return None
        return full

    # ---- position ------------------------------------------------------------
    def _speed(self):
        return max(25, min(200, int(self.settings.get("speed", 100)))) / 100.0

    def position(self):
        with self.lock:
            if self.state == "playing":
                return min(self.duration, self.base_pos + (time.monotonic() - self.base_clock) * self._speed())
            return self.base_pos

    def status(self):
        with self.lock:
            return {"state": self.state, "song": self.current,
                    "position": round(self.position(), 2), "duration": round(self.duration, 2),
                    "queueName": self.queue_name if self.queue else "", "upNext": self.up_next(),
                    "queueCount": len(self.manual), "queueVersion": self.queue_version}

    def _songs(self):
        """The songs Next moves through: the queue, minus deleted songs, or all songs."""
        if self.queue:
            alive = [q for q in self.queue if self.resolve(q)]
            if alive:
                return alive
        return self.list_all()

    def _order(self):
        """The queue's songs in the order Next plays them (shuffled when shuffle is on)."""
        songs = self._songs()
        if self.settings.get("shuffle"):
            key = (id(self.queue), len(songs))
            if self.shuffle_order is None or self.shuffle_key != key:
                self._reshuffle(songs, key)
            return self.shuffle_order
        self.shuffle_order = None
        return songs

    def _split(self):
        """The queue's songs before (and including) and after the place Next continues from,
        leaving out songs marked "don't like"."""
        order = self._order()
        i = order.index(self.ctx_current) if self.ctx_current in order else -1
        ok = lambda part: [x for x in part if not self.is_disliked(x)]
        return ok(order[:i + 1]), ok(order[i + 1:])

    def _reshuffle(self, songs, key, avoid_first=None):
        order = list(songs)
        random.shuffle(order)
        if self.ctx_current in order and avoid_first is None:  # the song playing now counts as played
            order.remove(self.ctx_current)
            order.insert(0, self.ctx_current)
        elif avoid_first and len(order) > 1 and order[0] == avoid_first:
            order.append(order.pop(0))
        self.shuffle_order, self.shuffle_key = order, key
        self.queue_version += 1

    def upcoming(self, limit=100):
        """What plays after this song: the songs the user queued, then the rest of the queue."""
        with self.lock:
            before, after = self._split()
            more_after = len(after)
            if self.settings.get("repeat") == "all" and not self.settings.get("shuffle"):
                after += before
            return {"manual": list(self.manual), "context": after[:limit],
                    "contextLeft": max(0, len(after) - limit), "contextName": self.queue_name if self.queue else "All songs",
                    "endsAfter": more_after if self.settings.get("repeat") == "off" else None}

    def up_next(self):
        """The song Next will play, when that's known."""
        if not self.current:
            return None
        if self.manual:
            return self.manual[0]
        if self.settings.get("repeat") == "one":
            return self.current
        c = self.upcoming(1)["context"]
        return c[0] if c else None

    # ---- the queue the user builds -------------------------------------------
    def _ctx_list(self):
        """The list the rest of the queue is read from, ready to be changed in place."""
        if self.settings.get("shuffle"):
            self._order()
            return self.shuffle_order
        if self.queue is None:
            self.queue = list(self._songs())  # "all songs": made into a list of its own
        return self.queue

    def _snapshot(self):
        return (list(self.manual), None if self.queue is None else list(self.queue),
                None if self.shuffle_order is None else list(self.shuffle_order), self.shuffle_key)

    def _take(self, manual_idx, ctx_names):
        """Take songs out of the queue: by place in the user's queue, by name in the rest.
        Returns them in the order they were in (the user's queue first)."""
        idx = sorted({i for i in manual_idx if isinstance(i, int) and 0 <= i < len(self.manual)})
        taken = [self.manual[i] for i in idx]
        self.manual = [n for i, n in enumerate(self.manual) if i not in idx]
        lst = self._ctx_list()
        for n in ctx_names:
            if isinstance(n, str) and n in lst and n != self.ctx_current:
                lst.remove(n)
                taken.append(n)
        return taken

    def _put_context(self, names, at):
        """Put songs into the rest of the queue, before the song now shown at place `at`
        (past the end: after the last one)."""
        lst = self._ctx_list()
        for n in names:
            if n in lst and n != self.ctx_current:
                lst.remove(n)
        shown = self.upcoming(100000)["context"]
        anchor = shown[at] if 0 <= at < len(shown) else None
        pos = lst.index(anchor) if anchor in lst else len(lst)
        lst[pos:pos] = names

    def queue_edit(self, b):
        """Play next / add to queue / remove / move / clear / jump to a queued song, and undo."""
        action = b.get("action")
        with self.lock:
            if action == "undo":
                if not self.undo:
                    return "Nothing to undo."
                self.manual, self.queue, self.shuffle_order, self.shuffle_key = self.undo.pop()
                if self.shuffle_order is not None:  # the restored list is a new object: keep its order
                    self.shuffle_key = (id(self.queue), len(self._songs()))
                self.queue_version += 1
                return None
            if action in ("take", "place", "clear", "remove", "move"):
                self.undo = (self.undo + [self._snapshot()])[-20:]
            if action == "take":
                # Songs picked in the queue (swipe, menu, or several selected): removed, played
                # next, or moved to the end.
                songs = self._take(b.get("manual") or [], b.get("context") or [])
                if b.get("to") == "next":
                    self.manual = songs + self.manual
                elif b.get("to") == "end":
                    self._put_context(songs, 10 ** 9)
            elif action == "place":
                # Dragged to a new place: `at` counts in the list it lands in, without the song itself.
                src = b.get("from")
                songs = self._take([int(b.get("index", -1))] if src == "manual" else [], [b.get("name")] if src == "context" else [])
                if not songs:
                    return "That song isn't in the queue any more."
                at = int(b.get("at", 0))
                if b.get("to") == "manual":
                    at = max(0, min(at, len(self.manual)))
                    self.manual[at:at] = songs
                else:
                    self._put_context(songs, at)
            elif action in ("next", "add"):
                names = [n for n in (b.get("names") or []) if isinstance(n, str) and self.resolve(n)]
                if not names:
                    return "Song not found."
                self.manual = names + self.manual if action == "next" else self.manual + names
                self.manual = self.manual[:500]
            elif action == "remove":
                i = int(b.get("index", -1))
                if 0 <= i < len(self.manual):
                    self.manual.pop(i)
            elif action == "move":
                i, to = int(b.get("index", -1)), int(b.get("to", -1))
                if 0 <= i < len(self.manual) and 0 <= to < len(self.manual):
                    self.manual.insert(to, self.manual.pop(i))
            elif action == "clear":
                self.manual = []
                if b.get("all"):  # the rest of the queue too: nothing after the song playing
                    lst = self._ctx_list()
                    lst[:] = [self.ctx_current] if self.ctx_current in lst else []
            elif action == "jump":
                # Tap a song in the queue: play it now. In the user's queue, the songs before it are
                # skipped; in the rest of the queue, the user's own queue stays as it is.
                i, where = int(b.get("index", -1)), b.get("from")
                if where == "manual" and 0 <= i < len(self.manual):
                    target = self.manual[i]
                    self.manual = self.manual[i + 1:]
                    self.queue_version += 1
                    return self.play(target, source="manual")
                if where == "context":
                    ctx = self.upcoming(100000)["context"]
                    if 0 <= i < len(ctx):
                        self.queue_version += 1
                        return self.play(ctx[i], source="context")
                return "That song isn't in the queue any more."
            else:
                return "Unknown queue action."
            self.queue_version += 1
        return None

    # ---- controls ------------------------------------------------------------
    def play(self, name, queue=None, queue_name=None, source=None):
        """Start a song. With queue, Next and Previous move through those songs
        (a genre, a playlist, search results); without it, the queue stays as it was.
        source "manual": a song from the user's own queue, which doesn't move the place in the queue."""
        if queue is not None:
            with self.lock:
                self.queue = [q for q in queue if isinstance(q, str)] or None
                self.queue_name = str(queue_name or "")[:80]
                self.history = []
                self.undo = []
                self.shuffle_order = None
        path = self.resolve(name)
        if not path:
            return "Song not found."
        try:
            events, duration = load_events(path)
        except Exception as e:
            log.write("Can't read '%s': %s" % (name, e))
            return "That file couldn't be read as MIDI: %s" % e
        self.stop()
        self.output.prepare_song(events)
        self.output.reset_instruments()
        with self.lock:
            self.events, self.times = events, [e[0] for e in events]
            self.duration, self.current = duration, name
            self.idx, self.base_pos, self.base_clock = 0, 0.0, time.monotonic()
            self.state = "playing"
            self.generation += 1
            if not self.history or self.history[-1] != name:
                self.history = (self.history + [name])[-200:]
            if source != "manual" and (queue is not None or source == "context" or name in self._songs()):
                self.ctx_current = name
            self.queue_version += 1
        log.write("Playing '%s'." % name)
        self.wake.set()
        if self.on_play:
            try:
                self.on_play(name)
            except Exception as e:
                log.write("Couldn't note '%s' as played: %s" % (name, e))
        return None

    def pause(self):
        with self.lock:
            if self.state != "playing":
                return
            self.base_pos = self.position()
            self.state = "paused"
        self.output.all_notes_off()
        self.wake.set()

    def resume(self):
        with self.lock:
            if self.state != "paused":
                return
            self._restore_pedals(self.base_pos)
            self.base_clock = time.monotonic()
            self.state = "playing"
        self.wake.set()

    def stop(self):
        with self.lock:
            was = self.state
            self.state, self.current = "stopped", None
            self.events, self.times, self.duration = [], [], 0.0
            self.idx, self.base_pos = 0, 0.0
            self.generation += 1
        if was != "stopped":
            self.output.all_notes_off()
        self.wake.set()

    def seek(self, seconds):
        with self.lock:
            if self.state == "stopped":
                return
            pos = max(0.0, min(self.duration, float(seconds)))
            self.output.all_notes_off()
            self.idx = bisect.bisect_left(self.times, pos)
            self.base_pos, self.base_clock = pos, time.monotonic()
            if self.state == "playing":
                self._restore_pedals(pos)
        self.wake.set()

    def set_speed(self, percent):
        """Change the tempo without jumping: pin the position at the old speed first."""
        with self.lock:
            if self.state == "playing":
                self.base_pos = self.position()
                self.base_clock = time.monotonic()
            self.settings["speed"] = max(25, min(200, int(percent)))
        self.wake.set()

    def _restore_pedals(self, pos):
        """After a seek or resume, put the pedals (and, for the other instruments, the
        sound, volume and bend) where the song has them at that point."""
        state = {}
        for t, data in self.events[: bisect.bisect_left(self.times, pos)]:
            kind = data[0] & 0xF0
            if kind == 0xB0 and data[1] not in (120, 121, 123):
                state[(data[0], data[1])] = data
            elif kind in (0xC0, 0xE0):
                state[(data[0], None)] = data
        # Controllers (bank select included) before instrument changes, as in the files.
        for data in sorted(state.values(), key=lambda d: (d[0] & 0xF0) != 0xB0):
            self.output.send_event(data)

    def next(self, wrap=True):
        with self.lock:
            while self.manual:
                target = self.manual.pop(0)
                self.queue_version += 1
                if self.resolve(target):  # skip songs deleted since they were queued
                    return self.play(target, source="manual") is None
            before, after = self._split()
            if after:
                target = after[0]
            elif not before or not wrap:
                return False
            elif self.settings.get("shuffle"):
                # Played them all: shuffle again, not starting with the song that just played.
                self._reshuffle(self._songs(), self.shuffle_key, avoid_first=self.current)
                self.ctx_current = None
                target = self._split()[1][0]
            else:
                target = before[0]
        return self.play(target, source="context") is None

    def previous(self):
        if self.current and self.position() > 3:
            self.seek(0)
            return
        target = None
        with self.lock:
            if len(self.history) >= 2:  # go back to the song played before this one
                self.history.pop()
                target = self.history.pop()
        if target is None:
            before, after = self._split()
            if len(before) >= 2:
                target = before[-2]
            elif before or after:
                target = (after or before)[-1]
            else:
                return
        self.play(target)

    # ---- the clock -----------------------------------------------------------
    def _run(self):
        while True:
            due = None
            with self.lock:
                playing = self.state == "playing"
                if playing and self.idx < len(self.events):
                    t, data = self.events[self.idx]
                    wait = (t - self.position()) / self._speed()
                    if wait <= 0.0005:
                        self.idx += 1
                        due, cut = data, self.output.cut
                elif playing:
                    gen, wait = self.generation, None
                else:
                    wait = None
            if due is not None:
                # Sent without holding the lock: a Bluetooth send can take a moment, and the
                # remote's status requests need the lock (holding it made the remote lag).
                self.output.send_event(due, cut)
                continue
            if playing and wait is None:
                self._song_finished(gen)
                continue
            self.wake.clear()
            self.wake.wait(timeout=min(wait, 0.25) if wait is not None else 1.0)

    def _song_finished(self, gen):
        time.sleep(0.6)  # let the last notes ring
        with self.lock:
            if gen != self.generation or self.state != "playing":
                return
            current = self.current
        self.output.all_notes_off()
        repeat = self.settings.get("repeat", "all")
        if repeat == "one" and current:
            self.play(current)
        elif not self.next(wrap=(repeat == "all")):
            self.stop()
