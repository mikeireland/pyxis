#!/usr/bin/env python
from __future__ import print_function, division
import sys, json, argparse
import pytomlpp
import collections
import importlib
import faulthandler
import os
import time, traceback # Local fix 2026-12-08: FSM poll back-off, exception hook
# Ensure these are set before any PyQt import so Qt falls back to software GL
os.environ.setdefault("QT_OPENGL", "software")
os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none") #Added the above three lines because of OpenGL issues in Ubuntu 24

faulthandler.enable()

def log_unhandled_exception(exc_type, exc_value, exc_tb):
    """Local fix 2026-12-08: safety net for exceptions raised inside Qt slots, timers and paint events.

    Without a sys.excepthook, PyQt5 (5.5 and later) calls qFatal() on an unhandled exception in a
    slot, which aborts the whole GUI. Here the traceback is written to stderr (the launcher sends
    it to gui.log) and the GUI keeps running; the action that raised is simply not completed.
    """
    try:
        stream = sys.stderr if sys.stderr is not None else sys.__stderr__
        if stream is None:
            return
        stream.write("\n*** %s Unhandled exception in the GUI (the GUI keeps running):\n"
                     % time.strftime("%Y-%m-%d %H:%M:%S"))
        traceback.print_exception(exc_type, exc_value, exc_tb, file=stream)
        stream.flush()
    except Exception:
        pass # never let the hook itself raise

sys.excepthook = log_unhandled_exception

sys.path.insert(0, './classes')
from classes.client_socket import ClientSocket

try:
    from PyQt5.QtWidgets import QApplication, QWidget, QPushButton, QHBoxLayout, \
        QVBoxLayout, QGridLayout, QLabel, QTabWidget, QScrollArea, QLineEdit, QTextEdit, QFrame, QComboBox
    from PyQt5.QtCore import QTimer
    from PyQt5.QtGui import QPixmap, QIcon
    from PyQt5.QtSvg import QSvgWidget
except:
    print("Please install PyQt5.")
    raise UserWarning

from qt_material import apply_stylesheet

#Command line options
parser = argparse.ArgumentParser(description="Pyxis server GUI")
parser.add_argument("config", nargs="?", default="port_setup.toml", help="Port setup file (default: port_setup.toml)")
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--external", dest="use_external", action="store_true",
                  help="Connect through the external IP, adding External_port_offset to every port")
mode.add_argument("--internal", dest="use_external", action="store_false",
                  help="Connect directly to the internal (LAN) IPs")
parser.set_defaults(use_external=None) # Neither given: use UseExternal from the config file
args, qt_args = parser.parse_known_args()

#Load config file
config = pytomlpp.load(args.config)

pyxis_config = config["Pyxis"]
config.pop("Pyxis")
config = collections.OrderedDict({k: {key: value for key, value in sorted(config[k].items(), key=lambda x:x[1]["port"])}  for k in ["Navis","Dextra","Sinistra"]})

#Time to automatically update the gui
refresh_time = int(pyxis_config["refresh_time"]*1000) #now in ms

def debug_trace():
  '''Set a tracepoint in the Python debugger that works with Qt.

  This is useful for bugshooting in a Gui environment.'''
  from PyQt5.QtCore import pyqtRemoveInputHook
  from pdb import set_trace
  pyqtRemoveInputHook()
  set_trace()

""" Load a module from a string """
def class_for_name(module_name, class_name):
    # load the module, will raise ImportError if module cannot be loaded
    m = importlib.import_module(module_name)
    # get the class, will raise AttributeError if class cannot be found
    c = getattr(m, class_name)
    return c

import random

""" Random string for debugging """
def random_string(len):

    random_str = ''
    for _ in range(len):
        # Considering only upper and lowercase letters
        random_integer = random.randint(97, 97 + 26 - 1)
        flip_bit = random.randint(0, 1)
        # Convert to lowercase if the flip bit is on
        random_integer = random_integer - 32 if flip_bit == 1 else random_integer
        # Keep appending random characters using chr(x)
        random_str += (chr(random_integer))
    return random_str


class CommandOnlyWidget(QWidget):
    def __init__(self, config, IP, parent=None):
        super(CommandOnlyWidget, self).__init__(parent)

        self.port = config["port"]
        self.prefix = config["prefix"]
        self.socket = ClientSocket(IP=IP, Port=self.port, auto_reconnect=True)

        layout = QVBoxLayout(self)
        command_layout = QHBoxLayout()
        command_layout.addWidget(QLabel("Command:", self))
        self.line_edit = QLineEdit(f"{self.prefix}.", self)
        self.line_edit.returnPressed.connect(self.command_enter)
        command_layout.addWidget(self.line_edit)
        layout.addLayout(command_layout)

        self.response_label = QTextEdit("[No Server Response Yet]", self)
        self.response_label.setReadOnly(True)
        self.response_label.setStyleSheet("QTextEdit { background-color : black; }")
        layout.addWidget(self.response_label)

    def command_enter(self):
        try:
            response = self.socket.send_command(self.line_edit.text())
            self.response_label.append(str(response))
        except Exception as e:
            self.response_label.append(f"Command failed: {str(e)}")
        self.line_edit.setText(f"{self.prefix}.")


""" Main class for Pyxis GUI"""
class PyxisGui(QTabWidget):
    # Local fix 2026-12-08: the automatic dashboard status poll (every refresh_time) waits at most
    # FSM_POLL_TIMEOUT ms for the FSM, and after a failure skips FSM_POLL_BACKOFF s of polls. With the
    # socket's 5 s timeout the GUI was frozen almost all the time while the FSM was down.
    # Buttons (REFRESH, Status, Start, Stop, Reboot) still use the normal 5 s timeout.
    FSM_POLL_TIMEOUT = 1500  # ms (2nd review: the FSM can take >0.5 s to answer while it checks dead servers)
    FSM_POLL_BACKOFF = 10.0  # s

    def __init__(self, pyx_IPs, use_external, parent=None):

        super(PyxisGui,self).__init__(parent)

        #We'll have tabs for different servers
        self.resize(900, 550)

        self.tab_widgets = {} #Main tabs
        self.sub_tab_widgets = {} #Sub tabs
        self.status_lights = {}
        self.status_texts = {}
        self.alive_light = {} #Status lights for each tab
        self.alive_text = {}
        self.operation_statuses = {}

        # External connections go through a firewall that adds an offset to each port (e.g. 24300 -> 4300)
        self.IPs = pyx_IPs["External"] if use_external else pyx_IPs["Internal"]
        self.port_offset = pyx_IPs["External_port_offset"] if use_external else 0
        self.FSM_port = self.port(pyx_IPs["FSM_port"])
        self.FSM_address = f"tcp://{self.IPs['FSM']}:{self.FSM_port}"

        #Dashboard Tab
        self.tab_widgets["dashboard"] = QWidget()
        self.addTab(self.tab_widgets["dashboard"],"Finite State Machine")

        listBox = QVBoxLayout()
        self.tab_widgets["dashboard"].setLayout(listBox)

        hbox = QHBoxLayout()
        self.fsm_socket = ClientSocket(self.IPs["FSM"], self.FSM_port, TIMEOUT=5000)
        self.fsm_poll_resume_time = 0.0 # Local fix 2026-12-08: no automatic FSM poll before this time.time()

        hbox0 = QHBoxLayout()

        # Status overview occupies the left 35% of the dashboard.
        status_scroll = QScrollArea(self.tab_widgets["dashboard"])
        status_scroll.setWidgetResizable(True)
        status_content = QWidget(status_scroll)
        status_layout = QVBoxLayout(status_content)
        status_scroll.setWidget(status_content)
        hbox0.addWidget(status_scroll, 35)

        dashboard_controls = QVBoxLayout()

        #First, the command entry box
        hbox = QHBoxLayout()
        lbl = QLabel('Command: ', self)
        self.line_edit = QLineEdit("")
        self.line_edit.returnPressed.connect(self.command_enter)
        # #Next, the status button
        self.status_button = QPushButton("Status", self)
        self.status_button.clicked.connect(self.status_click)
        hbox.addWidget(lbl)
        hbox.addWidget(self.line_edit)
        hbox.addWidget(self.status_button)
        dashboard_controls.addLayout(hbox)

        #Next, the response box
        self.response_label = QTextEdit('[No Server Response Yet]', self)
        self.response_label.setReadOnly(True)
        self.response_label.setStyleSheet("QTextEdit { background-color : black; }")
        self.response_label.setFixedHeight(120)
        dashboard_controls.addWidget(self.response_label)

        controls_layout = QHBoxLayout()
        self.connect_fsm_button = QPushButton("Connect to FSM", self)
        self.connect_fsm_button.clicked.connect(self.connect_fsm)
        self.dashboard_refresh_button = QPushButton("REFRESH", self)
        self.dashboard_refresh_button.clicked.connect(self.refresh_status)
        self.platform_selector = QComboBox(self)
        self.platform_selector.addItems(["All", "Navis", "Sinistra", "Dextra"])
        self.start_button = QPushButton("Start", self)
        self.start_button.clicked.connect(lambda: self.start_FSM(self.platform_selector.currentText()))
        self.stop_button = QPushButton("Stop", self)
        self.stop_button.clicked.connect(lambda: self.stop_FSM(self.platform_selector.currentText()))
        self.system_selector = QComboBox(self)
        self.system_selector.addItems(["All", "Star Tracking", "Coarse Metrology", "Fibre Injection", "Fringe Tracking"])
        for control in (self.connect_fsm_button, self.dashboard_refresh_button, self.start_button,
                        self.stop_button, self.platform_selector, self.system_selector):
            controls_layout.addWidget(control)
        dashboard_controls.addLayout(controls_layout)

        operation_grid = QGridLayout()
        operation_label_style = "font-size: 17px"
        operation_grid.addWidget(QLabel(""), 0, 0)
        for column, platform in enumerate(("Navis", "Sinistra", "Dextra"), start=1):
            header = QLabel(platform, self)
            header.setStyleSheet(f"font-weight: bold; {operation_label_style}")
            operation_grid.addWidget(header, 0, column)

        operation_modules = {
            "Star Tracking": ("NavisStarTracker", "SinistraStarTracker", "DextraStarTracker"),
            "Coarse Metrology": (None, "SinistraCoarseMet", "DextraCoarseMet"),
            "Fibre Injection": ("NavisFiberInjection", None, None),
        }
        for row, (operation, module_names) in enumerate(operation_modules.items(), start=1):
            header = QLabel(operation, self)
            header.setStyleSheet(f"font-weight: bold; {operation_label_style}")
            operation_grid.addWidget(header, row, 0)
            for column, module_name in enumerate(module_names, start=1):
                status = QLabel("Unresponsive", self)
                status.setStyleSheet(f"color: #ff7e40; {operation_label_style}")
                operation_grid.addWidget(status, row, column)
                if module_name:
                    self.operation_statuses.setdefault(module_name, []).append(status)
        dashboard_controls.addLayout(operation_grid)

        fringe_layout = QHBoxLayout()
        fringe_label = QLabel("Fringe tracking", self)
        fringe_label.setStyleSheet(operation_label_style)
        fringe_layout.addWidget(fringe_label)
        self.fringe_status = QLabel("Unresponsive", self)
        self.fringe_status.setStyleSheet(f"color: #ff7e40; {operation_label_style}")
        fringe_layout.addWidget(self.fringe_status)
        fringe_layout.addStretch()
        dashboard_controls.addLayout(fringe_layout)
        dashboard_controls.addStretch()

        hbox0.addLayout(dashboard_controls, 65)

        """Edited by Qianhui: read status of individual modules from FSM server"""
        # fsm_status_dict = self.get_status_from_fsm()

        #For each tab...
        for tab in config:
            self.tab_widgets[tab] = QTabWidget()
            if tab == "Navis":
                self.tab_widgets[tab].setUsesScrollButtons(True)
                self.tab_widgets[tab].tabBar().setExpanding(False)
                self.tab_widgets[tab].setStyleSheet("QTabBar::tab { font-size: 10px; padding: 4px 6px; }")
            self.sub_tab_widgets[tab] = {}
            self.status_lights[tab] = {}
            self.status_texts[tab] = {}
            self.alive_light[tab] = {}
            self.alive_text[tab] = {}

            status_heading = QLabel(tab, self)
            status_heading.setStyleSheet("font-weight: bold; font-size: 18px; color: #ffd740;")
            status_layout.addWidget(status_heading)

            #For each sub tab
            for item in config[tab]:
                sub_config = dict(config[tab][item], port=self.port(config[tab][item]["port"]), FSM_address=self.FSM_address)
                name = sub_config["name"]
                IP = self.IPs[tab]

                class_name = sub_config.get("module_type")
                if class_name == "TargetWidget":
                    # Local fix 2026-12-09 (evening): the Target tab's star picker needs every robot's
                    # plate solver and star tracker camera (Navis first)
                    sub_config["star_trackers"] = collections.OrderedDict(
                        (robot, {"ps": (self.IPs[robot], self.port(config[robot]["PlateSolver"]["port"])),
                                 "cam": (self.IPs[robot], self.port(config[robot]["StarTracker"]["port"]),
                                         config[robot]["StarTracker"]["prefix"])})
                        for robot in ["Navis", "Sinistra", "Dextra"]
                        if "PlateSolver" in config[robot] and "StarTracker" in config[robot])
                if class_name:
                    widget_module = class_for_name(class_name, class_name)
                    self.sub_tab_widgets[tab][name] = widget_module(sub_config, IP)
                    self.tab_widgets[tab].addTab(self.sub_tab_widgets[tab][name], sub_config["tab_name"])

                    self.status_lights[tab][name] = QSvgWidget(self.sub_tab_widgets[tab][name].status_light)
                    self.status_texts[tab][name] = QLabel("", self)
                elif sub_config["tab_name"] == "Plate Solver":
                    self.sub_tab_widgets[tab][name] = CommandOnlyWidget(sub_config, IP)
                    self.tab_widgets[tab].addTab(self.sub_tab_widgets[tab][name], sub_config["tab_name"])


                # Each module has one combined FSM status.
                status_row = QHBoxLayout()
                self.alive_light[tab][name] = QSvgWidget("assets/green.svg")
                self.alive_text[tab][name] = QLabel("Unresponsive", self)
                self.alive_light[tab][name].setFixedSize(25,25)
                port_label = QLabel(sub_config["tab_name"], self)
                port_label.setStyleSheet("font-weight: bold")
                status_row.addWidget(port_label)
                status_row.addStretch()
                status_row.addWidget(self.alive_light[tab][name])
                status_row.addWidget(self.alive_text[tab][name])
                reboot_button = QPushButton("Reboot", self)
                reboot_button.clicked.connect(lambda checked, module_name=name: self.reboot_click(module_name))
                status_row.addWidget(reboot_button)
                status_layout.addLayout(status_row)

            #Add master tab
            self.addTab(self.tab_widgets[tab],tab)

        listBox.addLayout(hbox0)

        #Now show everything, and start status timers.
        self.setWindowTitle("Pyxis Server Gui")

        self.stimer = QTimer()

        self.auto_updater()

    def port(self, port):
        """Port to connect to, including any external (firewall) offset."""
        return str(int(port) + self.port_offset)

    """ Start the specified robot's FSM processes"""
    def start_FSM(self, robot):
        #self.send_fsm_command("start_pyxis") #!!! To add after we remove "screen"
        print(f"Starting FSM processes for robot: {robot}")
        if robot == "All":
            for robot_i in ["Navis", "Dextra", "Sinistra"]:
                self.send_fsm_command(f"start_STprocess {robot_i}")
        elif robot in ["Navis", "Dextra", "Sinistra"]:
            self.send_fsm_command(f"start_STprocess {robot}")
        else:
            print(f"{robot} not a valid robot name. Could not start sub-processes.")

    """ Stop the specified robot's FSM processes"""
    def stop_FSM(self, robot):
        #self.send_fsm_command("stop_pyxis") #!!! To add after we remove "screen"
        print(f"Stopping FSM processes for robot: {robot}")
        if robot == "All":
            for robot_i in ["Navis", "Dextra", "Sinistra"]:
                self.send_fsm_command(f"stop_STprocess {robot_i}")
        elif robot in ["Navis", "Dextra", "Sinistra"]:
            self.send_fsm_command(f"stop_STprocess {robot}")
        else:
            print(f"{robot} not a valid robot name. Could not stop sub-processes.")

    """Get the alive status from the FSM server"""
    def get_status_from_fsm(self, rcvtimeo=None):
        try:
            fsm_status = self.fsm_socket.send_command("status", rcvtimeo=rcvtimeo) # Local fix 2026-12-08: rcvtimeo
            if not fsm_status:
                self.response_label.append("FSM returned empty response")
                return {}
            if not self.fsm_socket.connected:
                return {"error": f"FSM status request failed: {fsm_status}"}
            fsm_status_str = fsm_status.decode() if isinstance(fsm_status, bytes) else fsm_status
            fsm_status_str = fsm_status_str.replace("True", '"True"').replace("False", '"False"').replace("'", '"')
            try:
                return json.loads(fsm_status_str)
            except json.JSONDecodeError as error:
                return {"error": f"FSM returned non-JSON status: {fsm_status!r} ({error})"}
        except Exception as e:
            return ({"error": str(e) + ", returned status: " + str(fsm_status)} if 'fsm_status' in locals() else {"error": str(e)})
    

    def get_indicators(self, isalive, connected, name, tab):
        if isalive == "True" and connected == "True":
            self.alive_light[tab][name].load("assets/green.svg")
            self.alive_text[tab][name].setText("Connected")
            status_text = "Connected"
        else:
            self.alive_light[tab][name].load("assets/red.svg")
            self.alive_text[tab][name].setText("Unresponsive")
            status_text = "Unresponsive"

        for status_label in self.operation_statuses.get(name, []):
            status_label.setText(status_text)

    
    def reboot_click(self, name):
        try:
            command = "reboot " + name
            response = self.fsm_socket.send_command(command)
            self.response_label.append(f"Response: {response}")
        except Exception as e:
            self.response_label.append(f"Reboot failed: {str(e)}")

    def send_fsm_command(self, command):
        try:
            response = self.fsm_socket.send_command(command)
            self.response_label.append(f"Response: {response}")
        except Exception as e:
            self.response_label.append(f"Command failed: {str(e)}")


    """ Function to refresh the status of all clients (REFRESH button) """
    def refresh_status(self):
        self._refresh_status(periodic=False)

    """ Local fix 2026-12-08: the same, from the timer: short FSM timeout and back-off after a failure """
    def periodic_refresh(self):
        self._refresh_status(periodic=True)

    def _refresh_status(self, periodic=False):
        tab_index = self.currentIndex()

        if tab_index == 0:
            if periodic and time.time() < self.fsm_poll_resume_time:
                return # FSM did not answer recently: skip this automatic poll (Local fix 2026-12-08)
            try:
                fsm_status_dict = self.get_status_from_fsm(rcvtimeo=self.FSM_POLL_TIMEOUT if periodic else None)
                #Assert that the dictionary doesn't contain an error key
                if "error" in fsm_status_dict:
                    message = "FSM returned error: " + fsm_status_dict["error"]
                    if periodic:
                        self.fsm_poll_resume_time = time.time() + self.FSM_POLL_BACKOFF
                        message += " (next automatic check in %d s; press REFRESH to check now)" % self.FSM_POLL_BACKOFF
                    self.response_label.append(message)
                    return
                self.fsm_poll_resume_time = 0.0
                missing_modules = []
                for tab in config:
                    for item in config[tab]:
                        sub_config = config[tab][item]
                        name = sub_config["name"]
                        module_status = fsm_status_dict.get(name)
                        if module_status is None:
                            missing_modules.append(name)
                            self.get_indicators("False", "False", name, tab)
                            continue
                        self.get_indicators(module_status.get("isalive", "False"),
                                            module_status.get("connected", "False"), name, tab)
                if missing_modules:
                    self.response_label.append("Return dict: " + str(fsm_status_dict))
                    self.response_label.append(
                        "FSM status missing modules: " + ", ".join(missing_modules))
                fringe_services = [status for name, status in fsm_status_dict.items()
                                   if "fringe" in name.lower()]
                self.fringe_status.setText("Connected" if any(
                    status.get("isalive") == "True" and status.get("connected") == "True"
                    for status in fringe_services) else "Unresponsive")
            except Exception as e:
                self.response_label.append(f"Error refreshing: {str(e)}")

        else:
            tab = list(config.items())[tab_index-1][0]
            subtab_index = self.tab_widgets[tab].currentIndex()
            item = list(config[tab].items())[subtab_index][0]
            sub_config = config[tab][item]
            name = sub_config["name"]
            widget = self.sub_tab_widgets[tab][name]
            if name in self.status_lights[tab]:
                widget.ask_for_status()
                self.status_lights[tab][name].load(widget.status_light)
                self.status_texts[tab][name].setText(widget.status_text)


    # def handle_fsm_status(self, fsm_status_dict):
    #     if "error" in fsm_status_dict:
    #         self.dashboard_mainStatus.setText("PYXIS STATUS: ERROR - " + fsm_status_dict["error"])
    #         return
    #     for tab in config:
    #         for item in config[tab]:
    #             sub_config = config[tab][item]
    #             name = sub_config["name"]
    #             self.get_indicators(fsm_status_dict, name, tab)
    #     self.dashboard_mainStatus.setText("PYXIS STATUS: Refreshed")


    """Function to auto update at a given rate"""
    def auto_updater(self):
        # self.refresh_status()
        # self.stimer.singleShot(refresh_time, self.auto_updater)
        #Edited by Qianhui to prevent the GUI from freezing
        self.stimer.timeout.connect(self.periodic_refresh) # Local fix 2026-12-08: short FSM timeout + back-off
        self.stimer.start(refresh_time)
        return

    """ Function to connect to the FSM. """#Edited by Qianhui to actually connect to the FSM server
    def connect_fsm(self):
        self.fsm_socket.send_command("")
        return

    """ Button to start or kill all servers. CURRENTLY DOES NOTHING"""
    # def power(self):
    #     if not self.fsm_socket.connected:
    #         self.response_label.append("FSM is not connected. Cannot reboot.")
    #         return
    #     else:
    #         if self.power_button.isChecked():
    #             response = self.fsm_socket.send_command("start_pyxis")
    #             self.response_label.append(f"Response: {response}")
    #             self.power_button.setText("Kill Servers")
    #             self.power_button.setStyleSheet("QPushButton {background-color: #550000; border-color: #550000; color: #ffd740}")
    #         else:
    #             response = self.fsm_socket.send_command("stop_pyxis")
    #             self.response_label.append(f"Response: {response}")
    #             self.power_button.setText("Start Servers")
    #             self.power_button.setStyleSheet("QPushButton {background-color: #005500; border-color: #005500; color: #ffd740}")
    #         return

    """ Send a command to the FSM server """
    # def send_to_FSM_server(self, text):
    #     try:
    #         response = self.fsm_socket.send_command(text)
    #     except:
    #         response = "*** Connection Error ***"
    #     if type(response)==str:
    #         self.response_label.append(response)
    #     elif type(response)==bool:
    #         if response:
    #             self.response_label.append("Success!")
    #         else:
    #             self.response_label.append("Failure!")
    #     self.line_edit.setText("")

    """ Parse a command and send it to the FSM server"""
    def command_enter(self):
        self.send_fsm_command(str(self.line_edit.text()))
        self.line_edit.setText("")

    # """What happens when you click the status button"""
    def status_click(self):
        try:
            fsm_status_dict = self.get_status_from_fsm()
            #print out the status in a readable format
            navis_dict = {k: v for k, v in fsm_status_dict.items() if "Navis" in k or "CoarseMet" in k}
            self.response_label.append("-"*10  + "Navis" + "-"*10)
            self.response_label.append(str(navis_dict))

            dextra_dict = {k: v for k, v in fsm_status_dict.items() if "Dextra" in k and "CoarseMet" not in k}
            self.response_label.append("-"*10  + "Dextra" + "-"*10)
            self.response_label.append(str(dextra_dict))

            sinistra_dict = {k: v for k, v in fsm_status_dict.items() if "Sinistra" in k and "CoarseMet" not in k}
            self.response_label.append("-"*10  + "Sinistra" + "-"*10)
            self.response_label.append(str(sinistra_dict))
        except Exception as e:
            self.response_label.append(f"Error getting status: {str(e)}")


class PyxisMainWindow(QWidget):
    """Top-level window. Closing it stops every camera feed and quits the GUI.

    Camera feed windows are separate top-level windows, and each feed timer calls
    feed_window.show() on every tick, so without this the GUI process kept running
    (and kept popping feed windows back up) after the main window was closed.
    Only local GUI state is touched here: no command is sent to any server, so
    cameras on the robots stay in whatever state they were in.
    """
    pyxis_app = None # Set once the PyxisGui tab widget exists

    def closeEvent(self, event):
        if self.pyxis_app is not None:
            for tab_widgets in self.pyxis_app.sub_tab_widgets.values():
                for widget in tab_widgets.values():
                    camera_button = getattr(widget, "Camera_button", None)
                    if camera_button is not None:
                        camera_button.setChecked(False) # The next feed tick then stops instead of re-showing
                    feed_window = getattr(widget, "feed_window", None)
                    if feed_window is not None:
                        feed_window.close()
                    picker_window = getattr(widget, "picker_window", None) # Local fix 2026-12-09 (evening)
                    if picker_window is not None:
                        picker_window.timer.stop()
                        picker_window.close()
        event.accept()
        QApplication.quit()


# Start application
app = QApplication(sys.argv[:1] + qt_args)
app.setStyle("Fusion")
apply_stylesheet(app, theme='dark_amber_JH.xml')  #Design file

main = PyxisMainWindow()
main.resize(1200, 750)

#Add logo
logo_wig = QWidget()
header = QHBoxLayout(logo_wig)
logo = QLabel()
qpix = QPixmap('assets/Pyxis_logo.png')
qpix = qpix.scaledToWidth(80)
logo.setPixmap(qpix)
header.addWidget(logo)

# MAKE IP DICT
IPs = pyxis_config["IP"]
IP_dict = {}
IP_internal = collections.OrderedDict({k: IPs[k] for k in ["FSM","Navis","Dextra","Sinistra"]})
IP_external = collections.OrderedDict({k: IPs["External"] for k in ["FSM","Navis","Dextra","Sinistra"]})
IP_dict["Internal"] = IP_internal
IP_dict["External"] = IP_external
IP_dict["FSM_port"] = IPs["FSM_port"]
IP_dict["External_port_offset"] = int(IPs.get("External_port_offset", 0))

use_external = pyxis_config["IP"]["UseExternal"] if args.use_external is None else args.use_external
if use_external:
    connection = f"external {IPs['External']} (port offset {IP_dict['External_port_offset']})"
else:
    connection = "internal LAN IPs"
print(f"Connecting via {connection}")

pyxis_app = PyxisGui(pyx_IPs=IP_dict, use_external=use_external)
main.pyxis_app = pyxis_app

vbox = QVBoxLayout(main)

vbox.addWidget(logo_wig)
vbox.addWidget(pyxis_app)

main.setWindowTitle(f"Pyxis Control ({connection})")
icon_path = os.path.join(os.path.dirname(__file__), 'assets', 'telescope.jpg')
if os.path.exists(icon_path):
    app.setWindowIcon(QIcon(icon_path))

main.show()

sys.exit(app.exec_())
