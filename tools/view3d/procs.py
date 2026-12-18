"""Windows process helpers for the launcher, the command program and the tracking guard (no psutil on this laptop).

  job(kill_on_close=True, breakaway_ok=False)   a job object; every process put in it ends when its last handle closes
  put_in(job, popen)                            put a started process in it
  BREAKAWAY                                     creation flag: start a process outside the launcher's job
  Running(pid, created)                         a process started by an earlier run of a program, found again by its
                                                pid and creation time (a pid alone can be reused): poll(), kill()
  created(pid)                                  creation time of a running process (FILETIME units), or None
"""
import ctypes
import os
import subprocess
from ctypes import wintypes

BREAKAWAY = 0x01000000                      # CREATE_BREAKAWAY_FROM_JOB
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_K = ctypes.windll.kernel32 if os.name == "nt" else None
if _K is not None:
    _K.CreateJobObjectW.restype = wintypes.HANDLE
    _K.OpenProcess.restype = wintypes.HANDLE


class _LIMIT(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]


class _EXT(ctypes.Structure):
    _fields_ = [("Basic", _LIMIT), ("Io", _IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def job(kill_on_close=True, breakaway_ok=False):
    if _K is None:
        return None
    h = _K.CreateJobObjectW(None, None)
    info = _EXT()
    info.Basic.LimitFlags = (0x2000 if kill_on_close else 0) | (0x0800 if breakaway_ok else 0)   # KILL_ON_JOB_CLOSE, BREAKAWAY_OK
    if not _K.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
        return None
    return h


def put_in(j, proc):
    if j is not None and _K is not None:
        _K.AssignProcessToJobObject(j, int(proc._handle))


def end_job(j):
    if j is not None and _K is not None:
        _K.TerminateJobObject(j, 1)


def popen(args, breakaway=False, **kw):
    """subprocess.Popen without a console window; breakaway: outside the job this program runs in, when that job
    allows it (the launcher's does); where it does not (a terminal's own job), started inside it."""
    if _K is None:      # not Windows (the tests on Linux, aggressive-optimisation branch): a session of its own instead
        return subprocess.Popen(args, start_new_session=breakaway, **kw)
    flags = NO_WINDOW | (BREAKAWAY if breakaway else 0)
    try:
        return subprocess.Popen(args, creationflags=flags, **kw)
    except OSError:
        if not breakaway:
            raise
        return subprocess.Popen(args, creationflags=NO_WINDOW, **kw)


def _times(h):
    c, e, k, u = (wintypes.FILETIME() for _ in range(4))
    if not _K.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
        return None
    return (c.dwHighDateTime << 32) | c.dwLowDateTime


def created(pid):
    if _K is None:
        return _posix_created(pid)
    h = _K.OpenProcess(0x1000, False, int(pid))        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not _K.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:    # STILL_ACTIVE
            return None
        return _times(h)
    finally:
        _K.CloseHandle(h)


def _posix_created(pid):
    """Not Windows: the start time of a running process from /proc (clock ticks since boot), or None."""
    try:
        with open("/proc/%d/stat" % int(pid)) as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return None if fields[0] == "Z" else int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


class _PosixRunning:
    """Running on Linux (the tests): the same methods, with signals."""

    def __init__(self, pid, when):
        self.pid, self.when, self.returncode = int(pid), int(when), None
        if _posix_created(self.pid) != self.when:
            raise ProcessLookupError(pid)

    def poll(self):
        if self.returncode is None and _posix_created(self.pid) != self.when:
            self.returncode = 1
        return self.returncode

    def wait(self, timeout=None):
        import time
        end = None if timeout is None else time.time() + timeout
        while self.poll() is None and (end is None or time.time() < end):
            time.sleep(0.05)
        return self.poll()

    def kill(self):
        if self.poll() is None:
            import signal
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError:
                pass


class Running:
    """A process this program did not start itself (an earlier run of it did), with the Popen methods used here."""

    def __new__(cls, pid, when):
        if _K is None:
            return _PosixRunning(pid, when)
        return super().__new__(cls)

    def __init__(self, pid, when):
        self.pid = int(pid)
        self.h = _K.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, self.pid)   # QUERY_LIMITED, TERMINATE, SYNCHRONIZE
        if not self.h or _times(self.h) != int(when):
            raise ProcessLookupError(pid)
        self.returncode = None

    def poll(self):
        if self.returncode is None:
            code = wintypes.DWORD()
            if _K.GetExitCodeProcess(self.h, ctypes.byref(code)) and code.value != 259:
                self.returncode = code.value
        return self.returncode

    def wait(self, timeout=None):
        _K.WaitForSingleObject(self.h, 0xFFFFFFFF if timeout is None else int(timeout * 1000))
        return self.poll()

    def kill(self):
        if self.poll() is None:
            _K.TerminateProcess(self.h, 1)
