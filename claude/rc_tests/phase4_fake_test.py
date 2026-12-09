"""Phase 4 test of robot_driver against a fake Teensy on a pty (no hardware touched).

Usage: python phase4_fake_test.py <robot_driver> <shim.so> <workdir>
The shim redirects /dev/ttyACMn to <workdir>/fake/ttyACMn.
"""
import json
import os
import select
import struct
import subprocess
import sys
import threading
import time
import tty

import zmq

DRIVER, SHIM, WORK = sys.argv[1:4]
PORT = 4199
ADDR = f"tcp://127.0.0.1:{PORT}"
FAKE_DIR = os.path.join(WORK, "fake")
fails = 0


def check(label, cond, detail=""):
    global fails
    print(f"  CHECK {label}: {'ok' if cond else 'FAIL'} {detail}", flush=True)
    fails += 0 if cond else 1


class FakeTeensy:
    """Answers the Teensy byte protocol: ID, SetRaw0-6, STOP, Acc0-2Wr, Step0-6Wr."""

    def __init__(self):
        self.lock = threading.Lock()
        self.vel = [0] * 7
        self.steps = [0] * 7
        self.packets = 0
        self.id_requests = 0
        self.paused = False
        self.alive = True
        self.master = self.slave = None
        os.makedirs(FAKE_DIR, exist_ok=True)
        self.make_pty()
        threading.Thread(target=self.run, daemon=True).start()

    def make_pty(self):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        link = os.path.join(FAKE_DIR, "ttyACM0")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(os.ttyname(self.slave), link)
        self.buf = b""

    def kill(self):
        """Disappear like a USB reset, then come back on a new pty."""
        with self.lock:
            os.remove(os.path.join(FAKE_DIR, "ttyACM0"))
            os.close(self.master)
            os.close(self.slave)
            self.master = None
        time.sleep(0.5)
        with self.lock:
            self.make_pty()

    def run(self):
        while self.alive:
            m = self.master
            if m is None or self.paused:
                time.sleep(0.01)
                continue
            try:
                r, _, _ = select.select([m], [], [], 0.05)
                if not r:
                    self.buf = b""  # quiet for 50 ms: drop any stale partial packet
                    continue
                with self.lock:
                    if m != self.master:
                        continue
                    data = os.read(m, 4096)
                    self.buf += data
                    while len(self.buf) >= 128:
                        if self.buf[0] != 0xFF:
                            self.buf = self.buf[1:]
                            continue
                        pkt, self.buf = self.buf[:128], self.buf[128:]
                        reply = self.handle(pkt)
                        if reply:
                            os.write(m, reply.ljust(128, b"\0"))
            except OSError:
                time.sleep(0.01)

    def handle(self, pkt):
        self.packets += 1
        out = b""
        for i in range(1, 127, 3):
            c, b0, b1 = pkt[i], pkt[i + 1], pkt[i + 2]
            if c == 0x04:
                self.id_requests += 1
                out += bytes([0x04, 128, 7])
            elif 0x10 <= c <= 0x16:
                self.vel[c - 0x10] = struct.unpack(">h", bytes([b0, b1]))[0]
            elif c == 0x02:
                self.vel = [0] * 7
            elif c in (0xA3, 0xB3, 0xC3):
                out += bytes([c]) + struct.pack(">hhh", 0, 0, -16110)
            elif 0x30 <= c <= 0x36:
                out += bytes([c]) + struct.pack(">i", self.steps[c - 0x30])
        for k in range(7):
            self.steps[k] += self.vel[k] // 100
        return out


ctx = zmq.Context()


def send(cmd, timeout_ms=5000, quiet=False):
    s = ctx.socket(zmq.REQ)
    s.setsockopt(zmq.RCVTIMEO, timeout_ms)
    s.setsockopt(zmq.LINGER, 0)
    s.connect(ADDR)
    name, _, args = cmd.partition(" ")
    if args:
        cmd = name + " " + ",".join(args.split())  # commander arguments are comma-separated
    s.send_string(cmd)
    try:
        r = s.recv_string()
    except zmq.Again:
        r = "<timeout>"
    s.close()
    if not quiet:
        print(f">>> {cmd}\n{r[:300]}", flush=True)
    return r


def status(quiet=True):
    return json.loads(send("RC.status", quiet=quiet))


def nfds(pid):
    return len(os.listdir(f"/proc/{pid}/fd"))


def log_text():
    with open(os.path.join(WORK, "driver.log"), errors="replace") as f:
        return f.read()


fake = FakeTeensy()
with open(os.path.join(WORK, "test.toml"), "w") as f:
    f.write(f'port = "{PORT}"\nIP = "127.0.0.1"\nroll_target = -6400\npitch_target = -700\n'
            'roll_gain = -0.05\npitch_gain = -0.05\n')
env = dict(os.environ, LD_PRELOAD=SHIM, FAKE_TEENSY_DIR=FAKE_DIR,
           TSAN_OPTIONS="halt_on_error=0 second_deadlock_stack=1")
logf = open(os.path.join(WORK, "driver.log"), "w")
prefix = os.environ.get("DRIVER_PREFIX", "").split()
proc = subprocess.Popen(prefix + ["stdbuf", "-oL", "-eL", DRIVER, "test.toml"], cwd=WORK, env=env,
                        stdout=logf, stderr=subprocess.STDOUT)
time.sleep(2)

try:
    print("== manual move before start is refused")
    r = send("RC.move_actuator 0 0.001")
    check("refused, loop not running", "not running" in r)

    print("== one RC.start after RC.stop starts the loop (bug 8)")
    send("RC.stop")
    send("RC.start")
    time.sleep(2)
    fd_running = nfds(proc.pid)
    a = status()
    time.sleep(1)
    b = status()
    rate = b["loop_counter"] - a["loop_counter"]
    check("loop running", rate > 0)
    check("~1000 loops/s", 850 < rate < 1050, f"({rate})")
    check("ROBOT_IDLE", b["gss_state"] == "ROBOT_IDLE")
    p0 = fake.packets
    time.sleep(0.5)
    check("IDLE sends nothing", fake.packets == p0, f"({fake.packets - p0} packets)")

    print("== manual moves go through the robot loop")
    send("RC.move_actuator 1 0.003")
    time.sleep(0.2)
    check("actuator 1 velocity sent", fake.vel[3:6] == [0, 6553, 0], str(fake.vel))
    r = send("RC.move_motor 5 0.0")
    check("bad index refused", "invalid index" in r)
    send("RC.move_actuator 1 0.0")

    print("== translate")
    send("RC.translate 1 1 0 0 0 0 0 0")
    time.sleep(0.5)
    v = list(fake.vel)
    check("x = 1 mm/s -> motors 0, -1891, +1891", v[0] == 0 and v[1] == -1891 and v[2] == 1891, str(v))
    c = status()
    check("ROBOT_TRANSLATE", c["gss_state"] == "ROBOT_TRANSLATE")
    time.sleep(0.5)
    d = status()
    check("step counts change while moving", d["delta_motors"][2] > c["delta_motors"][2],
          f"{c['delta_motors']} -> {d['delta_motors']}")

    print("== velocity clamp (bug 4)")
    send("RC.translate 1 100 0 0 0 0 0 0")  # 100 mm/s, full scale is 15
    time.sleep(0.3)
    v = list(fake.vel)
    check("clamped, not wrapped", v[1] == -32767 and v[2] == 32767, str(v))
    send("RC.stop")
    time.sleep(0.3)
    check("stop -> zero velocities", fake.vel == [0] * 7, str(fake.vel))
    e = status()
    time.sleep(0.5)
    check("step counts stable after stop", status()["delta_motors"] == e["delta_motors"])

    print("== commands from 4 threads while the loop runs")
    errors = []

    def hammer(k):
        cmds = ["RC.status", "RC.translate 1 0.5 0 0 0 0 0 0", "RC.set_gains 0.1 0.1 0 0",
                "RC.receive_ST_angles 0.0001 0.0001 0", "RC.get_movement", "RC.update_offsets 0 0 0 0",
                "RC.set_origin", "RC.stop"]
        for i in range(150):
            r = send(cmds[(i + k) % len(cmds)], quiet=True)
            if r == "<timeout>":
                errors.append(r)

    ts = [threading.Thread(target=hammer, args=(k,)) for k in range(4)]
    a = status()
    [t.start() for t in ts]
    [t.join() for t in ts]
    b = status()
    check("600 commands, no timeouts", not errors, f"({len(errors)} timeouts)")
    check("loop kept running", b["loop_counter"] > a["loop_counter"])
    send("RC.stop")

    print("== Teensy stops reading: writes don't block the loop")
    send("RC.translate 1 0 0 0 0 0 0 0")
    time.sleep(0.3)
    fake.paused = True
    a = status()
    time.sleep(3)
    b = status()
    check("loop runs while the Teensy is stuck", b["loop_counter"] - a["loop_counter"] > 2500,
          f"({b['loop_counter'] - a['loop_counter']} loops in 3 s)")
    fake.paused = False
    time.sleep(0.5)
    p0 = fake.packets
    time.sleep(0.5)
    check("traffic resumes", fake.packets > p0 + 200, f"({fake.packets - p0} packets in 0.5 s)")
    check("no reconnect for a stuck Teensy", "lost the Teensy" not in log_text())

    print("== Teensy lost (USB reset): the loop reconnects, no fd leak")
    ids0 = fake.id_requests
    fake.kill()
    time.sleep(6)
    log = log_text()
    check("loss detected", "lost the Teensy" in log)
    check("watchdog restarted the loop", "restarting it in 2 s" in log)
    check("new ID request", fake.id_requests > ids0)
    a = status()
    time.sleep(0.5)
    b = status()
    check("loop running again", b["loop_counter"] > a["loop_counter"])
    check("still ROBOT_TRANSLATE", b["gss_state"] == "ROBOT_TRANSLATE")
    p0 = fake.packets
    time.sleep(0.5)
    check("traffic on the new link", fake.packets > p0 + 200)
    check("fds same as before the reset", nfds(proc.pid) == fd_running,
          f"({fd_running} -> {nfds(proc.pid)})")

    print("== resonance pause: watchdog warns, doesn't kill")
    send("RC.resonance 1 0 0 0 0 0 0")
    time.sleep(13)
    log = log_text()
    check("stall warning", "has not run for 1 s" in log)
    check("recovered", "running again after" in log)
    check("not restarted", log.count("restarting it in 2 s") == 1)
    send("RC.stop")

    print("== disconnect, then start again")
    send("RC.translate 1 1 0 0 0 0 0 0")
    time.sleep(0.3)
    r = send("RC.disconnect", timeout_ms=10000)
    check("disconnect returns", r != "<timeout>")
    check("zero velocities on disconnect", fake.vel == [0] * 7, str(fake.vel))
    e = status()
    time.sleep(0.5)
    check("ROBOT_DISCONNECT, loop stopped",
          e["gss_state"] == "ROBOT_DISCONNECT" and status()["loop_counter"] == e["loop_counter"])
    r = send("RC.move_motor 0 0.001")
    check("manual move refused after disconnect", "not running" in r)
    send("RC.start")
    t0 = time.time()
    running = False
    while time.time() - t0 < 12 and not running:
        time.sleep(0.5)
        a = status()
        time.sleep(0.2)
        running = status()["loop_counter"] > a["loop_counter"] and fake.id_requests > 0
    check("loop runs after restart", running, f"(after {time.time() - t0:.1f} s)")
    send("RC.disconnect", timeout_ms=10000)
    time.sleep(0.5)
    check("fds back to before start", nfds(proc.pid) < fd_running, f"({nfds(proc.pid)} vs {fd_running} running)")
finally:
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()
    fake.alive = False

log = log_text()
check("no ThreadSanitizer reports", "ThreadSanitizer" not in log,
      f"({log.count('WARNING: ThreadSanitizer')} reports)")
print("priority:", [l for l in log.splitlines() if "priority" in l][:1])
print(f"FAILURES: {fails}")
