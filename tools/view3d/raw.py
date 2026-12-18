"""Every reply, as it came, into recordings/<date>/raw_<hour>.jsonl.gz (plan 4.4), and back out again for a replay.

One line per request: {"t": unix time, "src": "Sinistra.RC", "cmd": "RC.status", "reply": text or null, "rtt": s}.
A new file every hour; the gzip stream is flushed every few seconds so that a crash loses little.
Recording stops (and says so) when the disk has less than [record] min_free_gb free.
"""
import glob
import gzip
import json
import os
import queue
import shutil
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))


class Recorder:
    def __init__(self, folder=None, min_free_gb=20.0, on=True):
        self.folder = folder or os.path.join(HERE, "recordings")
        self.min_free = float(min_free_gb) * 1e9
        self.q = queue.Queue(maxsize=20000)
        self.on = bool(on)
        self.stopped_why = "" if on else "recording switched off in the config"
        self.lines = 0
        self.file = None
        self.name = None
        self.closing = False
        self.thread = None
        if self.on:
            self.thread = threading.Thread(target=self._loop, daemon=True, name="recorder")
            self.thread.start()

    def add(self, t, src, cmd, reply, rtt=None):
        if not self.on:
            return
        try:
            self.q.put_nowait({"t": round(t, 3), "src": src, "cmd": cmd, "reply": reply, "rtt": None if rtt is None else round(rtt, 4)})
        except queue.Full:
            pass                        # never slow the reading down

    def _path(self, t):
        lt = time.localtime(t)
        return os.path.join(self.folder, time.strftime("%Y-%m-%d", lt), "raw_%s.jsonl.gz" % time.strftime("%H", lt))

    def _free_ok(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            return shutil.disk_usage(self.folder).free >= self.min_free
        except OSError:
            return False

    def _loop(self):
        last_flush = last_check = 0.0
        while True:
            try:
                rec = self.q.get(timeout=0.2 if self.closing else 1.0)
            except queue.Empty:
                rec = None
                if self.closing:            # everything written: stop
                    break
            now = time.time()
            if now - last_check > 60.0:
                last_check = now
                if not self._free_ok():
                    self.on = False
                    self.stopped_why = "less than %.0f GB free on the disk: recording stopped" % (self.min_free / 1e9)
                    self._close()
                    return
            if rec is not None:
                path = self._path(rec["t"])
                if path != self.name:
                    self._close()
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    self.file = gzip.open(path, "at", encoding="utf-8")
                    self.name = path
                self.file.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self.lines += 1
            if self.file is not None and now - last_flush > 3.0:
                last_flush = now
                try:
                    self.file.flush()
                except (OSError, ValueError):
                    pass
        self._close()

    def _close(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass
        self.file, self.name = None, None

    def close(self, wait=10.0):
        """Writes what is still queued, closes the file and returns (at most after `wait` seconds)."""
        self.closing = True
        if self.thread is not None:
            self.thread.join(wait)


def read(path_or_folder):
    """All records of a file, or of every raw_*.jsonl.gz in a folder (in time order)."""
    paths = [path_or_folder]
    if os.path.isdir(path_or_folder):
        paths = sorted(glob.glob(os.path.join(path_or_folder, "**", "*.jsonl.gz"), recursive=True))
    out = []
    for p in paths:
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        break           # the end of a file that was being written when the program stopped
        except (EOFError, OSError):
            pass                        # a file cut short (the program was killed): keep what came before
    out.sort(key=lambda r: r["t"])
    return out
