#!/usr/bin/env python3
"""Piano Remote: plays MIDI files on a player piano, controlled from a phone.

Run by the piano-remote system service (see install.sh). Settings, songs and the
log live in the data folder (default /home/<user>/piano).
"""
import gzip
import hashlib
import json
import os
import socket
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bluetooth  # noqa: E402
import eseq  # noqa: E402
import log  # noqa: E402
from library import Library  # noqa: E402
from midi_out import PianoOutput  # noqa: E402
from player import EXTENSIONS, Player  # noqa: E402

DATA = os.environ.get("PIANO_DATA", os.path.expanduser("~/piano"))
PORT = int(os.environ.get("PIANO_PORT", "80"))
SETTINGS_FILE = os.path.join(DATA, "settings.json")
WEB = os.path.join(HERE, "web")

DEFAULTS = {
    "device": "",            # MIDI port name; "" = first one found
    "btAddress": "",         # Bluetooth MIDI adapter to keep connected
    "btName": "",
    "volume": 100,           # Piano: how hard the keys strike, 5-150 %
    "speakers": 100,         # Speakers: the other instruments, 0-100 % (100 = as the song was written)
    "softPedal": False,
    "updateCheck": True,     # ask GitHub for a newer version each time the Piano tab opens (off: only on tap)
    "songSounds": True,      # pass on the songs' own sound setup (XG instruments, reverb) for the speakers      # hold the soft (left) pedal down while songs play
    "quiet": False,          # quiet mode: squeeze every key strike into softFloor..quietMax
    "quietMax": 70, "softFloor": 10,
    "quietNight": False, "nightStart": "21:00", "nightEnd": "09:00",
    "speed": 100, "transpose": 0,
    "allPartsOnPiano": False, "pianoChannel": 1, "skipDrums": False,
    "repeat": "all", "shuffle": False,
}

os.makedirs(DATA, exist_ok=True)
log.PATH = os.path.join(DATA, "log.txt")


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


settings = load_settings()
settings["speakers"] = max(0, min(100, int(settings.get("speakers", 100))))  # it once went to 200
settings_lock = threading.Lock()


def save_settings():
    with settings_lock:
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)


output = PianoOutput(settings)
player = Player(settings, output, os.path.join(DATA, "songs"))
library = Library(player.songs_dir, DATA, EXTENSIONS)
player.list_all = library.ids
player.on_play = library.played
player.is_disliked = library.is_disliked


def minutes(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return (int(h) % 24) * 60 + int(m) % 60
    except ValueError:
        return None


def quiet_now():
    """Quiet mode is on, or it's night and "Quiet mode at night" is on. Uses the Pi's
    clock and time zone (set by Raspberry Pi Imager)."""
    if settings.get("quiet"):
        return True
    if not settings.get("quietNight"):
        return False
    start, end = minutes(settings.get("nightStart")), minutes(settings.get("nightEnd"))
    if start is None or end is None or start == end:
        return False
    now = time.localtime()
    t = now.tm_hour * 60 + now.tm_min
    return start <= t < end if start < end else (t >= start or t < end)


output.quiet_now = quiet_now
bt_state = {"scanning": False, "found": [], "connecting": False}


def keep_connected():
    """Every few seconds: reconnect Bluetooth if needed, then (re)open the MIDI port."""
    last_bt_try = 0.0
    no_port = 0  # checks in a row with Bluetooth connected but no MIDI port
    while True:
        try:
            addr = settings.get("btAddress")
            if output.connected:
                no_port = 0
            elif addr and not bt_state["scanning"] and time.monotonic() - last_bt_try > 15:
                last_bt_try = time.monotonic()
                bt_state["connecting"] = True
                if not bluetooth.is_connected(addr):
                    bluetooth.connect(addr)
                    time.sleep(2)  # give ALSA a moment to add the port
                else:
                    # Connected over Bluetooth, yet no MIDI port: BlueZ's MIDI part failed when it
                    # connected (it doesn't retry by itself). Disconnect and connect again.
                    no_port += 1
                    if no_port >= 2:
                        log.write("Bluetooth adapter connected but no MIDI port: reconnecting it.")
                        bluetooth.disconnect(addr)
                        time.sleep(3)
                        bluetooth.connect(addr)
                        time.sleep(2)
                        no_port = 0
                bt_state["connecting"] = False
            output.maintain()
        except Exception as e:  # never let this thread die
            log.write("Connection check failed: %s" % e)
            bt_state["connecting"] = False
        time.sleep(4)


def page_stamp():
    """Changes whenever the remote's page is updated: open remotes see it and reload themselves."""
    try:
        return int(os.path.getmtime(os.path.join(WEB, "index.html")))
    except OSError:
        return 0


BT_MARK = "# piano-remote: Bluetooth off"


def bluetooth_power():
    """The remote's Bluetooth switch: whether the Pi's Bluetooth chip is set to be on, whether
    it is on right now (the setting takes effect at the next start), and whether the switch
    can be used (the installer sets it up)."""
    configured_off = False
    for c in ("/boot/firmware/config.txt", "/boot/config.txt"):
        try:
            with open(c, encoding="utf-8", errors="replace") as f:
                configured_off = any(line.startswith(BT_MARK) for line in f)
            break
        except OSError:
            continue
    try:
        chip_on = bool(os.listdir("/sys/class/bluetooth"))
    except OSError:
        chip_on = False
    return {"on": not configured_off, "chipOn": chip_on,
            "switchable": os.path.exists("/etc/systemd/system/piano-bluetooth@.service")}


def status():
    s = player.status()
    s.update({
        "connected": output.connected, "device": output.port_name,
        "wantedDevice": settings.get("device"), "btAddress": settings.get("btAddress"),
        "btName": settings.get("btName"), "btConnecting": bt_state["connecting"],
        "page": page_stamp(), "bluetooth": bluetooth_power(),
    })
    for k in ("volume", "speakers", "softPedal", "quiet", "quietMax", "softFloor", "quietNight", "nightStart", "nightEnd",
              "speed", "transpose", "allPartsOnPiano", "songSounds", "updateCheck", "pianoChannel", "skipDrums", "repeat", "shuffle"):
        s[k] = settings[k]
    s["quietNow"] = quiet_now()
    s["title"] = library.title(s["song"]) if s["song"] else None
    s["upNextTitle"] = library.title(s["upNext"]) if s.get("upNext") else None
    s["libraryVersion"], s["userVersion"] = library.version, library.user_version
    return s


# The git copy updates come from (the installer says where; older installs: ~/YamahaPlayerPiano).
REPO = os.environ.get("PIANO_REPO") or os.path.join(os.path.dirname(DATA), "YamahaPlayerPiano")
_repo_songs = None


def repo_has_songs():
    """Whether the GitHub copy holds songs (a personal song collection), for "Get new songs"."""
    global _repo_songs
    if _repo_songs is None:
        files = git("ls-tree", "-r", "--name-only", "HEAD") or ""
        _repo_songs = any(f.lower().endswith((".mid", ".midi", ".fil")) for f in files.splitlines())
    return _repo_songs


def git(*args, timeout=20):
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else None


def local_ip():
    """This Pi's address on the home network (what another phone or tablet can type in)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))  # sends nothing: only picks the network the Pi uses
            return s.getsockname()[0]
    except OSError:
        return ""


def update_info(check=False):
    """The installed version (numbered: one more for every change) and, when asked, whether
    GitHub has a newer one."""
    def read(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()[:200]
        except OSError:
            return ""
    info = {"autoUpdate": os.path.isdir(os.path.join(REPO, ".git"))
                          and os.path.exists("/etc/systemd/system/piano-update-now.service"),
            "lastCheck": read(os.path.join(DATA, "update-status.txt"))}
    if not info["autoUpdate"]:
        return info
    try:
        info["installing"] = subprocess.run(["systemctl", "is-active", "piano-update-now.service"],
                                            capture_output=True, text=True, timeout=10).stdout.strip() == "activating"
    except (OSError, subprocess.TimeoutExpired):
        info["installing"] = False
    if check:
        try:
            if git("rev-parse", "--is-shallow-repository") == "true":
                git("fetch", "-q", "--unshallow", "origin", "main", timeout=120)
            info["reached"] = git("fetch", "-q", "origin", "main", timeout=60) is not None
        except subprocess.TimeoutExpired:
            info["reached"] = False
    try:
        # The version actually installed: written by the installer next to this file. Older
        # installs have none (or a date): then the downloaded copy's number.
        installed = read(os.path.join(HERE, "VERSION"))
        info["version"] = int(installed) if installed.isdigit() else int(git("rev-list", "--count", "HEAD") or 0)
        info["latest"] = int(git("rev-list", "--count", "origin/main") or 0)
        info["behind"] = max(0, info["latest"] - info["version"])
        info["changes"] = (git("log", "--format=%s", "-n", str(min(8, info["behind"])), "origin/main") or "").splitlines() if info["behind"] else []
    except (ValueError, subprocess.TimeoutExpired):
        pass
    return info


# ---- songs: permanent delete (with restore) and getting new songs from GitHub ----------------
uploaded_fps, uploaded_lock = set(), threading.Lock()  # songs uploaded since the program started
DELETED_FILE = os.path.join(DATA, "deleted.json")   # fingerprint -> name, never copied again
TRASH = os.path.join(DATA, "deleted")               # the deleted files, kept so they can be restored
deleted_lock = threading.Lock()
song_import = {"running": False, "message": ""}


def load_deleted():
    try:
        with open(DELETED_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_deleted(d):
    tmp = DELETED_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, DELETED_FILE)


def delete_song(name):
    full = player.resolve(name)
    if not full:
        return "Song not found."
    if player.current == name:
        player.stop()
    import hashlib
    with open(full, "rb") as f:
        fp = hashlib.sha1(f.read()).hexdigest()
    os.makedirs(TRASH, exist_ok=True)
    with deleted_lock:
        d = load_deleted()
        d[fp] = name
        save_deleted(d)
        os.replace(full, os.path.join(TRASH, fp + os.path.splitext(full)[1].lower()))
    library.forget(name)
    library.rescan()
    log.write("Deleted '%s' for good." % name)
    return None


def restore_song(fp):
    with deleted_lock:
        d = load_deleted()
        name = d.get(fp)
        files = [f for f in os.listdir(TRASH) if f.startswith(fp + ".")] if os.path.isdir(TRASH) else []
        if not name:
            return "That song isn't in the deleted list."
        if files:
            target = os.path.realpath(os.path.join(player.songs_dir, name))
            if not target.startswith(player.songs_dir + os.sep):
                target = os.path.join(player.songs_dir, os.path.basename(name))
            stem, ext = os.path.splitext(target)
            n = 2
            while os.path.exists(target):
                target = "%s (%d)%s" % (stem, n, ext); n += 1
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.replace(os.path.join(TRASH, files[0]), target)
        del d[fp]
        save_deleted(d)
    library.rescan()
    log.write("Restored '%s'%s." % (name, "" if files else " (its file was gone: it comes back with the next song download)"))
    return None


def import_songs_from_github():
    """Runs in the background: the newest songs on GitHub, without touching the program."""
    import shutil
    tmp = os.path.join(DATA, "song-download")
    try:
        song_import["message"] = "Getting the song list from GitHub\u2026"
        if git("fetch", "-q", "origin", "main", timeout=600) is None:
            raise RuntimeError("couldn't reach GitHub")
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        song_import["message"] = "Downloading songs\u2026"
        arc = subprocess.Popen(["git", "-C", REPO, "archive", "--format=tar", "origin/main"], stdout=subprocess.PIPE)
        tar = subprocess.run(["tar", "-x", "-C", tmp, "--exclude=piano"], stdin=arc.stdout,
                             capture_output=True, text=True)  # the importer picks out the songs
        arc.stdout.close()
        if arc.wait() or tar.returncode:
            raise RuntimeError("the download failed " + tar.stderr.strip()[-200:])
        song_import["message"] = "Copying new songs to the Pi (this takes a few minutes)\u2026"
        r = subprocess.run([sys.executable, os.path.join(HERE, "import_songs.py"), tmp, player.songs_dir],
                           capture_output=True, text=True, timeout=3600)
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip()[-300:])
        m = re.search(r"copied: (\d+)\s+floppy songs converted: (\d+)", r.stdout)
        new = (int(m.group(1)) + int(m.group(2))) if m else 0
        library.rescan()
        song_import["message"] = "%s, %s." % (time.strftime("%b %-d, %-I:%M %p"),
                                              "no new songs" if not new else "%d new song%s added" % (new, "" if new == 1 else "s"))
        log.write("Songs from GitHub: " + " | ".join(r.stdout.strip().splitlines()))
    except Exception as e:  # noqa: BLE001 - shown on the remote
        song_import["message"] = "Couldn't get songs: %s" % e
        log.write("Songs from GitHub failed: %s" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        song_import["running"] = False


def test_scale():
    ch = int(settings["pianoChannel"]) - 1
    vel = output.key_strength(45)  # a gentle strike, then the Piano volume and quiet mode
    log.write("Test scale: sending to '%s' on channel %d, strength %d." % (output.port_name, ch + 1, vel))
    for n in (60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60):
        output.send_raw([0x90 | ch, n, vel])
        time.sleep(0.22)
        output.send_raw([0x80 | ch, n, 64])
        time.sleep(0.03)


def test_soft():
    """A few notes across the keyboard at the softest strike, to check they all sound."""
    ch = int(settings["pianoChannel"]) - 1
    vel = max(1, min(127, int(settings["softFloor"])))
    for n in (36, 43, 48, 55, 60, 64, 67, 72, 79, 84):
        output.send_raw([0x90 | ch, n, vel])
        time.sleep(0.35)
        output.send_raw([0x80 | ch, n, 64])
        time.sleep(0.1)


def clamp(b, key, lo, hi):
    settings[key] = max(lo, min(hi, int(b[key])))


def apply_settings(b):
    if "volume" in b:
        clamp(b, "volume", 5, 150)
    if "speakers" in b:
        clamp(b, "speakers", 0, 100)
        output.apply_speakers()
    if "quietMax" in b:
        clamp(b, "quietMax", 15, 127)
    if "softFloor" in b:
        clamp(b, "softFloor", 1, 60)
    for k in ("quiet", "quietNight", "softPedal"):
        if k in b:
            settings[k] = bool(b[k])
    for k in ("nightStart", "nightEnd"):
        if k in b and minutes(b[k]) is not None:
            settings[k] = "%02d:%02d" % divmod(minutes(b[k]), 60)
    if "speed" in b:
        player.set_speed(b["speed"])
    if "transpose" in b:
        settings["transpose"] = max(-12, min(12, int(b["transpose"])))
        output.all_notes_off()  # held notes were sent at the old pitch
    if "allPartsOnPiano" in b:
        settings["allPartsOnPiano"] = bool(b["allPartsOnPiano"])
        output.all_notes_off()
    if "pianoChannel" in b:
        settings["pianoChannel"] = max(1, min(16, int(b["pianoChannel"])))
        output.all_notes_off()
    if "skipDrums" in b:
        settings["skipDrums"] = bool(b["skipDrums"])
    if "songSounds" in b:
        settings["songSounds"] = bool(b["songSounds"])
    if "updateCheck" in b:
        settings["updateCheck"] = bool(b["updateCheck"])
    if b.get("repeat") in ("off", "one", "all"):
        settings["repeat"] = b["repeat"]
    if "shuffle" in b:
        settings["shuffle"] = bool(b["shuffle"])
    if "shuffle" in b or "repeat" in b:
        with player.lock:
            player.queue_version += 1
    save_settings()


_gz_cache = {}  # key -> (raw bytes, compressed bytes): the song list and the page change rarely


class Handler(BaseHTTPRequestHandler):
    server_version = "PianoRemote"
    protocol_version = "HTTP/1.1"  # keep the connection open between taps: much quicker on a Pi Zero W

    def log_message(self, *args):
        pass  # keep the log for things that matter

    # ---- helpers -----------------------------------------------------------
    def send(self, code=200, body=b"", ctype="application/json", cache_key=None):
        gz = None
        if cache_key is not None and cache_key in _gz_cache:
            body, gz = _gz_cache[cache_key]
        else:
            if isinstance(body, (dict, list)):
                body = json.dumps(body, separators=(",", ":")).encode()
            elif isinstance(body, str):
                body = body.encode()
            if len(body) > 4000:
                # Compress big answers (the song list is about 500 KB): the Pi Zero W's Wi-Fi is slow.
                gz = gzip.compress(body, compresslevel=5)
                if cache_key is not None:
                    _gz_cache.clear() if len(_gz_cache) > 20 else None
                    _gz_cache[cache_key] = (body, gz)
        use_gz = gz is not None and "gzip" in (self.headers.get("Accept-Encoding") or "")
        out = gz if use_gz else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-store")
        if code >= 400:  # a refused request may not have been read to the end: start afresh
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(out)

    def error(self, msg, code=400):
        self.send(code, json.dumps(msg).encode(), "application/json")

    def body(self, limit=1_000_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too big")
        return self.rfile.read(n) if n else b""

    def json_body(self):
        try:
            return json.loads(self.body() or b"{}")
        except ValueError:
            return {}

    def query(self):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)

    # ---- routes ------------------------------------------------------------
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self.static("index.html", "text/html; charset=utf-8")
        if path == "/manifest.json":
            return self.static("manifest.json", "application/manifest+json")
        if path == "/icon.svg":
            return self.static("icon.svg", "image/svg+xml")
        if path == "/qrcode.js":
            return self.static("qrcode.js", "text/javascript; charset=utf-8")
        if path == "/api/address":
            return self.send(body={"name": socket.gethostname() + ".local", "ip": local_ip()})
        if path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/icon-192.png", "/icon-512.png"):
            name = "apple-touch-icon.png" if path.startswith("/apple-touch-icon") else path[1:]
            return self.static(name, "image/png")
        if path == "/api/status":
            return self.send(body=status())
        if path == "/api/songs":
            return self.send(body=player.list_songs())
        if path == "/api/library":
            key = ("library", library.version, library.pending)
            if key in _gz_cache:
                return self.send(cache_key=key)
            return self.send(body=library.listing(), cache_key=key)
        if path == "/api/user":
            return self.send(body=library.user_data())
        if path == "/api/queue":
            q = player.upcoming(100)
            q["version"] = player.queue_version
            return self.send(body=q)
        if path == "/api/devices":
            return self.send(body=output.list_ports())
        if path == "/api/update":
            return self.send(body=update_info(check=self.query().get("check") == ["1"]))
        if path == "/api/songs/status":
            d = load_deleted()
            return self.send(body={"deleted": sorted(({"id": k, "name": v} for k, v in d.items()), key=lambda x: x["name"].lower()),
                                   "importing": song_import["running"], "message": song_import["message"],
                                   "canImport": os.path.isdir(os.path.join(REPO, ".git")) and repo_has_songs()})
        if path == "/api/bt":
            return self.send(body=bt_state)
        if path == "/api/download":
            name = (self.query().get("name") or [""])[0]
            full = player.resolve(name)
            if not full:
                return self.error("Song not found.", 404)
            with open(full, "rb") as f:
                return self.send(body=f.read(), ctype="audio/midi")
        self.send(404, b"Not found", "text/plain")

    def static(self, name, ctype):
        try:
            path = os.path.join(WEB, name)
            key = ("file", name, os.path.getmtime(path))
            if key in _gz_cache:
                return self.send(ctype=ctype, cache_key=key)
            with open(path, "rb") as f:
                self.send(body=f.read(), ctype=ctype, cache_key=key)
        except OSError:
            self.send(404, b"Not found", "text/plain")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/upload":
            return self.upload()
        b = self.json_body()
        if path == "/api/play":
            queue = b.get("queue") if isinstance(b.get("queue"), list) else None
            err = player.play(str(b.get("name", "")), queue, b.get("queueName"))
            return self.error(err) if err else self.send(body={})
        if path == "/api/favorite":
            name = str(b.get("name", ""))
            if not library.exists(name):
                return self.error("Song not found.", 404)
            library.set_favorite(name, bool(b.get("on")))
            return self.send(body=library.user_data())
        if path == "/api/update":
            if not update_info()["autoUpdate"]:
                return self.error("Automatic updates aren't set up yet. See \"Updating the program\" in the guide.")
            r = subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "start", "--no-block", "piano-update-now.service"],
                               capture_output=True, text=True, timeout=20)
            if r.returncode:
                return self.error("Couldn't start the update: " + (r.stderr or r.stdout).strip()[-200:])
            log.write("Update check started from the remote.")
            return self.send(body={})
        if path == "/api/bluetooth/power":
            on = bool(b.get("on"))
            if not bluetooth_power()["switchable"]:
                return self.error("The Bluetooth switch needs the newest installer: install the update first.")
            if not on:  # nothing uses Bluetooth after this: stop reconnecting the adapter
                settings["btAddress"], settings["btName"] = "", ""
                save_settings()
            player.stop()
            output.all_notes_off(every_key=True)
            r = subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "start", "--no-block",
                                "piano-bluetooth@%s.service" % ("on" if on else "off")],
                               capture_output=True, text=True, timeout=20)
            if r.returncode:
                return self.error("Couldn't switch Bluetooth: " + (r.stderr or r.stdout).strip()[-200:])
            log.write("Bluetooth switched %s from the remote: restarting the Pi." % ("on" if on else "off"))
            return self.send(body={})
        if path == "/api/songs/import":
            if not os.path.isdir(os.path.join(REPO, ".git")):
                return self.error("The Pi has no copy of the GitHub repository yet: run setup-auto-update.cmd once (see the guide).")
            if not song_import["running"]:
                song_import.update(running=True, message="Starting\u2026")
                threading.Thread(target=import_songs_from_github, name="songs", daemon=True).start()
            return self.send(body={})
        if path == "/api/songs/delete":
            names = [n for n in (b.get("names") or []) if isinstance(n, str)][:500]
            errors = [n for n in names if delete_song(n)]
            return self.send(body={"deleted": len(names) - len(errors), "failed": errors})
        if path == "/api/songs/restore":
            err = restore_song(str(b.get("id", "")))
            return self.error(err) if err else self.send(body={})
        if path == "/api/queue":
            err = player.queue_edit(b)
            return self.error(err) if err else self.send(body={})
        if path == "/api/dislike":
            name = str(b.get("name", ""))
            if not library.exists(name):
                return self.error("Song not found.", 404)
            on = bool(b.get("on"))
            library.set_disliked(name, on)
            with player.lock:
                player.queue_version += 1
            if on and player.current == name and player.state != "stopped":
                player.next()  # like Spotify: a song you don't like is skipped
            return self.send(body=library.user_data())
        if path == "/api/recent/clear":
            library.clear_recent()
            return self.send(body=library.user_data())
        if path == "/api/playlist":
            try:
                pid = library.edit_playlist(b)
            except ValueError as e:
                return self.error(str(e))
            return self.send(body=dict(library.user_data(), id=pid))
        simple = {"/api/pause": player.pause, "/api/resume": player.resume, "/api/stop": player.stop,
                  "/api/next": player.next, "/api/prev": player.previous}
        if path in simple:
            simple[path]()
            return self.send(body={})
        if path == "/api/seek":
            player.seek(float(b.get("seconds") or 0))
            return self.send(body={})
        if path == "/api/settings":
            apply_settings(b)
            return self.send(body={})
        if path == "/api/device":
            settings["device"] = str(b.get("name") or "")
            save_settings()
            output.reconnect()
            return self.send(body={})
        if path == "/api/panic":
            player.pause()
            output.all_notes_off(every_key=True)
            return self.send(body={})
        if path == "/api/test":
            if not output.connected:
                return self.error("The piano isn't connected.")
            threading.Thread(target=test_soft if b.get("soft") else test_scale, daemon=True).start()
            return self.send(body={})
        if path == "/api/bt/scan":
            if bt_state["scanning"]:
                return self.send(body={})
            def run():
                bt_state["scanning"] = True
                try:
                    bt_state["found"] = bluetooth.scan(10)
                finally:
                    bt_state["scanning"] = False
            threading.Thread(target=run, daemon=True).start()
            return self.send(body={})
        if path == "/api/bt/use":
            addr = str(b.get("address") or "").upper()
            if addr and not re.fullmatch(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}", addr):
                return self.error("That isn't a Bluetooth address.")
            old = settings.get("btAddress")
            settings["btAddress"], settings["btName"] = addr, str(b.get("name") or "")
            settings["device"] = ""  # pick the adapter's port automatically
            save_settings()
            if old and old != addr:
                bluetooth.disconnect(old)
            def run():
                if addr:
                    bt_state["connecting"] = True
                    bluetooth.connect(addr)
                    bt_state["connecting"] = False
                    time.sleep(2)
                output.reconnect()
            threading.Thread(target=run, daemon=True).start()
            return self.send(body={})
        self.send(404, b"Not found", "text/plain")

    def upload(self):
        clean = lambda part: re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", part).strip().strip(".")[:80]
        name = clean(os.path.basename((self.query().get("name") or [""])[0])) or "song.mid"
        # A folder upload from a computer keeps its folders (they become genres and albums).
        parts = [clean(p) for p in (self.query().get("dir") or [""])[0].replace("\\", "/").split("/")]
        folder = os.path.join(player.songs_dir, *[p for p in parts if p][:4])
        try:
            data = self.body(limit=20_000_000)
        except ValueError:
            return self.error("That file is too big for a MIDI file.")
        if eseq.is_eseq(data):  # Yamaha floppy song: convert it
            try:
                title, data = eseq.to_midi(data)
            except ValueError as e:
                return self.error("%s: couldn't convert this floppy song (%s)." % (name, e))
            name = eseq.safe_name(title, os.path.splitext(name)[0])
        elif data[:4] != b"MThd":
            return self.error(name + ": not a MIDI file or Yamaha floppy song.")
        if not name.lower().endswith(EXTENSIONS):
            name = os.path.splitext(name)[0] + ".mid"
        fp = hashlib.sha1(data).hexdigest()[:20]  # the same fingerprint the library uses
        if fp in load_deleted():
            return self.send(body={"skipped": name, "why": "deleted"})
        with uploaded_lock:
            if fp in uploaded_fps or fp in library.fingerprints():
                return self.send(body={"skipped": name, "why": "copy"})
            uploaded_fps.add(fp)  # also catches copies within one folder, before the list is updated
        os.makedirs(folder, exist_ok=True)
        base, ext = os.path.splitext(name)
        n = 2
        while os.path.exists(os.path.join(folder, name)):  # same name, different music: keep both
            name = "%s (%d)%s" % (base, n, ext)
            n += 1
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
        log.write("Uploaded '%s'." % os.path.relpath(os.path.join(folder, name), player.songs_dir))
        library.rescan()
        self.send(body={"saved": name})

    def do_DELETE(self):
        if urllib.parse.urlparse(self.path).path != "/api/songs":
            return self.send(404, b"Not found", "text/plain")
        name = (self.query().get("name") or [""])[0]
        err = delete_song(name)
        if err:
            return self.error(err, 404)
        self.send(body={})


def main():
    log.write("Piano Remote starting. Songs: %s" % player.songs_dir)
    threading.Thread(target=keep_connected, name="connect", daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    log.write("Remote is at http://%s.local%s/" % (os.uname().nodename, "" if PORT == 80 else ":%d" % PORT))
    try:
        server.serve_forever()
    finally:
        player.stop()


if __name__ == "__main__":
    main()
