#!/usr/bin/env python
from __future__ import print_function, division
import json, time
from RawWidget import RawWidget
from battery import BatteryMonitor, OK, LOW, CRITICAL, UNKNOWN # Local fix 2026-12-08
from motor_current_gui import MotorCurrentDisplay # Local fix 2026-12-08: motor-rail current

try:
    from PyQt5.QtWidgets import QPushButton, QHBoxLayout, QLabel, QGridLayout, QApplication, QMessageBox
    from PyQt5.QtSvg import QSvgWidget
    #Edited by Qianhui
    from PyQt5.QtCore import QTimer
except:
    print("Please install PyQt5.")
    raise UserWarning


class DepAuxControlWidget(RawWidget):
    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(DepAuxControlWidget,self).__init__(config,IP,parent)

        # Local fix 2026-12-08: thresholds and smoothing in classes/battery.py (shared with fsm.py).
        # 3 readings at 5 s = the median of the last 15 s; a reading older than 30 s no longer counts.
        self.battery = BatteryMonitor.from_config(config, window=3, max_age=30.0)
        self.voltage_limit = self.battery.warn # kept for anything that still reads it
        self.last_power_attempt = 0.0
        self.last_low_beep = 0.0
        self.critical_box = None
        self.motor_config = config # Local fix 2026-12-08: motor-current thresholds
        self.motor_display = None  # created on the first reading (needs self.Motorcurrent)
        self.full_window.addSpacing(40)

        # LED controls
        LED_layout = QHBoxLayout()
        lbl = QLabel("LED Controls:",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        LED_layout.addWidget(lbl)
        LED_layout.addStretch()
        self.LEDOn_button = QPushButton("LED On", self)
        self.LEDOn_button.setFixedWidth(200)
        self.LEDOn_button.clicked.connect(self.LEDOn_button_func)
        LED_layout.addWidget(self.LEDOn_button)
        LED_layout.addSpacing(50)
        self.LEDOff_button = QPushButton("LED Off", self)
        self.LEDOff_button.setFixedWidth(200)
        self.LEDOff_button.clicked.connect(self.LEDOff_button_func)
        LED_layout.addWidget(self.LEDOff_button)
        LED_layout.addStretch()
        self.full_window.addLayout(LED_layout)

        self.full_window.addSpacing(30)

        # Power status
        Power_hbox = QHBoxLayout()
        lbl = QLabel("Power System Controls:",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Power_hbox.addWidget(lbl)
        Power_hbox.addStretch()
        self.getPower_button = QPushButton("Get Power", self)
        self.getPower_button.setFixedWidth(200)
        self.getPower_button.clicked.connect(self.getPower_func)
        Power_hbox.addWidget(self.getPower_button)
        Power_hbox.addSpacing(50)
        
        # Current and voltage meters
        Power_layout = QGridLayout()
        Power_layout.setColumnMinimumWidth(0,100)
        Power_layout.setRowMinimumHeight(0, 30)
        Power_layout.setRowMinimumHeight(1, 30)
        Power_layout.setColumnMinimumWidth(1,100)
        Power_layout.setColumnMinimumWidth(2,100)
 
        self.PC = QLabel("PC: ")
        self.PC.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Power_layout.addWidget(self.PC,0,0)
        
        self.PCvoltage = QLabel("0.00 V")
        self.PCvoltage.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Power_layout.addWidget(self.PCvoltage,0,1)
        
        self.PCcurrent = QLabel("0.00 A")
        self.PCcurrent.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Power_layout.addWidget(self.PCcurrent,0,2)

        self.Motor = QLabel("Motor: ")
        self.Motor.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Power_layout.addWidget(self.Motor,1,0)
        
        self.Motorvoltage = QLabel("0.00 V")
        self.Motorvoltage.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Power_layout.addWidget(self.Motorvoltage,1,1)
        
        self.Motorcurrent = QLabel("0.00 A")
        self.Motorcurrent.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Power_layout.addWidget(self.Motorcurrent,1,2)
        
        Power_hbox.addLayout(Power_layout)
        
        # Complete setup, add status labels and indicators
        self.LED_status_light = 'assets/red.svg'
        self.LED_status_text = 'No battery reading yet'
        self.LED_svgWidget = QSvgWidget(self.LED_status_light)
        self.LED_svgWidget.setFixedSize(20,20)
        self.LED_status_label = QLabel(self.LED_status_text, self)
        Power_hbox.addWidget(self.LED_svgWidget)
        Power_hbox.addWidget(self.LED_status_label)
        Power_hbox.addStretch()
        
        self.full_window.addLayout(Power_hbox)
        self.full_window.addStretch()
        
        #Edited by Qianhui to add a watchdog timer monitoring the voltage
        self.watchdog_timer = QTimer(self)
        self.watchdog_timer.timeout.connect(self.getPower_func)
        self.watchdog_timer.start(5000)  # Check every 5 seconds 

    """ Ask for server status, updating the power meters as required """
    def ask_for_status(self):
        if (self.socket.connected):
            self.status_light = "assets/green.svg"
            self.svgWidget.load(self.status_light)
            self.status_text = "Socket Connected"
            self.status_label.setText(self.status_text)
            self.getPower_func()
        else:
            self.status_light = "assets/red.svg"
            self.status_text = "Socket Not Connected"
            self.status_label.setText(self.status_text)
            self.svgWidget.load(self.status_light)

    """ Turn LEDs on """
    def LEDOn_button_func(self):
        self.send_to_server("DA.LEDOn")
        print("Sending 'LEDOn' command")

    """ Turn LEDs off """
    def LEDOff_button_func(self):
        self.send_to_server("DA.LEDOff")
        print("Sending 'LEDOff' command")

    """ Get and set the power meters """
    # Local fix 2026-12-08: while the deputy is not answering, ask at most this often (s). Each
    # attempt then costs one 0.3 s reconnect probe (client_socket.py), which freezes the GUI briefly.
    RETRY_DISCONNECTED = 15.0
    LOW_BEEP_INTERVAL = 60.0   # s between beeps while the battery is LOW (CRITICAL beeps every check)

    def getPower_func(self):
        """Read the deputy's power (every 5 s from the watchdog timer, or the Get Power button).

        Local fix 2026-12-08:
        - It used to return at once when the socket was marked disconnected, without sending
          anything, so it never reconnected: a GUI started before the deputy was switched on never
          showed a battery reading (2026-12-08: 1310 x "Socket not connected, cannot get power.").
          Now it sends anyway; client_socket's auto-reconnect probes the server first.
        - Levels OK / LOW / CRITICAL from classes/battery.py on the median of the last readings,
          with thresholds voltage_warn / voltage_critical from port_setup.toml (was a single
          voltage_limit = 10 V, about empty for these batteries)."""
        now = time.time()
        if not self.socket.connected and now - self.last_power_attempt < self.RETRY_DISCONNECTED:
            self.battery.update(now)
            self._show_battery()
            return
        self.last_power_attempt = now
        power_str = self.socket.send_command("DA.reqpower")
        try:
            power_dict = json.loads(power_str)
            pc_v = power_dict["PC_voltage"] / 1000
            self.PCvoltage.setText("{:.2f} V".format(pc_v))
            self.PCcurrent.setText("{:.2f} A".format(power_dict["PC_current"]/1000))
            self.Motorvoltage.setText("{:.2f} V".format(power_dict["Motor_voltage"]/1000))
            self.Motorcurrent.setText("{:.2f} A".format(power_dict["Motor_current"]/1000))
        except (ValueError, TypeError, KeyError):
            power_dict = None
        self.battery.add(power_dict, now)
        self._show_battery()
        # Local fix 2026-12-08: motor-rail current level (colour of the Motor current label, beeps,
        # one warning window when OVER). See classes/motor_current_gui.py.
        if getattr(self, "motor_display", None) is None:
            self.motor_display = MotorCurrentDisplay(self, self.Motorcurrent, getattr(self, "motor_config", {}),
                                                     self.name.replace("DeputyAux", ""))
        self.motor_display.add(power_dict)

    def _show_battery(self):
        level = self.battery.level
        if level == OK:
            light = "assets/green.svg"
        elif level == LOW:
            light = "assets/yellow.svg"
        else:
            light = "assets/red.svg"
        text = self.battery.describe()
        if level == UNKNOWN and self.battery.voltage is None:
            text = "No battery reading (deputy off, or its aux server not answering)"
        if light != self.LED_status_light:
            self.LED_status_light = light
            self.LED_svgWidget.load(light)
        if text != self.LED_status_text:
            self.LED_status_text = text
            self.LED_status_label.setText(text)

        now = time.time()
        if self.battery.changed:
            self.response_label.append("{}: {}".format(time.strftime("%H:%M:%S"), text))
        if level == CRITICAL:
            # Edit by Qianhui: beep when voltage is low. (Must not create a QApplication or sleep:
            # this runs from a timer inside the GUI.)
            QApplication.beep()
            if self.battery.changed:
                self._show_critical_box(text)
        elif level == LOW and (self.battery.changed or now - self.last_low_beep > self.LOW_BEEP_INTERVAL):
            QApplication.beep()
            self.last_low_beep = now

    def _show_critical_box(self, text):
        """One non-blocking warning window each time the battery becomes CRITICAL, so it is seen
        whichever tab is open. The state machine (fsm.py) stops this robot at the same level."""
        if self.critical_box is not None:
            self.critical_box.close()
        box = QMessageBox(QMessageBox.Warning, "{} battery".format(self.name.replace("DeputyAux", "")),
                          text + "\n\nThe state machine stops this robot's star tracker / alignment process "
                          "and its motors at this level.", QMessageBox.Ok, self)
        box.setModal(False)
        box.show()
        self.critical_box = box




