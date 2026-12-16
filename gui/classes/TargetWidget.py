#!/usr/bin/env python
from __future__ import print_function, division
from conversion import RaDecDot
from astroquery.simbad import Simbad
from RawWidget import RawWidget
import numpy as np
import json

try:
    from PyQt5.QtWidgets import QPushButton, QHBoxLayout, QLabel, QLineEdit
    from PyQt5.QtCore import QTimer
except:
    print("Please install PyQt5.")
    raise UserWarning


class TargetWidget(RawWidget):
    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(TargetWidget,self).__init__(config,IP,parent)

        # Line edit to send a command to SIMBAD
        hbox = QHBoxLayout()
        lbl = QLabel('Command to SIMBAD: ', self)
        self.SIMBAD_line_edit = QLineEdit("")
        self.SIMBAD_line_edit.returnPressed.connect(self.send_to_SIMBAD)
        self.SIMBAD_submit_button = QPushButton("Submit", self)
        self.SIMBAD_submit_button.clicked.connect(self.send_to_SIMBAD)
        hbox.addWidget(lbl)
        hbox.addWidget(self.SIMBAD_line_edit)
        hbox.addWidget(self.SIMBAD_submit_button)
        # Local fix 2026-12-09 (evening): pick the target from a star tracker image (StarPicker.py).
        # gui_main.py passes the plate solver and star tracker addresses as config["star_trackers"].
        self.star_trackers = config.get("star_trackers", {})
        self.picker_window = None
        self.picker_button = QPushButton("Pick from star tracker image...", self)
        self.picker_button.clicked.connect(self.open_star_picker)
        self.picker_button.setEnabled(bool(self.star_trackers))
        hbox.addWidget(self.picker_button)
        self.full_window.addLayout(hbox)
        # Local fix 2026-12-09 (evening): a red line (and the main window title) while any
        # plate solver runs a simulated sky, checked every 5 s
        self.sim_banner = QLabel("", self)
        self.sim_banner.setStyleSheet("QLabel {font-size: 16px; font-weight: bold; color: #ff5050}")
        self.sim_banner.setVisible(False)
        self.full_window.addWidget(self.sim_banner)
        self.sim_robots_on = []
        self._base_title = None
        if self.star_trackers:
            self.sim_timer = QTimer(self)
            self.sim_timer.timeout.connect(self.check_sim_sky)
            self.sim_timer.start(5000)

        self.full_window.addSpacing(30)

        self.simbad = Simbad()
        #self.simbad.add_votable_fields('ra(d;A)', 'dec(d;D)')
        #self.simbad.remove_votable_fields('coordinates')

        # Layout to show the new target's information
        Coord_layout = QHBoxLayout()
        lbl = QLabel("New target:",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Coord_layout.addWidget(lbl)
        Coord_layout.addStretch()
        self.new_Target_Name = QLabel("Target: ")
        self.new_Target_Name.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.new_Target_Name)
        Coord_layout.addSpacing(50)
        self.new_RA = QLabel("RA = 0.0")
        self.new_RA.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.new_RA)
        Coord_layout.addSpacing(50)
        self.new_DEC = QLabel("DEC = 0.0")
        self.new_DEC.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.new_DEC)
        Coord_layout.addSpacing(50)
        self.Set_Target_button = QPushButton("Set Target", self)
        self.Set_Target_button.setFixedWidth(200)
        self.Set_Target_button.clicked.connect(self.set_target_func)
        Coord_layout.addWidget(self.Set_Target_button)
        Coord_layout.addStretch()
        self.full_window.addLayout(Coord_layout)
        self.full_window.addSpacing(10)

        # Show the Alt/Az in degrees
        Coord_layout = QHBoxLayout()
        lbl = QLabel("Alt/Az (degrees):",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Coord_layout.addWidget(lbl)
        Coord_layout.addStretch()
        self.ALT = QLabel("ALT = 0.0")
        self.ALT.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.ALT)
        Coord_layout.addSpacing(50)
        self.AZ = QLabel("AZ = 0.0")
        self.AZ.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.AZ)
        Coord_layout.addStretch()
        self.full_window.addLayout(Coord_layout)
        self.full_window.addSpacing(10)

        # Show the velocities in rad/s
        Coord_layout = QHBoxLayout()
        lbl = QLabel("Velocities (rad/s):",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Coord_layout.addWidget(lbl)
        Coord_layout.addStretch()
        self.dALTdt = QLabel("dALTdt = 0.0")
        self.dALTdt.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.dALTdt)
        Coord_layout.addSpacing(50)
        self.dAZdt = QLabel("dAZdt = 0.0")
        self.dAZdt.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffffff}")
        Coord_layout.addWidget(self.dAZdt)
        Coord_layout.addStretch()
        self.full_window.addLayout(Coord_layout)
        self.full_window.addSpacing(10)
        
        # Baseline update command
        Coord_layout = QHBoxLayout()
        lbl = QLabel("Baseline:",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Coord_layout.addWidget(lbl)
        Coord_layout.addStretch()
        lbl = QLabel('Input: ', self)
        self.baseline_line_edit = QLineEdit("1.0")
        self.baseline_line_edit.returnPressed.connect(self.change_baseline)
        self.baseline_submit_button = QPushButton("Configure", self)
        self.baseline_submit_button.clicked.connect(self.change_baseline)
        Coord_layout.addWidget(lbl)
        Coord_layout.addWidget(self.baseline_line_edit)
        Coord_layout.addWidget(self.baseline_submit_button)
        Coord_layout.addStretch()
        
        self.full_window.addLayout(Coord_layout)
        self.full_window.addSpacing(30)

        # Current target (sent to server!)
        Coord_layout = QHBoxLayout()
        lbl = QLabel("Current target:",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        Coord_layout.addWidget(lbl)
        Coord_layout.addStretch()
        self.current_Target_Name = QLabel("Target: ")
        self.current_Target_Name.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Coord_layout.addWidget(self.current_Target_Name)
        Coord_layout.addSpacing(50)
        self.current_RA = QLabel("RA = 0.0")
        self.current_RA.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Coord_layout.addWidget(self.current_RA)
        Coord_layout.addSpacing(50)
        self.current_DEC = QLabel("DEC = 0.0")
        self.current_DEC.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Coord_layout.addWidget(self.current_DEC)
        Coord_layout.addSpacing(50)
        self.current_baseline = QLabel("Baseline = 0.0")
        self.current_baseline.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        Coord_layout.addWidget(self.current_baseline)
        Coord_layout.addStretch()

        self.full_window.addLayout(Coord_layout)

    """ Ask for the server's status and update the current target coordinates"""
    def ask_for_status(self):
        response = self.socket.send_command("TS.getCoordinates")
        if (self.socket.connected):

            try:
                response_dict = json.loads(response)
            except:
                return

            self.current_RA.setText(str(response_dict["RA"]))
            self.current_DEC.setText(str(response_dict["DEC"]))

            self.status_light = "assets/green.svg"
            self.svgWidget.load(self.status_light)
            self.status_text = "Socket Connected"
            self.status_label.setText(self.status_text)

        else:
            self.status_light = "assets/red.svg"
            self.status_text = "Socket Not Connected"
            self.status_label.setText(self.status_text)
            self.svgWidget.load(self.status_light)


    """ Send the command to SIMBAD and parse it"""
    def send_to_SIMBAD(self):
        # Local fix 2026-12-08: a network error, an empty result table (newer astroquery returns
        # an empty table instead of None) or a missing column used to raise inside the Qt slot
        # and abort the GUI. Now the reason is shown and the "New target" fields are left as they were.
        query = str(self.SIMBAD_line_edit.text()).strip()
        if not query:
            self.response_label.append("Type a target name for SIMBAD first.")
            return
        # Local fix 2026-12-09 (night): fall back to the SIMBAD mirrors when a server is down.
        try:
            import simbad_mirror
            table, server = simbad_mirror.run(lambda simbad: simbad.query_object(query))
        except Exception as error:
            self.response_label.append("SIMBAD query failed: %s" % error)
            return
        if server != "simbad.cds.unistra.fr":
            self.response_label.append("(SIMBAD main server down; used mirror %s)" % server)
        if table is None or len(table) == 0:
            self.response_label.append("Target not found")
            return
        try:
            ra = '{0:.4f}'.format(float(table["ra"][0]))
            dec = '{0:.4f}'.format(float(table["dec"][0]))
            target_name = str(table["main_id"][0])
        except (KeyError, ValueError, TypeError, IndexError) as error:
            self.response_label.append("Could not read RA/DEC from the SIMBAD reply (%s). Columns: %s"
                                       % (error, ", ".join(table.colnames)))
            return
        self.show_new_target(target_name, ra, dec)
        return

    def show_new_target(self, target_name, ra, dec):
        """Fill the "New target" line and its Alt/Az and rates (now). ra, dec: strings or numbers."""
        # Local fix 2026-12-09 (evening): split out of send_to_SIMBAD, also used by the star picker
        ra = '{0:.4f}'.format(float(ra))
        dec = '{0:.4f}'.format(float(dec))
        ra_str = "RA = "+ra
        dec_str = "DEC = "+dec
        name = "Target = "+target_name#.split("*")[1]
        self.new_Target_Name.setText(name)
        self.new_RA.setText(ra_str)
        self.new_DEC.setText(dec_str)

        ALT, AZ, dALTdt, dAZdt = RaDecDot(float(ra),float(dec))
        ALT_str = "ALT = " + '{0:.4f}'.format(np.degrees(ALT))
        AZ_str = "AZ = " + '{0:.4f}'.format(np.degrees(AZ))
        dALTdt_str = "dALTdt = " + '{0:.4f}'.format(dALTdt)
        dAZdt_str = "dAZdt = " + '{0:.4f}'.format(dAZdt)
        self.ALT.setText(ALT_str)
        self.AZ.setText(AZ_str)
        self.dALTdt.setText(dALTdt_str)
        self.dAZdt.setText(dAZdt_str)

        return


    """ Function to send the coordinates of the target to the server """
    def set_target_func(self):
        # Local fix 2026-12-09 (evening): returns True if the coordinates were sent (Qt ignores it)
        #Edited by Qianhui: check the coordinates > +45deg before sending to the server
        if float(self.ALT.text().split('=')[1]) > 45.0:
            self.send_to_server("TS.setCoordinates %s,%s"%(str(float(self.new_RA.text().split('=')[1])),str(float(self.new_DEC.text().split('=')[1]))))
            self.send_to_server('TS.setTargetName "%s"'%self.new_Target_Name.text().split('=')[1].strip().replace('"', ''))
            self.current_Target_Name.setText(str(self.new_Target_Name.text()))
            self.current_RA.setText(str(self.new_RA.text()))
            self.current_DEC.setText(str(self.new_DEC.text()))
            return True
        else:
            self.response_label.append("Target must be +45 degrees above the horizon. Please observe a different target.")
            return False

    def pick_target(self, name, ra, dec):
        """
        Local fix 2026-12-09 (evening): used by the star picker. Shows the star as the new target and
        sets it with Set Target (same 45 degree check), then reads the target server back.
        Returns (ok, message).
        """
        self.show_new_target(name, ra, dec)
        alt = float(self.ALT.text().split('=')[1])
        if not self.set_target_func():
            return False, ("Not set: the star is at altitude %.1f deg now, and Set Target only accepts "
                           "targets above 45 deg." % alt)
        try:
            back = json.loads(self.socket.send_command("TS.getCoordinates"))
            ok = abs(float(back["RA"]) - float(ra)) < 1e-3 and abs(float(back["DEC"]) - float(dec)) < 1e-3
        except Exception as error:
            return False, "Sent, but could not read the target back from the target server (%s)." % error
        if not ok:
            return False, "Sent, but the target server now has RA %s, DEC %s." % (back.get("RA"), back.get("DEC"))
        return True, "Target set: %s, RA %.4f, Dec %.4f (altitude %.1f deg now)." % (name, float(ra), float(dec), alt)

    def check_sim_sky(self):
        """Local fix 2026-12-09 (evening): which plate solvers run a simulated sky (PS.sim_status)."""
        from StarPicker import sim_status
        on = []
        for robot, info in self.star_trackers.items():
            st = sim_status(info["ps"][0], info["ps"][1], timeout_ms=400)
            if st and st.get("on"):
                on.append("%s (%.0f min left)" % (robot, st.get("minutes_left", 0)))
        self.sim_robots_on = on
        self.sim_banner.setText("SIMULATED SKY ON: %s. Star tracking there uses stored stars, not the camera." % ", ".join(on))
        self.sim_banner.setVisible(bool(on))
        top = self.window()
        if top is not None and top is not self:
            if self._base_title is None:
                self._base_title = top.windowTitle()
            top.setWindowTitle(self._base_title + ("   ***  SIMULATED SKY: %s  ***" % ", ".join(r.split(" ")[0] for r in on) if on else ""))

    def open_star_picker(self):
        """Local fix 2026-12-09 (evening): the star picker window (one, reused)."""
        from StarPicker import StarPickerWindow
        if self.picker_window is None:
            self.picker_window = StarPickerWindow(self.star_trackers, target_widget=self)
        self.picker_window.show()
        self.picker_window.raise_()
        self.picker_window.activateWindow()



    """ Function to change the current baseline"""
    def change_baseline(self):
        # Local fix 2026-12-08: send nothing (and say why) if the box is not a number
        baseline_value = self.read_number(self.baseline_line_edit, "Baseline")
        if baseline_value is None:
            return
        self.send_to_server("TS.setBaseline %s"%str(baseline_value))
        baseline = "Baseline = "+str(baseline_value)
        self.current_baseline.setText(baseline)
