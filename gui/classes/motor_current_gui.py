"""GUI side of the motor-current monitoring (local fix 2026-12-08), used by DepAuxControlWidget and
ChiefAuxControlWidget. The levels come from classes/motor_current.py (shared with fsm.py).

Shows the level by the colour of the existing "Motor ... A" label, writes level changes into the
tab's message box, beeps while HIGH (once a minute) or OVER (every check), and pops up one
non-blocking warning window each time the level becomes OVER. The state machine is the one that
stops the robot (RC.stop); this only tells people.
"""
import time

from motor_current import MotorCurrentMonitor, OK, HIGH, OVER, OFF, UNKNOWN

try:
    from PyQt5.QtWidgets import QApplication, QMessageBox
except ImportError:
    print("Please install PyQt5.")
    raise

STYLE = "QLabel {font-size: 20px; font-weight: bold; color: %s}"
COLOURS = {OK: "#ffd740", UNKNOWN: "#ffd740", OFF: "#9e9e9e", HIGH: "#ff9100", OVER: "#ff1744"}
HIGH_BEEP_INTERVAL = 60.0


class MotorCurrentDisplay:
    def __init__(self, widget, label, config, robot_name, window=3):
        self.widget = widget
        self.label = label
        self.robot_name = robot_name
        self.monitor = MotorCurrentMonitor.from_config(config, window=window, over_count=2, max_age=60.0)
        self.colour = None
        self.last_beep = 0.0
        self.box = None

    def add(self, reply):
        """Feed one status reply (dict, JSON string or None) and update the display."""
        now = time.time()
        level = self.monitor.add(reply, now)
        colour = COLOURS.get(level, COLOURS[OK])
        if colour != self.colour:
            self.colour = colour
            self.label.setStyleSheet(STYLE % colour)
        text = self.monitor.describe()
        if self.monitor.changed and level != UNKNOWN:
            self.label.setToolTip(text)
            try:
                self.widget.response_label.append("{}: {}".format(time.strftime("%H:%M:%S"), text))
            except AttributeError:
                pass
        if level == OVER:
            QApplication.beep()
            if self.monitor.changed:
                self._show_box(text)
        elif level == HIGH and (self.monitor.changed or now - self.last_beep > HIGH_BEEP_INTERVAL):
            QApplication.beep()
            self.last_beep = now
        return level

    def _show_box(self, text):
        if self.box is not None:
            self.box.close()
        box = QMessageBox(QMessageBox.Warning, "{} motor current".format(self.robot_name),
                          text + "\n\nThe state machine stops this robot (RC.stop) at this level, but the "
                          "motor drivers keep their holding current until the motor power is switched off.",
                          QMessageBox.Ok, self.widget)
        box.setModal(False)
        box.show()
        self.box = box
