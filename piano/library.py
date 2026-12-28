"""The song library: titles, composers, genres and lengths, plus the household's
favorites, recently played songs and playlists.

Song details come from inside each MIDI file (most Disklavier and Pianocorder files
store the full title, composer and pianist). Reading every file on a Pi Zero W would
take over an hour, so song-info.json (next to this file) already holds the details of
the songs that came with the collection, looked up by each file's fingerprint. Songs
added later are read in the background, a few seconds each.

Genres come from folder names, set in genres.json next to this file. Edit it to move
a folder to another genre or to add a new folder.
"""
import hashlib
import json
import os
import re
import threading
import time

import log

HERE = os.path.dirname(os.path.abspath(__file__))
GENRES_FILE = os.path.join(HERE, "genres.json")
SHIPPED_INFO = os.path.join(HERE, "song-info.json")
DUPLICATES_INFO = os.path.join(HERE, "song-duplicates.json")  # same-titled songs compared note by note
RECENT_MAX = 50
GENERIC_TITLES = re.compile(r"^(|piano|grand piano|untitled|sequence|smf|tempo track|conductor|"
                            r"track ?\d*|seq-?\d*|system setup|setup|xg|gm|.*\.mid)$", re.I)


def fingerprint(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()[:20]


def clean_file_title(name):
    """'13_Moonlight_In_.MID' -> 'Moonlight In'. Used when the file has no title inside."""
    raw = os.path.splitext(os.path.basename(name))[0]
    t = re.sub(r"^(?:\d{1,3}(?=[A-Za-z])|\d{1,3}[_-]+|0\d[\s.-]+)", "", raw) or raw
    t = re.sub(r"\s+", " ", t.replace("_", " ")).strip(" -")
    return t or raw


SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "with"}


def nice_title(t, file_name=""):
    """Tidy a title for the list: 'MAPLE LEAF RAG' -> 'Maple Leaf Rag',
    '08 fly me to the moon' -> 'Fly Me to the Moon', '20615 IWillLove' -> 'I Will Love'."""
    t = re.sub(r"[\x00-\x1f\x7f]", "", t)               # stray control characters from old files
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^\d{5,}\s+", "", t)                     # catalog numbers
    m = re.match(r"(\d{1,3})\s+(?=\D)", t)
    if m and os.path.basename(file_name).startswith(m.group(1)):
        t = t[m.end():]                                    # the track number, also in the file name
    if " " not in t and re.search(r"[a-z][A-Z]", t):     # CamelCase file names
        t = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", t)
    if (t.isupper() and " " in t) or t.islower():
        words = t.lower().split(" ")
        t = " ".join(w if (i and w in SMALL_WORDS) else w[:1].upper() + w[1:] for i, w in enumerate(words))
    return t


def sort_key(title):
    """A to Z, ignoring leading quotes and punctuation."""
    return re.sub(r"^[^0-9A-Za-z]+", "", title).lower()


def code_like(t):
    """A title that is really an old 8-letter file name: 'KIDCHA~1', '!RIGHT_N', 'melody'."""
    return " " not in t and (bool(re.search(r"[~_!]|\d", t)) or t.lower() in ("melody", "piano", "song"))


def read_details(path):
    """Title, composer, pianist, show and length, read from inside a MIDI file."""
    import mido
    from player import load_events
    info = {}
    mid = mido.MidiFile(path, clip=True)
    for i, track in enumerate(mid.tracks[:3]):
        for msg in track[:80]:
            if not msg.is_meta:
                continue
            text = (getattr(msg, "name", None) or getattr(msg, "text", None) or "").strip()
            text = text.replace("\x00", "").strip()
            if msg.type == "track_name" and "title" not in info and not GENERIC_TITLES.match(text) and len(text) < 80:
                info["title"] = text
            elif msg.type == "text":
                m = re.match(r"(?i)composers?:\s*(.+)", text)
                if m and "composer" not in info:
                    info["composer"] = m.group(1).strip()
                m = re.match(r"(?i)pianists?:\s*(.+)", text)
                if m and "pianist" not in info:
                    info["pianist"] = m.group(1).strip()
                m = re.match(r'(?i)from\s+"(.+)"', text)
                if m and "show" not in info:
                    info["show"] = m.group(1).strip()
    events, duration = load_events(path)
    info["duration"] = round(duration, 1)
    # Which MIDI channels have notes: the piano's channel alone, or band parts for the speakers too.
    info["channels"] = sorted({d[0] & 0x0F for _, d in events if d[0] & 0xF0 == 0x90 and len(d) > 2 and d[2] > 0})
    info["pace"] = song_pace(events)
    return info


def song_pace(events):
    """How busy a song sounds: notes started per second (a chord counts once), the median of
    10-second stretches so pauses and endings don't count. Drums are left out. The tempo stored
    in the files can't be used: many were converted at a fixed 175-180."""
    starts = sorted({round(t / 0.05) * 0.05 for t, d in events
                     if d[0] & 0xF0 == 0x90 and len(d) > 2 and d[2] > 0 and d[0] & 0x0F != 9})
    if len(starts) < 2:
        return 0
    counts = {}
    for t in starts:
        counts[int(t // 10)] = counts.get(int(t // 10), 0) + 1
    rates = sorted(c / 10.0 for c in counts.values() if c >= 3)
    return round(rates[len(rates) // 2], 2) if rates else 0


class Library:
    def __init__(self, songs_dir, data_dir, extensions):
        self.songs_dir = songs_dir
        self.extensions = extensions
        self.index_file = os.path.join(data_dir, "song-index.json")
        self.user_file = os.path.join(data_dir, "library.json")
        self.lock = threading.RLock()
        self.version = 0          # goes up when the song list or details change
        self.user_version = 0     # goes up when favorites, recent or playlists change
        self.pending = 0          # songs still being read
        self.songs = {}           # id (path inside the songs folder) -> details
        self.cache = self._load_json(self.index_file, {})      # id -> {size, mtime, fp, ...details}
        self.shipped = self._load_json(SHIPPED_INFO, {})       # fingerprint -> details
        self.dups = self._load_json(DUPLICATES_INFO, {})       # fingerprint -> {rec, keep, n, v, speed}
        self.folders = {k.lower(): v for k, v in self._load_json(GENRES_FILE, {}).get("folders", {}).items()}
        self.genres = self._load_json(GENRES_FILE, {}).get("genres", [])
        self.composer_genres = [(name.lower(), genre) for genre, names in
                                self._load_json(GENRES_FILE, {}).get("composers", {}).items() for name in names]
        user = self._load_json(self.user_file, {})
        self.favorites = [x for x in user.get("favorites", []) if isinstance(x, str)]
        self.recent = [x for x in user.get("recent", []) if isinstance(x, list) and len(x) == 2]
        self.playlists = [p for p in user.get("playlists", []) if isinstance(p, dict) and "name" in p]
        self.disliked = [x for x in user.get("disliked", []) if isinstance(x, str)]
        self.wake = threading.Event()
        threading.Thread(target=self._indexer, name="library", daemon=True).start()

    # ---- files -------------------------------------------------------------
    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    @staticmethod
    def _save_json(path, data):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, path)

    def save_user(self):
        with self.lock:
            self.user_version += 1
            self._save_json(self.user_file, {"favorites": self.favorites, "recent": self.recent,
                                             "playlists": self.playlists, "disliked": self.disliked})

    # ---- genres ------------------------------------------------------------
    def folder_info(self, song_id):
        """(genre, album name) from the deepest folder genres.json knows about. A folder it
        doesn't know becomes a genre of its own (its top folder), so a "Jazz" folder gets a
        Jazz button. Songs not in any folder are under Other."""
        parts = song_id.split("/")[:-1]
        for part in reversed(parts):
            hit = self.folders.get(part.lower())
            if hit:
                return hit.get("genre", "Other"), hit.get("name", part)
        if not parts:
            return "Other", ""
        return parts[0], parts[-1]

    # ---- scanning ----------------------------------------------------------
    def fingerprints(self):
        """Fingerprints of every song already on the Pi, to skip uploads of exact copies."""
        with self.lock:
            return {c.get("fp") for c in self.cache.values() if c.get("fp")}

    def rescan(self):
        """Look for added, changed or deleted songs (called after uploads and deletes)."""
        self.wake.set()

    def _walk(self):
        found = {}
        for root, _, files in os.walk(self.songs_dir):
            for f in files:
                if f.lower().endswith(self.extensions):
                    full = os.path.join(root, f)
                    rel = os.path.relpath(full, self.songs_dir).replace(os.sep, "/")
                    try:
                        st = os.stat(full)
                    except OSError:
                        continue
                    found[rel] = (full, st.st_size, int(st.st_mtime))
        return found

    def _entry(self, song_id, details):
        genre, album = self.folder_info(song_id)
        composer = (details.get("composer") or "").lower()
        if composer and genre not in ("Christmas", "Gospel & sacred"):
            for name, g in self.composer_genres:
                if name in composer:
                    genre = g
                    break
        title = details.get("title")
        if not title or code_like(title):
            title = clean_file_title(song_id)
        e = {"id": song_id, "title": nice_title(title, song_id) or title,
             "genre": genre, "album": album, "duration": details.get("duration")}
        for k in ("composer", "pianist", "show"):
            if details.get(k):
                e[k] = details[k]
        if "channels" in details:
            e["ch"] = details["channels"]
        if details.get("pace"):
            e["pace"] = details["pace"]
        dup = self.dups.get(details.get("fp"))
        if dup:
            e["dup"] = dup  # rec: same recording as other songs with this number; keep: the copy we suggest keeping
        return e

    def _indexer(self):
        while True:
            try:
                self._index_once()
            except Exception as e:  # never let this thread die
                log.write("Song list update failed: %s" % e)
            self.wake.wait(timeout=600)
            self.wake.clear()

    def _index_once(self):
        found = self._walk()
        todo = []
        songs = {}
        for rel, (full, size, mtime) in found.items():
            c = self.cache.get(rel)
            if not (c and c.get("size") == size and c.get("mtime") == mtime):
                fp = fingerprint(full)
                c = dict(self.shipped.get(fp) or {}, fp=fp, size=size, mtime=mtime)
                if fp not in self.shipped:
                    c["unread"] = True
                    todo.append(rel)
                self.cache[rel] = c
            elif c.get("unread"):
                todo.append(rel)
            elif "channels" not in c or "pace" not in c:  # read before the remote knew about these
                shipped = self.shipped.get(c.get("fp"))
                if shipped and "channels" in shipped and "pace" in shipped:
                    c.update(shipped)
                else:
                    c["unread"] = True
                    todo.append(rel)
            songs[rel] = self._entry(rel, c)
        for rel in list(self.cache):
            if rel not in found:
                del self.cache[rel]
        with self.lock:
            changed = songs != self.songs
            self.songs = songs
            self.pending = len(todo)
            if changed:
                self.version += 1
        self._save_json(self.index_file, self.cache)
        if todo:
            log.write("Reading details of %d song(s) in the background." % len(todo))
        last_save = time.monotonic()
        for rel in sorted(todo):
            full = found[rel][0]
            c = self.cache.get(rel)
            if c is None:
                continue
            try:
                c.update(read_details(full))
            except Exception as e:
                log.write("Can't read details of '%s': %s" % (rel, e))
            c.pop("unread", None)
            with self.lock:
                if rel in self.songs:
                    self.songs[rel] = self._entry(rel, c)
                    self.version += 1
                self.pending -= 1
            if time.monotonic() - last_save > 30:
                self._save_json(self.index_file, self.cache)
                last_save = time.monotonic()
        if todo:
            self._save_json(self.index_file, self.cache)
            log.write("Song details are up to date.")

    # ---- reading -----------------------------------------------------------
    def listing(self):
        with self.lock:
            songs = sorted(self.songs.values(), key=lambda e: (sort_key(e["title"]), e["id"].lower()))
            present = sorted({e["genre"] for e in songs})
            genres = [g for g in self.genres if g in present] + [g for g in present if g not in self.genres]
            return {"version": self.version, "pending": self.pending, "genres": genres, "songs": songs}

    def exists(self, song_id):
        with self.lock:
            return song_id in self.songs

    def ids(self):
        """Every song by title. Kept until the library changes: the player asks every second."""
        with self.lock:
            if getattr(self, "_ids", (None,))[0] != self.version:
                self._ids = (self.version, sorted(self.songs, key=lambda i: (sort_key(self.songs[i]["title"]), i.lower())))
            return self._ids[1]

    def title(self, song_id):
        with self.lock:
            e = self.songs.get(song_id)
            return e["title"] if e else clean_file_title(song_id or "")

    def user_data(self):
        with self.lock:
            return {"version": self.user_version,
                    "favorites": [s for s in self.favorites if s in self.songs],
                    "recent": [r for r in self.recent if r[0] in self.songs],
                    "disliked": [s for s in self.disliked if s in self.songs],
                    "playlists": [{"id": p["id"], "name": p["name"], "songs": [s for s in p["songs"] if s in self.songs]}
                                  for p in self.playlists]}

    # ---- changing ----------------------------------------------------------
    def played(self, song_id):
        with self.lock:
            self.recent = [[song_id, int(time.time())]] + [r for r in self.recent if r[0] != song_id]
            self.recent = self.recent[:RECENT_MAX]
            self.save_user()

    def set_favorite(self, song_id, on):
        with self.lock:
            self.favorites = [s for s in self.favorites if s != song_id]
            if on:
                self.favorites.insert(0, song_id)
            self.save_user()

    def is_disliked(self, song_id):
        return song_id in self.disliked

    def set_disliked(self, song_id, on):
        with self.lock:
            self.disliked = [s for s in self.disliked if s != song_id]
            if on:
                self.disliked.insert(0, song_id)
            self.save_user()

    def clear_recent(self):
        with self.lock:
            self.recent = []
            self.save_user()

    def _playlist(self, pid):
        for p in self.playlists:
            if p["id"] == pid:
                return p
        raise ValueError("That playlist no longer exists.")

    def edit_playlist(self, b):
        """One change to the playlists, as sent by the remote. Returns the playlist id."""
        action = b.get("action")
        with self.lock:
            if action == "create":
                name = str(b.get("name") or "").strip()[:60]
                if not name:
                    raise ValueError("Give the playlist a name.")
                pid = "p%d" % int(time.time() * 1000)
                songs = [s for s in b.get("songs", []) if isinstance(s, str) and s in self.songs]
                self.playlists.append({"id": pid, "name": name, "songs": songs})
                self.save_user()
                return pid
            p = self._playlist(str(b.get("id")))
            song = b.get("song")
            if action == "rename":
                name = str(b.get("name") or "").strip()[:60]
                if not name:
                    raise ValueError("Give the playlist a name.")
                p["name"] = name
            elif action == "delete":
                self.playlists.remove(p)
            elif action == "add":
                if song in self.songs and song not in p["songs"]:
                    p["songs"].append(song)
            elif action == "remove":
                p["songs"] = [s for s in p["songs"] if s != song]
            elif action == "move":
                if song in p["songs"]:
                    i = p["songs"].index(song)
                    j = max(0, min(len(p["songs"]) - 1, i + int(b.get("by") or 0)))
                    p["songs"].insert(j, p["songs"].pop(i))
            else:
                raise ValueError("Unknown playlist change.")
            self.save_user()
            return p["id"]

    def forget(self, song_id):
        """A song was deleted: take it out of favorites, recent and playlists."""
        with self.lock:
            self.favorites = [s for s in self.favorites if s != song_id]
            self.disliked = [s for s in self.disliked if s != song_id]
            self.recent = [r for r in self.recent if r[0] != song_id]
            for p in self.playlists:
                p["songs"] = [s for s in p["songs"] if s != song_id]
            self.save_user()
        self.rescan()


def build_shipped_info(songs_dir, out_path, extensions=(".mid", ".midi", ".kar", ".smf")):
    """Developer tool: read every song once and write song-info.json."""
    info = {}
    for root, _, files in os.walk(songs_dir):
        for f in sorted(files):
            if f.lower().endswith(extensions):
                full = os.path.join(root, f)
                try:
                    info[fingerprint(full)] = read_details(full)
                except Exception as e:
                    print("skipped", full, e)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(info, fh, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    print("wrote details of %d songs to %s" % (len(info), out_path))


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3:
        sys.exit("usage: python3 library.py SONGS_FOLDER OUTPUT.json   (rebuilds song-info.json)")
    build_shipped_info(sys.argv[1], sys.argv[2])
