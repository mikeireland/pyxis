"""
The Robot Control tab's X/Y/Z/roll/pitch/yaw/goniometer buttons and keys on a robot that tracks a star (2026-12-18),
against the simulated robot controller of world.py (a port of robotThread.cpp / robotControllerServerFuncs.cpp, on
127.0.0.1). No window is shown (Qt offscreen). Never talks to the robots.

    python -u test_jog.py

While the robot tracks (ROBOT_TRACK, ST_SLEW_CLOSE) a jog press sends RC.track with the velocity and the release
RC.track with zeros: it moves and goes on tracking. Yaw, goniometer, roll and pitch are refused while it tracks, and
their release sends nothing (it used to send RC.translate, the Stop). While it levels or slews nothing is sent. A
robot that does not track gets what it always got: RC.translate on the press; Stop and the Level command on the release.

The Stop button of a deputy (2026-12-18): first the Stop to the robot, then stop_CMalign and stop_range to the state
machine (here a stand-in that notes them), so that its pupil alignment and a move to a set distance do not set it
moving again. Not on Navis, not when a jog button is let go; a state machine that does not answer delays nothing but
itself, and the tab says so.
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "gui", "classes"))

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtGui import QKeyEvent  # noqa: E402
from PyQt5.QtCore import QEvent  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

import world  # noqa: E402

failures = []


def check(ok, what):
    print("%s  %s" % ("PASS" if ok else "FAIL", what), flush=True)
    if not ok:
        failures.append(what)


class Recorder(world.RC):
    """The simulated robot controller, noting every command but the status questions."""

    def __init__(self):
        self.got = []
        super().__init__()

    def handle(self, m):
        if not m.startswith("RC.status") and not m.startswith("RC.get_movement"):
            self.got.append(m)
        return super().handle(m)


class FakeFSM(world.Server):
    """Stands in for the state machine (gui/fsm.py): notes each command and answers as it does to stop_CMalign and
    stop_range (str(None))."""

    def __init__(self):
        self.got = []
        super().__init__()

    def handle(self, m):
        self.got.append(m)
        return "None"


def when(server, command):
    """When the server last got this command, or None."""
    return next((t for t, m in reversed(list(server.seen)) if m == command), None)


def main():
    app = QApplication([])  # noqa: F841  (kept: the widgets need it alive)
    rc = Recorder()
    rc.handle("RC.start")
    os.chdir(os.path.join(REPO, "gui"))     # the widget loads assets/*.svg from there
    from RobotControlWidget import RobotControlWidget
    w = RobotControlWidget({"name": "SinistraRobotControl", "port": str(rc.port), "prefix": "RC", "description": "simulated"}, IP="127.0.0.1")
    w.status_timer.stop()
    w.Robot_Y_edit.setText("5")

    def press(button):
        rc.got.clear()
        button.pressed.emit()
        time.sleep(0.3)
        button.released.emit()
        time.sleep(0.3)
        return list(rc.got)

    # tracking a star: closed loop
    rc.handle("RC.track 1,0,0,0,0,0,0,0")
    rc.handle("RC.set_st 3")
    got = press(w.Robot_Y_R_button)
    check(got == ["RC.track 1,0,5.0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0"], "Y while tracking: RC.track there and back %s" % got)
    check(rc.state == 4 and rc.st == 3, "still tracking (ROBOT_TRACK, ST_SLEW_CLOSE)")
    w.Robot_X_edit.setText("3")
    got = press(w.Robot_X_L_button)
    check(got == ["RC.track 1,-3.0,0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0"] and rc.state == 4, "X while tracking %s" % got)
    for b, name in ((w.Robot_yaw_L_button, "yaw"), (w.Robot_gon_R_button, "goniometer"), (w.Robot_roll_L_button, "roll"),
                    (w.Robot_pitch_R_button, "pitch")):
        got = press(b)
        check(got == [] and rc.state == 4 and rc.st == 3, "%s while tracking: nothing sent, tracking goes on %s" % (name, got))
    check("Not sent: SinistraRobotControl tracks a star" in w.response_label.toPlainText(), "and the tab says why")
    w.Robot_Y_edit.setText("fast")
    got = press(w.Robot_Y_L_button)
    check(got == [] and rc.state == 4, "a speed that is not a number: nothing sent, also on the release %s" % got)
    w.Robot_Y_edit.setText("5")

    # keys: the repeats of a key held down send nothing more
    w.setFocus()
    rc.got.clear()
    for auto in (False, True, True):
        QApplication.sendEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_W, Qt.NoModifier, "w", auto))
        if auto:
            QApplication.sendEvent(w, QKeyEvent(QEvent.KeyRelease, Qt.Key_W, Qt.NoModifier, "w", auto))
    QApplication.sendEvent(w, QKeyEvent(QEvent.KeyRelease, Qt.Key_W, Qt.NoModifier, "w", False))
    time.sleep(0.3)
    check(rc.got == ["RC.track 1,0,-5.0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0"] and rc.state == 4,
          "key W held while tracking: one RC.track, one stop of the translation %s" % rc.got)

    # levelling / slewing: nothing
    rc.target = [1e9, 0.0]                  # a blind slew in yaw that goes on for a while
    rc.handle("RC.track 1,0,0,0,0,0,-3600,0")
    rc.handle("RC.set_st 2")
    got = press(w.Robot_Y_R_button)
    check(got == [] and rc.state == 4 and rc.st == 2, "Y during a blind slew: nothing sent %s" % got)

    # not tracking: as always
    rc.handle("RC.stop")
    got = press(w.Robot_Y_R_button)
    check(got == ["RC.translate 1,0,5.0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"],
          "Y while not tracking: RC.translate, then Stop and the Level button's command, as before %s" % got)
    got = press(w.Robot_yaw_L_button)
    check(len(got) == 3 and got[0].startswith("RC.translate 1,0,0,0,0,0,") and got[1] == "RC.translate 1,0,0,0,0,0,0,0",
          "yaw while not tracking: as before %s" % got)

    # 2026-12-18: the Stop button of a deputy also stops what the state machine would set it moving with again
    fsm = FakeFSM()
    config = {"port": str(rc.port), "prefix": "RC", "description": "simulated", "FSM_address": "tcp://127.0.0.1:%d" % fsm.port}
    ws = RobotControlWidget(dict(config, name="SinistraRobotControl"), IP="127.0.0.1")
    ws.status_timer.stop()
    ws.Robot_Y_edit.setText("5")
    rc.handle("RC.track 1,0,0,0,0,0,0,0")
    rc.handle("RC.set_st 3")
    rc.got.clear()
    ws.stop_button.click()
    check(rc.got == ["RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"] and rc.state == 2,
          "Stop on Sinistra: the robot stops, as before %s" % rc.got)
    check(fsm.got == ["stop_CMalign Sinistra", "stop_range Sinistra"],
          "and its pupil alignment and move to a set distance are stopped (state machine) %s" % fsm.got)
    t_rc, t_fsm = when(rc, "RC.translate 0,0,0,0,0,0,0,0"), when(fsm, "stop_CMalign Sinistra")
    check(t_rc is not None and t_fsm is not None and t_rc < t_fsm, "the robot first, then the state machine")
    check("Its pupil alignment and any move to a set distance are stopped too" in ws.response_label.toPlainText(),
          "the tab says so")
    fsm.got.clear()
    got = press(ws.Robot_Y_R_button)
    check(len(got) == 3 and got[1] == "RC.translate 1,0,0,0,0,0,0,0" and fsm.got == [],
          "a jog button let go (not tracking): the Stop to the robot, nothing to the state machine %s" % fsm.got)
    wn = RobotControlWidget(dict(config, name="NavisRobotControl"), IP="127.0.0.1")
    wn.status_timer.stop()
    wn.stop_button.click()
    check(fsm.got == [], "Stop on Navis: nothing to the state machine %s" % fsm.got)

    fsm.silent(6.0)                         # the state machine does not answer
    rc.got.clear()
    t0 = time.time()
    ws.stop_button.click()
    took = time.time() - t0
    check(rc.got[:1] == ["RC.translate 1,0,0,0,0,0,0,0"] and took < ws.FSM_STOP_TIMEOUT_MS / 1000.0 + 1.0,
          "state machine silent: the robot is stopped all the same; the tab waits %.1f s" % took)
    check("the state machine did not confirm 'stop_CMalign Sinistra'" in ws.response_label.toPlainText(),
          "and the tab says that the alignment may not be stopped")
    time.sleep(max(0.0, t0 + 6.5 - time.time()))
    fsm.got.clear()
    ws.stop_button.click()
    check(fsm.got == ["stop_CMalign Sinistra", "stop_range Sinistra"], "it answers again: the next Stop reaches it %s" % fsm.got)
    fsm.quit = True

    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    rc.quit = True
    return len(failures)


if __name__ == "__main__":
    os._exit(main())
