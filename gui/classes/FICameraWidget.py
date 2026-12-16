#!/usr/bin/env python
from __future__ import print_function, division
import json
from BaseFLIRCameraWidget import BaseFLIRCameraWidget
from client_socket import ClientSocket

try:
    from PyQt5.QtWidgets import QPushButton, QHBoxLayout, QLabel, QLineEdit, QMessageBox
    from PyQt5.QtCore import QTimer
except:
    print("Please install PyQt5.")
    raise UserWarning


class FICameraWidget(BaseFLIRCameraWidget):
    TIPTILT_TIMEOUT = 60000 # ms; Local fix 2026-12-08: enable_tiptiltservo can take long to answer

    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(FICameraWidget,self).__init__(config, IP, parent)

        self.numframes_edit.setText("0")

        # Button to enable centroiding
        hbox = QHBoxLayout()
        self.enable_button = QPushButton("Enable Centroiding", self)
        self.enable_button.setCheckable(True)
        self.enable_button.setFixedWidth(200)
        self.enable_button.clicked.connect(self.enable_centroid_loop_button_func)
        hbox.addWidget(self.enable_button)
        self.sidePanel.addLayout(hbox)
        
        # Button to start Dextra tip/tilt servoing
        hbox = QHBoxLayout()
        self.DextraTT_button = QPushButton("Dextra T/T", self)
        self.DextraTT_button.setCheckable(True)
        self.DextraTT_button.setFixedWidth(200)
        self.DextraTT_button.clicked.connect(self.switch_state_button_func)
        hbox.addWidget(self.DextraTT_button)
        self.sidePanel.addLayout(hbox)
        
        # Button to start Sinistra tip/tilt servoing
        hbox = QHBoxLayout()
        self.SinistraTT_button = QPushButton("Sinistra T/T", self)
        self.SinistraTT_button.setCheckable(True)
        self.SinistraTT_button.setFixedWidth(200)
        self.SinistraTT_button.clicked.connect(self.switch_state_button_func)
        hbox.addWidget(self.SinistraTT_button)
        self.sidePanel.addLayout(hbox)

        # 2026-12-16: how the tip/tilt servo is doing
        self.tt_label = QLabel("T/T: off", self)
        self.tt_label.setWordWrap(True)
        self.tt_label.setFixedWidth(290)
        self.sidePanel.addWidget(self.tt_label)
        self.tt_timer = QTimer(self)
        self.tt_timer.timeout.connect(self.tiptilt_poll)
        self.tt_timer.start(self.SEARCH_POLL)

        self.add_search_buttons(config, IP)

        self.feed_window.binning_button.setChecked(False)
        self.feed_window.set_binning()

    def tiptilt_poll(self):
        """Once a second while this tab is on screen: state of the servo, also if it was switched on elsewhere."""
        if not self.isVisible() or not self.Connect_button.isChecked():
            return
        try:
            s = json.loads(self.socket.send_command("FI.tiptilt_status", rcvtimeo=300))
            flag = s["flag"]
        except Exception:   # busy, not answering, or an old server
            return
        self.tiptilt_show(s)
        self.DextraTT_button.setChecked(bool(flag & 1))
        self.SinistraTT_button.setChecked(bool(flag & 2))

    def tiptilt_show(self, s):
        lines = []
        for name in ("Dextra", "Sinistra"):
            d = s[name]
            if not d["on"]:
                continue
            if d["found"] == 0:
                text = "no star (%s), piezos not moving" % (d["why"] or "--")
            else:
                text = "%s, %.1f px from the target" % ("LOCKED" if d["locked"] else "not locked", d["rms_px"])
                if d["found"] < 0.9:
                    text += ", star in only %.0f %% of the images" % (100*d["found"])
                if d["at_limit"] > 0.1:
                    text += ", piezos at the end of their range"
            volts = [v for v in d["volts"] if v is not None]
            lines.append("%s T/T: %s%s" % (name, text, " (%.0f, %.0f V)" % tuple(volts) if len(volts) == 2 else ""))
        if s["flag"] and s["chief_aux_error"]:
            lines.append("Chief Aux server: %s" % s["chief_aux_error"])
        self.tt_label.setText("\n".join(lines) or "T/T: off")

    # ------------------------------------------------------------------------------------------
    # 2026-12-16: spiral search for the star (servers/fi_search/fi_search.py on Navis, port 4140).
    # While both robots track a star, the server turns Sinistra a little at a time along a square
    # spiral until the star shows up on this camera, then puts it on the pixel of the fibre. These
    # buttons only start, pause and stop it and show how it is doing.
    SEARCH_POLL = 1000          # ms
    STEP_ARCMIN = 1.18          # 5 star tracker pixels

    def add_search_buttons(self, config, IP):
        self.search_socket = None
        self.search_last = None     # last state shown
        self.search_seen_running = False
        self.search_told_found = False
        self.search_box = None
        if not config.get("search_port"):
            return
        offset = int(config["port"]) - int(config["port"]) % 10000  # 20000 from outside, see gui_main.py
        self.search_socket = ClientSocket(IP=IP, Port=str(int(config["search_port"]) + offset), auto_reconnect=True)

        hbox = QHBoxLayout()
        hbox.addWidget(QLabel("Star search, rings:", self))
        self.search_rings = QLineEdit("4", self)
        self.search_rings.setFixedWidth(40)
        self.search_rings.setToolTip("4: 81 points, about 4 min; 8: 289 points, 12 min; 13: 729 points, 30 min")
        hbox.addWidget(self.search_rings)
        self.search_button = QPushButton("Start Search", self)
        self.search_button.clicked.connect(self.search_start)
        hbox.addWidget(self.search_button)
        self.sidePanel.addLayout(hbox)
        hbox = QHBoxLayout()
        self.search_pause_button = QPushButton("Pause Search", self)
        self.search_pause_button.clicked.connect(self.search_pause)
        hbox.addWidget(self.search_pause_button)
        self.search_stop_button = QPushButton("Stop Search", self)
        self.search_stop_button.clicked.connect(self.search_stop)
        hbox.addWidget(self.search_stop_button)
        self.sidePanel.addLayout(hbox)
        self.search_label = QLabel("Search: not connected", self)
        self.search_label.setWordWrap(True)
        self.search_label.setFixedWidth(290)
        self.sidePanel.addWidget(self.search_label)

        self.search_timer = QTimer(self)
        self.search_timer.timeout.connect(self.search_poll)
        self.search_timer.start(self.SEARCH_POLL)

    def search_ask(self, command, timeout=400):
        """Reply of the search server as a dict, or None."""
        try:
            reply = json.loads(self.search_socket.send_command(command, rcvtimeo=timeout))
            return reply if isinstance(reply, dict) else None
        except Exception:
            return None

    def search_message(self, title, text):
        """A window that does not block the GUI, and the same text in the message box."""
        self.response_label.append(text)
        if self.search_box is not None:
            self.search_box.close()
        self.search_box = QMessageBox(QMessageBox.Information, title, text, QMessageBox.Ok, self)
        self.search_box.setModal(False)
        self.search_box.show()

    def search_confirm(self, text):
        return QMessageBox.question(self, "Start Search", text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def search_start(self):
        rings = self.read_number(self.search_rings, "rings", int)
        if rings is None:
            return
        if not 0 <= rings <= 13:
            self.response_label.append("Not sent: rings must be 0 to 13.")
            return
        s = self.search_ask("FS.status")
        if s is None:
            self.search_message("Start Search", "The search server on Navis does not answer. Is fi_search.py running?")
            return
        if s.get("running"):
            self.search_message("Start Search", "A search is already running.")
            return
        if not s.get("ready"):
            self.search_message("Start Search", "Not started: %s." % s.get("problem"))
            return
        if not self.search_confirm("Sinistra will turn in small steps, up to %.0f arcminutes around where the star should be, "
                                   "while it goes on tracking. Start?" % (self.STEP_ARCMIN * rings + 1)):
            return
        r = self.search_ask("FS.start %d" % rings, timeout=4000)
        if r is None or not r.get("ok"):
            self.search_message("Start Search", "Not started: %s" % (r or {}).get("message", "no answer"))
            return
        self.search_seen_running = True
        self.search_told_found = False
        self.response_label.append("Search started at star tracker pixel (%.1f, %.1f), %d rings." % (
            r["centre"][0], r["centre"][1], r["rings"]))

    def search_pause(self):
        resume = self.search_pause_button.text() == "Go On"
        r = self.search_ask("FS.resume" if resume else "FS.pause", timeout=2000)
        self.response_label.append("Search: %s" % (r or {}).get("message", "no answer"))

    def search_stop(self):
        r = self.search_ask("FS.stop", timeout=2000)
        if r is None:
            self.search_message("Stop Search", "The search server does not answer. To stop Sinistra, press Stop on its "
                                "robot tab: the search cannot move it once it is not tracking.")
            return
        self.response_label.append("Search: %s" % r.get("message"))

    def search_poll(self):
        # Once a second while this tab is on screen or a search is running.
        if not (self.isVisible() or self.search_seen_running):
            return
        s = self.search_ask("FS.status", timeout=300)
        if s is None:
            self.search_label.setText("Search: server not answering")
            return
        state, running = s.get("state", "?"), bool(s.get("running"))
        text = "Search: %s" % state
        hold = s.get("hold") if state == "HOLDING" else None
        if hold:
            e = hold.get("error_px")
            text += " for %.0f s, %s from the target" % (hold.get("seconds", 0),
                    "%.0f px" % ((e[0]**2 + e[1]**2)**0.5) if e else "--")
            if (s.get("fine") or {}).get("on"):
                text += " without the piezos (fine lock on)"
        elif running and s.get("points"):
            text += " %d/%d, %.0f s" % (s.get("point", 0), s["points"], s.get("seconds", 0))
        if s.get("note"):
            text += "\n" + s["note"]
        if not running and not s.get("ready"):
            text += "\nNot ready: %s" % s.get("problem")
        self.search_label.setText(text)
        self.search_button.setEnabled(not running)
        self.search_stop_button.setEnabled(running)
        self.search_pause_button.setEnabled(running)
        self.search_pause_button.setText("Go On" if running and s.get("paused") else "Pause Search")
        if running:
            self.search_seen_running = True
            if state == "HOLDING" and not self.search_told_found:
                self.search_told_found = True
                r = s.get("result") or {}
                ref = r.get("ref_pix") or [0, 0]
                self.search_message("Star search: FOUND", "The star is on the Fiber Injection camera. New star tracker pixel: "
                                    "(%.1f, %.1f). The search server now keeps it on the target pixel until you press Stop "
                                    "Search." % (ref[0], ref[1]))
        elif self.search_seen_running:
            self.search_seen_running = False
            self.search_message("Star search: %s" % state, "%s: %s" % (state, s.get("note", "")))

    """ Edited function to run the camera"""
    def run_camera(self):
        if self.Connect_button.isChecked():
            if self.run_button.isChecked():
                self.run_button.setText("Stop Camera")
                print("Starting Camera")
                num_frames = str(self.numframes_edit.text())
                self.send_to_server("%s.start %s,%s"%(self.prefix,num_frames,self.coadd_flag))
            else:
                self.run_button.setText("Start Camera")
                print("Stopping Camera")
                self.send_to_server("%s.stop"%self.prefix, rcvtimeo=self.SLOW_TIMEOUT)
                self.DextraTT_button.setChecked(False)
                self.SinistraTT_button.setChecked(False)
        else:
            self.run_button.setChecked(False)
            print("CAMERA NOT CONNECTED")

    """ Function to determine which, if any, tip/tilt servos should be run (based on the buttons pressed)"""
    def switch_state_button_func(self):
        if self.Connect_button.isChecked():
            if self.run_button.isChecked():  
                # Local fix 2026-12-08: pass the 60 s timeout per command. Setting
                # self.socket.client.RCVTIMEO by hand was overridden to 1 s by send_command,
                # and after a timeout the socket is closed, so the reset line crashed (ZMQError).
                if self.DextraTT_button.isChecked():
                    if self.SinistraTT_button.isChecked():
                        # RUN BOTH SERVOS
                        self.send_to_server("FI.enable_tiptiltservo 3", rcvtimeo=self.TIPTILT_TIMEOUT)
                        print("Beginning Combined Tip/Tilt Servo Mode")
                    else:
                        # RUN ONLY DEXTRA SERVO
                        self.send_to_server("FI.enable_tiptiltservo 1", rcvtimeo=self.TIPTILT_TIMEOUT)
                        print("Beginning Dextra Tip/Tilt Servo Mode")
                elif self.SinistraTT_button.isChecked():
                    # RUN ONLY SINISTRA SERVO
                    self.send_to_server("FI.enable_tiptiltservo 2", rcvtimeo=self.TIPTILT_TIMEOUT)
                    print("Beginning Sinistra Tip/Tilt Servo Mode")
                else:
                    # DON'T RUN THE SERVOS
                    self.send_to_server("FI.enable_tiptiltservo 0", rcvtimeo=self.TIPTILT_TIMEOUT)
                    print("Beginning Acquisition Mode")
            else:
                self.DextraTT_button.setChecked(False)
                self.SinistraTT_button.setChecked(False)
                print("CAMERA NOT RUNNING")
        else:
            self.DextraTT_button.setChecked(False)
            self.SinistraTT_button.setChecked(False)
            print("CAMERA NOT CONNECTED")

    """ Function to enable centroiding (NOT SERVO!) """
    def enable_centroid_loop_button_func(self):
        if self.Connect_button.isChecked():       
            if self.enable_button.isChecked():
                self.enable_button.setText("Disable centroiding")
                self.send_to_server("FI.enable_centroiding 1")
                print("Enabling Centroiding")
            else:
                self.enable_button.setText("Enable centroiding")
                self.send_to_server("FI.enable_centroiding 0")
                print("Disabling Centroiding")
        else:
            self.enable_button.setChecked(False)
            print("CAMERA NOT CONNECTED")
