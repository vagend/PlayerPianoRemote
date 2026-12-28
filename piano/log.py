"""A small log file, kept next to the settings, plus the system journal (stdout)."""
import os
import threading
import time

PATH = None
_lock = threading.Lock()


def write(message):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + "  " + message
    print(line, flush=True)
    if not PATH:
        return
    with _lock:
        try:
            if os.path.exists(PATH) and os.path.getsize(PATH) > 1_000_000:
                os.replace(PATH, PATH + ".old")
            with open(PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass  # logging must never stop the music
