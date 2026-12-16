#!/usr/bin/env python
from __future__ import print_function, division
import json, re, time # Local fix 2026-12-09: Start Align prepares the camera and the LED flash
from BaseFLIRCameraWidget import BaseFLIRCameraWidget, FeedWindow

try:
    from PyQt5.QtWidgets import QPushButton, QHBoxLayout, QMessageBox, QLabel, QLineEdit
    from PyQt5.QtCore import QTimer
except:
    print("Please install PyQt5.")
    raise UserWarning


class CoarseMetCameraWidget(BaseFLIRCameraWidget):
    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(CoarseMetCameraWidget,self).__init__(config,IP=IP,parent=parent)

        # Button to enable the metrology loop
        self.numframes_edit.setText("1")
        hbox = QHBoxLayout()
        self.enable_button = QPushButton("LED flash", self)
        self.enable_button.setCheckable(True)
        self.enable_button.setFixedWidth(200)
        self.enable_button.clicked.connect(self.enable_met_loop_button_func)
        hbox.addWidget(self.enable_button)
        self.sidePanel.addLayout(hbox)

        hbox = QHBoxLayout()
        self.align_button = QPushButton("Start Align", self)
        self.align_button.setCheckable(True)
        self.align_button.setFixedWidth(200)
        self.align_button.clicked.connect(self.pupil_align_loop_button_func)
        hbox.addWidget(self.align_button)
        self.sidePanel.addLayout(hbox)

        # Local fix 2026-12-09: distance to the deputy, and "go to this distance" (see goto_range_button_func)
        hbox = QHBoxLayout()
        self.range_label = QLabel("Distance: -- (LED flash is off)", self)
        hbox.addWidget(self.range_label)
        self.sidePanel.addLayout(hbox)
        hbox = QHBoxLayout()
        hbox.addWidget(QLabel("Go to (mm):", self))
        self.range_edit = QLineEdit("1300")
        self.range_edit.setFixedWidth(80)
        hbox.addWidget(self.range_edit)
        self.range_button = QPushButton("Go to distance", self)
        self.range_button.setCheckable(True)
        self.range_button.setFixedWidth(150)
        self.range_button.clicked.connect(self.goto_range_button_func)
        hbox.addWidget(self.range_button)
        self.sidePanel.addLayout(hbox)

        if config["name"] == "DextraCoarseMet":
            self.deputy = "Dextra"
        elif config["name"] == "SinistraCoarseMet":
            self.deputy = "Sinistra" 
        else:
            self.deputy = "UnknownDeputy"
            print("WARNING: Unknown deputy name, using 'UnknownDeputy'")

        # Local fix 2026-12-09: see pupil_align_loop_button_func
        self.align_restore = None   # what Start Align changed, to put back at Stop Align
        self.align_box = None       # the last warning window
        self.align_watch = {"leds": None, "changed": 0.0, "warned": False}
        self.align_timer = QTimer(self)
        self.align_timer.timeout.connect(self._align_watch_tick)
        self.range_restore = None
        self.flash_restore = None   # what the LED flash button changed, to put back when it is switched off
        self.range_watch = {"sep": None, "changed": 0.0, "line": 0.0, "hold_warned": False, "fsm_warned": False, "recent": []}
        self.range_timer = QTimer(self)
        self.range_timer.timeout.connect(self._range_tick)
        self.range_timer.start(self.RANGE_TICK_MS)

    """ Function to enable the metrology loop """
    def enable_met_loop_button_func(self):
        # Local fix 2026-12-09 (afternoon): the LED positions (and so the distance) are only right
        # when the camera takes one frame per save, because only then is each frame exposed after
        # the LEDs were switched. With the camera free-running, bright and dark frames get mixed,
        # their difference is noise, and the "LEDs" are found at random places in the picture. So
        # this button now puts the camera in 1-frame mode itself and puts it back when the flash is
        # switched off.
        title = "%s LED flash" % self.deputy
        owner = "Stop Align" if self.align_button.isChecked() else ("Stop moving" if self.range_button.isChecked() else None)
        if owner is not None:
            self.enable_button.setChecked(True)
            self.enable_button.setText("Disable flash")
            self._align_message(title, "The LED flash is in use. Press %s first." % owner)
            return
        if not self.enable_button.isChecked():
            restore, self.flash_restore = self.flash_restore, None
            self._restore_after_align(restore or {"changed_flash": True})
            print("Disabling LED flash")
            return
        self.enable_button.setChecked(False)   # until the camera is known to be ready
        camstate, running, frames = self._camera_mode()
        if not camstate:
            self._align_message(title, "LED flash NOT switched on: the camera server on this tab does not answer.")
            return
        if camstate.startswith("Camera Not Connected"):
            self._align_message(title, "LED flash NOT switched on: the camera is not connected. Press Connect on this tab first.")
            return
        if not running and not camstate.startswith("Camera Waiting"):
            self._align_message(title, "LED flash NOT switched on: the camera is busy (%s). Try again in a few seconds." % camstate)
            return
        self.Connect_button.setChecked(True)
        self.Connect_button.setText("Disconnect")
        restore = {"changed_camera": False, "changed_flash": True, "running_before": running,
                   "frames_before": frames, "frames_text_before": self.numframes_edit.text()}
        if not (running and frames == 1):
            self._single_frame_mode(restore, "LED flash")
        self._cam("%s.enableLEDs 1" % self.prefix)
        self.enable_button.setChecked(True)
        self.enable_button.setText("Disable flash")
        self.flash_restore = restore
        self.range_watch.update({"sep": None, "changed": time.time(), "recent": []})
        print("Enabling LED flash")

    # ------------------------------------------------------------------------------------------
    # Local fix 2026-12-09: pupil alignment (Start Align / Stop Align).
    #
    # The alignment needs the camera running with 1 frame per save and the LED flash on, otherwise
    # the metrology server only repeats its last LED positions. The state machine refuses to move
    # the deputy on such a stale measurement, which looked like "the button does nothing". So the
    # button now sets these two things up itself, checks that both LEDs are really being measured,
    # and only then asks the state machine to start. If something it cannot fix is missing, a
    # window says what. Stop Align puts the camera and the LED flash back as they were.
    ALIGN_LED_WAIT = 8.0    # s to wait for a new LED measurement after switching the flash on
    ALIGN_POLL = 0.4        # s between LED readings while waiting
    ALIGN_WATCH_MS = 3000   # ms between progress lines while aligning
    ALIGN_STALE_S = 6.0     # s without a new LED measurement before a warning
    ALIGNED_MM = 5.0        # the state machine calls it aligned below this (fsm.py)

    def _cam(self, command, slow=False):
        """Send a command to the camera server; the reply text, or "" if it did not answer."""
        try:
            reply = self.socket.send_command(command, rcvtimeo=self.SLOW_TIMEOUT if slow else None)
        except Exception:
            return ""
        if not self.socket.connected or not isinstance(reply, str):
            return ""
        return reply

    def _camera_mode(self):
        """(camstate, running, frames per save); camstate is "" if the server does not answer."""
        try:
            camstate = json.loads(self._cam("%s.status" % self.prefix)).get("camstate", "")
        except Exception:
            camstate = ""
        frames = re.search(r"Saving (\d+) frames", camstate)
        return camstate, camstate.startswith("Camera Running"), int(frames.group(1)) if frames else 0

    def _single_frame_mode(self, restore, who):
        """Restart the camera with 1 frame per save and note it in restore."""
        if restore["running_before"]:
            self._cam("%s.stop" % self.prefix, slow=True)
        self._cam("%s.start 1,%s" % (self.prefix, self.coadd_flag))
        restore["changed_camera"] = True
        self.numframes_edit.setText("1")
        self.run_button.setChecked(True)
        self.run_button.setText("Stop Camera")
        self.response_label.append("%s: camera restarted with 1 frame per save (it was %s)."
                                   % (who, "running with %d" % restore["frames_before"] if restore["running_before"] else "not running"))

    def _read_leds(self):
        """(LED1_x, LED1_y, LED2_x, LED2_y) as the metrology server has them, or None."""
        try:
            d = json.loads(self._cam("%s.getLEDs" % self.prefix))
            return (d["LED1_x"], d["LED1_y"], d["LED2_x"], d["LED2_y"])
        except Exception:
            return None

    def _align_message(self, title, text):
        """A warning window that does not block the GUI, and the same text in the message box."""
        self.response_label.append(text)
        if self.align_box is not None:
            self.align_box.close()
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Ok, self)
        box.setModal(False)
        box.show()
        self.align_box = box

    def _align_reset_button(self):
        self.align_timer.stop()
        self.align_button.setChecked(False)
        self.align_button.setText("Start Align")

    def _prepare_for_align(self):
        """Put the camera in 1-frame mode with the LED flash on and wait for a new measurement of
        both LEDs. Returns (ok, text, restore); restore says what was changed."""
        restore = {"changed_camera": False, "changed_flash": False, "running_before": False,
                   "frames_before": 0, "frames_text_before": self.numframes_edit.text()}
        camstate, running, frames_now = self._camera_mode()
        if not camstate:
            return False, "The camera server on this tab does not answer. Check that the tab is green, then try again.", restore
        if camstate.startswith("Camera Not Connected"):
            return False, "The camera is not connected. Press Connect on this tab, then Start Align again.", restore
        self.Connect_button.setChecked(True)
        self.Connect_button.setText("Disconnect")
        if not running and not camstate.startswith("Camera Waiting"):
            return False, "The camera is busy (%s). Wait a few seconds, then press Start Align again." % camstate, restore
        restore["running_before"] = running
        restore["frames_before"] = frames_now
        baseline = self._read_leds()

        if not (running and restore["frames_before"] == 1):
            self._single_frame_mode(restore, "Start Align")
        # The server cannot be asked whether the flash is on, so it is always switched on here.
        restore["changed_flash"] = not self.enable_button.isChecked()
        self._cam("%s.enableLEDs 1" % self.prefix)
        self.enable_button.setChecked(True)
        self.enable_button.setText("Disable flash")
        if restore["changed_flash"]:
            self.response_label.append("Start Align: LED flash switched on.")
        self.response_label.repaint()

        leds, t0 = None, time.time()
        while time.time() - t0 < self.ALIGN_LED_WAIT:
            time.sleep(self.ALIGN_POLL)
            leds = self._read_leds()
            if leds is not None and min(leds) > 0 and leds != baseline:
                return True, "Both LEDs are measured: (%.1f, %.1f) and (%.1f, %.1f)." % leds, restore
        if leds is None:
            why = "The camera server stopped answering while waiting for the LED measurement."
        elif min(leds) > 0 or min(leds[:2]) <= 0:
            why = ("The LED positions are not updating: the camera did not get a new measurement of the two LEDs "
                   "in %.0f s." % self.ALIGN_LED_WAIT)
        else:
            why = ("Only one LED is found (at %.0f, %.0f). The second one is missing or much fainter." % leds[:2])
        why += ("\n\nCheck that:\n"
                "1. %s is switched on and its Deputy Auxilliary tab is green (that server switches the LEDs).\n"
                "2. Both LEDs face Navis and are inside this camera's picture (Start Feed).\n"
                "3. Nothing stands between the camera and the LEDs." % self.deputy)
        return False, why, restore

    def _restore_after_align(self, restore):
        """Put back what _prepare_for_align changed."""
        if not restore:
            return
        done = []
        if restore.get("changed_flash"):
            self._cam("%s.enableLEDs 0" % self.prefix)
            self.enable_button.setChecked(False)
            self.enable_button.setText("LED flash")
            done.append("LED flash off")
        if restore.get("changed_camera"):
            self._cam("%s.stop" % self.prefix, slow=True)
            self.numframes_edit.setText(restore["frames_text_before"])
            if restore["running_before"]:
                self._cam("%s.start %d,%s" % (self.prefix, restore["frames_before"], self.coadd_flag))
                self.run_button.setChecked(True)
                self.run_button.setText("Stop Camera")
                done.append("camera running with %d frames per save" % restore["frames_before"])
            else:
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
                done.append("camera stopped")
        if done:
            self.response_label.append("Put back as before: " + ", ".join(done) + ".")

    def _align_watch_tick(self):
        """While aligning: one line with the remaining offset, and a warning when the LEDs stop updating."""
        if not self.align_button.isChecked():
            self.align_timer.stop()
            return
        w, now = self.align_watch, time.time()
        leds = self._read_leds()
        if leds != w["leds"]:
            w["leds"], w["changed"] = leds, now
        stale = leds is None or min(leds) <= 0 or now - w["changed"] > self.ALIGN_STALE_S
        if stale:
            if not w["warned"]:
                w["warned"] = True
                self._align_message("%s pupil alignment" % self.deputy,
                    "The LED positions of %s are not updating. The state machine holds the deputy still until they "
                    "update again.\n\nCheck that the camera is running with 1 frame per save, that LED flash is on, "
                    "and that both LEDs are in the picture. Or press Stop Align." % self.deputy)
            return
        if w["warned"]:
            w["warned"] = False
            self.response_label.append("LED positions are updating again; the alignment continues.")
        try:
            p = json.loads(self._cam(self.get_alignerr_cmd))["dlt_p"]
            v, h = float(p["x"]), float(p["y"])
            self.response_label.append("Alignment offset: up/down %.1f mm, sideways %.1f mm%s"
                                       % (v, h, "  (inside %.0f mm: aligned)" % self.ALIGNED_MM
                                          if abs(v) < self.ALIGNED_MM and abs(h) < self.ALIGNED_MM else ""))
        except Exception:
            pass

    # ------------------------------------------------------------------------------------------
    # Local fix 2026-12-09: the distance to the deputy, and "Go to distance".
    #
    # The label shows the coarse metrology range while the LED flash is on and the camera takes
    # 1 frame per save. "Go to distance"
    # prepares the camera and the LEDs like Start Align, then asks the state machine to drive the
    # deputy along its x axis until the range equals the number in the box (fsm.py, goto_range).
    # The loop runs in the state machine; this tab only starts it, shows its progress and puts the
    # camera and LED flash back when it ends.
    RANGE_TICK_MS = 1000

    def _range_reset_button(self):
        self.range_button.setChecked(False)
        self.range_button.setText("Go to distance")

    def _range_finish(self):
        self._restore_after_align(self.range_restore)
        self.range_restore = None
        self._range_reset_button()

    def goto_range_button_func(self):
        title = "%s distance" % self.deputy
        if self.range_button.isChecked():
            if self.align_button.isChecked():
                self._range_reset_button()
                self._align_message(title, "The pupil alignment is running. Press Stop Align first, then Go to distance.")
                return
            target = self.read_number(self.range_edit, "The distance (mm)")
            if target is None:
                self._range_reset_button()
                return
            self.range_button.setText("Stop moving")
            self.response_label.append("Go to %.0f mm for %s: preparing the camera and the LEDs (up to %.0f s) ..."
                                       % (target, self.deputy, self.ALIGN_LED_WAIT + 2))
            self.response_label.repaint()
            ok, text, restore = self._prepare_for_align()
            if not ok:
                self._restore_after_align(restore)
                self._range_reset_button()
                self._align_message(title, "%s was NOT moved.\n\n%s" % (self.deputy, text))
                return
            try:
                reply = self.fsm_socket.send_command("goto_range %s %s" % (self.deputy, target))
                fsm_ok = self.fsm_socket.connected
            except Exception as e:
                reply, fsm_ok = str(e), False
            if not fsm_ok or str(reply).strip().strip('"') not in ("None", "null", ""):
                self._restore_after_align(restore)
                self._range_reset_button()
                self._align_message(title, "%s was NOT moved.\n\n%s\n\n%s" % (self.deputy,
                    "The state machine refused:" if fsm_ok else "Error communicating with FSM server:", reply))
                return
            self.range_restore = restore
            self.range_watch.update({"line": 0.0, "hold_warned": False, "fsm_warned": False})
            self.response_label.append("%s now drives by itself to %.0f mm from Navis (forwards/backwards only). "
                                       "Press Stop moving to end it." % (self.deputy, target))
        else:
            self.range_button.setText("Go to distance")
            try:
                reply = self.fsm_socket.send_command("stop_range %s" % self.deputy)
                if not self.fsm_socket.connected:
                    raise IOError(reply)
                self.response_label.append("Move stopped.")
            except Exception as e:
                self._align_message(title, "Stop moving could NOT reach the state machine for %s:\n\n%s\n\n"
                                    "If the deputy is still moving, press STOP on its Robot Control tab." % (self.deputy, e))
            self._restore_after_align(self.range_restore)
            self.range_restore = None

    def _range_tick(self):
        """Once a second: progress of a running move, else the current distance while the flash is on."""
        w, now = self.range_watch, time.time()
        if self.range_button.isChecked():
            try:
                reply = self.fsm_socket.send_command("range_status")
                if not self.fsm_socket.connected:
                    raise IOError(reply)
                s = json.loads(reply)[self.deputy]
            except Exception as e:
                if not w["fsm_warned"]:
                    w["fsm_warned"] = True
                    self._align_message("%s distance" % self.deputy, "The state machine does not answer (%s).\n\nIf %s is "
                                        "still moving, press STOP on its Robot Control tab." % (e, self.deputy))
                return
            w["fsm_warned"] = False
            d, state, msg = s.get("d_mm"), s.get("state"), s.get("message", "")
            if d is not None:
                self.range_label.setText("Distance: %.1f mm  (target %.0f, %+.0f to go)" % (d, s["target_mm"], s["target_mm"] - d))
            if state == "DONE":
                self.response_label.append("%s arrived: %s." % (self.deputy, msg))
                self._range_finish()
            elif state == "FAILED":
                self._range_finish()
                self._align_message("%s distance" % self.deputy, "The move of %s was stopped by the state machine:\n\n%s" % (self.deputy, msg))
            elif state in ("IDLE", "STOPPED"):
                self.response_label.append("The move of %s is no longer running in the state machine (%s)." % (self.deputy, state))
                self._range_finish()
            elif state == "HOLD":
                if not w["hold_warned"]:
                    w["hold_warned"] = True
                    self._align_message("%s distance" % self.deputy, "%s is held still: %s.\n\nCheck that the camera is running with "
                                        "1 frame per save, that LED flash is on and both LEDs are in the picture. "
                                        "Or press Stop moving." % (self.deputy, msg))
            else:
                w["hold_warned"] = False
                if now - w["line"] > 3.0:
                    w["line"] = now
                    self.response_label.append("%s: %s" % (self.deputy, msg))
            return
        if not (self.enable_button.isChecked() and self.Connect_button.isChecked()):
            self.range_label.setText("Distance: -- (LED flash is off)")
            return
        camstate, running, frames = self._camera_mode()
        if camstate and not (running and frames == 1):
            # free-running camera: the LED positions are noise (see enable_met_loop_button_func)
            self.range_label.setText("Distance: -- (needs 1 frame per save)")
            w["recent"] = []
            return
        try:
            r = json.loads(self._cam("%s.getDistance" % self.prefix))
            if "d_mm" not in r:
                self.range_label.setText("Distance: not available from this server")
                return
            if r.get("sep_px") != w["sep"]:
                w["sep"], w["changed"] = r.get("sep_px"), now
                if r.get("valid"):
                    w["recent"] = (w.get("recent", []) + [r["d_mm"]])[-4:]
            recent = w.get("recent", [])
            if not r.get("valid"):
                self.range_label.setText("Distance: no valid pair of LEDs")
                w["recent"] = []
            elif len(recent) >= 3 and max(recent) > 1.2 * min(recent):
                # real readings repeat to a millimetre or so; jumps of 20% mean the LEDs are not really found
                self.range_label.setText("Distance: unstable (LEDs not found reliably)")
            elif now - w["changed"] > self.ALIGN_STALE_S:
                self.range_label.setText("Distance: %.1f mm (NOT updating)" % r["d_mm"])
            else:
                self.range_label.setText("Distance: %.1f mm" % r["d_mm"])
        except Exception:
            self.range_label.setText("Distance: -- (no answer)")

    """ Function to start the pupil alignment loop """
    def pupil_align_loop_button_func(self):
        title = "%s pupil alignment" % self.deputy
        if self.align_button.isChecked() and self.range_button.isChecked():
            self._align_reset_button()
            self._align_message(title, "%s is being moved to a set distance. Press Stop moving first, then Start Align." % self.deputy)
            return
        if self.align_button.isChecked():
            self.align_button.setText("Stop Align")
            self.response_label.append("Start Align for %s: preparing the camera and the LEDs (up to %.0f s) ..."
                                       % (self.deputy, self.ALIGN_LED_WAIT + 2))
            self.response_label.repaint()
            ok, text, restore = self._prepare_for_align()
            if not ok:
                self._restore_after_align(restore)
                self._align_reset_button()
                self._align_message(title, "Pupil alignment was NOT started for %s.\n\n%s" % (self.deputy, text))
                return
            self.response_label.append(text)
            try:
                reply = self.fsm_socket.send_command(f"start_CMalign {self.deputy}")
                fsm_ok = self.fsm_socket.connected
            except Exception as e:
                reply, fsm_ok = str(e), False
            # The state machine answers None when it starts; any text is its reason for refusing.
            if not fsm_ok or str(reply).strip().strip('"') not in ("None", "null", ""):
                self._restore_after_align(restore)
                self._align_reset_button()
                self._align_message(title, "Pupil alignment was NOT started for %s.\n\n%s\n\n%s" % (self.deputy,
                    "The state machine refused:" if fsm_ok else "Error communicating with FSM server:", reply))
                return
            self.align_restore = restore
            self.align_watch = {"leds": None, "changed": time.time(), "warned": False}
            self.align_timer.start(self.ALIGN_WATCH_MS)
            self.response_label.append("Pupil alignment started: %s now moves by itself (sideways and up/down). "
                                       "Press Stop Align to end it." % self.deputy)
        else:
            # Stop the deputy first, whatever else fails.
            self.align_timer.stop()
            self.align_button.setText("Start Align")
            self.response_label.append("Asking FSM to stop pupil alignment for " + self.deputy +
                                       " (star tracking, if it is on, goes on: Stop on its Robot Control tab ends that)")
            try:
                reply = self.fsm_socket.send_command(f"stop_CMalign {self.deputy}")
                if not self.fsm_socket.connected:
                    raise IOError(reply)
                self.response_label.append("FSM reply: " + str(reply))
            except Exception as e:
                self._align_message(title, "Stop Align could NOT reach the state machine for %s:\n\n%s\n\n"
                                    "If the deputy is still moving, press STOP on its Robot Control tab." % (self.deputy, e))
            self._restore_after_align(self.align_restore)
            self.align_restore = None
