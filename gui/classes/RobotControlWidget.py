#!/usr/bin/env python
from __future__ import print_function, division
from RawWidget import RawWidget
from robot_states import RC_GSS_STATES, RC_ST_STATES, state_name
from client_socket import ClientSocket
import json

try:
    from PyQt5.QtWidgets import QPushButton, QHBoxLayout, \
        QVBoxLayout, QLabel, QLineEdit, QGridLayout
    from PyQt5.QtCore import Qt, QTimer
except:
    print("Please install PyQt5.")
    raise UserWarning



# Local fix 2026-12-08 (evening): text for RC.status "gonio_limits" (see Globals.h).
def gonio_limits_text(v):
    if v is None or v == -1:
        return "limits: n/a"
    if v == -2:
        return "limits: ?"
    try:
        v = int(v)
    except (TypeError, ValueError):
        return "limits: ?"
    return "limits: 15={} 17={}".format(v & 1, (v >> 1) & 1)

class RobotControlWidget(RawWidget):
    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(RobotControlWidget,self).__init__(config,IP,parent)
        self.level_mode = False
        self.jog = "" # 2026-12-18: what the last jog press sent: "track" (RC.track), "translate", or "" (nothing)
        self.fsm_address = config.get("FSM_address") # 2026-12-18: see stop_deputy_processes (gui_main sets it)
        self.fsm_socket = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.refresh_button.setText("Status") #Change the refresh button to status button
        self.refresh_button.clicked.disconnect()  # Remove previous connections
        self.refresh_button.clicked.connect(self.print_status)

        button_layout = QHBoxLayout()
        self.start_button = QPushButton("Start", self)
        self.start_button.setFixedWidth(200)
        self.start_button.clicked.connect(self.start_button_func)
        button_layout.addWidget(self.start_button)
        self.level_button = QPushButton("Level", self)
        self.level_button.setCheckable(True)
        self.level_button.setFixedWidth(200)
        self.level_button.clicked.connect(self.level_button_func)
        button_layout.addWidget(self.level_button)
        self.stop_button = QPushButton("Stop", self)
        self.stop_button.setFixedWidth(200)
        self.stop_button.clicked.connect(self.stop_button_func)
        self.stop_button.clicked.connect(lambda: self.level_button.setChecked(False))  # Uncheck level button when stop is pressed
        self.stop_button.clicked.connect(self.level_button_func)
        self.stop_button.clicked.connect(self.stop_deputy_processes) # 2026-12-18: after the Stop has gone to the robot
        button_layout.addWidget(self.stop_button)
        self.hard_stop_button = QPushButton("Disconnect", self)
        self.hard_stop_button.setFixedWidth(200)
        self.hard_stop_button.clicked.connect(self.hard_stop_button_func)
        button_layout.addWidget(self.hard_stop_button)

        self.full_window.addLayout(button_layout)

        self.full_window.addSpacing(30)

        # Motor control layout
        content_layout = QVBoxLayout()
        motor_controls_hbox = QHBoxLayout()
        lbl = QLabel("Motor Controls (velocity in units of mm/s or arcsec/s):",self)
        lbl.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        motor_controls_hbox.addWidget(lbl)
        motor_controls_hbox.addSpacing(10)
        #Add a set_origin button behind the motor controls words
        self.set_origin_button = QPushButton("Set As Origin", self)
        self.set_origin_button.setFixedWidth(160)
        self.set_origin_button.clicked.connect(self.set_origin_func)
        motor_controls_hbox.addWidget(self.set_origin_button)
        motor_controls_hbox.addStretch()
        content_layout.addLayout(motor_controls_hbox)
        config_grid = QGridLayout()
        config_grid.setColumnMinimumWidth(0,150)
        config_grid.setColumnMinimumWidth(1,50)
        config_grid.setColumnMinimumWidth(2,140)
        config_grid.setVerticalSpacing(5)

        # X Translation
        hbox = QHBoxLayout()
        lbl = QLabel('X Translation', self)
        self.Robot_X_edit = QLineEdit("3.0")
        self.Robot_X_edit.setFixedWidth(120)
        # Local fix 2026-12-08: << >> use move_from_edit: a speed box that is not a number gives a message,
        # not a ValueError inside the Qt slot (which used to abort the GUI).
        self.Robot_X_L_button = QPushButton("<<", self)
        self.Robot_X_L_button.pressed.connect(lambda: self.move_from_edit(0, self.Robot_X_edit, -1, "X Translation speed"))
        self.Robot_X_L_button.released.connect(self.jog_release)
        self.Robot_X_L_button.setFixedWidth(50)
        self.Robot_X_R_button = QPushButton(">>", self)
        self.Robot_X_R_button.pressed.connect(lambda: self.move_from_edit(0, self.Robot_X_edit, 1, "X Translation speed"))
        self.Robot_X_R_button.released.connect(self.jog_release)
        self.Robot_X_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_X_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_X_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_X_R_button)
        #Show X movement away from the origin
        hbox.addSpacing(20)
        self.xmove = QLabel("0")
        self.xmove.setFixedWidth(40)
        hbox.addWidget(self.xmove)
        hbox.addSpacing(5)
        xmove_label = QLabel("mm from origin  ", self)
        hbox.addWidget(xmove_label)
        hbox.addStretch()
        config_grid.addLayout(hbox,0,0)

        # Y Translation
        hbox = QHBoxLayout()
        lbl = QLabel('Y Translation', self)
        self.Robot_Y_edit = QLineEdit("3.0")
        self.Robot_Y_edit.setFixedWidth(120)
        self.Robot_Y_L_button = QPushButton("<<", self)
        self.Robot_Y_L_button.pressed.connect(lambda: self.move_from_edit(1, self.Robot_Y_edit, -1, "Y Translation speed"))
        self.Robot_Y_L_button.released.connect(self.jog_release)
        self.Robot_Y_L_button.setFixedWidth(50)
        self.Robot_Y_R_button = QPushButton(">>", self)
        self.Robot_Y_R_button.pressed.connect(lambda: self.move_from_edit(1, self.Robot_Y_edit, 1, "Y Translation speed"))
        self.Robot_Y_R_button.released.connect(self.jog_release)
        self.Robot_Y_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_Y_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_Y_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_Y_R_button)
        #Show Y movement away from the origin
        hbox.addSpacing(20)
        self.ymove = QLabel("0")
        self.ymove.setFixedWidth(40)
        hbox.addWidget(self.ymove)
        hbox.addSpacing(5)
        ymove_label = QLabel("mm from origin  ", self)
        hbox.addWidget(ymove_label)
        hbox.addStretch()
        config_grid.addLayout(hbox,1,0)

        # Z Translation
        hbox = QHBoxLayout()
        lbl = QLabel('Z Translation', self)
        self.Robot_Z_edit = QLineEdit("3.0")
        self.Robot_Z_edit.setFixedWidth(120)
        self.Robot_Z_L_button = QPushButton("<<", self)
        self.Robot_Z_L_button.pressed.connect(lambda: self.move_from_edit(2, self.Robot_Z_edit, -1, "Z Translation speed"))
        self.Robot_Z_L_button.released.connect(self.jog_release)
        self.Robot_Z_L_button.setFixedWidth(50)
        self.Robot_Z_R_button = QPushButton(">>", self)
        self.Robot_Z_R_button.pressed.connect(lambda: self.move_from_edit(2, self.Robot_Z_edit, 1, "Z Translation speed"))
        self.Robot_Z_R_button.released.connect(self.jog_release)
        self.Robot_Z_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_Z_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_Z_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_Z_R_button)
        #Show Z movement away from the lowest limit
        hbox.addSpacing(20)
        self.zmove = QLabel("0")
        self.zmove.setFixedWidth(40)
        hbox.addWidget(self.zmove)
        hbox.addSpacing(5)
        zmove_label = QLabel("mm from bottom", self)
        hbox.addWidget(zmove_label)
        hbox.addStretch()
        config_grid.addLayout(hbox,2,0)

        # Roll movement
        hbox = QHBoxLayout()
        lbl = QLabel('   Roll   ', self)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.Robot_roll_edit = QLineEdit("0.0")
        self.Robot_roll_edit.setFixedWidth(120)
        self.Robot_roll_L_button = QPushButton("<<", self)
        self.Robot_roll_L_button.pressed.connect(lambda: self.move_from_edit(3, self.Robot_roll_edit, -1, "Roll speed"))
        self.Robot_roll_L_button.released.connect(self.jog_release)
        self.Robot_roll_L_button.setFixedWidth(50)
        self.Robot_roll_R_button = QPushButton(">>", self)
        self.Robot_roll_R_button.pressed.connect(lambda: self.move_from_edit(3, self.Robot_roll_edit, 1, "Roll speed"))
        self.Robot_roll_R_button.released.connect(self.jog_release)
        self.Robot_roll_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_roll_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_roll_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_roll_R_button)
        hbox.addSpacing(160)
        hbox.addStretch()
        config_grid.addLayout(hbox,0,1)

        # Pitch movement
        hbox = QHBoxLayout()
        lbl = QLabel('  Pitch   ', self)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.Robot_pitch_edit = QLineEdit("0.0")
        self.Robot_pitch_edit.setFixedWidth(120)
        self.Robot_pitch_L_button = QPushButton("<<", self)
        self.Robot_pitch_L_button.pressed.connect(lambda: self.move_from_edit(4, self.Robot_pitch_edit, -1, "Pitch speed"))
        self.Robot_pitch_L_button.released.connect(self.jog_release)
        self.Robot_pitch_L_button.setFixedWidth(50)
        self.Robot_pitch_R_button = QPushButton(">>", self)
        self.Robot_pitch_R_button.pressed.connect(lambda: self.move_from_edit(4, self.Robot_pitch_edit, 1, "Pitch speed"))
        self.Robot_pitch_R_button.released.connect(self.jog_release)
        self.Robot_pitch_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_pitch_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_pitch_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_pitch_R_button)
        hbox.addSpacing(160)
        hbox.addStretch()
        config_grid.addLayout(hbox,1,1)

        # Yaw movement
        hbox = QHBoxLayout()
        lbl = QLabel('   Yaw   ', self)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.Robot_yaw_edit = QLineEdit("1000.0")
        self.Robot_yaw_edit.setFixedWidth(120)
        self.Robot_yaw_L_button = QPushButton("<<", self)
        self.Robot_yaw_L_button.pressed.connect(lambda: self.move_from_edit(5, self.Robot_yaw_edit, -1, "Yaw speed"))
        self.Robot_yaw_L_button.released.connect(self.jog_release)
        self.Robot_yaw_L_button.setFixedWidth(50)
        self.Robot_yaw_R_button = QPushButton(">>", self)
        self.Robot_yaw_R_button.pressed.connect(lambda: self.move_from_edit(5, self.Robot_yaw_edit, 1, "Yaw speed"))
        self.Robot_yaw_R_button.released.connect(self.jog_release)
        self.Robot_yaw_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_yaw_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_yaw_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_yaw_R_button)
        #Show Yaw movement away from the origin
        hbox.addSpacing(20)
        self.yawmove = QLabel("0")
        self.yawmove.setFixedWidth(40)
        hbox.addWidget(self.yawmove)
        hbox.addSpacing(5)
        yawmove_label = QLabel("deg from origin", self)
        hbox.addWidget(yawmove_label)
        hbox.addStretch()
        config_grid.addLayout(hbox,2,1)
        
        # Gonometer movement
        hbox = QHBoxLayout()
        lbl = QLabel('Goniometer', self)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.Robot_gon_edit = QLineEdit("0.0")
        self.Robot_gon_edit.setFixedWidth(120)
        self.Robot_gon_L_button = QPushButton("<<", self)
        self.Robot_gon_L_button.pressed.connect(lambda: self.move_from_edit(6, self.Robot_gon_edit, -1, "Goniometer speed"))
        self.Robot_gon_L_button.released.connect(self.jog_release)
        self.Robot_gon_L_button.setFixedWidth(50)
        self.Robot_gon_R_button = QPushButton(">>", self)
        self.Robot_gon_R_button.pressed.connect(lambda: self.move_from_edit(6, self.Robot_gon_edit, 1, "Goniometer speed"))
        self.Robot_gon_R_button.released.connect(self.jog_release)
        self.Robot_gon_R_button.setFixedWidth(50)
        hbox.addStretch()
        hbox.addWidget(lbl)
        hbox.addSpacing(20)
        hbox.addWidget(self.Robot_gon_L_button)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_gon_edit)
        hbox.addSpacing(10)
        hbox.addWidget(self.Robot_gon_R_button)
        #Show Elevation movement away from the origin
        hbox.addSpacing(20)
        self.elmove = QLabel("0")
        self.elmove.setFixedWidth(40)
        hbox.addWidget(self.elmove)
        hbox.addSpacing(5)
        elmove_label = QLabel("deg from vertical", self)
        hbox.addWidget(elmove_label)
        # Local fix 2026-12-08 (evening): raw levels of the goniometer limit-switch inputs
        # (Teensy pins 15/17), read only. "n/a" = the Teensy firmware does not report them.
        self.gonio_limits_label = QLabel("limits: n/a", self)
        self.gonio_limits_label.setToolTip("Goniometer limit-switch inputs as read by the Teensy "
                                           "(1 = high). Which level means 'pressed' is not known yet.")
        hbox.addWidget(self.gonio_limits_label)
        hbox.addStretch()
        config_grid.addLayout(hbox,3,1)

        content_layout.addLayout(config_grid)
        self.full_window.addLayout(content_layout)
        self.full_window.addSpacing(20)

        # Edited by Qianhui to add a set_gain button
        gain_layout = QHBoxLayout()
        hbox = QHBoxLayout()
        lbl = QLabel("az (yaw)",self)
        lbl.setStyleSheet("QLabel {font-size: 15px}")
        lbl.setFixedWidth(70)
        self.yaw_edit = QLineEdit("0.0")
        self.yaw_edit.setFixedWidth(70)
        hbox.addWidget(lbl)
        hbox.addWidget(self.yaw_edit)
        hbox.addSpacing(20)
        gain_layout.addLayout(hbox)
        

        hbox = QHBoxLayout()
        lbl = QLabel("alt (el)",self)
        lbl.setStyleSheet("QLabel {font-size: 15px}")
        lbl.setFixedWidth(70)
        self.el_edit = QLineEdit("0.0")
        self.el_edit.setFixedWidth(70)
        hbox.addWidget(lbl)
        hbox.addWidget(self.el_edit)
        hbox.addSpacing(20)
        gain_layout.addLayout(hbox)

        hbox = QHBoxLayout()
        lbl = QLabel("az (yaw) intergal",self)
        lbl.setStyleSheet("QLabel {font-size: 15px}")
        lbl.setFixedWidth(130)
        self.yint_edit = QLineEdit("0.0")
        self.yint_edit.setFixedWidth(70)
        hbox.addWidget(lbl)
        hbox.addWidget(self.yint_edit)
        hbox.addSpacing(20)
        gain_layout.addLayout(hbox)

        hbox = QHBoxLayout()
        lbl = QLabel("alt (el) intergal",self)
        lbl.setStyleSheet("QLabel {font-size: 15px}")
        lbl.setFixedWidth(130)
        self.eint_edit = QLineEdit("0.0")
        self.eint_edit.setFixedWidth(70)
        hbox.addWidget(lbl)
        hbox.addWidget(self.eint_edit)
        hbox.addSpacing(20)
        gain_layout.addLayout(hbox)
        

        # Connect the set_gain button to the server command
        # This will send the alt and az values to the server
        # to set the gain for the robot.
        hbox = QHBoxLayout()
        self.setgain_button = QPushButton("Set Gains", self)
        self.setgain_button.setFixedWidth(150)
        self.setgain_button.clicked.connect(self.set_gain_go) # Local fix 2026-12-08: inputs checked in set_gain_go
        hbox.addWidget(self.setgain_button)
        hbox.addSpacing(400)
        hbox.addStretch()
        gain_layout.addLayout(hbox)
        self.full_window.addLayout(gain_layout)


        # #Edited by Qianhui to add pitch&roll info showing
        status_layout = QHBoxLayout()
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.status_button_func)
        # Poll from the start, not only after this GUI's Start button: the robot loop may have been
        # started by another GUI, the FSM or by hand, and the labels then stayed "NULL". When the
        # socket is not connected status_button_func only sets the labels to "NULL".
        self.status_timer.start(1000)

        # Pitch and Roll info
        hbox = QHBoxLayout()
        self.pitch = QLabel("Pitch: ")
        self.pitch.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        status_layout.addWidget(self.pitch)
        status_layout.addSpacing(20)
        self.pitchinfo = QLabel("NULL")
        self.pitchinfo.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        hbox.addWidget(self.pitchinfo)
        hbox.addSpacing(50)

        self.roll = QLabel("Roll: ")
        self.roll.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        hbox.addWidget(self.roll)
        hbox.addSpacing(20)
        self.rollinfo = QLabel("NULL")
        self.rollinfo.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        hbox.addWidget(self.rollinfo)
        hbox.addSpacing(50)

        self.robot = QLabel("Robot: ")
        self.robot.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        hbox.addWidget(self.robot)
        hbox.addSpacing(20)
        self.robot_status = QLabel("NULL")
        self.robot_status.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        hbox.addWidget(self.robot_status)
        hbox.addSpacing(50)

        self.star_track = QLabel("Star track: ")
        self.star_track.setStyleSheet("QLabel {font-size: 20px; font-weight: bold}")
        hbox.addWidget(self.star_track)
        hbox.addSpacing(20)
        self.st_status = QLabel("NULL")
        self.st_status.setStyleSheet("QLabel {font-size: 20px; font-weight: bold; color: #ffd740}")
        hbox.addWidget(self.st_status)
        hbox.addSpacing(50)

        self.st_status_button = QPushButton("Set ST", self)
        self.st_status_button.setFixedWidth(100)
        self.st_status_button.clicked.connect(self.set_st_go) # Local fix 2026-12-08: input checked in set_st_go
        hbox.addWidget(self.st_status_button)
        self.st_edit = QLineEdit("1")
        self.st_edit.setFixedWidth(70)
        self.st_edit.setToolTip("\n".join(f"{n}: {name}" for n, name in RC_ST_STATES.items()))
        hbox.addWidget(self.st_edit)
        hbox.addSpacing(50)
        hbox.addStretch()
        status_layout.addLayout(hbox)
        self.full_window.addLayout(status_layout)

        # Save to file button
        hbox = QHBoxLayout()
        lbl = QLabel('Save to file: ', self)
        self.file_line_edit = QLineEdit("")
        self.file_line_edit.returnPressed.connect(self.save_file)
        self.file_submit_button = QPushButton("Submit", self)
        self.file_submit_button.clicked.connect(self.save_file)
        hbox.addWidget(lbl)
        hbox.addWidget(self.file_line_edit)
        hbox.addWidget(self.file_submit_button)
        self.full_window.addLayout(hbox)
        

    """ Ask for server status """
    def ask_for_status(self):
        if (self.socket.connected):
            self.status_light = "assets/green.svg"
            self.svgWidget.load(self.status_light)
            self.status_text = "Socket Connected"
            self.status_label.setText(self.status_text)

        else:
            self.status_light = "assets/red.svg"
            self.status_text = "Socket Not Connected"
            self.status_label.setText(self.status_text)
            self.svgWidget.load(self.status_light)

    """ UPDATE THESE TO PROPERLY DO THE REQUIRED THINGS! """
        
    """ Request status to the server """
    def status_button_func(self):
        if (self.socket.connected):
            try:
                recv = self.socket.send_command("RC.status")
                recv = json.loads(recv)
                if "roll" in recv:
                    current_roll = recv["roll"]
                else:
                    current_roll = "0.0"
                if "pitch" in recv:
                    current_pitch = recv["pitch"]
                else:
                    current_pitch = "0.0"
                current_loop_status = state_name(RC_GSS_STATES, recv.get("loop_status"))
                current_st_status = state_name(RC_ST_STATES, recv.get("st_status"))
                self.pitchinfo.setText("{:.2f} ".format(float(current_pitch)))
                self.rollinfo.setText("{:.2f} ".format(float(current_roll)))
                self.robot_status.setText(current_loop_status)
                self.st_status.setText(current_st_status)
                self.gonio_limits_label.setText(gonio_limits_text(recv.get("gonio_limits")))

                if current_loop_status != "ROBOT_DISCONNECT":
                    self.update_movement()
                else:
                    pass  # Do not update movement if disconnected
            except (ValueError, TypeError): # Local fix 2026-12-08: also a non-JSON or non-numeric reply (was JSONDecodeError only)
                print("Error decoding JSON response from server.")
                self.pitchinfo.setText("NULL")
                self.rollinfo.setText("NULL")
                self.robot_status.setText("NULL")
                self.st_status.setText("NULL")
        else:
            self.pitchinfo.setText("NULL")
            self.rollinfo.setText("NULL")
            self.robot_status.setText("NULL")
            self.st_status.setText("NULL")

    """ Set the star tracker status """
    def set_st_func(self, new_st_status):
        if (self.socket.connected):
            if new_st_status in RC_ST_STATES:
                recv = self.socket.send_command("RC.set_st %d"%new_st_status)
            else:
                message = ("Invalid RC ST state. Use one of: " +
                      ", ".join(f"{n} ({name})" for n, name in RC_ST_STATES.items()))
                print(message)
                self.response_label.append(message) # Local fix 2026-12-08: visible in the GUI too
                return
        
            

    """ Level the robot. Not finished yet! (13th August 2025) """
    def level_button_func(self):
        if self.socket.connected:
            if self.level_button.isChecked():
                self.level_button.setText("Stop Level")
                self.send_to_server("RC.track 1,0,0,0,0,0,0,0")
                print("Sending 'Level' command")
            else:
                self.level_button.setText("Level")
                self.send_to_server("RC.translate 0,0,0,0,0,0,0,0")
                print("Stopping 'Level' command")
        else:
            print("Not connected to server, cannot level the robot.")
            self.level_button.setText("Level")
            self.level_button.setChecked(False)


    """ Stop the robot """
    def stop_button_func(self):
        self.send_to_server("RC.translate 1,0,0,0,0,0,0,0")
        print("Sending 'Stop' command")
        

    FSM_STOP_TIMEOUT_MS = 3000 # 2026-12-18: see stop_deputy_processes

    """ 2026-12-18: the Stop button of a deputy also ends what the state machine would set it moving with again: its
        pupil alignment (Start Align on its Coarse Met tab) and a move to a set distance (Go to distance). Each step of
        these sends the robot a new velocity, and the robot controller translates a robot that does not track when it
        gets RC.receive_AlignmentError, so until now the robot moved on a fraction of a second after Stop (seen in the
        simulation: Sinistra moved another 40 mm within a minute). Sent after the Stop has gone to the robot, so a slow
        or absent state machine never delays the Stop itself. Nothing for Navis, and nothing when a jog button is let
        go: that sends the same robot command, but means "stop jogging", not "stop everything". """
    def stop_deputy_processes(self):
        deputy = self.name[:-len("RobotControl")] if self.name.endswith("RobotControl") else ""
        if deputy not in ("Sinistra", "Dextra") or not self.fsm_address:
            return
        if self.fsm_socket is None:
            fsm_ip, fsm_port = self.fsm_address.split("://", 1)[-1].rsplit(":", 1)
            self.fsm_socket = ClientSocket(IP=fsm_ip, Port=fsm_port, TIMEOUT=self.FSM_STOP_TIMEOUT_MS)
        for command in ("stop_CMalign %s" % deputy, "stop_range %s" % deputy):
            try:
                reply = self.fsm_socket.send_command(command)
                ok = self.fsm_socket.connected and reply == "None"
            except Exception as e:
                reply, ok = repr(e), False
            if not ok:
                self.response_label.append("Stopped, but the state machine did not confirm '%s' (%s). If Start Align or "
                                           "Go to distance is on for %s, stop it there too, or it sets the robot moving "
                                           "again." % (command, reply, deputy))
                return
        self.response_label.append("Stopped. Its pupil alignment and any move to a set distance are stopped too (state machine).")

    """ Disconnect the robot """
    def hard_stop_button_func(self):
        self.send_to_server("RC.disconnect")
        self.set_st_func(0)
        self.status_button_func()
        print("Sending 'Disconnect' command")
        self.level_button.setText("Level")
        self.level_button.setChecked(False)

        
    """ Start the robot """
    def start_button_func(self):
        try:
            self.send_to_server("RC.start")
            print("Sending 'Start' command")
            self.status_timer.start(1000)
        except Exception as e:
            print("Error starting the robot: ", e)



    """ Save the file """
    def save_file(self):
        filename = str(self.file_line_edit.text())
        self.send_to_server("RC.file %s"%filename)
        print("Sending 'Save' command")        

    """ Local fix 2026-12-08: Set Gains button. Sends nothing if a box is not a number. """
    def set_gain_go(self):
        values = [self.read_number(edit, name) for edit, name in ((self.yaw_edit, "az (yaw) gain"), (self.el_edit, "alt (el) gain"),
                  (self.yint_edit, "az (yaw) integral gain"), (self.eint_edit, "alt (el) integral gain"))]
        if None not in values:
            self.set_gain_func(*values)

    """ Local fix 2026-12-08: Set ST button. Sends nothing if the box is not a whole number. """
    def set_st_go(self):
        new_st_status = self.read_number(self.st_edit, "ST state", int)
        if new_st_status is not None:
            self.set_st_func(new_st_status)

    """ Local fix 2026-12-08: move along an axis at the speed typed in a box (sign = +1 or -1).
        Sends nothing if the box is not a number. """
    def move_from_edit(self, axis, edit, sign, name):
        self.jog = "" # 2026-12-18: nothing sent yet
        speed = self.read_number(edit, name)
        if speed is not None:
            self.move_func(axis, sign*speed)

    """ Set the gain for the robot """
    def set_gain_func(self, yaw_gain, el_gain, yaw_integral, el_integral):
        command = ["0","0", "0", "0"] #The integration is set to zero for now.
        command[0] = str(yaw_gain)
        command[1] = str(el_gain)
        command[2] = str(yaw_integral)
        command[3] = str(el_integral)
        str_command = ",".join(command)
        self.send_to_server("RC.set_gains %s"%str_command)
        print("Sending RC.set_gains %s"%str_command + " to the server")

    """ 2026-12-18: is the robot tracking a star now? "closed": in the closed loop (ROBOT_TRACK, ST_SLEW_CLOSE);
        "turning": ROBOT_TRACK on its way there (ST_READY_TO_SLEW: levelling, ST_SLEW_BLIND); "" otherwise, and when
        RC.status gives no usable answer (then the buttons do what they always did). """
    def tracking_mode(self):
        try:
            status = json.loads(self.socket.send_command("RC.status"))
        except Exception:
            return ""
        if not isinstance(status, dict) or status.get("loop_status") != 4:
            return ""
        st = status.get("st_status")
        return "closed" if st == 3 else "turning" if st in (1, 2) else ""

    """ Move the robot along the required axis at a given velocity"""
    def move_func(self,axis,velocity):
        # Prevent lifting z axis when it is at the top
        if axis == 2 and velocity > 0:
            try:
                if float(self.zmove.text()) >= 40: #Maximum Z height (mm)
                    self.response_label.append("Z axis is at the top, cannot lift further.")
                    return
            except ValueError:
                self.response_label.append("Invalid Z position value.")
                return
        self.jog = ""
        command = ["1","0","0","0","0","0","0","0"]
        command[axis+1] = str(velocity)
        str_command = ",".join(command)
        # 2026-12-18: while the robot tracks a star, X, Y and Z are sent with RC.track: it moves and goes on tracking
        # (the closed loop keeps turning it; robotThread.cpp track() adds these velocities). RC.translate would end
        # the tracking, and with it a run of star_to_fibre.py that waits for the deputy to be put in place by hand.
        # Turning it by hand (roll, pitch, yaw, goniometer) would work against the star loop: refused while it
        # tracks. While it levels or slews to the star nothing is sent: RC.track would cut a blind slew short.
        mode = self.tracking_mode()
        if mode == "closed" and axis <= 2:
            self.jog = "track"
            self.send_to_server("RC.track %s"%str_command)
            print("moving %s at %s, tracking goes on"%(axis,velocity))
            return
        if mode == "closed":
            self.response_label.append("Not sent: %s tracks a star. While it tracks only X, Y and Z move it (it goes on tracking); "
                                       "to turn it by hand, press Stop first." % self.name)
            return
        if mode == "turning":
            self.response_label.append("Not sent: %s is levelling or turning to its star. Wait until it tracks (ST_SLEW_CLOSE), "
                                       "or press Stop first." % self.name)
            return
        self.jog = "translate"
        self.send_to_server("RC.translate %s"%str_command)
        print("moving %s at %s"%(axis,velocity))
        return

    """ 2026-12-18: a jog button or key released. After a jog sent with RC.track (the robot tracks): zero translation,
        tracking goes on. After one sent with RC.translate: as before, Stop (RC.translate 1,0,...), then the Level
        button's command. After a press that sent nothing (refused, or the speed box not a number): nothing, so that
        a tracking robot is not stopped by a button it was not moved with. """
    def jog_release(self):
        jog, self.jog = self.jog, ""
        if jog == "track":
            self.send_to_server("RC.track 1,0,0,0,0,0,0,0")
        elif jog == "translate":
            self.stop_button_func()
            self.level_button_func()
    
    """When the keyboard is pressed, move corresponding axis"""
    def keyPressEvent(self, event):
        # If the command line is focused, do not activate the event to move robot
        if self.line_edit.hasFocus():
            super().keyPressEvent(event)
            return
        if self.file_line_edit.hasFocus():
            super().keyPressEvent(event)
            return

        # 2026-12-18: a key held down repeats; while a jog with tracking goes on, the repeats send nothing more
        if event.isAutoRepeat() and self.jog == "track":
            return
        # Local fix 2026-12-08: move_from_edit sends nothing (and shows a message) if the speed box is not a number
        if event.key() == Qt.Key_A:
            self.move_from_edit(0, self.Robot_X_edit, -1, "X Translation speed")
        if event.key() == Qt.Key_D:
            self.move_from_edit(0, self.Robot_X_edit, 1, "X Translation speed")
        if event.key() == Qt.Key_W:
            self.move_from_edit(1, self.Robot_Y_edit, -1, "Y Translation speed")
        if event.key() == Qt.Key_S:
            self.move_from_edit(1, self.Robot_Y_edit, 1, "Y Translation speed")
        if event.key() == Qt.Key_Down:
            self.move_from_edit(2, self.Robot_Z_edit, -1, "Z Translation speed")
        if event.key() == Qt.Key_Up:
            self.move_from_edit(2, self.Robot_Z_edit, 1, "Z Translation speed")
        if event.key() == Qt.Key_Left:
            self.move_from_edit(5, self.Robot_yaw_edit, -1, "Yaw speed")
        if event.key() == Qt.Key_Right:
            self.move_from_edit(5, self.Robot_yaw_edit, 1, "Yaw speed")
        if event.key() == Qt.Key_Comma:
            self.move_from_edit(6, self.Robot_gon_edit, -1, "Goniometer speed")
        if event.key() == Qt.Key_Period:
            self.move_from_edit(6, self.Robot_gon_edit, 1, "Goniometer speed")
    
    """When the keyboard is released, stop the robot"""
    def keyReleaseEvent(self, event):
        # If the command line is focused, do not activate the event to move robot
        if self.line_edit.hasFocus():
            super().keyReleaseEvent(event)
            return
        if self.file_line_edit.hasFocus():
            super().keyReleaseEvent(event)
            return

        if event.key() in [Qt.Key_A, Qt.Key_D, Qt.Key_W, Qt.Key_S, Qt.Key_Up, Qt.Key_Down,
                           Qt.Key_Left, Qt.Key_Right, Qt.Key_Comma, Qt.Key_Period]:
            if event.isAutoRepeat() and self.jog == "track":
                return # the key is still held down
            self.jog_release()

    def print_status(self):
        if self.socket.connected:
            try:
                recv = self.socket.send_command("RC.status")
                self.response_label.append(recv)
            except json.JSONDecodeError:
                self.response_label.append("*** Error receiving status ***")
        else:
            self.response_label.append("*** Not connected to server ***")

    def set_origin_func(self):
        if self.socket.connected:
            try:
                recv = self.socket.send_command("RC.set_origin")
                self.response_label.append(recv)
            except json.JSONDecodeError:
                self.response_label.append("*** Error setting origin ***")
        else:
            self.response_label.append("*** Not connected to server ***")

    def update_movement(self):
        if self.socket.connected:
            try:
                recv = self.socket.send_command("RC.get_movement")
                recv = json.loads(recv)
                if "x" in recv:
                    self.xmove.setText("{:.1f}".format(float(recv["x"])))
                if "y" in recv:
                    self.ymove.setText("{:.1f}".format(float(recv["y"])))
                if "z" in recv:
                    self.zmove.setText("{:.1f}".format(-float(recv["z"])))
                if "az" in recv:
                    self.yawmove.setText("{:.1f}".format(float(recv["az"])))
                if "el" in recv:
                    self.elmove.setText("{:.1f}".format(float(recv["el"])))
            except (ValueError, TypeError): # Local fix 2026-12-08: also a non-JSON or non-numeric reply
                self.response_label.append("*** Error receiving movement data ***")
        else:
            pass  # Do not update movement if not connected