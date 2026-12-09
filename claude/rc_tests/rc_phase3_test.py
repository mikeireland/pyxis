"""Non-moving hardware test for the Phase 3 build (all velocities stay zero)."""
import json
import time
import zmq

ADDR = "tcp://192.168.1.3:4100"
ctx = zmq.Context()
fails = 0


def send(cmd, timeout_ms=5000):
    s = ctx.socket(zmq.REQ)
    s.setsockopt(zmq.RCVTIMEO, timeout_ms)
    s.setsockopt(zmq.LINGER, 0)
    s.connect(ADDR)
    s.send_string(cmd)
    try:
        r = s.recv_string()
    except zmq.Again:
        r = "<timeout>"
    s.close()
    print(f">>> {cmd}\n{r}", flush=True)
    return r


def check(label, cond):
    global fails
    print(f"  CHECK {label}: {'ok' if cond else 'FAIL'}\n", flush=True)
    fails += 0 if cond else 1


def status():
    return json.loads(send("RC.status"))


send("RC.stop")  # before start: the order that used to need two Starts
send("RC.start")  # once
time.sleep(3)
a = status()
time.sleep(1)
b = status()
check("loop running after one start", b["loop_counter"] > a["loop_counter"] > 0)
check("ROBOT_IDLE", b["gss_state"] == "ROBOT_IDLE" and b["loop_status"] == 1)
rate = (b["loop_counter"] - a["loop_counter"])
print(f"  loops in ~1 s: {rate}\n")

send("RC.stop")  # ROBOT_TRANSLATE, zero velocities: reads accelerometers and step counts
time.sleep(3)
c = status()
check("ROBOT_TRANSLATE", c["gss_state"] == "ROBOT_TRANSLATE")
check("step counts read", any(v != 0 for v in c["delta_motors"]))
check("roll near -6400 target", abs(c["roll"] + 6400) < 600)
check("pitch near -700 target", abs(c["pitch"] + 700) < 600)
time.sleep(1)
d = status()
check("step counts stable (not moving)", d["delta_motors"] == c["delta_motors"])
send("RC.get_movement")

send("RC.disconnect", timeout_ms=10000)
time.sleep(1)
e = status()
check("ROBOT_DISCONNECT and loop stopped",
      e["gss_state"] == "ROBOT_DISCONNECT" and status()["loop_counter"] == e["loop_counter"])
print(f"FAILURES: {fails}")
