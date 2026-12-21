#!/home/pyxisuser/miniconda3/bin/python
"""#!/usr/bin/env python"""
"""
A finite state machine that stores the state of the Pyxis servers, and also
is a server itself. 

All server commands are in the class FSM, which owns the dictionary of clients.

Each client is a very simple class with key properties "name", "IP", "port" and 
booleans for status types. 

*** Note that there is a notation error here: the FSM is a client to the pyxis servers,
so usually you would call the array of servers "servers" and the FSM would be a "client" to them. 
But in this code, we call the pyxis servers "clients", which is confusing... ***
"""
import sys
import pytomlpp
import collections
import zmq
import json
import inspect
import time
import os # 2026-12-21: the baseline limits are kept in a file beside the config
from subprocess import call

print("Running with Python:", sys.executable)

sys.path.insert(0, './classes')
from classes.client_socket import ClientSocket
from classes.robot_states import RC_GSS_STATES, RC_ST_STATES, state_name
from classes import battery as battery_mod # Local fix 2026-12-08: deputy battery monitoring
from classes import motor_current as motor_mod # Local fix 2026-12-08: motor-rail current monitoring

#Load config file
CONFIG_PATH = sys.argv[1] if len(sys.argv) > 1 else "port_setup.toml" # 2026-12-21: also where baseline_limits.json goes
config = pytomlpp.load(CONFIG_PATH)

#The overall config, that include the FSM_port
pyxis_config = config["Pyxis"]

#The config for all the clients, which give the port.
config.pop("Pyxis")
config = collections.OrderedDict({k: {key: value for key, value in sorted(config[k].items(), key=lambda x:x[1]["port"])}  for k in ["Navis","Dextra","Sinistra"]})

#Edited by Qianhui: define systemctl command dictionary, e.g., NavisRobotControl: pyxis-robot.
systemctl_commands = {
    "NavisRobotControl": "pyxis-robot",
    "NavisChiefAux": "pyxis-auxillary",
    "DextraCoarseMet": "pyxis-dextra-met",
    "SinistraCoarseMet": "pyxis-sinistra-met",
    "NavisFiberInjection": "pyxis-fiber-injection",
    "NavisStarTracker": "pyxis-fst",
    "NavisScienceCam": "pyxis-science-camera"
}

#Define our client class
class Client:
    def __init__(self, name, IP, port, prefix, n_state_machines, settings=None):
        self.name = name
        self.settings = settings or {} # Local fix 2026-12-08: this server's entry in port_setup.toml
        if self.name.startswith("Navis"):
            self.robot = "Navis"
        elif self.name.startswith("Dextra"):
            self.robot = "Dextra"
        elif self.name.startswith("Sinistra"):
            self.robot = "Sinistra"
        self.IP = IP
        self.port = port
        self.prefix = prefix
        self.status = {}  # Dictionary to hold client status
        self.nerrors = 0  # Number of errors encountered
        self.isalive = True #Assume alive until proven otherwise
        self.socket = ClientSocket(IP=IP, Port=port, TIMEOUT=1000, logdir="FSMcommand_log")
        self.previous_log = {} # Dictionary to hold previous logs of client's state machine(s)
        self.n_state_machines = n_state_machines
        if self.n_state_machines > 0:
            for i in range(self.n_state_machines):
                self.previous_log[i] = "" # Initialise dictionary with empty logs (1 per state machine)

    def __repr__(self):
        return f"Client(name={self.name}, IP={self.IP}, port={self.port})"

from enum import Enum
class CoarseMetState(Enum):   
    """Enum for Course Metrolog"""
    RESET=0
    FINDING_LEDS=1
    AQUIRING=2 #LEDs can be seen, but outside 1/4 of beam diameter (5mm)
    TRACKING=3 #LEDs are within 1/4 of beam diameter (5mm)
    STOP = 4  # pause the alignment process for whatever reasons

class StarTrackerState(Enum):
    """Enum for Star Tracker"""
    SOFT_RESET = 0
    HARD_RESET = 1
    IDLE = 2
    READY_TO_SLEW = 3
    SLEW_BLIND = 4
    SLEW_CLOSE = 5
    CENTROIDING = 6
    STOP = 7

# A little messy, and copied from "Globals.h" in the robot control code.
ST_SERVER_STATE = {
    0: StarTrackerState.IDLE,
    1: StarTrackerState.READY_TO_SLEW,
    2: StarTrackerState.SLEW_BLIND,
    3: StarTrackerState.SLEW_CLOSE,
    4: StarTrackerState.CENTROIDING,
    5: StarTrackerState.SOFT_RESET,
}

# The robot turns by itself in these, on what the plate solver last sent (2026-12-17)
ST_MOVING_STATES = (StarTrackerState.SLEW_BLIND, StarTrackerState.SLEW_CLOSE, StarTrackerState.CENTROIDING)

# Human readable states
# RC GSS and RC ST state names are in classes/robot_states.py (shared with the GUI)
# PS states - copied from run_plate_solver.py, PlateSolverState
PS_states = {
    0: "IDLE", 
    1: "RUNNING", 
    2: "DISCONNECTED", 
    3: "ERROR", 
    4: "SIMULATION",
}
# FST states - copied from FineStarTrackerServer.cpp, FSTStatus
FST_states = {
    0: "PLATE_SOLVING", 
    1: "CENTROIDING", 
    2: "FST_ERROR",
}

class FSM:
    """Finite State Machine class that holds the state of all clients"""
    def __init__(self, port):
        self.clients = {}  # Dictionary to hold client objects
        # Open a zmq server socket for the FSM
        self.context = zmq.Context()
        self.socket = self.context.socket(zmq.REP)
        self.socket.bind(f"tcp://*:{port}")
        self.logdir = "FSMcommand_log"
        #Set the command dictionary for the FSM, using all methods of the FSM class
        #that do not start with '_'
        self.command_dict = {}
        for name, method in inspect.getmembers(self, predicate=inspect.ismethod):
            if not name.startswith('_'):
                self.command_dict[name] = method
        # Here we initialize the states of the FSM
        self.dextra_coarse_met_state = CoarseMetState.STOP #I will wait for the user to start the alignment process
        self.sinistra_coarse_met_state = CoarseMetState.STOP #I will wait for the user to start the alignment process
        self.star_tracker_states = {
            "Dextra": StarTrackerState.STOP,
            "Sinistra": StarTrackerState.STOP,
            "Navis": StarTrackerState.STOP
        }
        self.status_logs = {
            "Navis": "Navis_status_log.txt",
            "Dextra": "Dextra_status_log.txt",
            "Sinistra": "Sinistra_status_log.txt",
            "Event": "FSM_level_events_log.txt"
        }
        self.prev_st_logs = {
            "Navis": "",
            "Dextra": "",
            "Sinistra": "",
        }
        self.event_logs = {}
        # Local fix 2026-12-07 (night): what has already been sent to the servers since this
        # robot last entered READY_TO_SLEW (None = not in READY_TO_SLEW). See _run.
        self.st_ready_sent = {"Navis": None, "Dextra": None, "Sinistra": None}
        # Local fix 2026-12-09: whether the tracking gains have been sent to the robot controller
        # since this robot last entered SLEW_CLOSE. See _send_track_gains.
        self.st_gains_sent = {"Navis": False, "Dextra": False, "Sinistra": False}
        # 2026-12-17: riding out short gaps while a robot tracks, see _st_gap
        self.st_gap_since = {"Navis": None, "Dextra": None, "Sinistra": None}
        self.st_ps_since = {"Navis": None, "Dextra": None, "Sinistra": None}
        self.st_ps_sent = {"Navis": 0.0, "Dextra": 0.0, "Sinistra": 0.0}
        self.st_off_since = {"Navis": None, "Dextra": None, "Sinistra": None}
        self.st_stop_pending = {} # robot -> time of the stop that has not been confirmed, see stop_STprocess
        # Local fix 2026-12-08 (2nd review): whether the alignment process has given this deputy a
        # (possibly non-zero) translation that has not been stopped yet. _halt_deputy only acts then.
        self.cm_moving = {"DextraRobotControl": False, "SinistraRobotControl": False}
        self.cm_led = {} # Local fix 2026-12-09: freshness of the LED measurement, see _cm_leds_fresh
        # 2026-12-18: has the alignment of this deputy worked with the deputy tracking a star, and is it waiting
        # because the deputy no longer tracks (logged once). See _cm_deputy_stopped.
        self.cm_with_tracking = {"Dextra": False, "Sinistra": False}
        self.cm_held = {"Dextra": False, "Sinistra": False}
        self.range_proc = {"Dextra": None, "Sinistra": None} # Local fix 2026-12-09: see goto_range
        # 2026-12-21 (Shan): the distance each deputy may be from Navis, see set_baseline_limits
        self.baseline = self._baseline_load()
        self.baseline_seen = {"Dextra": None, "Sinistra": None}   # last distance measured here: (mm, time)
        self.baseline_out = {"Dextra": None, "Sinistra": None}    # since when the alignment has measured it outside
        self.baseline_trip = {"Dextra": None, "Sinistra": None}   # the last time a limit stopped something
        # Local fix 2026-12-08: deputy battery monitoring, one BatteryMonitor per robot with a
        # DeputyAux server (created in _add_client). See _process_battery.
        self.battery = {}
        self.last_battery_update = 0.0
        # Local fix 2026-12-08: motor-rail current monitoring (after Dextra's wheel driver burned),
        # one MotorCurrentMonitor per robot with an aux server: DA (deputies), CA (Navis ChiefAux).
        # See _process_motor_current.
        self.motor = {}
        self.motor_last_stop = {}

    def _add_client(self, name, IP, port, prefix="", n_state_machines = 0, settings=None):
        """Add a new client to the FSM"""
        self.clients[name] = Client(name, IP, port, prefix, n_state_machines, settings)
        if prefix == "DA":
            # The status poll (DA.status, every check_interval = 0.5 s) returns the power readings,
            # so 10 readings = the median of the last 5 s.
            self.battery[self.clients[name].robot] = battery_mod.BatteryMonitor.from_config(
                settings or {}, window=10, max_age=30.0)
        if prefix in ("DA", "CA"):
            # Local fix 2026-12-08: the same status poll carries Motor_current (mA); 10 readings =
            # median of the last 5 s, OVER after 2 readings in a row (about 1 s) above the limit.
            self.motor[self.clients[name].robot] = motor_mod.MotorCurrentMonitor.from_config(
                settings or {}, window=10, over_count=2, max_age=30.0)

    def _process_battery(self, robot, reply):
        """Local fix 2026-12-08. Feed a deputy aux status reply (or None) to that robot's battery
        monitor and act when the level changes:
          LOW      -> event log only (the GUI beeps);
          CRITICAL -> stop that robot: its star tracker process, its alignment process, and its
                      motors (RC.stop sets all velocities to zero). Sent once, when the level
                      becomes CRITICAL; after that the user can still move the robot by hand
                      (e.g. to park it), but start_STprocess / start_CMalign are refused until
                      the battery is swapped.
        Before this nothing outside the GUI looked at the battery voltage."""
        monitor = self.battery.get(robot)
        if monitor is None:
            return
        level = monitor.add(reply) if reply is not None else monitor.update()
        if not monitor.changed:
            return
        label = "error" if level in (battery_mod.LOW, battery_mod.CRITICAL) else "info"
        self._log_event(self.status_logs["Event"], label, "Battery",
                        f"{robot}: {monitor.previous_level} -> {level}. {monitor.describe()}")
        print(f"{robot} battery: {monitor.describe()}")
        if level == battery_mod.CRITICAL:
            self._battery_stop(robot)

    MOTOR_STOP_REPEAT = 5.0 # s between repeated RC.stop while the motor current stays OVER

    def _process_motor_current(self, robot, reply):
        """Local fix 2026-12-08. Feed an aux status reply (or None) to that robot's motor-current
        monitor (classes/motor_current.py) and act:
          HIGH -> event log (error); start_STprocess / start_CMalign refused while HIGH or OVER.
                  RC.stop would not help: the drivers hold current at rest, only switching the motor
                  power off does (the aux boards cannot switch it).
          OVER -> stop that robot like a CRITICAL battery (its processes and RC.stop), and repeat
                  RC.stop every MOTOR_STOP_REPEAT s while it stays OVER, so motion commanded from
                  the GUI is stopped too.
          OFF  -> event log (info): motor rail not powered."""
        monitor = self.motor.get(robot)
        if monitor is None:
            return
        level = monitor.add(reply) if reply is not None else monitor.update()
        if monitor.changed:
            label = "error" if level in (motor_mod.HIGH, motor_mod.OVER) else "info"
            self._log_event(self.status_logs["Event"], label, "Motor-Current",
                            f"{robot}: {monitor.previous_level} -> {level}. {monitor.describe()}")
            print(f"{robot} motor current: {monitor.describe()}")
        if level == motor_mod.OVER:
            now = time.time()
            if monitor.changed:
                self.motor_last_stop[robot] = now
                self._battery_stop(robot, reason="motor current OVER LIMIT", tag="Motor-Current")
            elif now - self.motor_last_stop.get(robot, 0.0) > self.MOTOR_STOP_REPEAT:
                self.motor_last_stop[robot] = now
                rc = self.clients.get(robot + "RobotControl")
                if rc is not None and rc.socket.connected:
                    rc.socket.send_command("RC.stop")
                    self._log_event(self.status_logs["Event"], "error", "Motor-Current",
                                    f"{robot}: still OVER ({monitor.last:.0f} mA): RC.stop sent again")

    def _motor_blocks(self, robot):
        """A message if this robot's motor current is HIGH or OVER (then processes are not started)."""
        monitor = self.motor.get(robot)
        if monitor is not None and monitor.update() in (motor_mod.HIGH, motor_mod.OVER):
            return f"Not started: {robot} {monitor.describe()}"
        return None

    def motor_status(self):
        """Motor-rail current of each robot (local fix 2026-12-08): level OK / HIGH / OVER / OFF /
        UNKNOWN, median, last and peak reading (mA), age of the last reading, and the thresholds."""
        now = time.time()
        out = {}
        for robot, monitor in self.motor.items():
            monitor.update(now)
            out[robot] = monitor.summary(now)
        return json.dumps(out)

    def _battery_stop(self, robot, reason="battery CRITICAL", tag="Battery"):
        """Stop everything that may move this robot (local fix 2026-12-08, see _process_battery;
        also used for an over-limit motor current, see _process_motor_current)."""
        done = []
        if self.star_tracker_states.get(robot, StarTrackerState.STOP) != StarTrackerState.STOP:
            self.stop_STprocess(robot) # sends RC.stop, RC.set_st 0, PS idle
            done.append("star tracker process stopped")
        cm_attr = robot.lower() + "_coarse_met_state"
        if getattr(self, cm_attr, CoarseMetState.STOP) != CoarseMetState.STOP:
            self.stop_CMalign(robot) # sends RC.stop
            done.append("alignment process stopped")
        if self._range_active(robot): # Local fix 2026-12-09
            self._range_end(robot, "FAILED", f"stopped: {reason}")
            done.append("move to distance stopped")
        rc = self.clients.get(robot + "RobotControl")
        if rc is not None and rc.socket.connected:
            response = rc.socket.send_command("RC.stop")
            done.append(f"RC.stop sent ({response!r})")
        else:
            done.append("robot controller not connected, RC.stop NOT sent")
        self._log_event(self.status_logs["Event"], "error", tag,
                        f"{robot}: {reason}: " + "; ".join(done))

    def _battery_blocks(self, robot):
        """A message if this robot's battery is CRITICAL (then processes are not started), else None."""
        monitor = self.battery.get(robot)
        if monitor is not None and monitor.update() == battery_mod.CRITICAL:
            return f"Not started: {robot} {monitor.describe()}"
        return None

    def power_status(self):
        """Battery level of each deputy (local fix 2026-12-08): level OK / LOW / CRITICAL / UNKNOWN,
        the aux-board reading, the estimated voltage at the battery terminals, the age of the last
        reading, and the thresholds."""
        now = time.time()
        out = {}
        for robot, monitor in self.battery.items():
            monitor.update(now)
            out[robot] = monitor.summary(now)
        return json.dumps(out)

    def _remove_client(self, name):
        """Remove a client from the FSM"""
        if name in self.clients:
            del self.clients[name]
            
    def _process_status(self, client_name, status):
        """Process the status of a client and update the FSM state accordingly"""
        client = self.clients[client_name]
        robot  = client.robot
        if client.prefix in ("DA", "CA"): # Local fix 2026-12-08: motor-rail current
            self._process_motor_current(robot, status)
        if client.prefix == "DA": # Local fix 2026-12-08: DA.status carries the power readings
            self._process_battery(robot, status)
            return
        logfile_path = self.status_logs[robot]
        # Update the StarTrackerState unless we are stopped.
        if self.star_tracker_states[robot] != StarTrackerState.STOP:
            if client.prefix == "RC":
                # Update the FSM state based on the robot control status
                server_state = status.get("st_status", 0) # RC ST state number
                if server_state >= 2: #If a state that the robot control transitions to itself.
                    if self.star_tracker_states[robot] != StarTrackerState.SOFT_RESET:
                        self.star_tracker_states[robot] = ST_SERVER_STATE.get(server_state, StarTrackerState.STOP)
                        self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "Updated from RC server")                 
            elif client.prefix == "PS":
                # Update the FSM state based on the plate solver status
                server_state = status.get("state", 0)
                if self.star_tracker_states[robot] in ST_MOVING_STATES:
                    pass # 2026-12-17: the robot goes on by itself for a while, see _st_keep_plate_solver
                elif server_state == 2 or server_state == 3: # Plate Solver process error or disconnection
                    self.star_tracker_states[robot] = StarTrackerState.SOFT_RESET
                    self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "Error / Disconnect in PS server")
            elif client.prefix == "FST":
                server_state = status.get("status", 0)
                if server_state == 2: # FST camera error
                    self.star_tracker_states[robot] = StarTrackerState.SOFT_RESET
                    self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "Camera error in FST server")

    def _log_fsm_status(self, logfile_path, robot, machine_id, state, description):
        if self.prev_st_logs[robot] != machine_id + str(state) + description:
            self._log_status_helper(logfile_path, "FSM", machine_id, state, description, time.strftime('%Y-%m-%dT%H:%M:%S')) # Local fix 2026-12-08: was a set literal {…}
            self.prev_st_logs[robot] = machine_id + str(state) + description
    
    def _log_client_status(self, client_name, status):
        """
        Log client state transitions to the relevant robot's state record.
        Each new state transition should be logged only once.
        """
        client = self.clients[client_name]
        logfile_path = self.status_logs[client.robot]
        if client.prefix == "RC":
            state_RC_ST = state_name(RC_ST_STATES, status.get("st_status", 0)) # Default to ST_IDLE
            state_RC_GSS = state_name(RC_GSS_STATES, status.get("loop_status", 1)) # Default to ROBOT_IDLE

            if self._update_client_prev_log(client, 0, state_RC_ST):
                self._log_status_helper(logfile_path, "RC", "ST", state_RC_ST)
            if self._update_client_prev_log(client, 1, state_RC_GSS):
                self._log_status_helper(logfile_path, "RC", "GSS", state_RC_GSS)
        elif client.prefix == "PS":
            PS_index = status.get("state", 0) # Default to IDLE
            PS_state = PS_states.get(PS_index, "No state string at index: " + str(PS_index))
            PS_description = status.get("description", "")
            PS_transition = status.get("timestamp", "")

            if self._update_client_prev_log(client, 0, PS_state, PS_description, PS_transition):
                self._log_status_helper(logfile_path, "PS", "Main", PS_state, PS_description, PS_transition)
        elif client.prefix == "FST":
            FST_index = status.get("status", 0) # Default to PLATE_SOLVING
            FST_state = FST_states.get(FST_index, "No state string at index: " + str(FST_index))
            FST_description = status.get("description", "")

            if self._update_client_prev_log(client, 0, FST_state, FST_description):
                self._log_status_helper(logfile_path, "FST", "Main", FST_state, FST_description)

    def _update_client_prev_log(self, client, machine_id, state, description = "", transition_time = ""):
        """
        Check if a client status represents a state transition. Return True if so, False otherwise.
        Update client's previous log with the current state for future comparisons.
        """
        if machine_id in client.previous_log:
            current_log = str(state) + description #+ transition_time
            if client.previous_log[machine_id] != current_log:
                client.previous_log[machine_id] = current_log
                return True
            else:
                return False
        else:
            self._log_event(self.status_logs[client.robot], "error", "ID-Err", f"Error: Client {client.name} not initialised with state machine id {machine_id}.")
            return False

    def _log_status_helper(self, logfile_path, prefix, machine_id, state, description = "", transition_time = ""):
        """
        Log server state transition to a log_file in the format: 
            Time of logging, [info], time of transition (if unique/provided), server prefix, state machine id,  state, desription
        This is a helper function for _log_status()
        The logfile_path variable is the name of the status log within the log directory.
        """
        with open(self.logdir + "/" + logfile_path, "a") as log_file:
            try:
                if transition_time:
                    log_file.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}, [info], {prefix}, {machine_id}, {state}, {description}, {transition_time}\n")
                else:
                    log_file.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}, [info], {prefix}, {machine_id}, {state}, {description}, [No transition time]\n")
            except:
                log_file.flush()
            log_file.flush()

    def _log_event(self, logfile_path, label, id, description):
        """
        Log [label] entry for an event to a specified file if this is the first time the event has occurred,
        or if more than 5 seconds have passed since the same event was logged.
        """
        with open(self.logdir + "/" + logfile_path, "a") as log_file:
            try:
                log_file.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}, [{label}], {id}, {description}\n")
            except:
                log_file.flush()
            log_file.flush()

    def hello(self, name):
        """A simple test command to check if the FSM is working"""
        return f"Hello, {name}! The FSM is working."
    
    def help(self):
        """Return a dictionary of available commands and their descriptions"""
        help_dict = {}
        for command, func in self.command_dict.items():
            help_dict[command] = func.__doc__ or "No description available"
        return help_dict
    
    def quit(self):
        """Quit the FSM server"""  
        self.keepgoing = False
    
    def status(self):
        """Return the operational status of all clients"""
        status_dict = {}
        for client_name, client in self.clients.items():
            status_dict[client_name] = {
                "isalive": client.isalive,
                "connected": client.socket.connected
            }
        return status_dict

    def fsm_status(self, process):
        if process == "CM":
            cm_dict = {
                "Dextra": self.dextra_coarse_met_state,
                "Sinistra": self.sinistra_coarse_met_state
            }
            return cm_dict
        elif process == "ST":
            return self.star_tracker_states
        elif process == "FI":
            return {}

    def reconnect(self, client_name):
        """Reconnect a specific client by name. Accepts a plain name (internal calls)
        or a JSON string such as "NavisRobotControl" (typed commands)."""
        try:
            client_name = str(json.loads(client_name))
        except json.JSONDecodeError:
            pass # Already a plain name
        if client_name in self.clients:
            client = self.clients[client_name]
            # Set nerrors to 0, and the _run loop will reconnect.
            client.isalive = True
            client.nerrors = 0
            return f"Reconnecting {client_name}."
        else:
            return f"Client {client_name} not found."

    """Reboot a specific server by name"""
    def reboot(self, reboot_client_name):
        # Local fix 2026-12-08: behave like reconnect. The old code set socket.connected = True
        # although the socket had been closed after the failure, so the next command failed
        # with "not a socket", and it returned None (the GUI showed "null").
        try:
            reboot_client_name = str(json.loads(reboot_client_name))
        except (json.JSONDecodeError, TypeError):
            pass
        if reboot_client_name in self.clients:
            reboot_client = self.clients[reboot_client_name]
            reboot_client.isalive = True  # Reset the client's alive status, assuming reboot was successful
            reboot_client.nerrors = 0
            return f"Reconnecting {reboot_client_name} (the server itself is not restarted)."
            # Here we can implement the actual reboot command, e.g., using systemctl
            # if reboot_client_name in systemctl_commands:
            #     if call(["systemctl", "is-active", systemctl_commands[reboot_client_name]]) != 0:
            #         call(["systemctl", "restart", systemctl_commands[reboot_client_name]])
            #         return(f"Rebooting {reboot_client_name}. Please wait...")
            #     else:
            #         return(f"Client {reboot_client_name} is already active, no need to restart.")
            # else:
            #     return(f"No systemctl command defined for {reboot_client_name}. Cannot reboot.")
        else:
            return(f"Client {reboot_client_name} not found.")
         

    def start_pyxis(self):
        """start all pyxis.service"""
        if call(["systemctl", "is-active", "pyxis.service"]) != 0:
            call(["systemctl", "start", "pyxis.service"])
            return("Pyxis service started.")
        else:
            return("Pyxis service is already active, no need to start.")

    def stop_pyxis(self):
        """stop all pyxis.service"""
        if call(["systemctl", "is-active", "pyxis.service"]) == 0:
            call(["systemctl", "stop", "pyxis.service"])
            return("Pyxis service stop request sent.")
            
        else:
            return("Pyxis service is deactived, no need to stop.")
        
    def get_LEDs(self, deputyMet_name):
        """Get the positions of the LEDs on the specific deputy"""
        led_positions = {"LED1": "NULL", "LED2": "NULL"}
        try:
            response = self.clients[deputyMet_name].socket.send_command("CM.getLEDs")
            leds = json.loads(response)
            led_positions["LED1"] = (leds["LED1_x"], leds["LED1_y"])
            led_positions["LED2"] = (leds["LED2_x"], leds["LED2_y"])
        except Exception as e:
            print(f"Error getting LED positions: {e} for deputy {deputyMet_name}")
        return led_positions
    

    def _halt_deputy(self, deputyMet_name):
        """Local fix 2026-12-08: set the deputy's alignment translation to zero.

        RC.receive_AlignmentError 0, 0 is the same command the alignment loop uses, with zero
        offsets. With the robot controller from 2026-12-09 afternoon on, a deputy that tracks a star
        (ROBOT_TRACK) only gets its sideways/vertical velocities zeroed; otherwise, like every
        alignment step, it puts the robot controller into ROBOT_TRANSLATE. It is still only sent
        if this alignment process has itself sent the deputy a translation since the last stop
        (self.cm_moving), never to a deputy that the alignment never moved. Errors are only
        printed: this is called on paths that are already failing."""
        deputyRC_name = "DextraRobotControl" if deputyMet_name.startswith("Dextra") else "SinistraRobotControl"
        if deputyRC_name not in self.clients or not self.cm_moving.get(deputyRC_name, False):
            return
        rc = self.clients[deputyRC_name]
        if not rc.socket.connected:
            print(f"{deputyRC_name} is not connected: could not stop its alignment translation.")
            return
        try:
            rc.socket.send_command("RC.receive_AlignmentError 0, 0")
            self.cm_moving[deputyRC_name] = False
        except Exception as e:
            print(f"Could not stop the alignment translation of {deputyRC_name}: {e}")

    def _cm_deputy_stopped(self, deputy):
        """2026-12-18: True if the pupil alignment of this deputy must send nothing on this pass, because the deputy
        has stopped tracking.

        In the robot controller an alignment step (RC.receive_AlignmentError) only changes the sideways and vertical
        velocities of a robot that tracks (ROBOT_TRACK); a robot that does not track is TRANSLATED by it
        (robotControllerServerFuncs.cpp). So when a deputy that tracked with its alignment on was stopped (Stop on its
        Robot Control tab, RC.stop, stop_STprocess; or by itself: lifted, motor board lost), the next alignment step
        set it moving again, and the alignment went on moving it for as long as it was on: Stop did not stop it (seen
        in the simulation: Stop pressed 3 s after Start Align, and Sinistra was moved another 40 mm). Now, once the
        alignment has worked with the deputy tracking (its robot controller in ROBOT_TRACK, or its star tracker
        process running), and its robot controller says that it is no longer in ROBOT_TRACK:
          - the alignment sends no step; a translation it has sent since its last zero (possibly after the stop,
            before a status read showed it) is set to zero (_halt_deputy);
          - while the star tracker process of this state machine runs, the alignment waits: that process either
            brings the robot back to tracking (SOFT_RESET), or finds within ST_OFF_S that somebody else stopped it
            and goes to STOP;
          - otherwise the alignment process is stopped, as the star tracker process is (see _st_robot_off): whoever
            stopped the robot wanted it to stop. Start Align to go on.
        An alignment that was started on a deputy that does not track (by translation, e.g. indoors) is not changed,
        and nothing is changed while the robot controller's status is not known."""
        rc = self.clients.get(deputy + "RobotControl")
        status = rc.status if rc is not None else None
        if not isinstance(status, dict) or "loop_status" not in status:
            return False
        tracking = status["loop_status"] == 4 # ROBOT_TRACK
        st_state = self.star_tracker_states.get(deputy, StarTrackerState.STOP)
        if tracking or st_state != StarTrackerState.STOP:
            self.cm_with_tracking[deputy] = True
        if tracking or not self.cm_with_tracking[deputy]:
            if self.cm_held[deputy]:
                self.cm_held[deputy] = False
                self._log_event(self.status_logs["Event"], "info", "CM-Align", f"{deputy}: tracking again; the pupil alignment goes on.")
            return False
        self._halt_deputy(deputy + "CoarseMet")
        why = state_name(RC_GSS_STATES, status["loop_status"]) + (f", {status['fault']}" if status.get("fault") else "")
        if st_state != StarTrackerState.STOP:
            if not self.cm_held[deputy]:
                self.cm_held[deputy] = True
                self._log_event(self.status_logs["Event"], "info", "CM-Align",
                                f"{deputy}: not tracking ({why}) while its star tracker process is {st_state.name}: "
                                "the pupil alignment does not move it until it tracks again.")
            return True
        setattr(self, deputy.lower() + "_coarse_met_state", CoarseMetState.STOP)
        self.cm_led.pop(deputy + "CoarseMet", None)
        self.cm_with_tracking[deputy] = self.cm_held[deputy] = False
        self._log_event(self.status_logs["Event"], "error", "CM-Align",
                        f"{deputy}: no longer tracking ({why}): pupil alignment stopped. Each alignment step would move "
                        "a robot that does not track, and whoever stopped it wanted it to stop. Start Align to go on.")
        return True

    CM_LED_STALE_S = 3.0 # s without a new LED measurement before the deputy is stopped

    def _cm_leds_fresh(self, deputyMet_name, signature):
        """Local fix 2026-12-09: is the coarse metrology measurement a new one?

        The metrology server keeps answering with its last LED positions when the LEDs are not
        flashing (LED FLASH off) or are no longer found, and the alignment loop then drove the
        deputy at a constant velocity on a measurement that never changed: no feedback, it does
        not stop by itself (seen on Sinistra, 2026-12-09). A live measurement differs from the
        previous one in the last digits (sub-pixel centroids, about 2 per second), so:
        - the first reading after start_CMalign is only a baseline, never acted on;
        - a reading is fresh if it differs from the previous one, or the last change was less
          than CM_LED_STALE_S ago."""
        now = time.time()
        rec = self.cm_led.setdefault(deputyMet_name, {"sig": None, "changed": None, "since": now, "logged": False})
        if rec["sig"] is None:
            rec["sig"] = signature
            rec["since"] = now
            return False
        if signature != rec["sig"]:
            rec["sig"] = signature
            rec["changed"] = now
            if rec["logged"]:
                rec["logged"] = False
                self._log_event(self.status_logs["Event"], "info", "CM-Align",
                                f"{deputyMet_name}: LED positions are updating again, alignment continues.")
            return True
        return rec["changed"] is not None and (now - rec["changed"]) <= self.CM_LED_STALE_S

    def _is_zero(self, vec):
        return all(abs(v) < 1e-6 for v in vec.values())
    
    def _exceed_limits(self, dlt_p):
        MAX_MOVE = 1000 #in unit of mm
        """Check if the misalignment exceeds the limits"""
        if abs(dlt_p["x"]) > MAX_MOVE or abs(dlt_p["y"]) > MAX_MOVE:
            print("Y or Z misalignment exceeds safety limits (1 meter), please check manually.")
            return True
        else:
            return False
        
    def pupil_aquiring(self, deputyMet_name):
        """Start the pupil alignment process by passing misalignment between Coarse Metrology and Robot Control"""
        if deputyMet_name == "DextraCoarseMet":
            state_attr = "dextra_coarse_met_state"
            deputyRC_name = "DextraRobotControl"
            sub_config = config['Navis']['DextraCoarseMet']
            sign = -1 #Dextra CoarseMetCam is rotated 90 degree clockwise
        else:
            state_attr = "sinistra_coarse_met_state"
            deputyRC_name = "SinistraRobotControl"
            sub_config = config['Navis']['SinistraCoarseMet']
            sign = +1 #Sinistra CoarseMetCam is rotated 90 degree counter-clockwise
        beta, gamma, x0, alpha_c = sub_config["beta"], sub_config["gamma"], sub_config["x0"], sub_config["alpha_c"]
        print(f"x0: {x0}, alpha_c: {alpha_c}")
        x0_json = json.dumps({"x": x0[0], "y": x0[1]})
        alpha_c_json = json.dumps({"x": alpha_c[0], "y": alpha_c[1]})
        print(f"x0_json: {x0_json}, alpha_c_json: {alpha_c_json}")

        if self.clients[deputyMet_name].socket.connected:
            cmd = f'CM.getAlignmentError {beta}, {gamma}, {x0_json}, {alpha_c_json}'
            response = self.clients[deputyMet_name].socket.send_command(cmd)
            print("Sending command: "+cmd)
            # Parse the JSON response
            try:
                result = json.loads(response)
                alpha_1 = result["alpha_1"]
                alpha_2 = result["alpha_2"]
                dlt_p = result["dlt_p"]
                v_offset = dlt_p["x"] # vertical offset
                h_offset = dlt_p["y"] # horizontal offset
            except Exception as e:
                print(f"Error parsing alignment error response: {e} (response: {response})")
                return False

            # Local fix 2026-12-09: only act on a measurement that is new (see _cm_leds_fresh).
            if not self._cm_leds_fresh(deputyMet_name, json.dumps([alpha_1, alpha_2], sort_keys=True)):
                self._halt_deputy(deputyMet_name)
                rec = self.cm_led[deputyMet_name]
                last = rec["changed"] if rec["changed"] is not None else rec["since"]
                if not rec["logged"] and time.time() - last > self.CM_LED_STALE_S:
                    rec["logged"] = True
                    self._log_event(self.status_logs["Event"], "error", "CM-Align",
                                    f"{deputyMet_name}: the LED positions are not updating (LED FLASH off, camera not in "
                                    f"1-frame mode, or LEDs not seen). The deputy is not moved until they update.")
                setattr(self, state_attr, CoarseMetState.AQUIRING)
                return True

            # 2026-12-21: no step, and after BASELINE_OUT_S no alignment, outside the baseline limits (_baseline_align)
            deputy = deputyMet_name[:-len("CoarseMet")]
            d_now = None
            try:
                if "d_mm" in result:
                    d_now = float(result["d_mm"])
                else:   # a metrology server built before 2026-12-09 does not send it with the alignment error
                    r = json.loads(self.clients[deputyMet_name].socket.send_command("CM.getDistance"))
                    d_now = float(r["d_mm"]) if isinstance(r, dict) and r.get("valid") else None
            except Exception:
                d_now = None
            if self._baseline_align(deputy, d_now):
                if getattr(self, state_attr) != CoarseMetState.STOP:
                    setattr(self, state_attr, CoarseMetState.AQUIRING)
                return True

            if abs(v_offset) < 5 and abs(h_offset) < 5:
                print(f"Alignment is within 5mm in {deputyMet_name}. Coarse Metrlogy state is TRACKING now.")
                setattr(self, state_attr, CoarseMetState.TRACKING)
            else:
                setattr(self, state_attr, CoarseMetState.AQUIRING)

            #check if the misalignment exceeds the limits
            if self._exceed_limits(dlt_p):
                return False
            #check if the calculated misalignment is reasonable
            elif self._is_zero(alpha_1) and self._is_zero(alpha_2) and v_offset == -1 and h_offset == -1:
                print(f"Something went wrong in the image:compute_alignment_error in {deputyMet_name}. Cannot proceed")
                return False
            # check if the misalignment is already zero
            elif self._is_zero(alpha_1) and self._is_zero(alpha_2) and self._is_zero(dlt_p):
                print(f"Alignment is already perfect in {deputyMet_name}. No need to adjust.")
                # Local fix 2026-12-08: stop the velocity sent on the previous pass, or it overshoots.
                self._halt_deputy(deputyMet_name)
                return True
            
            #Pass the misalignment to the corresponding robot controller
            else:
                if self.clients[deputyRC_name].socket.connected:
                    cmd = f'RC.receive_AlignmentError {sign * v_offset}, {h_offset}'
                    self.cm_moving[deputyRC_name] = True # Local fix 2026-12-08 (2nd review), see _halt_deputy
                    response = self.clients[deputyRC_name].socket.send_command(cmd)
                    print(f"Sending misalignment to {deputyRC_name}. Delta_p: {dlt_p}")
                    return True
                else:
                    print(f"{deputyRC_name} is not connected, cannot send misalignment.")
                    print("Please ensure this deputy is awake and Pyxis is running. Trying to reconnect now.")
                    self.reconnect(deputyRC_name)
                    return False
                    
        else:
            print(f"{deputyMet_name} is not connected, cannot start pupil alignment process.")
            print("Trying to reconnect to the deputy metrology camera.")
            self.reconnect(deputyMet_name)
            return False


    def _cm_stop_command(self, deputy_name):
        """Local fix 2026-12-09 (afternoon): how Stop Align stops the deputy. RC.stop also ends star
        tracking (ROBOT_TRANSLATE, gains zero), so while this deputy is tracking only the alignment
        velocities are set to zero; the robot controller keeps tracking (it changes only the
        sideways/vertical velocities when it is in ROBOT_TRACK).
        Local fix 2026-12-16: "is tracking" is now what the robot controller itself says
        (RC.status, ROBOT_TRACK), not only whether this state machine started it. On 9 December the
        tracking had been started by hand, the state machine thought the process was stopped, and
        Stop Align ended Sinistra's tracking at 21:46:54. If the robot controller gives no usable
        answer: RC.stop, as before. To stop the deputy altogether, press Stop on its Robot Control
        tab after Stop Align."""
        if self.star_tracker_states.get(deputy_name, StarTrackerState.STOP) != StarTrackerState.STOP:
            return "RC.receive_AlignmentError 0, 0"
        try:
            status = json.loads(self.clients[deputy_name + "RobotControl"].socket.send_command("RC.status"))
            tracking = status.get("loop_status") == 4 # ROBOT_TRACK
        except Exception as e:
            print(f"Stop Align: no usable RC.status from {deputy_name} ({e}); sending RC.stop.")
            tracking = False
        if tracking:
            self._log_event(self.status_logs["Event"], "info", "CM-Align",
                            f"{deputy_name}: alignment stopped; the robot is in ROBOT_TRACK and keeps tracking.")
            return "RC.receive_AlignmentError 0, 0"
        return "RC.stop"

    def stop_CMalign(self, deputy_name):
        """Stop the pupil alignment process of the specified deputy"""
        if deputy_name in self.cm_with_tracking: # 2026-12-18, see _cm_deputy_stopped
            self.cm_with_tracking[deputy_name] = self.cm_held[deputy_name] = False
        if deputy_name == "Dextra":
            self.dextra_coarse_met_state = CoarseMetState.STOP
            self.cm_led.pop("DextraCoarseMet", None) # Local fix 2026-12-09
            if self.clients["DextraRobotControl"].socket.connected:
                response = self.clients["DextraRobotControl"].socket.send_command(self._cm_stop_command("Dextra"))
                self.cm_moving["DextraRobotControl"] = False # Local fix 2026-12-08 (2nd review)
        elif deputy_name == "Sinistra":
            self.sinistra_coarse_met_state = CoarseMetState.STOP
            self.cm_led.pop("SinistraCoarseMet", None) # Local fix 2026-12-09
            if self.clients["SinistraRobotControl"].socket.connected:
                response = self.clients["SinistraRobotControl"].socket.send_command(self._cm_stop_command("Sinistra"))
                self.cm_moving["SinistraRobotControl"] = False # Local fix 2026-12-08 (2nd review)
        else:
            print(f"Unknown deputy name: {deputy_name}. Cannot stop alignment process. Choose Dextra or Sinistra.")
        return None

    def start_CMalign(self, deputy_name):
        """Start the pupil alignment process of the specified deputy"""
        blocked = self._battery_blocks(deputy_name) or self._motor_blocks(deputy_name) # Local fix 2026-12-08
        if blocked:
            self._log_event(self.status_logs["Event"], "error", "Start-Refused", blocked)
            return blocked
        if self._range_active(deputy_name): # Local fix 2026-12-09: both would command the same robot
            return f"Not started: {deputy_name} is being moved to a set distance. Stop that first."
        # Local fix 2026-12-09: the first LED reading after a start is a baseline only.
        self.cm_led.pop(f"{deputy_name}CoarseMet", None)
        if deputy_name in self.cm_with_tracking: # 2026-12-18, see _cm_deputy_stopped
            self.cm_with_tracking[deputy_name] = self.cm_held[deputy_name] = False
        if deputy_name in self.baseline_out: # 2026-12-21, see _baseline_align
            self.baseline_out[deputy_name] = None
        if deputy_name == "Dextra":
            self.dextra_coarse_met_state = CoarseMetState.RESET
        elif deputy_name == "Sinistra":
            self.sinistra_coarse_met_state = CoarseMetState.RESET
        else:
            print(f"Unknown deputy name: {deputy_name}. Cannot start alignment process. Choose Dextra or Sinistra.")
        return None

    # ------------------------------------------------------------------------------------------
    # Local fix 2026-12-09: move a deputy to a chosen distance from Navis ("baseline length").
    #
    #   goto_range <Dextra|Sinistra> <mm>   start; answers None, or the reason it did not start
    #   stop_range <Dextra|Sinistra>        stop it (zero velocity)
    #   range_status                        JSON, state and numbers for both deputies
    #
    # Closed loop on the coarse metrology range (CM.getDistance, already scaled by range_scale):
    # the deputy drives along its x axis at up to RANGE_VMAX mm/s, slower near the target, and is
    # stopped inside +-RANGE_TOL_MM. It runs here rather than in the GUI so that a frozen or closed
    # GUI cannot leave the robot driving. Like the pupil alignment it only acts on a measurement
    # that is new (LED flash on, camera in 1-frame mode); otherwise the deputy is held still.
    # It only changes the distance: sideways and height are the pupil alignment's job, and the
    # two are not allowed to run together (both send the robot velocities).
    RANGE_MIN_MM, RANGE_MAX_MM = 500.0, 2500.0   # accepted targets
    RANGE_TOL_MM = 3.0            # done when inside this for RANGE_SETTLE new measurements
    RANGE_SETTLE = 3
    RANGE_VMAX, RANGE_VMIN, RANGE_GAIN = 5.0, 1.0, 0.25   # mm/s, mm/s, 1/s
    RANGE_PERIOD = 0.25           # s between steps
    RANGE_DIVERGE_MM = 30.0       # error grown by this much: wrong direction, stop
    RANGE_NO_MOTION_S = 10.0      # commanded this long with under 2 mm change: stop
    RANGE_TIMEOUT_S = 900.0

    def _range_active(self, deputy):
        p = self.range_proc.get(deputy)
        return p is not None and p["state"] in ("MOVING", "HOLD")

    def _range_send(self, deputy, vx, now=None):
        """Send the x velocity (mm/s, already signed for the robot); repeats are sent once a second."""
        p = self.range_proc[deputy]
        now = time.time() if now is None else now
        if p["v_sent"] is not None and abs(vx - p["v_sent"]) < 0.05 and now - p["t_sent"] < 1.0:
            return
        rc = self.clients[deputy + "RobotControl"]
        if not rc.socket.connected:
            return
        rc.socket.send_command(f"RC.translate 1,{vx:.2f},0,0,0,0,0,0")
        p["v_sent"], p["t_sent"] = vx, now

    def _range_end(self, deputy, state, message):
        p = self.range_proc[deputy]
        p["v_sent"] = None # force the zero through
        try:
            self._range_send(deputy, 0.0)
        except Exception as e:
            message += f" (zero velocity could not be sent: {e})"
        p["state"], p["message"], p["t_end"] = state, message, time.time()
        self._log_event(self.status_logs["Event"], "info" if state in ("DONE", "STOPPED") else "error", "Range",
                        f"{deputy}: move to {p['target']:.0f} mm {state}: {message}")

    def goto_range(self, deputy_name, target_mm=None):
        """Drive a deputy along its x axis until the coarse metrology range equals target_mm."""
        if deputy_name not in self.range_proc:
            return f"Not started: unknown deputy {deputy_name}. Choose Dextra or Sinistra."
        try:
            target = float(target_mm)
        except (TypeError, ValueError):
            return "Not started: give the distance in mm, e.g. goto_range Sinistra 1300"
        if not (self.RANGE_MIN_MM <= target <= self.RANGE_MAX_MM):
            return f"Not started: the distance must be between {self.RANGE_MIN_MM:.0f} and {self.RANGE_MAX_MM:.0f} mm."
        b = self.baseline.get(deputy_name)
        if b and not (b["min_mm"] <= target <= b["max_mm"]):     # 2026-12-21, see set_baseline_limits
            blocked = (f"Not started: {target:.0f} mm is outside the baseline limits of {deputy_name} ({b['min_mm']:.0f}-"
                       f"{b['max_mm']:.0f} mm, its board). Change them in the 3-D view if the board is elsewhere.")
            self._log_event(self.status_logs["Event"], "error", "Start-Refused", blocked)
            return blocked
        blocked = self._battery_blocks(deputy_name) or self._motor_blocks(deputy_name)
        if not blocked and getattr(self, deputy_name.lower() + "_coarse_met_state") != CoarseMetState.STOP:
            blocked = f"Not started: the pupil alignment of {deputy_name} is running. Stop Align first."
        if not blocked and self.star_tracker_states.get(deputy_name, StarTrackerState.STOP) != StarTrackerState.STOP:
            blocked = f"Not started: the star tracker process of {deputy_name} is running. Stop it first."
        if not blocked:
            for name in (deputy_name + "CoarseMet", deputy_name + "RobotControl"):
                if name not in self.clients or not self.clients[name].socket.connected:
                    blocked = f"Not started: {name} is not connected to the state machine."
                    break
        # 2026-12-17: RC.translate ends star tracking. Ask the robot itself: on 9 December tracking had been
        # started by hand and this state machine thought it was stopped (the same as for Stop Align).
        if not blocked and self._rc_tracking(deputy_name):
            blocked = f"Not started: {deputy_name} is tracking a star (ROBOT_TRACK). Stop that first."
        if blocked:
            self._log_event(self.status_logs["Event"], "error", "Start-Refused", blocked)
            return blocked
        sign = float(config['Navis'][deputy_name + 'CoarseMet'].get("approach_x_sign", 1))
        now = time.time()
        self.range_proc[deputy_name] = {
            "state": "MOVING", "message": "waiting for a new distance measurement", "target": target,
            "sign": sign, "t0": now, "t_end": None, "last_step": 0.0, "d": None, "d_start": None,
            "err_start": None, "sig": None, "since": now, "changed": None, "in_tol": 0,
            "v_sent": None, "t_sent": 0.0, "move_t": None, "move_d": None}
        self._log_event(self.status_logs["Event"], "info", "Range", f"{deputy_name}: move to {target:.0f} mm started")
        return None

    def stop_range(self, deputy_name):
        """Stop a move started with goto_range."""
        if deputy_name in self.range_proc and self._range_active(deputy_name):
            self._range_end(deputy_name, "STOPPED", "stopped by the user")
        return None

    def range_status(self):
        """JSON: the state of the goto_range move of each deputy."""
        out, now = {}, time.time()
        for deputy, p in self.range_proc.items():
            if p is None:
                out[deputy] = {"state": "IDLE"}
            else:
                out[deputy] = {"state": p["state"], "message": p["message"], "target_mm": p["target"],
                               "d_mm": p["d"], "error_mm": None if p["d"] is None else round(p["d"] - p["target"], 2),
                               "start_mm": p["d_start"], "running_s": round((p["t_end"] or now) - p["t0"], 1)}
        return json.dumps(out)

    def _range_step(self, deputy, now):
        """One step of the goto_range loop (called on every pass of _run)."""
        p = self.range_proc.get(deputy)
        if p is None or p["state"] not in ("MOVING", "HOLD") or now - p["last_step"] < self.RANGE_PERIOD:
            return
        p["last_step"] = now
        met, rc = self.clients[deputy + "CoarseMet"], self.clients[deputy + "RobotControl"]
        if not rc.socket.connected:
            return self._range_end(deputy, "FAILED", "the robot controller stopped answering")
        if now - p["t0"] > self.RANGE_TIMEOUT_S:
            return self._range_end(deputy, "FAILED", f"not there after {self.RANGE_TIMEOUT_S:.0f} s")

        d, sig, new, reply = None, None, False, None
        if met.socket.connected:
            reply = met.socket.send_command("CM.getDistance")
            try:
                r = json.loads(reply)
                if isinstance(r, dict) and "d_mm" not in r and "error" in r:
                    # a metrology server built before 2026-12-09 (not restarted since) has no such command
                    return self._range_end(deputy, "FAILED", f"this metrology server has no CM.getDistance ({reply[:60]}); "
                                           "restart it with the current build")
                if r.get("valid") and 200.0 < float(r["d_mm"]) < 5000.0:
                    d, sig = float(r["d_mm"]), r.get("sep_px")
            except Exception:
                pass
        fresh = False
        if d is not None:
            if p["sig"] is None:
                p["sig"], p["since"] = sig, now          # baseline only, as in _cm_leds_fresh
            elif sig != p["sig"]:
                p["sig"], p["changed"], fresh, new = sig, now, True, True
            else:
                fresh = p["changed"] is not None and now - p["changed"] <= self.CM_LED_STALE_S
        if not fresh:
            self._range_send(deputy, 0.0, now)
            p["move_t"] = None
            last = p["changed"] if p["changed"] is not None else p["since"]
            if p["state"] != "HOLD" and now - last > self.CM_LED_STALE_S:
                p["state"] = "HOLD"
                p["message"] = ("the distance is not updating (LED flash off, camera not in 1-frame mode, or "
                                "LEDs not seen); the deputy is held still")
                self._log_event(self.status_logs["Event"], "error", "Range", f"{deputy}: {p['message']}")
            return
        if p["state"] == "HOLD":
            p["state"] = "MOVING"
            self._log_event(self.status_logs["Event"], "info", "Range", f"{deputy}: distance is updating again, moving on")

        p["d"] = d
        self.baseline_seen[deputy] = (d, now)
        out = self._baseline_outside(deputy, d)          # 2026-12-21: outside the limits it may only come back
        if out > 0 and out > p.setdefault("out_best", out) + self.BASELINE_WORSE_MM:
            return self._range_end(deputy, "FAILED", self._baseline_tripped(deputy, d, "move to a distance") +
                                   ", and it was moving further out")
        if out > 0:
            p["out_best"] = min(p["out_best"], out)
        err = d - p["target"]                            # > 0: too far, go towards Navis
        if p["d_start"] is None:
            p["d_start"], p["err_start"] = d, abs(err)
        if abs(err) > p["err_start"] + self.RANGE_DIVERGE_MM:
            return self._range_end(deputy, "FAILED", f"the distance error grew from {p['err_start']:.0f} to {abs(err):.0f} mm: "
                                   "wrong direction (approach_x_sign) or the robot is being moved by something else")
        if abs(err) <= self.RANGE_TOL_MM:
            self._range_send(deputy, 0.0, now)
            p["move_t"] = None
            p["in_tol"] += 1 if new else 0
            p["message"] = f"inside {self.RANGE_TOL_MM:.0f} mm, checking that it stays"
            if p["in_tol"] >= self.RANGE_SETTLE:
                self._range_end(deputy, "DONE", f"at {d:.1f} mm (target {p['target']:.0f} mm, started at {p['d_start']:.0f} mm)")
            return
        p["in_tol"] = 0
        v = max(-self.RANGE_VMAX, min(self.RANGE_VMAX, self.RANGE_GAIN * err))
        if abs(v) < self.RANGE_VMIN:
            v = self.RANGE_VMIN if err > 0 else -self.RANGE_VMIN
        if p["move_t"] is None:
            p["move_t"], p["move_d"] = now, d
        elif now - p["move_t"] > self.RANGE_NO_MOTION_S:
            if abs(d - p["move_d"]) < 2.0:
                return self._range_end(deputy, "FAILED", "the robot was commanded but the distance does not change. "
                                       "Is its control loop started (START on its Robot Control tab) and are the motors powered?")
            p["move_t"], p["move_d"] = now, d
        p["message"] = f"moving, {err:+.0f} mm to go"
        self._range_send(deputy, v * p["sign"], now)

    # ------------------------------------------------------------------------------------------
    # 2026-12-21 (Shan): baseline limits. The robots stand on three small boards, not on the ground; moved a little too
    # far, a deputy goes over the edge of its board. So each deputy has a distance from Navis it must stay within,
    # min_mm to max_mm: the coarse metrology distance (CM.getDistance d_mm, camera on Navis to the deputy's LEDs), the
    # same number as goto_range and the 3-D view's "Baseline (m)" use.
    #
    #   baseline_limits                              JSON: the limits of both deputies, the last distance measured here,
    #                                                and the last time a limit stopped something
    #   set_baseline_limits <Dextra|Sinistra> <min_mm> <max_mm>     answers None, or why not
    #
    # What a limit does here (whatever started the motion: the GUI, star_to_fibre.py, the 3-D view):
    #   - goto_range refuses a target outside the limits; a move that is outside them anyway (the deputy was put there)
    #     may only bring it back: if it goes BASELINE_WORSE_MM further out, it is stopped;
    #   - the pupil alignment sends no step while the distance it measures is outside the limits, and is stopped (the
    #     deputy goes on tracking, as with Stop Align) once it has been outside for BASELINE_OUT_S. A reading or two
    #     outside (a light taken for an LED, 21 Dec) only hold it for those steps.
    # The 3-D view's X/Y/Z jog keeps to the same limits itself (tools/view3d/view_command.py), reading them from here.
    # Moving a robot with the GUI's own buttons is not limited: the person pressing them sees where it is.
    # Kept in baseline_limits.json beside the config file (set from the 3-D view, or with the command above); without
    # that file: baseline_min_mm / baseline_max_mm in the deputy's CoarseMet entry of the config. Not set anywhere ("from":
    # "default"): RANGE_MIN_MM to RANGE_MAX_MM, i.e. nothing more is held back than before. The size of the boards is
    # not known, and a guessed narrow default could stop a night's run (decided 21 Dec, see CHANGES 7y).
    BASELINE_DEFAULT_MM = (500.0, 2500.0)   # = RANGE_MIN_MM, RANGE_MAX_MM
    BASELINE_SPAN_MM = 20.0                 # min and max at least this far apart
    BASELINE_OUT_S = 3.0                    # the alignment stops after this long outside (fresh readings; as CM_LED_STALE_S)
    BASELINE_WORSE_MM = 10.0                # a goto_range that starts outside may not go further out than this

    def _baseline_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(CONFIG_PATH)), "baseline_limits.json")

    def _baseline_load(self):
        out = {}
        try:
            with open(self._baseline_path(), encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        for deputy in ("Dextra", "Sinistra"):
            entry = config["Navis"].get(deputy + "CoarseMet", {}) if "Navis" in config else {}
            lo, hi, source = self.BASELINE_DEFAULT_MM[0], self.BASELINE_DEFAULT_MM[1], "default"
            if "baseline_min_mm" in entry and "baseline_max_mm" in entry:
                lo, hi, source = entry["baseline_min_mm"], entry["baseline_max_mm"], "config"
            s = saved.get(deputy) if isinstance(saved, dict) else None
            if isinstance(s, dict) and "min_mm" in s and "max_mm" in s:
                lo, hi, source = s["min_mm"], s["max_mm"], "saved"
            if self._baseline_bad(lo, hi):
                print(f"Baseline limits of {deputy} from the {source} are not usable ({lo}, {hi}): using the defaults.")
                lo, hi, source = self.BASELINE_DEFAULT_MM[0], self.BASELINE_DEFAULT_MM[1], "default"
            out[deputy] = {"min_mm": float(lo), "max_mm": float(hi), "from": source,
                           "set_at": s.get("set_at") if source == "saved" else None}
        return out

    def _baseline_bad(self, lo, hi):
        """None if lo, hi are usable limits, else why not."""
        try:
            lo, hi = float(lo), float(hi)
        except (TypeError, ValueError):
            return "give two distances in mm"
        if not (self.RANGE_MIN_MM <= lo and hi <= self.RANGE_MAX_MM):
            return f"the limits must be between {self.RANGE_MIN_MM:.0f} and {self.RANGE_MAX_MM:.0f} mm"
        if hi - lo < self.BASELINE_SPAN_MM:
            return f"the largest distance must be at least {self.BASELINE_SPAN_MM:.0f} mm more than the smallest"
        return None

    def _baseline_outside(self, deputy, d):
        """How far (mm) the distance d is outside the limits of this deputy: 0 inside."""
        b = self.baseline[deputy]
        return max(0.0, b["min_mm"] - d, d - b["max_mm"])

    def _baseline_tripped(self, deputy, d, what):
        b = self.baseline[deputy]
        side = "closer than" if d < b["min_mm"] else "further than"
        self.baseline_trip[deputy] = {"t": time.time(), "what": what, "d_mm": round(d, 1), "min_mm": b["min_mm"], "max_mm": b["max_mm"]}
        return f"{deputy} is {d:.0f} mm from Navis, {side} its baseline limits ({b['min_mm']:.0f}-{b['max_mm']:.0f} mm)"

    def set_baseline_limits(self, deputy_name=None, min_mm=None, max_mm=None):
        """set_baseline_limits <Dextra|Sinistra> <min_mm> <max_mm>: the distance from Navis (coarse metrology, mm) this
        deputy must stay within: its board. Kept for the next start. Answers None, or why not."""
        if deputy_name not in self.baseline:
            return "Not set: choose Dextra or Sinistra, e.g. set_baseline_limits Sinistra 950 1450"
        why = self._baseline_bad(min_mm, max_mm)
        if why:
            return f"Not set: {why}."
        lo, hi = round(float(min_mm), 1), round(float(max_mm), 1)
        new = dict(self.baseline)
        new[deputy_name] = {"min_mm": lo, "max_mm": hi, "from": "saved", "set_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        path = self._baseline_path()
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({k: {"min_mm": v["min_mm"], "max_mm": v["max_mm"], "set_at": v.get("set_at")} for k, v in new.items()
                           if v["from"] == "saved"}, f, indent=1)
            os.replace(path + ".tmp", path)
        except OSError as e:
            return f"Not set: could not write {path} ({e})."
        self.baseline = new
        self._log_event(self.status_logs["Event"], "info", "Baseline-Limits", f"{deputy_name}: {lo:.0f} to {hi:.0f} mm from Navis")
        return None

    def baseline_limits(self):
        """JSON: for each deputy, the distance from Navis it must stay within (min_mm, max_mm, where they come from),
        the last distance measured by this state machine (d_mm, d_age_s; None if none) and the last time a limit stopped
        something (trip: what, when, the distance then)."""
        out, now = {}, time.time()
        for deputy, b in self.baseline.items():
            seen = self.baseline_seen.get(deputy)
            trip = self.baseline_trip.get(deputy)
            out[deputy] = dict(b, d_mm=None if seen is None else round(seen[0], 1),
                               d_age_s=None if seen is None else round(now - seen[1], 1),
                               trip=None if trip is None else dict(trip, age_s=round(now - trip["t"], 1)))
        return json.dumps(out)

    def _baseline_align(self, deputy, d):
        """The pupil alignment of this deputy has a new distance d (mm, or None): True = send no step on this pass."""
        if d is None or d <= 0:
            return False
        now = time.time()
        self.baseline_seen[deputy] = (d, now)
        if self._baseline_outside(deputy, d) <= 0:
            if self.baseline_out[deputy] is not None:
                self.baseline_out[deputy] = None
                self._log_event(self.status_logs["Event"], "info", "Baseline-Limits",
                                f"{deputy}: back inside its baseline limits ({d:.0f} mm); the pupil alignment goes on.")
            return False
        self._halt_deputy(deputy + "CoarseMet")
        if self.baseline_out[deputy] is None:
            self.baseline_out[deputy] = now
            self._log_event(self.status_logs["Event"], "error", "Baseline-Limits",
                            f"{deputy}: {d:.0f} mm from Navis, outside its baseline limits: no alignment step.")
            return True
        if now - self.baseline_out[deputy] < self.BASELINE_OUT_S:
            return True
        why = self._baseline_tripped(deputy, d, "pupil alignment")
        setattr(self, deputy.lower() + "_coarse_met_state", CoarseMetState.STOP)
        self.cm_led.pop(deputy + "CoarseMet", None)
        self.cm_with_tracking[deputy] = self.cm_held[deputy] = False
        self.baseline_out[deputy] = None
        self._log_event(self.status_logs["Event"], "error", "Baseline-Limits",
                        f"{why}: pupil alignment stopped (the robot goes on tracking). Move it back onto its board "
                        "(inside the limits), then Start Align.")
        return True

    def start_STprocess(self, robot):
        """Start the ST&PO process on the specified robot. Can be used to exit a STOP state."""
        print("Initiating start_STprocess for robot:", robot)
        blocked = self._battery_blocks(robot) or self._motor_blocks(robot) # Local fix 2026-12-08
        if not blocked and robot in self.range_proc and self._range_active(robot): # Local fix 2026-12-09
            blocked = f"Not started: {robot} is being moved to a set distance. Stop that first."
        if blocked:
            self._log_event(self.status_logs["Event"], "error", "Start-Refused", blocked)
            return blocked
        if robot in ["Navis", "Dextra", "Sinistra"]:
            logfile_path = self.status_logs[robot]
            self.st_stop_pending.pop(robot, None) # 2026-12-17: an old, unconfirmed stop must not stop this one
            self.st_gap_since[robot] = self.st_ps_since[robot] = self.st_off_since[robot] = None
            self.star_tracker_states[robot] = StarTrackerState.SOFT_RESET
            self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], f"Start {robot}")
        else:
            print(f"Unknown platform name: {robot}. Cannot start ST process.")
        return None

    def _send_track_gains(self, robot):
        """Local fix 2026-12-09. Send the closed-loop gains to this robot's controller, once each
        time the robot enters SLEW_CLOSE.

        Nothing used to set them: the robot controller starts with all gains 0 and RC.stop (sent
        by every SOFT_RESET and STOP) zeroes them again, so in SLEW_CLOSE the robot did not move
        until somebody pressed "Set Gains" in the GUI - and stopped following again, with the
        state still SLEW_CLOSE, after any reset. The values are "track_gains" in this robot's
        RobotControl entry of port_setup.toml: [yaw, elevation, yaw integral, elevation integral].
        No such entry = nothing is sent (the old behaviour). Gains typed into the GUI afterwards
        stay until the robot next leaves SLEW_CLOSE.
        Signs: yaw must be NEGATIVE (checked on the robots 2026-12-08); elevation is POSITIVE once
        the elevation direction has been measured and set with RC.set_el_dir. Until then (RC.status
        "el_dir_set" false, or a robot controller too old to report it) the two elevation gains are
        sent as 0: with the wrong direction a positive elevation gain drives the telescope AWAY
        from the target."""
        self.st_gains_sent[robot] = True # once per entry, also when there is nothing to send
        rc_client = self.clients.get(robot + "RobotControl")
        if rc_client is None:
            return
        gains = rc_client.settings.get("track_gains")
        if not gains:
            return
        try:
            values = [float(g) for g in gains]
        except (TypeError, ValueError):
            values = []
        if len(values) != 4:
            self._log_event(self.status_logs["Event"], "error", "ST-Gains", f"{robot}: track_gains in port_setup.toml must be 4 numbers, got {gains!r}; no gains sent.")
            return
        if not rc_client.socket.connected:
            self.st_gains_sent[robot] = False # try again on the next pass
            return
        note = ""
        el_dir_set = isinstance(rc_client.status, dict) and rc_client.status.get("el_dir_set") is True
        if not el_dir_set and (values[1] != 0.0 or values[3] != 0.0):
            values[1] = values[3] = 0.0
            note = " Elevation gains sent as 0: the elevation direction has not been set (RC.set_el_dir)."
        # Local fix 2026-12-16: a robot_driver from before that day keeps summing and correcting on
        # an old offset while no new one arrives; with the present gains that overshoots and grows.
        if not (isinstance(rc_client.status, dict) and "offset_age_s" in rc_client.status) and (values[2] or values[3]):
            values = [max(-0.02, min(0.02, values[0])), max(-0.02, min(0.02, values[1])), 0.0, 0.0]
            note += " This robot_driver is older than 2026-12-16: gains limited to 0.02, no integral terms."
        command = "RC.set_gains " + ",".join(str(v) for v in values)
        response = rc_client.socket.send_command(command)
        self._log_event(self.status_logs["Event"], "error" if note else "info", "ST-Gains",
                        f"{robot}: entered SLEW_CLOSE, sent {command} (reply {response!r}).{note}")

    # ------------------------------------------------------------------------------------------
    # 2026-12-17: a robot that tracks no longer stops because of one missing reply.
    #
    # One status request without an answer within 1 s (a camera that is reconnecting, the network
    # outdoors, a plate solver that waited for another server) used to send every robot through
    # SOFT_RESET: RC.stop, gains zero, plate solver and camera started again. That also ended the
    # fibre search and the lock on the fibre. The robot controller of 16 December goes on turning with
    # the sky by itself for up to 120 s without new offsets, so a gap is now ridden out:
    #  - a server of a tracking robot that does not answer is asked again every ST_RETRY_S; only after
    #    ST_PATIENCE_S is there a SOFT_RESET, as before;
    #  - a plate solver that stopped (restarted, gave up on another server) is started again without
    #    touching the robot;
    #  - a robot that somebody else stopped (RC.stop, its Robot Control tab, robot_driver restarted) is
    #    reported and the process goes to STOP. It used to show SLEW_CLOSE for ever. Nothing is sent to
    #    the robot and it is not started again: whoever stopped it wanted it to stop.
    ST_PATIENCE_S = 30.0
    ST_RETRY_S = 2.0
    ST_OFF_S = 3.0

    def _rc_tracking(self, robot):
        """True if this robot's controller itself says it is in ROBOT_TRACK; False if not or no usable answer."""
        try:
            return json.loads(self.clients[robot + "RobotControl"].socket.send_command("RC.status")).get("loop_status") == 4
        except Exception:
            return False

    def _st_gap(self, robot, names, now):
        """Not all servers of a running process are connected: True = wait, False = give up (SOFT_RESET)."""
        since = self.st_gap_since[robot]
        missing = ", ".join(n for n in names if not self.clients[n].socket.connected)
        if since is None:
            since = self.st_gap_since[robot] = now
            self._log_event(self.status_logs["Event"], "error", "ST-Gap",
                            f"{robot}: no answer from {missing}; the robot goes on tracking, asking again for {self.ST_PATIENCE_S:.0f} s")
        if now - since <= self.ST_PATIENCE_S:
            return True
        self._log_event(self.status_logs["Event"], "error", "ST-Gap", f"{robot}: still no answer from {missing}: starting over")
        self.st_gap_since[robot] = None
        return False

    def _st_keep_plate_solver(self, robot, now):
        """While the robot moves by itself: start the plate solver again if it is not RUNNING. False = give up."""
        client = self.clients[robot + "PlateSolver"]
        state = client.status.get("state", 1) if isinstance(client.status, dict) else 1
        if state == 1:
            self.st_ps_since[robot] = None
            return True
        if self.st_ps_since[robot] is None:
            self.st_ps_since[robot] = now
        if now - self.st_ps_since[robot] > self.ST_PATIENCE_S:
            self.st_ps_since[robot] = None
            return False
        # only on a status read after the last command
        if client.last_check_time > self.st_ps_sent[robot] and now - self.st_ps_sent[robot] > self.ST_RETRY_S:
            self._log_event(self.status_logs["Event"], "error", "ST-Gap",
                            f"{robot}: the plate solver is {PS_states.get(state, state)} "
                            f"({client.status.get('description', '')}); starting it again")
            client.socket.send_command(f"PS.set_ps_st 1, {json.dumps('RUNNING Plate Solver again due to FSM')}")
            self.st_ps_sent[robot] = time.time()
        return True

    def _st_robot_off(self, robot, now):
        """True once the robot controller has said for ST_OFF_S that it is not tracking, while we think it is."""
        status = self.clients[robot + "RobotControl"].status
        if not isinstance(status, dict) or "loop_status" not in status:
            return False
        if status["loop_status"] == 4 and status.get("st_status", 0) >= 1:
            self.st_off_since[robot] = None
            return False
        if self.st_off_since[robot] is None:
            self.st_off_since[robot] = now
        return now - self.st_off_since[robot] > self.ST_OFF_S

    def _st_confirm_stop(self, robot, now):
        """Repeat the stop until the robot controller says it is not in ROBOT_TRACK (see stop_STprocess)."""
        p = self.st_stop_pending[robot]
        if now - p["t"] < p["wait"]:
            return
        rc = self.clients[robot + "RobotControl"]
        if not rc.socket.connected:
            rc.socket.send_command("", rcvtimeo=300) # reconnect now, do not wait for the next status check
            if rc.socket.connected:
                rc.socket.client.RCVTIMEO = rc.socket.TIMEOUT
        for again in (True, False): # look, stop, and look at once whether that has worked
            if not rc.socket.connected:
                break
            try:
                tracking = json.loads(rc.socket.send_command("RC.status")).get("loop_status") == 4
            except Exception:
                tracking = True
            if not tracking:
                del self.st_stop_pending[robot]
                return
            if again and rc.socket.connected:
                rc.socket.send_command("RC.stop")
                rc.socket.send_command("RC.set_st 0")
        p["n"] += 1
        p["t"], p["wait"] = time.time(), 1.0
        if p["n"] in (1, 5):
            self._log_event(self.status_logs["Event"], "error", "ST-Stop",
                            f"{robot}: the stop was not confirmed by its robot controller, sending it again ({p['n']})")
        if p["n"] >= 30:
            self._log_event(self.status_logs["Event"], "error", "ST-Stop",
                            f"{robot}: NOT CONFIRMED STOPPED after 30 tries. If it still turns, switch its motor power off.")
            del self.st_stop_pending[robot]

    def stop_STprocess(self, robot):
        """Stop the ST&PO process on the specified robot"""
        if robot in ["Navis", "Dextra", "Sinistra"]:
            logfile_path = self.status_logs[robot]
            self.star_tracker_states[robot] = StarTrackerState.STOP
            self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], f"Stop {robot}")
        else: 
            print(f"Unknown platform name: {robot}. Cannot stop ST process.")
            return None

        RC_name = robot + "RobotControl"
        PS_name = robot + "PlateSolver"
        if self.clients[RC_name].socket.connected:
            response = self.clients[RC_name].socket.send_command("RC.stop")        # RC GSS to ROBOT_TRANSLATE
            response = self.clients[RC_name].socket.send_command("RC.set_st 0")    # RC ST to ST_IDLE
        if self.clients[PS_name].socket.connected:
            description = "IDLE Plate Solver due to FSM STOP"
            response = self.clients[PS_name].socket.send_command(f"PS.set_ps_st 0, {json.dumps(description)}") # Plate Solver to IDLE
        # 2026-12-17: a lost RC.stop used to leave the robot tracking with the process shown as STOP. Ask at once,
        # and only if it did not work go on in _st_confirm_stop: somebody may start tracking by hand right after this.
        rc = self.clients[RC_name]
        self.st_stop_pending.pop(robot, None)
        if rc.socket.connected or (isinstance(rc.status, dict) and rc.status.get("loop_status") == 4):
            try:
                stopped = json.loads(rc.socket.send_command("RC.status")).get("loop_status") != 4
            except Exception:
                stopped = False
            if not stopped:
                self.st_stop_pending[robot] = {"t": time.time(), "wait": 0.3, "n": 0}

    def _test_logs(self):
        """
        Test update links.
        """
        description = "PS log desccription test"
        response = self.clients["NavisPlateSolver"].socket.send_command(f"PS.set_ps_st 0, {json.dumps(description)}")
        self._log_client_status("NavisPlateSolver", self.clients["NavisPlateSolver"].status)
        self.star_tracker_states["Navis"] = StarTrackerState.SOFT_RESET
        self._run()
               

    def _run(self):
        """Run the FSM server, listening for commands, and checking on clients
        one at a time """
        self.keepgoing = True
        check_interval = 0.5  # Check status every 0.5 seconds
        error_threshold = 1  # Number of errors before marking a client as dead
        # Local fix 2026-12-07: a client marked dead used to stay dead until someone sent
        # "reconnect" (a server busy for a couple of seconds, e.g. connecting a camera, was
        # enough). Now dead clients are probed again every dead_retry_interval seconds with a
        # short timeout, and at most one per loop pass, so servers that are really off (e.g. a
        # deputy that is powered down) only delay the loop by dead_probe_timeout_ms at a time.
        dead_retry_interval = 15  # seconds between probes of a dead client
        dead_probe_timeout_ms = 300
        while self.keepgoing:
            now = time.time()
            # Record the start time, as we want to run this at 2 Hz maximum.
            # loop_start = time.time()
            
            # Check for incoming commands to the FSM server socket, i.e. commands from the GUI.
            # We use zmq.NOBLOCK to avoid blocking the loop if no command is received.
            request_received = False
            reply_attempted = False
            try:
                message = self.socket.recv_string(flags=zmq.NOBLOCK)
                request_received = True
                self._log_event(self.status_logs["Event"],"info","Cmd-Rec",f"Received command: {message}")

                # Handle empty message as a connection ping
                if not message.strip():
                    reply_attempted = True
                    self.socket.send_string("CONNECT_FSM")
                    continue

                command, *args = message.split()
                if command in self.command_dict:
                    response = self.command_dict[command](*args)
                    reply_attempted = True
                    self.socket.send_string(str(response))
                else:
                    reply_attempted = True
                    self.socket.send_string(f"Unknown command: {command}")
            except zmq.Again:
                pass
            except zmq.ZMQError as error:
                error_message = f"ZeroMQ error {error.errno}: {error}"
                print(error_message)
                self._log_event(self.status_logs["Event"], "error", "Cmd-ZMQ-Err", error_message)
                if request_received and not reply_attempted:
                    try:
                        self.socket.send_string("Error processing command")
                    except zmq.ZMQError as reply_error:
                        reply_error_message = f"ZeroMQ error sending reply {reply_error.errno}: {reply_error}"
                        print(reply_error_message)
                        self._log_event(self.status_logs["Event"], "error", "Cmd-Reply-ZMQ-Err", reply_error_message)
            except Exception as error:
                error_message = f"Error processing command: {error}"
                print(error_message)
                self._log_event(self.status_logs["Event"], "error", "Cmd-Err", error_message)
                if request_received and not reply_attempted:
                    try:
                        self.socket.send_string("Error processing command")
                    except zmq.ZMQError as reply_error:
                        reply_error_message = f"ZeroMQ error sending reply {reply_error.errno}: {reply_error}"
                        print(reply_error_message)
                        self._log_event(self.status_logs["Event"], "error", "Cmd-Reply-ZMQ-Err", reply_error_message)
            
            #Now check the status of one client at a time
            dead_probe_done = False # at most one probe of a dead client per loop pass
            for client_name, client in self.clients.items():
                if now - client.last_check_time > check_interval:
                    client.last_check_time = now  # Update the last check time
                    if client.isalive:
                        if client.socket.connected:
                            try:
                                #Check if the client is alive by sending a status command.
                                #We expect a json structure as a response.
                                #The client_socket will handle the connection and disconnection.
                                # Local fix 2026-12-08: deputy aux servers are asked DA.reqpower (same
                                # power JSON): Dextra's aux server (older build) has no DA.status and
                                # answers {"error":"_Map_base::at"}, so its battery was never read.
                                status_cmd = "DA.reqpower" if client.prefix == "DA" else client.prefix + ".status"
                                response = client.socket.send_command(status_cmd)
                                if not client.socket.connected:
                                    raise ConnectionError(f"Status request failed: {response}")
                                client.status = json.loads(response)
                                self._log_client_status(client_name, client.status)
                                self._process_status(client_name, client.status)
                            except Exception as e:
                                self._log_event(
                                    self.status_logs["Event"], "error", "Proc-Err",
                                    f"Error checking server {client_name}: {e}, "
                                    f"response type: {type(response).__name__}, response: {response!r}")
                        elif client.nerrors < error_threshold:
                            # By convention, sending an empty command will try to reconnect. Automatically 
                            # reconecting like this is part of the "lazy pirate" pattern.
                            response = client.socket.send_command("")
                            if client.socket.connected:
                                client.isalive = True
                                client.nerrors = 0
                            else:
                                client.nerrors += 1
                                self._log_event(self.status_logs["Event"], "error", "Proc-Err", f"Server {client_name} is not responding with status, error count: {client.nerrors}")
                        else:
                            client.isalive = False
                            self._log_event(self.status_logs["Event"], "error", "Proc-Err", f"Server {client_name} is not responding with status, marking as dead after {client.nerrors} errors.")
                    elif not dead_probe_done and now - getattr(client, "last_dead_probe", 0) > (
                            self.ST_RETRY_S if self.st_gap_since.get(client.robot) is not None else dead_retry_interval): # 2026-12-17
                        # Probe a dead client again (local fix 2026-12-07, see above).
                        dead_probe_done = True
                        client.last_dead_probe = now
                        response = client.socket.send_command("", rcvtimeo=dead_probe_timeout_ms)
                        if client.socket.connected:
                            client.socket.client.RCVTIMEO = client.socket.TIMEOUT # the probe set the short timeout on the new socket
                            client.isalive = True
                            client.nerrors = 0
                            self._log_event(self.status_logs["Event"], "info", "Proc-Info", f"Server {client_name} is responding again, marking as alive.")
                    else:
                        # Here we could implement something to automatically try to restart the client.
                        """Jon has implemented this in the systemctl. !!!TODO """
                        # self.reboot(client)
                        pass
            # Local fix 2026-12-08: let battery readings of a deputy that stopped answering expire
            # (level UNKNOWN, logged once). New readings arrive through _process_status.
            if now - self.last_battery_update > 5.0:
                self.last_battery_update = now
                for battery_robot in self.battery:
                    self._process_battery(battery_robot, None)
                for motor_robot in self.motor: # Local fix 2026-12-08
                    self._process_motor_current(motor_robot, None)
            # # Wait until the next clock tick.
            time.sleep(0.01)  # Sleep for a short time to avoid busy waiting
            # time.sleep(max(0, 0.5 - (time.time() - loop_start)))  # Adjust sleep time to maintain a 10Hz loop

            # Local fix 2026-12-09: the goto_range moves (see goto_range). Never let them stop the loop.
            for range_deputy in ("Dextra", "Sinistra"):
                try:
                    self._range_step(range_deputy, time.time())
                except Exception as range_error:
                    print(f"goto_range step failed for {range_deputy}: {range_error}")
                    try:
                        self._range_end(range_deputy, "FAILED", f"internal error: {range_error}")
                    except Exception:
                        self.range_proc[range_deputy] = None

            """Deputy Metrology Alignment Process"""
            #Based on our current state and key status items from the servers, we can decide to transition to a different state.cm
            # We can only transition between status if we are connected.
            for CoarseMet in ["DextraCoarseMet", "SinistraCoarseMet"]:
                if CoarseMet == "DextraCoarseMet":
                    state_attr = "dextra_coarse_met_state"
                else:
                    state_attr = "sinistra_coarse_met_state"
                CMstate = getattr(self, state_attr)

                if self.clients[CoarseMet].socket.connected and CMstate != CoarseMetState.STOP:
                    # 2026-12-18: nothing that would move a deputy that has stopped tracking, see _cm_deputy_stopped
                    if self._cm_deputy_stopped(CoarseMet[:-len("CoarseMet")]):
                        time.sleep(0.01)
                        continue
                    if CMstate == CoarseMetState.RESET:
                    # If the DextraCoarseMet is connected, and the camera is running, we can transition to FINDING_LEDS
                        # Local fix 2026-12-08: the status is the parsed JSON reply {"camstate": "..."},
                        # not a string, so the old comparisons never matched and the coarse metrology
                        # process could never leave RESET.
                        camstate = self.clients[CoarseMet].status.get("camstate", "") if isinstance(self.clients[CoarseMet].status, dict) else str(self.clients[CoarseMet].status)
                        if camstate == "Camera Waiting":
                            print(f"{CoarseMet} camera is waiting, please start exposure.")
                        elif camstate.startswith("Camera Running"):
                            # If the camera is running, we can transition to FINDING_LEDS
                            setattr(self, state_attr, CoarseMetState.FINDING_LEDS)
                            print(f"{CoarseMet} state changed to FINDING_LEDS.")
                        else:
                            #The server is not connected to the camera. The user should connect the camera.
                            print(f"{CoarseMet}  is not connected to camera.")
                    elif CMstate == CoarseMetState.FINDING_LEDS:
                        #We read in the LED positions.
                        ledpositions = self.get_LEDs(CoarseMet)
                        led1 = ledpositions["LED1"]
                        led2 = ledpositions["LED2"]

                        # If we have sensible LED positions, we can transition to AQUIRING
                        if "NULL" not in led1 and "NULL" not in led2:
                            if led1[0]>0 and led1[1]>0 and led2[0]>0 and led2[1]>0:
                                setattr(self, state_attr, CoarseMetState.AQUIRING)
                            else:
                                # If the LED positions are not sensible, we can stay in FINDING_LEDS. Given this 
                                # means we are a long way out, we basically wait for the user to move the robot
                                # appropriately (they will know we are in this state on the FSM tab of the GUI)
                                setattr(self, state_attr, CoarseMetState.RESET)
                                print(f"LEDs in {CoarseMet} are not sensible, staying in FINDING_LEDS state.")
                        else:
                            setattr(self, state_attr, CoarseMetState.RESET)
                            print(f"LEDs in {CoarseMet} are not found, returning to RESET state.")

                    elif CMstate == CoarseMetState.AQUIRING or CMstate == CoarseMetState.TRACKING:
                        # Here we operate the pupil alignment process.
                        result = self.pupil_aquiring(f"{CoarseMet}")
                        #If the alignment process was failed, we reset the state to RESET.
                        if not result:
                            # Local fix 2026-12-08: the deputy keeps the last velocity it was sent
                            # (RC.receive_AlignmentError -> translate), so stop it before going back
                            # to RESET. Otherwise it drifts on with nothing watching it.
                            self._halt_deputy(CoarseMet)
                            setattr(self, state_attr, CoarseMetState.RESET)
                            print(f"Alignment process failed in {CoarseMet}, returning state to RESET.")
                        else:
                            print(f"{CoarseMet} pupil alignment process is running, state is {CMstate}.")
                    
                    time.sleep(0.01)  # Sleep to avoid busy waiting

                elif CMstate != CoarseMetState.STOP:
                    # If the DextraCoarseMet is not connected, we try to connect to it.
                    print(f"{CoarseMet} is not connected to FSM, trying to reconnect.")
                    # Local fix 2026-12-08: without the metrology camera nothing corrects the deputy
                    # any more, so stop the translation it was last given.
                    if CMstate in (CoarseMetState.AQUIRING, CoarseMetState.TRACKING):
                        self._halt_deputy(CoarseMet)
                    self.reconnect(CoarseMet)
                    setattr(self, state_attr, CoarseMetState.RESET)
                    time.sleep(0.01)  # Sleep to avoid busy waiting
                else:
                    pass  # If the state is STOP, we do nothing
            """ Star Tracker State Transitions """
            # Loop through each robot, and direct the respective robot controller to
            # make the appropriate state transitions based on the FSM state and the server status. 
            for robot in ["Navis","Dextra","Sinistra"]:
                ST_camera = robot + "StarTracker"
                RC_name   = robot + "RobotControl"
                PS_name   = robot + "PlateSolver"
                logfile_path = self.status_logs[robot]
                ST_state  = self.star_tracker_states.get(robot, StarTrackerState.STOP)
                # Relevant robot control and camera must be connected
                # The STOP state would be typically externally triggered by the user.
                if robot in self.st_stop_pending and ST_state == StarTrackerState.STOP: # 2026-12-17
                    self._st_confirm_stop(robot, time.time())
                if ST_state != StarTrackerState.STOP:
                    # If not any server connected, we must RESET the connection.
                    if not self.clients[RC_name].socket.connected or not self.clients[ST_camera].socket.connected or not self.clients[PS_name].socket.connected:
                        # 2026-12-17: not at once if the robot is turning by itself, see _st_gap
                        if ST_state in ST_MOVING_STATES and self._st_gap(robot, (RC_name, ST_camera, PS_name), time.time()):
                            time.sleep(0.05)
                            continue
                        self.star_tracker_states[robot] = StarTrackerState.SOFT_RESET
                        self._log_fsm_status(logfile_path, robot,"ST", self.star_tracker_states[robot], "FSM-Server Disconnection")
                    elif self.st_gap_since[robot] is not None:
                        self._log_event(self.status_logs["Event"], "info", "ST-Gap", f"{robot}: all servers answer again after "
                                        f"{time.time() - self.st_gap_since[robot]:.1f} s")
                        self.st_gap_since[robot] = None
                    if ST_state in ST_MOVING_STATES and self.star_tracker_states[robot] == ST_state: # 2026-12-17
                        if self._st_robot_off(robot, time.time()):
                            self.st_off_since[robot] = None
                            self.star_tracker_states[robot] = ST_state = StarTrackerState.STOP
                            self.st_gains_sent[robot] = False
                            rc_status = self.clients[RC_name].status
                            self._log_fsm_status(logfile_path, robot, "ST", ST_state, "The robot is no longer tracking")
                            self._log_event(self.status_logs["Event"], "error", "ST-Off",
                                            f"{robot}: its controller is no longer tracking ({state_name(RC_GSS_STATES, rc_status.get('loop_status', 1))}, "
                                            f"{state_name(RC_ST_STATES, rc_status.get('st_status', 0))}) although nobody asked this state machine to stop. "
                                            "Process set to STOP; start it again to go on.")
                            self.clients[PS_name].socket.send_command(f"PS.set_ps_st 0, {json.dumps('IDLE: the robot is no longer tracking')}")
                            time.sleep(0.05)
                            continue
                        if ST_state != StarTrackerState.CENTROIDING and not self._st_keep_plate_solver(robot, time.time()):
                            self.star_tracker_states[robot] = ST_state = StarTrackerState.SOFT_RESET
                            self._log_fsm_status(logfile_path, robot, "ST", ST_state, "Plate solver does not stay RUNNING")
                    
                    # Local fix 2026-12-07 (night): forget what was sent once we leave READY_TO_SLEW.
                    if ST_state != StarTrackerState.READY_TO_SLEW:
                        self.st_ready_sent[robot] = None

                    # Local fix 2026-12-09: closed-loop gains, once per entry into SLEW_CLOSE.
                    if ST_state != StarTrackerState.SLEW_CLOSE:
                        self.st_gains_sent[robot] = False
                    elif not self.st_gains_sent[robot]:
                        self._send_track_gains(robot)

                    if ST_state == StarTrackerState.READY_TO_SLEW:
                        # Local fix 2026-12-07 (night). These commands used to be sent on EVERY
                        # pass of this loop (about 5 times a second) while the robot controller's
                        # status is only read every check_interval (0.5 s). "RC.track 0..." zeroes
                        # the velocities and "RC.set_st 1" puts the robot controller back in
                        # ST_READY_TO_SLEW, so a blind slew the plate solver had just started was
                        # cancelled again and again until a status read happened to catch it, and
                        # the star tracker camera was stopped and restarted 5 times a second.
                        # Now each command is sent once per entry into READY_TO_SLEW, and repeated
                        # only when the server's own status shows it did not take (or, for the
                        # plate solver, that it went back to IDLE, e.g. after an image it could
                        # not solve).
                        st_camera_timeout_ms = 8000 # switchPlateSolve stops, reconfigures and restarts the camera
                        retry_interval = 2.0        # seconds before a command that did not take is repeated
                        sent = self.st_ready_sent[robot]
                        if sent is None:
                            sent = self.st_ready_sent[robot] = {"camera_ok": robot != "Navis", "t_camera": 0.0, "t_ps": 0.0, "t_rc": 0.0}
                        description = "RUNNING Plate Solver due to FSM READY_TO_SLEW"
                        t_now = time.time()
                        # Set FST state if dealing with Navis
                        if not sent["camera_ok"] and t_now - sent["t_camera"] > retry_interval:
                            response = self.clients[ST_camera].socket.send_command("FST.switchPlateSolve", rcvtimeo=st_camera_timeout_ms)
                            sent["t_camera"] = time.time()
                            print(response)
                            if response == '"Switched to Plate Solving Mode"': #!!!! OMG strings
                                sent["camera_ok"] = True
                            else:
                                self._log_event(self.status_logs["Event"], "error", "ST-Cmd", f"{robot}: FST.switchPlateSolve answered {response!r}; trying again in {retry_interval} s.")
                        if sent["camera_ok"]:
                            # Plate solver: start it; start it again if its status says it is IDLE.
                            ps_client = self.clients[PS_name]
                            ps_idle_again = ps_client.last_check_time > sent["t_ps"] and ps_client.status.get("state", 0) == 0
                            if sent["t_ps"] == 0.0 or (ps_idle_again and time.time() - sent["t_ps"] > retry_interval):
                                response = ps_client.socket.send_command(f"PS.set_ps_st 1, {json.dumps(description)}") # Sets PS to RUNNING
                                sent["t_ps"] = time.time()
                            # Robot controller: put it in ROBOT_TRACK / ST_READY_TO_SLEW; repeat only if a
                            # status read AFTER the command still shows ST_IDLE or not ROBOT_TRACK.
                            # (st_status >= 2 is handled in _process_status and takes us out of READY_TO_SLEW.)
                            rc_client = self.clients[RC_name]
                            rc_not_ready = rc_client.last_check_time > sent["t_rc"] and (
                                rc_client.status.get("st_status", 0) == 0 or rc_client.status.get("loop_status", 4) != 4)
                            if sent["t_rc"] == 0.0 or (rc_not_ready and time.time() - sent["t_rc"] > retry_interval):
                                if sent["t_rc"] != 0.0:
                                    self._log_event(self.status_logs["Event"], "error", "ST-Cmd", f"{robot}: robot controller not in ROBOT_TRACK / ST_READY_TO_SLEW after RC.track and RC.set_st 1; sending them again.")
                                response = rc_client.socket.send_command("RC.track 0, 0, 0, 0, 0, 0, 0, 0")       # Sets RC GSS to ROBOT_TRACK
                                response = rc_client.socket.send_command("RC.set_st 1")    # Sets RC ST to READY_TO_SLEW
                                sent["t_rc"] = time.time()
                    elif ST_state == StarTrackerState.CENTROIDING:
                        description = "IDLE Plate Solver due to FSM CENTROIDING"
                        response = self.clients[PS_name].socket.send_command(f"PS.set_ps_st 0, {json.dumps(description)}")  # Sets PS to IDLE
                    elif ST_state == StarTrackerState.SOFT_RESET:
                        # If connected to robot, stop all offset correction
                        if self.clients[RC_name].socket.connected:
                            response = self.clients[RC_name].socket.send_command("RC.set_st 0") #ST_IDLE
                            response = self.clients[RC_name].socket.send_command("RC.stop")     #ROBOT_TRANSLATE
                        else: # Otherwise, reconnect to server
                            self.reconnect(RC_name)

                        # If connected to plate solver, stop solving operations
                        if self.clients[PS_name].socket.connected:
                            description = "IDLE Plate Solver due to FSM SOFT_RESET"
                            response = self.clients[PS_name].socket.send_command(f"PS.set_ps_st 0, {json.dumps(description)}")
                        else:
                            self.reconnect(PS_name)

                        self.reconnect(ST_camera) # Reconnect ST camera server
                        time.sleep(0.01)  # Sleep to avoid busy waiting (copied from CM logic)

                        # Transition to READY_TO_SLEW if all servers connected 
                        if self.clients[RC_name].socket.connected and self.clients[ST_camera].socket.connected and self.clients[PS_name].socket.connected:
                            self.star_tracker_states[robot] = StarTrackerState.READY_TO_SLEW
                            self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "FSM-Servers (re)connected")
                        # Otherwise trigger a Hardware RESET
                        else:
                            self.star_tracker_states[robot] = StarTrackerState.HARD_RESET
                            self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "SOFT_RESET failed. HARD_RESET required.")
                    elif ST_state == StarTrackerState.HARD_RESET:
                        # TODO: Do some hardware reset things
                        self.star_tracker_states[robot] = StarTrackerState.SOFT_RESET
                        self._log_fsm_status(logfile_path, robot, "ST", self.star_tracker_states[robot], "HARD_RESET completed.")
                else: # STOP or IDLE state
                    self.st_gains_sent[robot] = False # Local fix 2026-12-09

                time.sleep(0.05)
            
#Initialise the FSM with the port from the config
fsm = FSM(pyxis_config['IP']['FSM_port'])

# FSM is only run on the local machine so it always connects to other servers via internal IP
# (UseExternal in the config only sets the GUI's default)
for robot in config:
    #For each sub tab
    for item in config[robot]:
        sub_config = config[robot][item]
        IP = pyxis_config["IP"][robot]
        fsm._add_client(sub_config["name"], IP, sub_config["port"], prefix = sub_config["prefix"], n_state_machines=sub_config["n_state_machines"], settings=sub_config)

if __name__ == "__main__":
    # Print the FSM clients for debugging
    for client_name, client in fsm.clients.items():
        print(f"Client: {client_name}, IP: {client.IP}, Port: {client.port}, Alive: {client.isalive}, Connected: {client.socket.connected}")
        client.last_check_time = 0  # Initialize last check time for each client
        client.nerrors = 0  # Initialize error count for each client
    # # Example of how to access a specific client
    # if "NavisRobotControl" in fsm.clients:
    #     navis_robot_control = fsm.clients["NavisRobotControl"]
    #     print(f"Navis Robot Control - IP: {navis_robot_control.IP}, Port: {navis_robot_control.port}")
        
    # Start the FSM server
    fsm._run()

    # Run logging test
    #fsm._test_logs()
    
    # After a "quit" command, we close the socket and exit
    fsm.socket.close()
    fsm.context.term()
