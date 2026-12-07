#!/usr/bin/env python3
"""Battery guard for a deputy (Dextra / Sinistra): shut the computer down cleanly before the
battery runs out. Added 2026-12-08.

Why: nothing else acts on the deputy battery. The GUI only beeps (and only while it is open), the
state machine on Navis stops the robot at voltage_critical but cannot switch the deputy off, and
when the LiFePO4 battery's own protection cuts the power the computer just dies (files being
written can be damaged).

What it does, every --interval seconds:
  1. asks the local deputy aux server for DA.reqpower (the same reading the GUI shows);
  2. takes the median PC_voltage of the last --window valid readings;
  3. if that median stays below --shutdown-below for --hold seconds:
       sends RC.stop to the local robot controller (all velocities to zero), writes a wall message,
       and runs "shutdown -h +<--delay-min>" (needs root: run it from the systemd unit);
  4. if the median comes back above --shutdown-below + 0.2 V before then (battery swapped),
     it cancels the shutdown ("shutdown -c").
If the aux server does not answer or gives an implausible value (e.g. 0 when its Teensy is not
found), nothing is done: no reading is never a reason to shut down. That also means this guard
does nothing while the aux server is down.

Thresholds are in volts as the aux board reads them (PC_voltage). On 2026-12-08 the battery
terminals read about 0.36 V more. Default --shutdown-below 11.7 V = battery about 12.05 V, below
the state machine's voltage_critical (12.0 V reading), which stops the robot first.

Test without touching anything: --dry-run (logs what it would do), --once (one reading).
"""
import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import time

try:
    import zmq
except ImportError:
    print("battery_guard: needs pyzmq (the same python as the plate solver has it)", file=sys.stderr)
    raise

# Which ports belong to which deputy (gui/port_setup.toml).
PORTS = {"dextra": (4201, 4200), "sinistra": (4301, 4300)}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def ask(ctx, port, command, timeout_ms=2000):
    """One request on a fresh REQ socket (a REQ socket that timed out cannot be reused). None on failure."""
    s = ctx.socket(zmq.REQ)
    s.setsockopt(zmq.LINGER, 0)
    s.setsockopt(zmq.RCVTIMEO, timeout_ms)
    s.setsockopt(zmq.SNDTIMEO, timeout_ms)
    try:
        s.connect("tcp://127.0.0.1:%d" % port)
        s.send_string(command)
        return s.recv_string()
    except zmq.ZMQError:
        return None
    finally:
        s.close()


def reading(reply):
    """PC voltage (V) from a DA.reqpower reply, or None if missing or implausible."""
    try:
        v = float(json.loads(reply)["PC_voltage"]) / 1000.0
    except (TypeError, ValueError, KeyError):
        return None
    return v if 5.0 <= v <= 20.0 else None


def run(cmd, dry_run):
    if dry_run:
        log("DRY RUN, would run: " + " ".join(cmd))
        return 0
    try:
        return subprocess.call(cmd)
    except OSError as e:
        log("could not run %s: %s" % (cmd[0], e))
        return -1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--robot", default=socket.gethostname().lower(), help="dextra or sinistra (default: hostname)")
    p.add_argument("--aux-port", type=int, help="deputy aux server port (default from --robot)")
    p.add_argument("--rc-port", type=int, help="robot controller port (default from --robot)")
    p.add_argument("--shutdown-below", type=float, default=11.7, help="V, aux-board reading (default 11.7)")
    p.add_argument("--hold", type=float, default=120.0, help="s the median must stay below before acting (default 120)")
    p.add_argument("--interval", type=float, default=10.0, help="s between readings (default 10)")
    p.add_argument("--window", type=int, default=6, help="readings in the median (default 6)")
    p.add_argument("--delay-min", type=int, default=1, help="minutes between the warning and the power-off (default 1)")
    p.add_argument("--dry-run", action="store_true", help="only log, never stop the robot or shut down")
    p.add_argument("--once", action="store_true", help="take one reading, print it and exit")
    a = p.parse_args(argv)

    robot = a.robot.split(".")[0]
    aux_port, rc_port = PORTS.get(robot, (None, None))
    aux_port = a.aux_port or aux_port
    rc_port = a.rc_port or rc_port
    if aux_port is None or rc_port is None:
        p.error("unknown robot %r: give --aux-port and --rc-port" % robot)

    ctx = zmq.Context()
    if a.once:
        r = ask(ctx, aux_port, "DA.reqpower")
        print("reply:", r)
        print("PC voltage (V):", reading(r))
        return 0

    log("battery guard for %s: aux port %d, robot controller port %d; shut down if the median of %d "
        "readings stays below %.2f V for %.0f s%s" % (robot, aux_port, rc_port, a.window, a.shutdown_below,
                                                     a.hold, " (DRY RUN)" if a.dry_run else ""))
    if not a.dry_run and os.geteuid() != 0:
        log("WARNING: not running as root, 'shutdown' will probably fail. Use the systemd unit.")

    values = []
    below_since = None
    shutdown_pending = False
    last_no_reading_log = 0.0
    last_status_log = 0.0
    while True:
        t0 = time.time()
        v = reading(ask(ctx, aux_port, "DA.reqpower"))
        if v is None:
            if t0 - last_no_reading_log > 600:
                log("no valid reading from the aux server on port %d (nothing done)" % aux_port)
                last_no_reading_log = t0
        else:
            values = (values + [v])[-a.window:]
        med = statistics.median(values) if len(values) == a.window else None
        if t0 - last_status_log > 600 and med is not None:
            log("median reading %.3f V" % med)
            last_status_log = t0

        if med is not None and v is not None:
            if med < a.shutdown_below:
                if below_since is None:
                    below_since = t0
                    log("median %.3f V below %.2f V; shutting down if it stays there for %.0f s"
                        % (med, a.shutdown_below, a.hold))
                elif not shutdown_pending and t0 - below_since >= a.hold:
                    msg = ("Pyxis %s battery low (aux reading %.2f V, below %.2f V for %.0f s): "
                           "stopping the robot and shutting down in %d min. Swap the battery."
                           % (robot, med, a.shutdown_below, t0 - below_since, a.delay_min))
                    log(msg)
                    r = None if a.dry_run else ask(ctx, rc_port, "RC.stop")
                    log("RC.stop -> %r" % r if not a.dry_run else "DRY RUN, would send RC.stop")
                    run(["wall", msg], a.dry_run)
                    rc = run(["/sbin/shutdown", "-h", "+%d" % a.delay_min, msg], a.dry_run)
                    shutdown_pending = rc == 0
                    if not shutdown_pending:
                        log("shutdown command failed (%s); trying again next reading" % rc)
            elif med >= a.shutdown_below + 0.2:
                if below_since is not None:
                    log("median %.3f V back above %.2f V" % (med, a.shutdown_below + 0.2))
                below_since = None
                if shutdown_pending:
                    log("battery recovered: cancelling the shutdown")
                    run(["/sbin/shutdown", "-c", "Pyxis battery guard: battery recovered"], a.dry_run)
                    shutdown_pending = False
        time.sleep(max(0.0, a.interval - (time.time() - t0)))


if __name__ == "__main__":
    sys.exit(main())
