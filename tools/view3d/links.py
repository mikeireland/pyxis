"""Talking to the Pyxis servers: addresses, one request at a time, and this program's own list of allowed commands.

Written after pyxis_panel/net.py (Setup, Link), which is not imported: that folder stays untouched.
Every command goes through the list its Link was made with: anything that is not on it is refused before it is sent.
The state program and the camera program have lists that only read, so they cannot make a robot move, whatever a
bug or a page asks for. The command program (view_command.py) has one more list from 2026-12-20, JOG_COMMANDS: the
X, Y, Z jog of the Robots panel, the only robot commands it sends itself (Track and Stop go through star_to_fibre.py),
and from 2026-12-21 LIMIT_COMMANDS: the baseline limits it sets in the state machine (they move nothing).
"""
import json
import os
import re
import time
import tomllib

import zmq

HERE = os.path.dirname(os.path.abspath(__file__))

# The state program (view_state.py) may only send these (plan 4.1). All of them only read.
STATE_COMMANDS = re.compile(
    r"^(RC\.status|PS\.status|PS\.solve_result|PS\.sim_status"
    r"|fsm_status (CM|ST)|range_status|power_status|motor_status|baseline_limits"
    r"|CM\.status|CM\.getDistance|CM\.getAlignmentError [-+0-9.eE]+, [-+0-9.eE]+, \{[^{}]*\}, \{[^{}]*\}"
    r"|TS\.getCoordinates|TS\.getTargetName|FS\.status"
    r"|FI\.status|FI\.get_target_position [12]|FI\.tiptilt_status|FI\.getparams"
    r"|(CST|FST|SC)\.status)$")

# The picture program (view_cams.py): only the cameras' status and their latest picture.
CAMERA_COMMANDS = re.compile(r"^((CST|FST|CM|FI|SC)\.status|(CST|FST|CM|FI|SC)\.getlatestimage \d+,\d+)$")


# The command program's jog (view_command.py, 2026-12-20), and nothing else: the status, the height
# (RC.get_movement), RC.stop, and a translation along one of X, Y, Z (the first three velocity fields) with RC.track
# (the robot tracks and goes on tracking) or RC.translate, written as the GUI writes them (str(float)), at most
# HARD_MAX_MM_S, the rest zero; and the GUI's command after a translation (RC.translate 0,...). No turning, no tilting.
HARD_MAX_MM_S = 5.0
_V = r"(0|-?\d\.\d)"          # 0, or one digit and one decimal: how -5.0 ... 5.0 are written


class _JogCommands(object):
    """Like a compiled pattern (match), with two more conditions the pattern cannot say well: at most one of the
    three velocities is not zero, and none is above HARD_MAX_MM_S (fixed here: no config can raise it)."""
    pattern = re.compile(r"^(RC\.status|RC\.get_movement|RC\.stop"
                         r"|RC\.(track|translate) 1,%s,%s,%s,0,0,0,0"
                         r"|RC\.translate 0,0,0,0,0,0,0,0)$" % (_V, _V, _V))

    def match(self, command):
        m = self.pattern.fullmatch(command)       # also no newline at the end
        if m is None or m.group(2) is None:
            return m
        v = [float(m.group(k)) for k in (3, 4, 5)]
        if sum(1 for x in v if x != 0.0) > 1 or max(abs(x) for x in v) > HARD_MAX_MM_S:
            return None
        return m


JOG_COMMANDS = _JogCommands()

# 2026-12-21: the command program sets the baseline limits of a deputy in the state machine (gui/fsm.py
# set_baseline_limits): the distance from Navis it must stay within, its board. This moves nothing; it reads them back.
LIMIT_COMMANDS = re.compile(r"^(baseline_limits|set_baseline_limits (Sinistra|Dextra) \d{3,4}(\.\d)? \d{3,4}(\.\d)?)$")


class NotAllowed(Exception):
    pass


def load_config(path=None):
    path = path or os.environ.get("PYXIS_VIEW_CONFIG") or os.path.join(HERE, "view3d_config.toml")
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg["_path"] = path
    for k in ("port_setup", "pyxis_repo", "panel_status", "python"):    # relative: to this folder; ~: the user's home
        if cfg.get(k):
            cfg[k] = os.path.normpath(os.path.join(HERE, os.path.expanduser(cfg[k])))
    saved = os.path.join(os.path.dirname(path), "saved.json")
    try:
        with open(saved, encoding="utf-8") as f:
            cfg["_saved"] = json.load(f)
    except (OSError, ValueError):
        cfg["_saved"] = {}
    return cfg


def save_setting(cfg, key, value):
    """Values set in the window (the baseline): saved.json beside the config, kept for the next start."""
    path = os.path.join(os.path.dirname(cfg["_path"]), "saved.json")
    s = dict(cfg.get("_saved") or {})
    s[key] = value
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(path + ".tmp", path)
    cfg["_saved"] = s


def run_file(fake=None):
    """Where the guard of a tracking run started from the window writes its state (in logs/). A simulated Pyxis
    (--fake: a dry run or a test) has its own file for each simulated world, so that it never finds, and never stops,
    a run of the real robots or of another simulation (2026-12-18: a dry run found a test's run)."""
    if not fake:
        return "view_command_run.json"
    import hashlib
    return "view_command_run_test_%s.json" % hashlib.sha1(str(fake).encode("utf-8")).hexdigest()[:8]


def roster(cfg, status=None):
    """Robots in order with their status: [(name, 'active'|'repair'|'absent')]. Never 'three' or 'two' anywhere else."""
    out = []
    for name in ("Navis", "Sinistra", "Dextra"):
        s = (cfg.get("robots") or {}).get(name, "absent")
        if s not in ("active", "repair", "absent"):
            s = "absent"
        if status is None or s == status:
            out.append((name, s))
    return out


def active(cfg):
    return [n for n, _ in roster(cfg, "active")]


class Setup:
    """Addresses from port_setup.toml. Keys: 'Navis.RC', 'Sinistra.PS', 'Sinistra.ST' (its star tracker camera),
    'FSM', 'TS', 'FS', 'FI', 'SC', 'CM.Sinistra' (the coarse metrology camera on Navis that looks at Sinistra)."""

    def __init__(self, cfg, port_setup=None, require_local=False):
        self.cfg = cfg
        path = port_setup or os.environ.get("PYXIS_VIEW_PORT_SETUP") or cfg["port_setup"]
        with open(path, "rb") as f:
            ps = tomllib.load(f)
        self.port_setup = path
        self.ps = ps
        ip = ps["Pyxis"]["IP"]
        nav = ps["Navis"]
        self.robots = active(cfg)
        self.deputy = cfg.get("deputy", "Sinistra")
        self.addr = {"FSM": (ip["FSM"], int(ip["FSM_port"])),
                     "TS": (ip["Navis"], int(nav["TargetControl"]["port"])),
                     "FI": (ip["Navis"], int(nav["FiberInjection"]["port"])),
                     "SC": (ip["Navis"], int(nav["ScienceCamera"]["port"]))}
        sp = nav["FiberInjection"].get("search_port")
        if sp:
            self.addr["FS"] = (ip["Navis"], int(sp))
        self.cm = {}
        for r in self.robots:
            self.addr[r + ".RC"] = (ip[r], int(ps[r]["RobotControl"]["port"]))
            self.addr[r + ".PS"] = (ip[r], int(ps[r]["PlateSolver"]["port"]))
            self.addr[r + ".ST"] = (ip[r], int(ps[r]["StarTracker"]["port"]))
            if r != "Navis" and (r + "CoarseMet") in nav:
                c = nav[r + "CoarseMet"]
                self.addr["CM." + r] = (ip["Navis"], int(c["port"]))
                self.cm[r] = {"beta": float(c["beta"]), "gamma": float(c["gamma"]), "x0": [float(v) for v in c["x0"]],
                              "alpha_c": [float(v) for v in c["alpha_c"]]}
        if require_local:
            bad = sorted("%s %s" % (k, a[0]) for k, a in self.addr.items() if a[0] != "127.0.0.1")
            if bad:
                raise ValueError("test mode: every address must be 127.0.0.1, these are not: " + ", ".join(bad))

    def align_command(self, deputy):
        c = self.cm[deputy]
        return "CM.getAlignmentError %s, %s, %s, %s" % (
            c["beta"], c["gamma"], json.dumps({"x": c["x0"][0], "y": c["x0"][1]}), json.dumps({"x": c["alpha_c"][0], "y": c["alpha_c"][1]}))

    def fi_index(self, deputy):
        return {"Dextra": 1, "Sinistra": 2}[deputy]


_ctx = zmq.Context.instance()


class Link:
    """One REQ connection, used by one thread only. A request without an answer in time is dropped together with
    the socket and the next one opens a new socket: commands never pile up at a busy server."""

    def __init__(self, addr, allowed):
        self.url = "tcp://%s:%d" % tuple(addr)
        self.allowed = allowed
        self.sock = None
        self.last_rtt = None

    def _open(self):
        self.sock = _ctx.socket(zmq.REQ)
        self.sock.setsockopt(zmq.LINGER, 0)
        self.sock.connect(self.url)

    def close(self):
        if self.sock is not None:
            self.sock.close(0)
            self.sock = None

    def ask(self, command, timeout=1.0, cancel=None):
        """The reply as text, or None. Refuses (NotAllowed) anything that is not on this program's list."""
        if not self.allowed.match(command):
            raise NotAllowed(command)
        if self.sock is None:
            self._open()
        t0 = time.monotonic()
        try:
            self.sock.send_string(command, zmq.NOBLOCK)
            end = t0 + timeout
            while True:
                left = end - time.monotonic()
                if left <= 0 or (cancel is not None and cancel.is_set()):
                    self.close()
                    return None
                if self.sock.poll(int(max(1, min(left, 0.05) * 1000))):
                    reply = self.sock.recv_string(zmq.NOBLOCK)
                    self.last_rtt = time.monotonic() - t0
                    return reply
        except zmq.ZMQError:
            self.close()
            return None


def as_json(reply):
    """The reply as a dict; None for no reply, text, or an error from the server."""
    if reply is None:
        return None
    try:
        d = json.loads(reply)
    except ValueError:
        return None
    if isinstance(d, str):          # some servers send a JSON string that holds JSON
        try:
            d = json.loads(d)
        except ValueError:
            return None
    if not isinstance(d, dict) or set(d) == {"error"}:
        return None
    return d


def as_text(reply):
    if reply is None:
        return None
    try:
        d = json.loads(reply)
    except ValueError:
        return reply.strip()
    if isinstance(d, dict):
        return str(d.get("camstate", d))
    return str(d).strip()


def read_shared(path):
    """The text of a file, opened so that its writer can still replace it meanwhile (the panel writes status.json with
    os.replace, which fails on Windows while another program holds the file open the usual way)."""
    if os.name != "nt":
        with open(path, encoding="utf-8") as f:
            return f.read(), os.path.getmtime(path)
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = wintypes.HANDLE
    h = k.CreateFileW(str(path), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None)   # GENERIC_READ, share all, OPEN_EXISTING
    if h == wintypes.HANDLE(-1).value or h is None:
        raise OSError("cannot open %s" % path)
    try:
        mtime = os.path.getmtime(path)
        chunks = []
        buf = ctypes.create_string_buffer(65536)
        n = wintypes.DWORD()
        while k.ReadFile(h, buf, 65536, ctypes.byref(n), None) and n.value:
            chunks.append(buf.raw[:n.value])
        return b"".join(chunks).decode("utf-8", "replace"), mtime
    finally:
        k.CloseHandle(h)


def parse_fsm_states(reply):
    """"{'Dextra': <CoarseMetState.STOP: 4>, ...}" -> {'Dextra': 'STOP', ...}"""
    if not reply:
        return None
    out = dict(re.findall(r"'(\w+)': <\w+\.(\w+): -?\d+>", reply))
    return out or None
