#!/usr/bin/env python
"""
To test:

import client_socket as cs
cl = cs.ClientSocket(IP="150.203.91.206", Port="4100")
"""
from __future__ import print_function, division
import time
import sys
import os

try:
    import zmq
except:
    print("Please install zmq, e.g. with 'pip install --user zmq' if you don't have sudo privliges.")
    raise UserWarning

# Default directory is the GUIcommand_log directory in the directory where the script is run.
# This is where the log files will be saved.
import os
TIMEOUT = 1000  # Default timeout for socket operations in milliseconds

class ClientSocket:
    def __init__(self,IP="127.0.0.1",Port="44010",TIMEOUT=TIMEOUT, logdir=None, auto_reconnect=False):
        """A socket

        auto_reconnect: after a timeout, try by itself to get the connection back (see
        _try_auto_reconnect). Off by default; the GUI turns it on, the state machine does not.
        """
        self.count=0
        self.auto_reconnect = auto_reconnect
        self.last_probe = 0.0
        self.Port = Port
        self.TIMEOUT = TIMEOUT
        if logdir is None:
            logdir = os.path.dirname(os.path.abspath(__file__)) + "/GUIcommand_log"
            if not os.path.exists(logdir):
                os.makedirs(logdir)
        self.logdir = logdir
        self.tcpstring = "tcp://"+IP+":"+Port
        try:
            # One context shared by every ClientSocket in the process. A context of its own per
            # socket costs ~10 file handles (I/O and reaper threads, kqueue, mailboxes), so the
            # ~25 sockets of the GUI ran into macOS's default limit of 256 open files.
            self.context = zmq.Context.instance()
            self.client = self.context.socket(zmq.REQ)
            self.client.connect(self.tcpstring)
            self.client.RCVTIMEO = self.TIMEOUT
            self.connected=True
            print('Socket open to server at {0}'.format(self.tcpstring))
        except:
            print('Could not open socket at {0}'.format(self.tcpstring))
            self.connected=False
            self.log_command("Could not open socket at {0}".format(self.tcpstring))

    def _discard_socket(self):
        """Discard a REQ socket that cannot safely issue another request."""
        try:
            self.client.setsockopt(zmq.LINGER, 0)
            self.client.close()
        except Exception:
            pass

    # How often (s) a lost connection is probed, and how long (ms) a probe waits for its answer.
    PROBE_INTERVAL = 3.0
    PROBE_TIMEOUT = 300

    def _try_auto_reconnect(self, command):
        """After a timeout, quietly check whether the server answers again.

        A server handles one command at a time, so a status poll or a frame request that arrives
        while it is busy (connecting a camera, stopping, saving) times out and the socket is
        marked as lost. Until now the only way back was to type e.g. "FST." in the command box.
        Here the same harmless probe (the bare prefix, which the server answers with an error
        and nothing else) is sent automatically, at most once every PROBE_INTERVAL seconds.
        The real command is only sent if the probe was answered just now, so nothing is ever
        queued for a server that is down.
        """
        if not self.auto_reconnect or "." not in command:
            return False
        now = time.time()
        if now - self.last_probe < self.PROBE_INTERVAL:
            return False
        self.last_probe = now
        self.send_command(command.split(".", 1)[0] + ".", rcvtimeo=self.PROBE_TIMEOUT)
        return self.connected

    def send_command(self, command, rcvtimeo=None):
        """Send a command"""
        if rcvtimeo is None:
            rcvtimeo = self.TIMEOUT

        # Empty, dotless, and incomplete commands are safe to use as reconnect probes.
        if (self.connected==False):
            command_suffix = command.split(".", 1)[1] if "." in command else ""
            if command and command_suffix and self._try_auto_reconnect(command):
                return self.send_command(command, rcvtimeo=rcvtimeo)
            if not command or not command_suffix:
                try:
                    self._discard_socket()
                    self.client = self.context.socket(zmq.REQ)
                    self.client.connect(self.tcpstring)
                    self.client.RCVTIMEO = rcvtimeo
                    self.client.send_string(command,zmq.NOBLOCK)
                    response = self.client.recv_string()
                except Exception as error:
                    self._discard_socket()
                    self.count += 1
                    message = "Reconnect attempt to {0} failed: {1} ({2:d} times).".format(
                        self.tcpstring, error, self.count)
                    self.log_command(message)
                    return message
                self.connected=True
                self.log_command("Reconnected to server.")
                return response if command else "Connection re-established!"
            else:
                self.log_command("Connection lost, but command is not empty. Not reconnecting.")
                return "Connection lost, but command is not empty. Not reconnecting."

        #Send a command to the client.
        try:
            # Apply this command's receive timeout (the default TIMEOUT unless the caller asked
            # for longer, e.g. camera connect/disconnect/stop, which can take several seconds).
            self.client.RCVTIMEO = rcvtimeo
            self.client.send_string(command,zmq.NOBLOCK)
            self.log_command(command)
        except Exception as error:
            self.connected=False
            self._discard_socket()
            self.count += 1
            message = "Error sending command to {0}: {1} ({2:d} times).".format(
                self.tcpstring, error, self.count)
            self.log_command(message)
            return message

        #Receive the response
        try:
            then = time.time()
            response = self.client.recv_string()
            dt = time.time()-then 
            if (dt > 0.5):
                print(f"Long response time: {dt:.1f}s")
            if response == "success":
                response = True
            elif response == "fail":
                response = False
            self.log_response(response)
            return response
        except Exception as error:
            self.connected=False
            self._discard_socket()
            self.count += 1
            message = "Error receiving response from {0}: {1} ({2:d} times).".format(
                self.tcpstring, error, self.count)
            self.log_response(message)
            return message
        

        #Edited by Qianhui: log all commands sent to the server with a timestamp
    def log_file_name(self):
        """Log file for this port, e.g. 4300 or 24300 (external) -> Sinistra_log.txt"""
        names = {40: "FSM_log.txt", 41: "Navis_log.txt", 42: "Dextra_log.txt", 43: "Sinistra_log.txt"}
        try:
            return names.get((int(self.Port) % 10000) // 100, "Other_log.txt") # % 10000 strips any external port offset
        except ValueError:
            return "Other_log.txt"

    def log_command(self, command):
        with open(self.logdir + "/" + self.log_file_name(), "a") as log_file:
            try:
                log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - Sent: {command}\n")
            except:
                log_file.flush()
            log_file.flush()

    def log_response(self, response):
        """Log the response received from the server."""
        if not isinstance(response, str): # Local fix 2026-12-08: "success"/"fail" become True/False above,
            response = str(response)      # and `"Image" in True` raised, turning a good reply into a lost connection.
        with open(self.logdir + "/" + self.log_file_name(), "a") as log_file:
            if "Image" in response:
                response = "Image received"
            if "Error" in response: #Only log errors responses
                try:
                    log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - Received: {response}\n")
                except:
                    log_file.flush()
            log_file.flush()
