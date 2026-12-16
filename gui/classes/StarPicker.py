#!/usr/bin/env python
"""
Star picker window (Local fix 2026-12-09, evening).

Opened from the Target tab ("Pick from star tracker image..."). It asks one robot's plate solver
to solve the latest star tracker image once (PS.solve_now / PS.solve_result / PS.solve_image),
shows a small picture of the image with the brightest stars numbered, and lists them with the
offsets the robot would have to turn by. A star (or the current pointing) can then be set as the
target, through the Target tab's own Set Target (same 45 degree check).

What it sends:
  - to the plate solver: PS.solve_now, PS.solve_result, PS.solve_image (nothing reaches the robot;
    the plate solver's tracking state is not changed);
  - to the star tracker camera: getlatestfilename and status; and, only if the camera is not
    saving images and the user agrees in a dialog, FST.switchPlateSolve (Navis) or stop +
    start 1,0 (deputies);
  - to the target server, only when "Set as target" is pressed: TS.setCoordinates, TS.setTargetName.
"""
from __future__ import print_function, division
import base64
import json
import time

import numpy as np
import zmq

try:
    from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QPointF, QRectF
    from PyQt5.QtGui import QImage, QPainter, QPen, QColor, QFont
    from PyQt5.QtWidgets import (QWidget, QLabel, QPushButton, QComboBox, QHBoxLayout, QVBoxLayout,
                                 QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                                 QMessageBox, QApplication, QSizePolicy, QCheckBox)
except ImportError:
    print("Please install PyQt5.")
    raise UserWarning

BLIND_SLEW_DEG = 0.5    # robot_driver: both offsets within 0.5 deg -> straight to the closed loop
N_STARS = 15            # how many of the brightest sources the plate solver lists
POLL_MS = 500           # how often PS.solve_result is asked while solving
GIVE_UP_S = 90.0        # stop waiting for a result after this long
OLD_IMAGE_S = 30.0      # warn if the solved image is older than this
NOT_SAVING = ("CAMERA_NOT_SAVING", "NOFILESAVED", "NOT_SAVED")


def ask(ip, port, command, timeout_ms=2000):
    """One request on a fresh socket. Returns the reply text, or None if there was no answer."""
    sock = zmq.Context.instance().socket(zmq.REQ)
    sock.setsockopt(zmq.LINGER, 0)
    sock.RCVTIMEO = int(timeout_ms)
    sock.SNDTIMEO = int(timeout_ms)
    try:
        sock.connect("tcp://%s:%s" % (ip, port))
        sock.send_string(command)
        return sock.recv_string()
    except zmq.ZMQError:
        return None
    finally:
        sock.close()


def ask_json(ip, port, command, timeout_ms=2000):
    """Like ask(), but the reply decoded from JSON (the text itself if it is not JSON)."""
    reply = ask(ip, port, command, timeout_ms)
    if reply is None:
        return None
    try:
        return json.loads(reply)
    except ValueError:
        return reply


SIM_MINUTES = 30       # how long the simulated sky stays on (the plate solver switches it off)


def sim_status(ps_ip, ps_port, timeout_ms=1500):
    """PS.sim_status of one plate solver: dict, or None if it does not answer / does not know it."""
    reply = ask_json(ps_ip, ps_port, "PS.sim_status", timeout_ms)
    if isinstance(reply, dict) and "on" in reply:
        return reply
    return None


def simbad_names(stars, radius_arcmin):
    """Names of the stars from SIMBAD by position (needs internet). '' where nothing is found."""
    names = [""] * len(stars)
    try:
        from astropy.coordinates import SkyCoord
        import astropy.units as u
        import simbad_mirror  # Local fix 2026-12-09 (night): fall back to the SIMBAD mirrors
        for i, star in enumerate(stars):
            try:
                table, _ = simbad_mirror.run(
                    lambda simbad: simbad.query_region(SkyCoord(star["ra"], star["dec"], unit="deg"),
                                                       radius=radius_arcmin * u.arcmin),
                    configure=lambda simbad: simbad.add_votable_fields("V"))
            except Exception:
                break  # no network: do not wait for every star
            if table is None or len(table) == 0:
                continue
            best, mag = 0, 99.0
            vcol = next((c for c in table.colnames if c.lower() in ("v", "flux_v")), None)
            if vcol is not None:
                mags = [float(v) if str(v) not in ("--", "", "nan") else 99.0 for v in table[vcol]]
                best = min(range(len(mags)), key=lambda k: mags[k])
                mag = mags[best]
            idcol = next((c for c in table.colnames if c.lower() == "main_id"), table.colnames[0])
            names[i] = str(table[idcol][best]) + ("  V=%.1f" % mag if mag < 90 else "")
    except Exception:
        pass
    return names


class SkyImage(QWidget):
    """The binned star tracker picture with the reference pixel and the numbered stars."""
    clicked = pyqtSignal(float, float)  # full-image pixel coordinates

    def __init__(self, parent=None):
        super(SkyImage, self).__init__(parent)
        self.setMinimumSize(420, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._buf = None
        self.qimage = None
        self.binning = 1
        self.full_size = (0, 0)
        self.stars = []        # dicts with x, y (full-image pixels)
        self.ref = None        # (x, y) reference pixel
        self.selected = -1     # table row: 0 = pointing (reference pixel), k = stars[k-1]
        self.message = "No image yet. Press 'Solve latest image'."

    def set_picture(self, picture):
        """picture: the dict from PS.solve_image ('w', 'h', 'binning', 'full_w', 'full_h', 'data')."""
        if not picture:
            self._buf, self.qimage = None, None
        else:
            w, h = int(picture["w"]), int(picture["h"])
            buf = np.frombuffer(base64.b64decode(picture["data"]), dtype=np.uint8)
            if buf.size != w * h:
                self._buf, self.qimage = None, None
                self.message = "The picture from the plate solver has the wrong size."
            else:
                self._buf = buf.copy()  # QImage does not copy: keep the bytes alive
                self.qimage = QImage(self._buf.data, w, h, w, QImage.Format_Grayscale8)
                self.binning = int(picture.get("binning", 1))
                self.full_size = (int(picture.get("full_w", w)), int(picture.get("full_h", h)))
        self.update()

    def set_marks(self, stars, ref):
        self.stars = list(stars or [])
        self.ref = tuple(ref) if ref else None
        self.update()

    def _geometry(self):
        """Scale and offset from full-image pixels to widget pixels (aspect ratio kept)."""
        if self.qimage is not None:
            fw = self.qimage.width() * self.binning
            fh = self.qimage.height() * self.binning
        elif self.full_size[0] > 0:
            fw, fh = self.full_size
        else:
            return None
        scale = min(self.width() / float(fw), self.height() / float(fh))
        off_x = (self.width() - fw * scale) / 2.0
        off_y = (self.height() - fh * scale) / 2.0
        return scale, off_x, off_y, fw, fh

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0))
        geom = self._geometry()
        if geom is None or self.qimage is None:
            painter.setPen(QColor(200, 200, 200))
            painter.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            if geom is None:
                return
        scale, off_x, off_y, fw, fh = geom
        if self.qimage is not None:
            painter.drawImage(QRectF(off_x, off_y, fw * scale, fh * scale), self.qimage)

        def to_widget(x, y):
            # pixel x covers [x - 0.5, x + 0.5) in the coordinates sep and astrometry.net use
            return QPointF(off_x + (x + 0.5) * scale, off_y + (y + 0.5) * scale)

        font = QFont()
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)
        if self.ref is not None:
            p = to_widget(*self.ref)
            pen = QPen(QColor(0, 230, 0) if self.selected != 0 else QColor(255, 60, 60))
            pen.setWidth(2 if self.selected != 0 else 3)
            painter.setPen(pen)
            painter.drawLine(QPointF(p.x() - 12, p.y()), QPointF(p.x() - 4, p.y()))
            painter.drawLine(QPointF(p.x() + 4, p.y()), QPointF(p.x() + 12, p.y()))
            painter.drawLine(QPointF(p.x(), p.y() - 12), QPointF(p.x(), p.y() - 4))
            painter.drawLine(QPointF(p.x(), p.y() + 4), QPointF(p.x(), p.y() + 12))
            painter.drawText(QPointF(p.x() + 8, p.y() + 18), "0")
        for k, star in enumerate(self.stars, start=1):
            p = to_widget(star["x"], star["y"])
            chosen = (k == self.selected)
            pen = QPen(QColor(255, 60, 60) if chosen else QColor(255, 215, 64))
            pen.setWidth(3 if chosen else 1)
            painter.setPen(pen)
            painter.drawEllipse(p, 9, 9)
            painter.drawText(QPointF(p.x() + 10, p.y() - 8), str(k))

    def mousePressEvent(self, event):
        geom = self._geometry()
        if geom is None:
            return
        scale, off_x, off_y, fw, fh = geom
        x = (event.x() - off_x) / scale - 0.5
        y = (event.y() - off_y) / scale - 0.5
        self.clicked.emit(x, y)

    def nearest(self, x, y, max_widget_px=15.0):
        """Table row of the mark nearest to full-image pixel (x, y), or -1 if none is close."""
        geom = self._geometry()
        if geom is None:
            return -1
        scale = geom[0]
        best, best_d = -1, max_widget_px / scale
        marks = ([(0, self.ref)] if self.ref is not None else []) + \
                [(k, (s["x"], s["y"])) for k, s in enumerate(self.stars, start=1)]
        for row, (mx, my) in marks:
            d = float(np.hypot(mx - x, my - y))
            if d < best_d:
                best, best_d = row, d
        return best


class StarPickerWindow(QWidget):
    COLUMNS = ["#", "Name", "Az offset", "Alt offset", "Then", "RA (deg)", "Dec (deg)", "Alt now", "x, y"]

    def __init__(self, robots, target_widget=None, parent=None):
        """
        robots: {name: {"ps": (ip, port), "cam": (ip, port, prefix)}}, in the order to offer them.
        target_widget: the Target tab (needs pick_target(name, ra, dec) -> (ok, message)).
        """
        super(StarPickerWindow, self).__init__(parent)
        self.setWindowTitle("Pick a target from the star tracker image")
        self.resize(1180, 620)
        self.robots = robots
        self.target_widget = target_widget
        self.job = None          # (robot, id, t_start) while waiting for PS.solve_result
        self.robot_shown = None  # robot whose result is shown
        self.result = None
        self.names = []

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Star tracker of:", self))
        self.robot_box = QComboBox(self)
        for name in robots:
            self.robot_box.addItem(name)
        row.addWidget(self.robot_box)
        self.solve_button = QPushButton("Solve latest image", self)
        self.solve_button.clicked.connect(self.solve_click)
        row.addWidget(self.solve_button)
        self.status = QLabel("", self)
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        layout.addLayout(row)

        # Local fix 2026-12-09 (evening): simulated sky switch (plate solver PS.sim_sky)
        row = QHBoxLayout()
        self.sim_box = QCheckBox("Simulated sky (indoor dry run, %d min)" % SIM_MINUTES, self)
        self.sim_box.clicked.connect(self.sim_clicked)
        row.addWidget(self.sim_box)
        self.sim_label = QLabel("", self)
        self.sim_label.setWordWrap(True)
        row.addWidget(self.sim_label, 1)
        layout.addLayout(row)
        self.robot_box.currentIndexChanged.connect(self.refresh_sim)

        self.info = QLabel("", self)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)

        middle = QHBoxLayout()
        self.sky = SkyImage(self)
        self.sky.clicked.connect(self.image_clicked)
        middle.addWidget(self.sky, 5)
        right = QVBoxLayout()
        self.table = QTableWidget(0, len(self.COLUMNS), self)
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        right.addWidget(self.table)
        buttons = QHBoxLayout()
        self.names_button = QPushButton("Look up names (SIMBAD)", self)
        self.names_button.clicked.connect(self.names_click)
        buttons.addWidget(self.names_button)
        self.set_button = QPushButton("Set as target", self)
        self.set_button.clicked.connect(self.set_target_click)
        buttons.addWidget(self.set_button)
        right.addLayout(buttons)
        note = QLabel(
            "Row 0 is where the robot points now (its reference pixel, green cross). Offsets are what "
            "THIS robot would turn by. 'closed loop': both within %.1f deg, no blind slew. Until the "
            "elevation direction has been measured (pyxis_night.py probe), prefer a 'closed loop' star." % BLIND_SLEW_DEG,
            self)
        note.setWordWrap(True)
        right.addWidget(note)
        middle.addLayout(right, 6)
        layout.addLayout(middle, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.sim_timer = QTimer(self)
        self.sim_timer.timeout.connect(self.refresh_sim)
        self.sim_timer.start(5000)
        self.sim_on = False
        self._update_buttons()
        self.refresh_sim()

    # ------------------------------------------------------------------ simulated sky
    def refresh_sim(self, *args):
        """Show whether the chosen robot's plate solver runs a simulated sky."""
        if not self.isVisible() and args == () and self.sim_label.text():
            return
        robot = str(self.robot_box.currentText())
        if robot not in self.robots:
            return
        st = sim_status(*self.robots[robot]["ps"])
        self.sim_on = bool(st and st.get("on"))
        self.sim_available = st is not None
        self.sim_box.blockSignals(True)
        self.sim_box.setChecked(self.sim_on)
        self.sim_box.setEnabled(st is not None and self.job is None)
        self.sim_box.blockSignals(False)
        if st is None:
            self.sim_label.setText("(this plate solver does not offer a simulated sky, or does not answer)")
            self.sim_label.setStyleSheet("")
        elif self.sim_on:
            p = st.get("pointing")
            self.sim_label.setText("SIMULATED SKY ON for %s, %.0f min left%s. Tracking uses it, not the camera." % (
                robot, st.get("minutes_left", 0),
                "; simulated pointing alt %.2f, az %.2f" % (p["alt"], p["az"]) if p else ""))
            self.sim_label.setStyleSheet("QLabel { color: #ff5050; font-weight: bold }")
        else:
            self.sim_label.setText("off (real camera)")
            self.sim_label.setStyleSheet("")

    def sim_clicked(self, checked):
        robot = str(self.robot_box.currentText())
        ps_ip, ps_port = self.robots[robot]["ps"]
        if checked:
            if not self._confirm(
                    "Switch on the simulated sky?",
                    "The %s plate solver will stop using the camera for %d minutes. It will pretend that %s "
                    "points at a stored star field (stars of 2026-10-08, near RA 330, Dec -47) and that the "
                    "pointing changes exactly as the robot's step counts change.\n\n"
                    "Star tracking started from the main window then really drives the robot: the state machine, "
                    "robot_driver and the motors are real. For a first dry run, unplug the motor power: the "
                    "step counts still change, nothing moves.\n\n"
                    "(For Navis the state machine still needs the star tracker camera connected, because it "
                    "switches it to plate-solve mode; its images are not used.)\n\nSwitch it on?" % (robot, SIM_MINUTES, robot)):
                self.refresh_sim()
                return
            reply = ask_json(ps_ip, ps_port, "PS.sim_sky 1,%d" % SIM_MINUTES, 4000)
            if not isinstance(reply, dict) or not reply.get("ok"):
                msg = reply.get("message") if isinstance(reply, dict) else reply
                self._popup("Simulated sky not switched on", "The %s plate solver said: %s" % (robot, msg))
                self.refresh_sim()
                return
            self.refresh_sim()
            self._set_status("Simulated sky on for %s. Solving the simulated sky ..." % robot)
            self.solve_click()
        else:
            reply = ask_json(ps_ip, ps_port, "PS.sim_sky 0", 4000)
            if not isinstance(reply, dict) or not reply.get("ok"):
                self._popup("Simulated sky", "The %s plate solver did not confirm switching it off (%r)." % (robot, reply))
            self.refresh_sim()
            self._set_status("Simulated sky off for %s: back to the real camera." % robot)

    # ------------------------------------------------------------------ helpers (patched in tests)
    def _popup(self, title, text):
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Ok, self)
        box.setModal(False)
        box.show()
        self._last_popup = box
        return box

    def _confirm(self, title, text):
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def _set_status(self, text):
        self.status.setText(text)

    def _update_buttons(self):
        busy = self.job is not None
        self.solve_button.setEnabled(not busy)
        self.robot_box.setEnabled(not busy)
        solved = bool(self.result and self.result.get("solved"))
        self.names_button.setEnabled(solved and not busy)
        self.set_button.setEnabled(solved and not busy and self.target_widget is not None)
        if hasattr(self, "sim_box"):
            self.sim_box.setEnabled(not busy and getattr(self, "sim_available", False))

    # ------------------------------------------------------------------ solving
    def solve_click(self):
        if self.job is not None:
            return
        robot = str(self.robot_box.currentText())
        info = self.robots[robot]
        cam_ip, cam_port, cam_prefix = info["cam"]
        ps_ip, ps_port = info["ps"]

        st = sim_status(ps_ip, ps_port)
        if st and st.get("on"):  # simulated sky: the camera is not used
            self._start_solve(robot, 2.0)
            return
        reply = ask_json(cam_ip, cam_port, cam_prefix + ".getlatestfilename", 3000)
        if reply is None:
            self._popup("Star tracker does not answer",
                        "The %s star tracker camera server (%s:%s) does not answer.\n\n"
                        "Is it running? Check its tab in the %s window." % (robot, cam_ip, cam_port, robot))
            return
        name = reply if isinstance(reply, str) else json.dumps(reply)
        wait_s = 5.0
        if (not name.strip()) or any(name.startswith(k) for k in NOT_SAVING):
            if not self.prepare_camera(robot):
                return
            wait_s = 20.0
        self._start_solve(robot, wait_s)

    def _start_solve(self, robot, wait_s):
        ps_ip, ps_port = self.robots[robot]["ps"]
        reply = ask_json(ps_ip, ps_port, "PS.solve_now %.1f,%d" % (wait_s, N_STARS), 3000)
        if reply is None:
            self._popup("Plate solver does not answer",
                        "The %s plate solver (%s:%s) does not answer. Is it running?" % (robot, ps_ip, ps_port))
            return
        if not isinstance(reply, dict) or "error" in reply or "id" not in reply:
            self._popup("Plate solver too old",
                        "The %s plate solver does not know PS.solve_now (it answered %r).\n\n"
                        "It has to be restarted with the code of 2026-12-09 evening or later." % (robot, reply))
            return
        self.job = (robot, int(reply["id"]), time.time())
        self._set_status("Solving the latest %s image%s ..." % (
            robot, "" if reply.get("started") else " (a solve was already running; waiting for it)"))
        self._update_buttons()
        self.timer.start(POLL_MS)

    def prepare_camera(self, robot):
        """The camera is not saving images: offer to make it save every image. True if done."""
        cam_ip, cam_port, prefix = self.robots[robot]["cam"]
        status = ask_json(cam_ip, cam_port, prefix + ".status", 3000)
        camstate = status.get("camstate", "") if isinstance(status, dict) else str(status or "")
        if status is None or "Not Connected" in camstate or "not connected" in camstate.lower():
            self._popup("Star tracker not connected",
                        "The %s star tracker camera is not connected (it says: %s).\n\n"
                        "Press Connect in its Star Tracker tab, then try again." % (robot, camstate or "no answer"))
            return False
        if prefix == "FST":
            what = ("switch it to plate-solve mode (FST.switchPlateSolve: the camera is stopped, "
                    "the exposure set to 250 ms, and every image is saved)")
        else:
            what = ("restart it saving every image (%s.stop, then %s.start 1,0; the exposure is not changed)"
                    % (prefix, prefix))
        if not self._confirm("Star tracker is not saving images",
                             "The %s star tracker camera is running but not saving images, so there is "
                             "nothing to solve.\n\nShould the GUI %s?" % (robot, what)):
            self._set_status("Nothing done: the camera is not saving images.")
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if prefix == "FST":
                answer = ask(cam_ip, cam_port, "FST.switchPlateSolve", 15000)
            else:
                answer = "ok"
                if "Running" in camstate:
                    answer = ask(cam_ip, cam_port, prefix + ".stop", 15000)
                    time.sleep(0.5)
                if answer is not None:
                    answer = ask(cam_ip, cam_port, prefix + ".start 1,0", 15000)
        finally:
            QApplication.restoreOverrideCursor()
        if answer is None:
            self._popup("Camera did not answer",
                        "The %s star tracker did not answer while being switched to saving images. "
                        "Check its Star Tracker tab." % robot)
            return False
        self._set_status("%s camera: %s. Waiting for its first saved image ..." % (robot, answer.strip()))
        return True

    def poll(self):
        if self.job is None:
            self.timer.stop()
            return
        robot, job_id, t0 = self.job
        ps_ip, ps_port = self.robots[robot]["ps"]
        reply = ask_json(ps_ip, ps_port, "PS.solve_result", 1500)
        elapsed = time.time() - t0
        if isinstance(reply, dict) and reply.get("id", -1) > job_id:
            job_id = int(reply["id"])  # someone else started a newer solve: show that one
            self.job = (robot, job_id, t0)
        if isinstance(reply, dict) and reply.get("id") == job_id and not reply.get("running"):
            self.timer.stop()
            self.job = None
            self.show_result(robot, reply.get("result"))
            return
        if elapsed > GIVE_UP_S:
            self.timer.stop()
            self.job = None
            self._update_buttons()
            self._popup("No result", "No result from the %s plate solver after %.0f s. Try again; "
                        "if it keeps happening, look at the plate solver's log." % (robot, elapsed))
            self._set_status("Gave up waiting.")
            return
        self._set_status("Solving the latest %s image ... %.0f s%s" % (
            robot, elapsed, "" if reply is not None else " (plate solver not answering)"))

    def show_result(self, robot, res):
        self.robot_shown = robot
        self.result = res if isinstance(res, dict) else None
        self.names = []
        self.sky.selected = -1
        ps_ip, ps_port = self.robots[robot]["ps"]
        picture = ask_json(ps_ip, ps_port, "PS.solve_image", 8000)
        if isinstance(picture, dict) and isinstance(picture.get("image"), dict):
            self.sky.set_picture(picture["image"])
        else:
            self.sky.message = "No picture of the image."
            self.sky.set_picture(None)
        if self.result is None:
            self.info.setText("The plate solver gave no result.")
            self._set_status("")
            self.sky.set_marks([], None)
            self.fill_table()
            self._update_buttons()
            return
        res = self.result
        image = str(res.get("image", "")).split("/")[-1]
        age = res.get("image_age_s")
        age_text = "" if age is None else ", taken %.0f s ago%s" % (age, "  <b>(OLD IMAGE)</b>" if age > OLD_IMAGE_S else "")
        if res.get("solved"):
            ref = res.get("ref_pix", [0, 0])
            self.info.setText(
                "<b>%s points at</b> RA %.4f&deg;, Dec %.4f&deg; &nbsp; (alt %.2f&deg;, az %.2f&deg; when the image "
                "was taken; reference pixel %.0f, %.0f)<br>Image %s%s; %d sources; %.2f\"/pixel; solved in %.1f s."
                % (robot, res["ra"], res["dec"], res["alt_deg"], res["az_deg"], ref[0], ref[1], image, age_text,
                   res.get("n_sources", 0), res.get("pixscale_arcsec", float("nan")), res.get("solve_s", 0.0)))
            if res.get("simulated"):
                self.info.setText("<span style='color:#ff5050'><b>SIMULATED SKY</b> (stored stars, not the camera)."
                                  "%s</span><br>" % (" " + res["note"] if res.get("note") else "") + self.info.text())
            self._set_status("Solved. Pick a star (click it in the table or on the image).")
        else:
            self.info.setText("<b>Could not solve the %s image</b> %s%s: %s<br>Lens cap off? Clouds? "
                              "Stars in focus? Exposure long enough?"
                              % (robot, image, age_text, res.get("reason", "unknown reason")))
            self._set_status("Not solved.")
        self.sky.set_marks(res.get("stars", []), res.get("ref_pix"))
        self.fill_table()
        self._update_buttons()

    # ------------------------------------------------------------------ table and selection
    def rows(self):
        """[(label, star dict)] for the table: row 0 the pointing, then the stars."""
        res = self.result
        if not res or not res.get("solved"):
            return []
        pointing = {"ra": res["ra"], "dec": res["dec"], "alt_deg": res["alt_deg"], "az_deg": res["az_deg"],
                    "d_az_deg": 0.0, "d_alt_deg": 0.0,
                    "x": res.get("ref_pix", [0, 0])[0], "y": res.get("ref_pix", [0, 0])[1]}
        return [("current pointing", pointing)] + [("", s) for s in res.get("stars", []) if "ra" in s]

    def fill_table(self):
        rows = self.rows()
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, (label, s) in enumerate(rows):
            closed = abs(s["d_az_deg"]) <= BLIND_SLEW_DEG and abs(s["d_alt_deg"]) <= BLIND_SLEW_DEG
            name = label or (self.names[i - 1] if i - 1 < len(self.names) else "")
            cells = [str(i), name, "%+.3f deg" % s["d_az_deg"], "%+.3f deg" % s["d_alt_deg"],
                     "closed loop" if closed else "blind slew first",
                     "%.4f" % s["ra"], "%.4f" % s["dec"], "%.2f deg" % s["alt_deg"],
                     "%.0f, %.0f" % (s["x"], s["y"])]
            for j, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if j == 4:
                    item.setForeground(QColor(0, 200, 0) if closed else QColor(255, 150, 0))
                self.table.setItem(i, j, item)
        self.table.clearSelection()
        self.table.blockSignals(False)

    def selected_row(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1

    def select_row(self, row):
        if 0 <= row < self.table.rowCount():
            self.table.selectRow(row)

    def selection_changed(self):
        self.sky.selected = self.selected_row()
        self.sky.update()

    def image_clicked(self, x, y):
        row = self.sky.nearest(x, y)
        if row >= 0:
            self.select_row(row)

    # ------------------------------------------------------------------ names and target
    def names_click(self):
        rows = self.rows()[1:]
        if not rows:
            return
        scale = float(self.result.get("pixscale_arcsec", 1.5))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.names = simbad_names([s for _, s in rows], 2.0 if scale > 5 else 0.5)
        finally:
            QApplication.restoreOverrideCursor()
        found = sum(1 for n in self.names if n)
        keep = self.selected_row()
        self.fill_table()
        self.select_row(keep)
        self._set_status("SIMBAD: %d of %d stars named%s." % (
            found, len(rows), "" if found else " (no internet, or nothing listed there)"))

    def set_target_click(self):
        row = self.selected_row()
        rows = self.rows()
        if not (0 <= row < len(rows)):
            self._popup("No star selected", "Select a row in the table (or click a star on the image) first.")
            return
        label, s = rows[row]
        robot = self.robot_shown
        if row == 0:
            name = "%s pointing" % robot
        else:
            name = (self.names[row - 1].split("  V=")[0] if row - 1 < len(self.names) else "") or \
                   "star %d in %s field" % (row, robot)
        ok, message = self.target_widget.pick_target(name, s["ra"], s["dec"])
        if not ok:
            self._popup("Target not set", message)
            self._set_status("Target NOT set.")
            return
        closed = abs(s["d_az_deg"]) <= BLIND_SLEW_DEG and abs(s["d_alt_deg"]) <= BLIND_SLEW_DEG
        self._set_status("Target set: %s (RA %.4f, Dec %.4f). For %s this means %s. Start the star tracking "
                         "from the main window when ready." % (
                             name, s["ra"], s["dec"], robot,
                             "the closed loop straight away" if closed else "a blind slew first"))
