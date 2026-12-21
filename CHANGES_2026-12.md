# Pyxis software changes, 7–8 December 2026

Shan Liu, working with Claude Code (an AI coding assistant). This note says what was changed, why, and
how far each change has been tested, so that the rest of the team can follow and check it.

In the code, every change is marked with a comment starting `Local fix 2026-12-07` or
`Local fix 2026-12-08`. `git log` shows the commits (from `4093dd5` onwards on `master`).

How far each item has been tested:

- **Hardware**: run on Navis with the real cameras or the real Teensy.
- **Shadow**: run on Navis in a separate test setup on other ports, with fake Teensys and a fake star
  tracker camera that replays star images saved on 8 Oct 2026. No motor moved. See "Shadow test setup"
  below.
- **Offline**: unit tests or test scripts with fake servers, no Pyxis hardware.
- **Not tested**: compiled or read through only.

The deputies (Dextra, Sinistra) were switched off for all of this. **Nothing on the deputies has been
changed or tested**: they still run the old programs until they get `git pull` and a rebuild.

---

## 1. Navis set-up (not in git)

- **QHY science camera driver.** After Navis was reinstalled (Oct 2025) only the QHY library had been
  copied over: the udev rule, `fxload` and the camera firmware were missing. Without them the camera
  shows up as "Cypress WestBridge" (`1618:2020`, USB 2) and the server cannot open it. They were
  installed from the SDK that is already in the repository
  (`servers/libs/camera/qhy_sdk_linux64_22.03.11.zip`). The camera now appears as `1618:2021` on USB 3
  and connects. If it ever shows up as WestBridge again, first check that
  `/etc/udev/rules.d/85-qhyccd.rules` is still there. *Hardware.*
- **Target server on Navis** (port 4130, screen window "Target"). The three plate-solver configs and the
  science camera config now point to `192.168.1.3:4130`. The GUI's two Target tabs are now called
  `NavisTargetControl` and `DextraTargetControl`; before, they had the same name, so the FSM mixed them
  up and Navis's light stayed red. The target is kept only in memory, so **set the target again after a
  restart** (the plate solver now refuses to work with the 0,0 a fresh server starts with).
  *Hardware (the science camera reads it); the deputy configs are updated in git but not yet pulled on
  the deputies.*
- **`robot_driver` and `ChiefAuxServer` now run as `pyxisuser` without sudo.** `screen_config_navis` is
  changed the same way. They used to run as `pyxisuser2` because of the old Teensy/Spinnaker conflict
  (Spinnaker removing the Teensy's `/dev/ttyACM*`). The `00-teensy.rules` workaround is not installed
  on this Navis, and no Teensy reset has been seen when the cameras connect. **If the Teensy drops out
  whenever a FLIR camera connects, go back to the old way.** *Hardware.*
- **YKUSH hub.** Navis has a single YKUSH, `YK26735`: port 1 = Sinistra coarse-metrology camera,
  port 2 = Dextra coarse-metrology camera, port 3 = fine star tracker. The fibre-injection camera is
  plugged straight into the PC, so its power cannot be switched in software. `port_setup.toml` and the
  screen configs used to name hubs (`YK55735`, `Y3N11029`) that do not exist on Navis; they are
  corrected.

## 2. GUI (`gui/`)

- Slow camera commands (connect, disconnect, stop, reconfigure) now wait up to 15 s. Before, the
  client always gave up after 1 s, whatever timeout was asked for, and the tab then stayed
  "disconnected".
- A tab marked disconnected tries the server again by itself before the next command (at most once
  every 3 s). There is no more need to type `FST.` and press Refresh.
- Closing a camera feed window turns its Start Feed button off, so the window no longer pops back up.
  Closing the main window closes all feed windows and exits. Cameras are left as they are.
- Empty parameter boxes are filled from the camera. Reconfigure no longer fails silently when a box is
  empty, holds something that is not a number, or the camera is running; it says why in the message
  box.
- Fixed with the newer numpy/PyQt: the science camera feed was black, and binned images (widths that
  are not a multiple of 4) were sheared, with junk on the bottom rows.
- An exception in a Qt callback is now logged instead of closing the whole GUI. Fixed: a crash every
  5 s when a deputy battery was low, divide-by-zero and 16-bit wrap in the fine delay stage GO (it
  could run the stage much faster than asked), and crashes on non-numeric input.
- *Offline tests* (`local_changes/tests`, not in git). On the real GUI only the 15 s timeouts and the
  science camera feed have been used so far; the other changes have not been tried there yet.

## 3. Camera servers (`servers/libs/camera`, `commander`)

- Connect, stop, reconfigure and disconnect no longer wait for ever. Reconfiguring a running camera is
  refused at once ("Stop the camera before reconfiguring"); before, it waited for the whole run
  (about 11 h for continuous mode). Disconnect while running stops the camera first.
- QHY: a failed connect returns "Camera Failed to Connect" instead of hanging the server, and the
  `getchar()` calls that waited for a key press inside screen are removed.
- FLIR: when a camera stops delivering frames, the server recovers by itself in stages: restart
  acquisition, then re-initialise, then (for cameras on the YKUSH) power-cycle its USB port and restore
  the settings. A Spinnaker exception no longer kills the server process. *Hardware*, for the stages
  that could be triggered.
- `commander` client calls (e.g. a camera thread asking another server) time out after 5 s instead of
  blocking the camera thread for ever.
- Fixed a crash when an image is requested right after Start.
- Science camera files: each run gets its own name (`<prefix>_<UTC start>_<nnnn>.fits`); before, every
  run overwrote `test_0000.fits`, and every file had an old frame in its first slot. Nothing is saved
  when the disk has less than `min_free_gb` free. *Hardware.*
- Science camera: right after connecting, the server checks for "stuck" columns (a whole column at one
  value; seen at columns 0, 512, 1025, 1537 after one connection on 7 Dec). The result goes in the log
  and in the FITS header keyword `STUCKCOL`. *The check is hardware-tested; whether the automatic retry
  clears real stuck columns is not tested.*
- Centroid fixes: 16-bit overflow in the star tracker's centre of gravity, an x/y mix-up in the
  fibre-injection target comparison, and a window check that was the wrong way round. *Offline.*

## 4. Robot controller (`servers/robot_controller`)

This is the code that drives the motors. Read this section before the next motion test.

- **File descriptor leak.** Each time the watchdog restarted the robot loop, it leaked the Teensy
  serial port. After about 1000 restarts (around 3 h after START) `robot_driver` stopped answering on
  port 4100, and the motors could then not be stopped from software. The restarts were mostly caused
  by `usleep()` getting a negative time, which it reads as about 71 minutes. Both are fixed.
  *Hardware, idle loop: about 20 min with no watchdog restart (the old build, on fake Teensys,
  restarted every few seconds).*
- **Elevation blind slew.** Its velocity, 3600″/s, did not fit the 16-bit Teensy value and wrapped to
  about −2600″/s; the end-of-slew test had been written for the wrapped sign. Velocities are now
  clamped, the blind slew asks for 2600″/s in the direction the robot really moved before, and the
  end-of-slew test matches. *Shadow.*
- After a blind slew, the closed loop used to apply the whole pre-slew offset a second time, until a
  new plate solve arrived. The offset is now cleared at the end of the slew. The integral terms only
  build up while the closed loop is on. A blind slew that has not arrived after twice its expected time
  plus 10 s is stopped. *Shadow.*
- `RC.set_el_90` always uses a blind slew back to 0 steps and then goes idle. Before, with a non-zero
  elevation gain, it could drive the goniometer to its end stop. *Shadow.*
- **Azimuth blind slew direction (8 Dec): changed in the morning, then undone in the afternoon.**
  - *Morning:* the azimuth blind slew was reversed (commit `b6d7c38`) so that it would agree with the
    closed loop with positive gains. This was based on on-sky notes that report the robot turning the
    wrong way.
  - *Afternoon:* the convention was measured on the real robots.
    - **`RC.translate` with yaw < 0 turns the robot clockwise seen from above**, so its azimuth
      increases. Someone watched Sinistra from above while it turned. Navis's coarse-metrology camera
      and Sinistra's LEDs seen from Navis agree.
    - The plate solver sends `g_az` = target azimuth − current azimuth, with azimuth measured north
      through east. A positive `g_az` therefore needs yaw < 0, which is what the **original** code did.
  - So the morning change was wrong, and it is reverted.
  - The earlier notes are better explained in other ways. The August 2025 "350° instead of 10°" was
    the long way round, which the ±180° wrap (August 2025) fixed. The October 2026 note does not say
    whether it was the blind slew or the closed loop.
  - **The closed loop (`g_ygain*g_az`) needs a negative yaw gain.**
  - Elevation direction has not been checked against the sky.

## 5. State machine (`gui/fsm.py`)

- In READY_TO_SLEW the FSM used to resend `FST.switchPlateSolve`, `PS.set_ps_st 1`, `RC.track` and
  `RC.set_st 1` on every loop pass (about 5 times a second). This kept restarting the star tracker
  exposure: on the real camera the first image comes 1.6–2 s after the switch, so none ever got saved.
  It also pulled a robot that had already started slewing back to READY_TO_SLEW. Each command is now
  sent once, and repeated only if it did not take effect. *Shadow; the switch timing was measured on
  the real camera.*
- Servers marked dead are probed again every 15 s.
- Coarse-metrology alignment could never leave RESET (it compared a dict with a string). Now that it
  works, it really moves the deputies. The FSM only sends "stop" to a deputy that this alignment has
  actually moved. **The signs and gains of this loop have never been run on hardware: the first time,
  have someone watching and ready to press Stop Align.** *Offline.*

## 6. Plate solver (`servers/plate_solver`)

- Its own ERROR/DISCONNECTED states never reached the FSM (an enum was passed to `int()` and fell into
  the `except`), so it always looked IDLE. Fixed.
- It does not send offsets when the target is 0,0 or below `min_target_altitude_deg` (new optional
  config key, default 0 = horizon).
- An image that does not solve no longer stops the solver; it tries the next image, reports
  "Cannot solve ...", and counts failures in `PS.status`. Each image is solved only once.
- It used about 100% of one CPU core while idle; now it is about 0%.
- The deputy tip/tilt correction path never worked (wrong command name and wrong dictionary keys). It is
  fixed, but stays off unless `use_fi_tiptilt_offset = true`, because `tt_to_plate()` is still a
  placeholder.
- *Shadow* (8 scenarios), apart from the deputy path (*not tested*).

## 7. Shadow test setup

A full copy of the star-acquisition chain (FSM, plate solver, Target server, `robot_driver` with fake
Teensys, fake star tracker camera) on ports 4197/4902/4907/4931/4990. It can run next to the real
servers without touching them. The scripts are on Navis in `~/pyxis_build_20261207/st_test/`
(`up.sh`, `st_run.py`, `down.sh`); they are not in git yet. Note: the plate solver uses the current
time, so in daytime the replayed star field is below the horizon and the new altitude check stops it,
which is expected.

## 7a. Deputy battery monitoring (8 December)

The deputies run on 12.8 V, 12 Ah LiFePO4 batteries. Before this change, only the GUI's Deputy Auxilliary
tab looked at the voltage: it beeped below `voltage_limit = 10` V, which for these batteries is about
empty. It also stopped reading for good if the GUI was opened before the deputy was switched on.

- **Measured offset.** A multimeter on the battery terminals read 0.36–0.37 V more than the aux board's
  `PC_voltage` on both deputies (13.13 V against 12.77 V, and 13.12 V against 12.75 V, at about 0.6 A).
  This is probably the drop across the switch-over diodes. The thresholds below are in aux-board volts;
  `battery_offset` is only used to display an estimate of the battery voltage.
- **Shared logic** in `gui/classes/battery.py`, used by both the GUI and the FSM. A level is set only
  once there are at least 3 readings. It uses the median of recent readings, so a short sag while the
  motors start does not trigger anything. Going back up a level needs 0.1 V of hysteresis. Implausible
  readings (for example 0 V when the Teensy is not found) are ignored. The new keys in
  `port_setup.toml` are `voltage_warn = 12.5`, `voltage_critical = 12.0` and `battery_offset`.
- **GUI tab.** It now reconnects by itself when the deputy comes up later. The light is green, yellow
  (LOW) or red (CRITICAL). LOW beeps once a minute. CRITICAL beeps on every check and opens one
  non-blocking warning window.
- **FSM.** It already polls `DA.status` every 0.5 s and now feeds those readings into the same logic.
  At LOW it only logs. When a deputy becomes CRITICAL, it stops that deputy's star-tracker process and
  alignment process and sends it `RC.stop`, once. While the level stays CRITICAL, `start_STprocess`
  and `start_CMalign` are refused. The new command `power_status` returns the levels.
- **On the deputy itself:** `servers/deputy_aux/battery_guard.py` with the systemd unit
  `pyxis-battery-guard.service`. If the median reading stays below 11.7 V (battery about 12.05 V) for
  2 minutes, it sends `RC.stop`, writes a `wall` message and runs `shutdown -h +1`. If the voltage
  recovers first, it cancels the shutdown. If there is no reading, it does nothing.
- *Offline tests* (fake servers): `local_changes/tests/test_battery.py` (38 checks) and
  `test_battery_guard.py`. **Not yet installed** on Navis or on the deputies.

## 7b. Motor-rail current monitoring (8 December)

On 8 December a wheel stepper driver on Dextra's motor board burned out. Once its motor cable was
connected, Dextra's motor rail drew 1.76 A at rest, against 0.85 A on Sinistra. About 17 minutes later,
4 s after a small translation had stopped, the reading reached 4095 mA (the sensor's full scale). Up to
then nothing had looked at the motor current.

What software can and cannot do:
- The robot firmware drives only STEP and DIR. The drivers therefore always hold current, and their
  current limit is set by the Vref trimmer on each carrier.
- The aux boards can measure the motor rail but cannot switch it.
- So this monitor can stop motion (`RC.stop`) and warn people, but it cannot reduce the holding
  current. If the current is too high at rest, someone has to switch the motor power off.

The changes:
- **Shared logic** is in `gui/classes/motor_current.py`. It reads `Motor_current` from the replies
  the FSM and the GUI already ask for (`DA.reqpower`, `CA.status`), so no extra requests are sent.
  The levels are:
  - OK: the median of recent readings is at or below `high`.
  - HIGH: the median is above `motor_current_high`.
  - OVER: two readings in a row are above `motor_current_over`, or one reading is at full scale. It
    stays OVER until the median is back below `high`.
  - OFF: the reading is below 100 mA, meaning the motor rail is not powered.
  - UNKNOWN: there is no recent reading.

  The new keys in `port_setup.toml` are `motor_current_normal`, `motor_current_high` and
  `motor_current_over`:

  | Robot | normal | high | over | Note |
  |---|---|---|---|---|
  | Navis | 2900 | 3500 | 4000 | measured at rest; the current while moving has not been measured |
  | Deputies | 850 | 1150 | 1500 | Sinistra measured 0.85 A at rest and 0.89 A while moving |

- **FSM.**
  - HIGH is logged as an error, and `start_STprocess` and `start_CMalign` are refused.
  - OVER stops that robot like a CRITICAL battery: its processes are stopped and it is sent `RC.stop`.
    `RC.stop` is then repeated every 5 s while the level stays OVER, so that motion commanded from
    the GUI is stopped too.
  - OFF is logged as info.
  - The new command `motor_status` returns the level, the median, last and peak readings, and the
    thresholds.
- **GUI aux tabs (deputies and Navis ChiefAux).** The colour of the motor-current label shows the
  level: yellow for OK, orange for HIGH, red for OVER and grey for OFF. Level changes are written to
  the message box. HIGH beeps once a minute. OVER beeps on every check and opens one non-blocking
  warning window.
- *Offline tests* (fake servers): `local_changes/tests/test_motor_current.py` (47 checks). The earlier
  GUI, battery and FSM tests still pass.

## 7c. Goniometer limit switches: read-only report; firmware boot fix (8 December, evening)

- **Firmware (`robot/firmware`), version 3.** The board wiring shows two extra wires on Teensy pins 15
  and 17, which the February 2026 source already named as the goniometer limits (`glim_pins`, never
  used, and missing a `;`, so that source did not compile). The pins are now inputs with pull-ups, and
  a new command `GLimWr` (0x05) returns one byte, `0x80 | levels` (bit 0 = pin 15, bit 1 = pin 17,
  1 = high). **Nothing acts on them yet**: no motion is stopped by a switch. The February
  "zero the actuator step count at a limit" line is kept behind `PYXIS_ZERO_ACTUATOR_STEPS_AT_LIMIT`
  (off), so apart from the report this firmware does the same as the 2025-07-27 source.
- **Firmware boot fix.** The accelerometer SPI set-up ran in a constructor of a global object. Built
  with Teensyduino 1.58 (GCC 11), the `SPI` object is initialised *after* that constructor, so the
  Teensy hard-faulted at boot and rebooted every 8 s. The 2025-07-27 source has the same problem with
  this toolchain; the firmware that was on the robots must have been built with an older one. The same
  steps now run in `Controller::Begin()` from `setup()`. **Anyone rebuilding the robot firmware with a
  current Teensyduino needs this fix.**
- **`robot_driver`.** Sends `GLimWr` only to firmware version 3 or later (older firmware would answer
  "unrecognised command"). `RC.status` has a new field `gonio_limits`: -1 not supported, -2 no reading
  yet, 0-3 the pin levels.
- **GUI robot tab.** Shows `limits: 15=… 17=…` next to the goniometer row (`n/a` for old firmware).
- *Shadow*: new `robot_driver` with fake firmware 2 and 3, and the installed `robot_driver` with fake
  firmware 3, all work; the old one simply never asks.
- *Hardware (Sinistra only)*: firmware 3 flashed into the robot Teensy (ID 128) with
  `teensy_loader_cli`; it answers ID 128 / version 3, the tilt readings match those before the flash,
  and no reboots. The new `robot_driver` is installed there and the GUI shows the pin levels. Jogging
  the goniometer slowly: **pin 15 goes low (pressed) at one end**, at the same place within about 1
  degree on two runs. **Pin 17 never changed**, even about 95 degrees from the pin-15 switch; not
  known whether that switch is wired. Navis and Dextra still run their old firmware. Flashing resets
  the Teensy step counts to zero.
- Sinistra's goniometer stage was found to have a damaged bearing at the end of these tests.
- *9 December*: Navis's robot Teensy was also flashed with firmware 3 (same file) and runs the new
  `robot_driver`. Navis's goniometer is blocked mechanically (by a cable connector) before either
  limit switch can be reached in both directions, so a two-switch homing is not possible on Navis
  as built; neither pin ever went low there. Homing by limit switches has been put aside for now.

## 7d. Coarse metrology ranging: sub-pixel LEDs, per-camera distance scale (9 December)

- **Sub-pixel LED positions** (`servers/libs/imageproc`). The LED finder used whole-pixel peak
  positions (the old interpolation was commented out), so the distance moved in steps of
  d² / (90 mm × 2203 px/rad): about 6 mm at 1.1 m and 19 mm at 2 m. Each peak is now refined by an
  intensity-weighted centroid of the smoothed difference image (pixels within 8 px of the peak, above
  30 % of the peak value; clipped at the image edge). This works on saturated, flat-topped LEDs, where
  a three-point interpolation does not. `subpixel = false` gives the old behaviour. The alignment
  error also uses these positions.
- **`[CoarseMet] range_scale`** in each coarse metrology config (default 1.0). The reported distance
  is 90 mm / (LED angular separation) × range_scale. Sinistra's camera: **1.023**, from three
  tape-measured distances (1.22, 1.62, 2.04 m; residuals < 0.3 mm). The LED spacing was checked to be
  90 mm, so the camera's effective plate scale is about 2.3 % larger than 7.6 mm / 3.45 µm (lens
  focal-length tolerance; focusing at 1-2 m alone accounts for about 0.5 %). Dextra's camera is not
  calibrated (1.0). The alignment calculation (`x0`, `alpha_c`) does **not** use range_scale.
- **`CM.getDistance`** returns `d_mm` (calibrated), `d_raw_mm`, `sep_px`, `range_scale`, `valid`;
  `CM.getAlignmentError` also returns `d_mm` and `d_raw_mm`.
- *Hardware (Navis camera looking at Sinistra)*: the reading scatter at a fixed position went from
  one whole step (6-19 mm) to 0.2-1.4 mm (standard deviation over 10 s). Driving Sinistra under
  control of `d_mm` to 1600 mm and 1200 mm stopped within 1 mm of the target each time.
- The wheel odometry (`RC.get_movement`) under-reports straight-line travel by about 7 % (tape and
  coarse metrology agree on this). Not changed.

## 7e. Before the first night outdoors: elevation direction switch, tracking gains, night helper (9 December)

Three things were missing for an unattended "solve, slew, track" run.

**Elevation direction (`servers/robot_controller`).** Whether a rising goniometer step count raises
or lowers the altitude depends on which side of vertical the telescope leans (checked by hand on
Sinistra on 8 December and on Navis on 9 December: on the side the telescope leaned to, a rising
step count tilted it further down). The code assumed one fixed sense.
- New command `RC.set_el_dir 1|-1` (`g_el_dir`). `+1` = rising step count raises the altitude: the
  default, and exactly the old behaviour. `-1` = it lowers it. The blind slew (target step count and
  velocity sign) and the closed loop use it, so with the direction set correctly a **positive**
  elevation gain closes the loop. Refused during a blind slew. `RC.set_el_90` is in step counts and
  is not affected. Not stored: it is back to the default when `robot_driver` restarts.
- `RC.status` now also reports `el_dir`, `el_dir_set` (false until `RC.set_el_dir` has been called),
  `gains` (yaw, elevation, yaw integral, elevation integral; they could not be read back before) and
  `st_offsets` (last star tracker offsets, arcsec).
- `RC.stop` and `RC.disconnect` now zero the integral gains and sums too (they only zeroed the
  proportional gains).
- Tested on the shadow stack (fake Teensy): 20/20, including both signs in a 1 degree blind slew and
  in the closed loop. **Not yet run on a robot.**

**Tracking gains (`gui/fsm.py`, `gui/port_setup.toml`).** Nothing set the gains: the robot
controller starts with 0, and `RC.stop` (every SOFT_RESET and STOP) zeroes them, so in SLEW_CLOSE the
robot did not follow until somebody pressed "Set Gains" - and silently stopped following after any
reset. Now the state machine sends `RC.set_gains` once each time a robot enters SLEW_CLOSE, with
`track_gains = [yaw, el, yaw integral, el integral]` from that robot's `RobotControl` entry in
`port_setup.toml` (starting values `[-0.02, 0.02, 0, 0]`, changed on 16 December, see 7j; no entry =
nothing sent). While
`el_dir_set` is false the two elevation gains are sent as 0, because with the wrong direction a
positive elevation gain drives the telescope away from the target. Gains typed into the GUI
afterwards hold until the robot next leaves SLEW_CLOSE. Logged as `ST-Gains` in the event log.

**Night helper (`tools/night/pyxis_night.py`, `servers/plate_solver/solve_now.py`).**
`solve_now.py` runs on a robot: it solves the star tracker's latest image once, without the plate
solver server, target or state machine, and prints the pointing (RA/Dec of the reference pixel,
altitude/azimuth at the time of the image) and the sky positions of the brightest sources. Checked
against the stored 8 October images on Navis (same RA/Dec as the plate solver; the same stars come
out at the same RA/Dec within a few arcsec in two images 169 s apart). `pyxis_night.py` runs on the
control PC:
- `check` - read-only: control loop running, motor power, battery, camera connected and saving
  every frame, plate solver state and its description text, target set and above the horizon, clock
  difference, elevation direction set. Each problem comes with the button to press.
- `where <robot> [--set N]` - where the telescope points and the brightest stars in the field
  (names from SIMBAD by position when there is internet); `--set N` makes star N the target
  (`0` = the current pointing). This is how to pick a target without typing coordinates; the plate
  solver itself does not solve until a target is set.
- `probe <robot> --go` - measures the elevation direction on the sky: solve, move the goniometer
  about 0.3 degrees, solve, move back; compares the altitude change with the step count change and
  sends `RC.set_el_dir`. Then the same for yaw (report only). Watches the motor current, stops on
  any error. Without `--go` it only lists what is not ready. Logic tested offline with fake servers
  (12/12); **the real measurement needs stars.**

## 7f. Pupil alignment (Start Align) no longer moves a deputy on a stale LED measurement (9 December)

The coarse metrology server keeps answering `CM.getAlignmentError` with its last LED positions when
the LEDs are not flashing (LED FLASH not pressed, camera not in 1-frame mode) or are no longer found.
The alignment loop in `gui/fsm.py` did not notice: it sent the deputy the same offset on every pass,
so the deputy translated at a constant velocity (up to 3 mm/s sideways, plus a height change) with no
feedback and no end. Seen on Sinistra on 9 December: Start Align pressed without LED FLASH, the
metrology values were half an hour old, and the robot moved 15 mm sideways and 6 mm down in the 5 s
before Stop Align.

Now the state machine only acts on a measurement that is new (`_cm_leds_fresh`): the first reading
after `start_CMalign` is a baseline only, and a reading counts as fresh if it differs from the previous
one or the last change was less than 3 s ago (live sub-pixel LED positions change in the last digits
about twice a second). Otherwise the deputy is sent zero velocity (only if this alignment had moved
it), nothing more is sent until the positions update again, and the event log gets one `CM-Align`
line saying so. Offline test with fake servers: `test_fsm_cm.py`, 18/18.

The GUI button does the preparation itself (`gui/classes/CoarseMetCameraWidget.py`): Start Align
restarts the camera with 1 frame per save if needed, switches the LED flash on, waits up to 8 s for a
new measurement of both LEDs and only then asks the state machine to start. If it cannot (camera not
connected or busy, LEDs not updating, only one LED found, state machine down or refusing), a warning
window says what is missing, nothing is started and the settings are put back. While aligning, the tab
prints the remaining offset every 3 s and warns once if the LED positions stop updating. Stop Align
stops the alignment first, then puts the camera and the LED flash back as they were. Offline test:
`test_cm_align_button.py`, 20/20. Not yet tried on the real GUI.

Start Align makes the deputy move by itself: have somebody at the deputy. The calibration values it
steers to (`x0`, `alpha_c`, `beta`, `gamma`) have not been re-checked.

## 7g. "Go to distance": set the chief-deputy separation from the GUI (9 December)

Nothing in the software could change the distance between Navis and a deputy: the pupil alignment
only moves a deputy sideways and in height, and the Baseline box on the Target tab is only a number
stored for the FITS header. New:

- State machine (`gui/fsm.py`): `goto_range <Dextra|Sinistra> <mm>`, `stop_range <deputy>`,
  `range_status`. A closed loop on `CM.getDistance` drives the deputy along its x axis at up to
  5 mm/s (slower near the target, never under 1 mm/s) and stops it inside +-3 mm for three new
  measurements. Like the pupil alignment it only acts on a measurement that is new, and holds the
  deputy still otherwise. It stops by itself if the error grows by 30 mm (wrong direction), if the
  distance does not change for 10 s while commanded (control loop not started, motors off), after
  15 minutes, or on a battery / motor-current stop. Accepted targets: 500-2500 mm. It does not run
  together with the pupil alignment or the star tracker process of the same robot.
- `port_setup.toml`: `approach_x_sign` per coarse metrology camera (+1: the deputy's +x velocity
  brings it closer to Navis). Measured on Sinistra; assumed for Dextra.
- GUI, coarse metrology tabs: a "Distance" line (shown while the LED flash is on), a "Go to (mm)" box
  and a "Go to distance" / "Stop moving" button. The button prepares the camera and the LED flash the
  same way as Start Align, shows progress, says in a window why a move did not start or was stopped,
  and puts the camera and LED flash back afterwards.
- The loop runs in the state machine, not in the GUI, so a frozen or closed GUI cannot leave the
  robot driving.

Tested offline only (simulated robot and range): `test_fsm_range.py` 17/17, `test_cm_align_button.py`
35/35. Not yet run on a robot. The Dextra metrology server must be restarted with the current build
before it knows `CM.getDistance`.

**LED flash button and distance display (9 Dec, afternoon).** The LED positions, and so the
distance, are only right when the camera takes one frame per save: only then is every frame
exposed after the LEDs were switched. With the camera free-running and the flash on, bright and
dark frames get mixed, their difference is noise, and the server reports "LEDs" at random places
in the picture (seen on Navis: distances between 0.16 m and 10 m within ten seconds, all flagged
valid). The LED flash button now restarts the camera in 1-frame mode itself and puts it back when
the flash is switched off; it says in a window why it could not (camera not connected, server
silent). It is refused while Start Align or Go to distance is running, which own the flash. The
Distance line shows no number unless the camera is in 1-frame mode, and says "unstable" when
successive readings differ by more than 20%. Offline tests only (47 cases in the align-button
test). Not changed: the metrology server still reports such noise as a valid LED pair.

**Pupil alignment no longer ends star tracking (9 Dec, afternoon).** The plan of operations
runs the coarse-metrology pupil alignment and the star tracking of a deputy together, but every
alignment step (`RC.receive_AlignmentError`) went through `translate_robot()`, which switched the
robot controller to ROBOT_TRANSLATE and set the yaw and elevation rates to zero: levelling, a
blind slew or the closed loop stopped at the first step. Now, when the robot is in ROBOT_TRACK,
the command only sets the sideways and vertical velocities, which `track()` already applies; the
x velocity, the angular rates and the tracking state are left alone. Outside ROBOT_TRACK it
translates as before. In the state machine, Stop Align sends `RC.receive_AlignmentError 0, 0`
instead of `RC.stop` while that deputy's star-tracker process runs (RC.stop would end the
tracking and zero the gains). Shadow test with a fake Teensy (9 checks): the old build left
ROBOT_TRACK at the first alignment step and stopped a 5 degree blind slew after about 1.5
degrees; the new one stays in ROBOT_TRACK, finishes the slew to SLEW_CLOSE with the full 5
degrees of yaw while moving sideways, adds the vertical velocity on top of the levelling, and
stops the sideways motion on a zero command. State machine: offline test. Not yet on hardware.

## 7h. Pick the target from a star tracker image, in the GUI (9 December, evening)

Until now the GUI could only set a target by name (SIMBAD), and a star seen in the star tracker
could only be chosen with the command-line helper `tools/night/pyxis_night.py where`.

- Plate solver (`run_plate_solver.py`): three new commands. `PS.solve_now [max_wait, n_stars]`
  starts one solve of the camera's latest image in a background thread and answers at once (the
  command server answers one command at a time, and a solve takes seconds; done inside the
  command, `PS.status` would time out in the state machine). `PS.solve_result` gives the pointing
  of the reference pixel, the brightest stars with their sky positions and the offsets the robot
  would turn by if that star were the target, or the reason it could not solve. `PS.solve_image`
  gives a small 8-bit picture of the image (binned to at most 800 pixels wide). Nothing is sent to
  the robot or the target server, and the plate solver's tracking state is not changed.
  The solving code is the one in `solve_now.py` (new: `thumbnail()`, and an unsolved result still
  lists the pixel positions of what was found).
- GUI: the Target tab has a button "Pick from star tracker image...". It opens a window
  (`gui/classes/StarPicker.py`): choose the robot, press "Solve latest image"; the picture is shown
  with the reference pixel (row 0, "current pointing") and the brightest stars numbered; the table
  gives each star's azimuth and altitude offsets and whether the robot would go straight to the
  closed loop (both within 0.5 degrees) or blind slew first. Click a star on the picture or in the
  table, optionally look up names in SIMBAD, and press "Set as target": this goes through the
  Target tab's own Set Target (same 45 degree check) and reads the target server back.
- If the camera is not saving images, the window asks before doing anything, then sends
  `FST.switchPlateSolve` (Navis) or `CST.stop` + `CST.start 1,0` (deputies). If the camera is not
  connected, the plate solver does not answer, or it is an older version without `PS.solve_now`,
  a window says so and nothing is sent.
- Tested: offline (fake servers, 27 checks: solving, picture, clicking stars, setting the target,
  the 45 degree refusal, camera not saving / not connected, old or silent plate solver, unsolved
  image); and against a second plate solver with the new code on Navis on a test port, with a fake
  camera serving stored star images of 8 October: `test_0250` solved in 0.3-0.6 s to RA 330.64628,
  Dec -47.26171 (as before), the brightest star came out at the same sky position in two images
  taken 3 minutes apart (within 4 arcsec), and `PS.status` kept answering within 0.06 s during the
  solve. Not yet with the real cameras or a real sky.

## 7i. Simulated sky: an indoor dry run of the star tracking from the GUI (9 December, evening)

A switch in the plate solver lets the whole star-tracking chain run indoors on the real
robots, without a sky. Files: `servers/plate_solver/sim_sky.py` (new),
`servers/plate_solver/sim_sky/sim_sky_2026-10-08.json` (new, 535 stars),
`run_plate_solver.py`, `gui/classes/StarPicker.py`, `gui/classes/TargetWidget.py`.

- `PS.sim_sky 1[, minutes]` (default 30, at most 240) / `PS.sim_sky 0`, and `PS.sim_status`. When
  on, the plate solver does not use the camera. At switch-on the robot is taken to point at the
  centre of a stored star field (the stars the Navis star tracker found and solved in four images
  of 8 October, near RA 330.4, Dec -47.3), at that field's altitude and azimuth at that moment.
  From then on the pointing is that altitude/azimuth plus what the robot has turned since, from
  its own step counts (`RC.status` delta_motors, with robot_driver's own steps-to-angle factors and
  its elevation direction `el_dir`); the sky keeps turning as it really does. The tracking loop
  sends `RC.receive_ST_angles` (target minus pointing) every 1.5 s, and `PS.solve_now` returns the
  stored stars around the simulated pointing with a synthetic picture, so the star picker works.
- Everything after the plate solver is real: state machine, robot_driver, Teensy and, if they have
  power, the motors. Unplugging the motor power gives a dry run in which the step counts still
  change and nothing moves.
- Safety: off at every start of the plate solver; switches itself off when the time is up; refuses
  to start if the robot controller does not answer or the stored field is below 15 degrees now.
  Switched off while tracking in the closed loop, it sends zero offsets once (otherwise the robot
  would keep turning on the last simulated offset until a real image is solved). While on,
  `PS.status` has `sim_sky: true` and a fixed description saying so.
- GUI: the star picker has a "Simulated sky (indoor dry run, 30 min)" box (with a confirmation that
  explains it, and a red line while on; it is disabled for a plate solver that does not offer it).
  The Target tab shows a red line, and the main window's title says SIMULATED SKY, while any plate
  solver runs it (checked every 5 s). Navis's star tracker camera still has to be connected for
  the state machine to start the tracking (it sends `FST.switchPlateSolve`); its images are not used.
- Cannot test: whether the elevation direction is right (the simulated pointing uses robot_driver's
  own `el_dir`, so it always agrees with it), the camera, the solving.
- Tested offline (24 checks of `sim_sky.py` with a fake robot: steps-to-angle, el_dir, offsets going
  to zero after robot_driver's blind-slew step count, the sky's drift, the projection scale, picker
  offsets equal to tracking offsets, robot silent, time up; 9 more GUI checks), and in the shadow
  stack on Navis (real state machine and plate solver, robot_driver on fake Teensys, test ports):
  a 1.8 degree blind slew in azimuth ended at the target (offsets 0 at the end of the slew), the
  closed loop then turned the right way on both axes, and switching the simulated sky off while
  tracking stopped the robot and sent the plate solver back to the camera.
- **What the dry run showed:** with the default tracking gains (yaw -0.02, el 0.02, no integral
  terms) the closed loop does not keep up with the sky. Its correcting rate is gain x offset, so it
  settles where that equals the target's motion: in the shadow run (target at altitude 73 degrees,
  azimuth 220) the azimuth offset grew to about 1200" and the target was about 470" from the
  pointing on the sky after 100 s. Integral terms (as used in June 2025) or a larger gain are
  needed before the closed loop can hold a star; this can now be tried indoors. In the same run
  the elevation stopped moving for offsets below about 150" (fake Teensy following the firmware's
  speed formula; consistent with the firmware's coarse minimum speed noted in section 8).

## 7j. Tracking without the lag; elevation direction in the config; Stop Align keeps tracking (16 December)

Follow-up of the night of 9 December (`claude/sinistra-issues-2026-12-09.md` items 2, 3 and 10). Not yet run on
the real robots.

**PI tracking loop (`robotThread.cpp`, `track()`).** That night both robots settled 1200-1500" (azimuth) behind the
sky, because with a proportional gain only the robot turns at the sky's rate only if the offset is large enough.
`track_gains` in `port_setup.toml` is now `[-0.05, 0.05, -0.0015, 0.0015]` for all three robots (was
`[-0.02, 0.02, 0, 0]`). The integral terms alone would have made Navis worse in the wind (gaps of up to 110 s
between solves; simulated with that night's solve times: 1290" rms with the old code and integral gain 0.0007,
against 1470" of steady lag without it, but swinging by up to 2400"). So between two offsets:

- the proportional term works on what is left of the offset after its own correction, `offset * exp(-gain * age)`;
- the integral terms grow only for 3 s after each new offset, then hold: the robot coasts at the learned rate;
- after 120 s without any offset the robot stops turning (before, it went on turning for ever);
- offsets above 600" count as 600" in the integral terms, and the rates they can reach are limited (yaw 120"/s,
  elevation 30"/s), so that the first approach or one wrong solve does not teach a rate far from the sky's;
- offsets of exactly 0,0 (sent when the simulated sky is switched off) clear the integral terms: the robot stops.

The elevation needs its integral term too: the firmware moves in speed steps of about 3.1"/s (elevation) and
10.5"/s (yaw), so with a gain of 0.02 an altitude offset below about 155" did nothing.

`RC.status` has three new entries: `offset_age_s` (seconds since the last offsets, -1 = none yet), `int_rates`
(the learned rates, "/s) and `el_dir_from`. The state machine sends the new gains only to a robot_driver that
reports `offset_age_s`; an older one gets at most 0.02 and no integral terms. For tracking started by hand:
`RC.set_gains -0.05,0.05,-0.0015,0.0015`.

**Elevation direction.** New optional key `el_dir` (1 or -1) in the robot controller's config file. It is -1 for
Navis and Sinistra, as used on the sky on 9 December, so `RC.set_el_dir` is no longer needed after every restart
and the state machine sends the elevation gains. It holds for a telescope leaning to the same side of vertical as
that night; leaning to the other side it must be +1 (`RC.set_el_dir 1` overrides the file until the restart).
Dextra has no such line: not measured.

**Stop Align (`fsm.py`)** asks the robot controller whether it is in ROBOT_TRACK, instead of relying on the state
machine having started the tracking. While the deputy tracks, only the sideways and vertical alignment velocities
are set to zero. On 9 December Stop Align ended Sinistra's tracking, which had been started by hand.
Battery and motor-current stops still send `RC.stop`.

**What stops a robot now:** Stop on its Robot Control tab (zero velocities, ends tracking), and Stop Align as well
if the pupil alignment is on, because the alignment goes on sending velocities. Neither Stop Align nor stopping the
plate solver stops a robot that is tracking: without the plate solver it coasts for up to 120 s. Stop on the Robot
Control tab does not clear the gains (`RC.stop` and the state machine's Stop do).

**Tests.** Shadow stack on Navis (real state machine and plate solver, robot_driver on fake Teensys that follow the
firmware's speed steps, simulated sky, test ports), with the field placed like Achernar at the meridian (altitude 68
degrees, 21.6"/s in azimuth): the old program and gains lag by 1155" in azimuth and 154" in altitude, like the real
robots on 9 December; the new ones are within 6" and 9" rms after about 2.5 minutes. A 60 s gap without
solves in the same geometry: it went on at 20.8"/s (20.9 before the gap) and was within 41" when the solves came back.
The full run (13 checks: gains and direction sent, tracking started by hand, Stop Align, gap, simulated sky off,
coasting ends after 120 s, one wrong solve) passed, and so did the offline tests of the state machine and the GUI.
Not modelled: wind, wobble of the platform, wrong elevation direction, images that do not solve (only in the
offline simulation with that night's solve times: about 10" rms in azimuth with Sinistra's, 80" with Navis's in the
wind, 60" in altitude).

## 7k. Spiral search for the star on the fibre injection camera (16 December)

Both robots have tracked a star, but the star has not been seen on the fibre injection (FI) camera:
its field (about 170" x 145" on the sky) is much smaller than the uncertainty of the star tracker
pixel that sends the light to Navis. The new server `servers/fi_search` moves Sinistra over a square
spiral until the star shows up, then puts it on the pixel of the fibre.

- **Plate solver** (`ref_offset.py`, new; `run_plate_solver.py`; `sim_sky.py`): `PS.set_ref_offset
  dx,dy[,settle_s]` keeps the star (dx, dy) star tracker pixels from the configured reference pixel
  (at most 120 pixels, 0 at every start, never written to the config). It answers how far the robot
  has to turn. Images taken while the robot is being moved are skipped. `PS.status` also has
  `ref_offset`, `ref_pix`, `star_pixel` (where the target was in the last solved image) and its time.
  `PS.sim_sky 1,minutes,1`: a simulated sky that stands still.
- **Robot controller**: `RC.nudge d_az,d_alt,seconds` (arcsec), a small turn on top of the closed loop,
  measured by the step counts. Only in ROBOT_TRACK + ST_SLEW_CLOSE; at most 2000" in azimuth and 600"
  in altitude; given up after twice the time + 1 s; cancelled by RC.stop and by leaving the closed
  loop. The closed loop alone would need about half a minute for each point.
- **Search server** (Navis, port 4140; `fi_search.py`, settings in `fi_search.toml`): `FS.start
  [rings[, x, y]]`, `FS.stop`, `FS.pause`, `FS.resume`, `FS.move x,y`, `FS.reset`, `FS.status`.
  Points are 5 star tracker pixels (71") apart; 4 rings cover +-4.7', 8 rings +-9.5', 13 rings
  +-15.4'. It starts from the pixel of the October 2025 calibration at the tilt of the target (about
  (774, 575) for Achernar on the meridian), not from the (707, 579) of 2023 in the plate solver config.
  - A spot counts as the star only if it moves with the robot (a small square of 2 star tracker
    pixels); one that stays put is ignored from then on.
  - It pauses while Sinistra or Navis does not solve or track, or the pupil is more than 10 mm off
    (Start Align must be on), and ends if Sinistra leaves the closed loop (e.g. RC.stop).
  - The result (new reference pixel) is reported and logged to `servers/fi_search/data/`, not written
    to any config.
- **Detection** (`star_detect.py`): uses the 8-bit pictures of `FI.getlatestimage`, so the FI server is
  unchanged. `FI.enable_centroiding` always reports a position, star or not.
- **GUI**: Start / Pause / Stop Search and the progress on the Fiber Injection tab.
- The spiral searches in angle, not position: the pupil alignment has to put the beam on the lens.
- **Holding** (`hold` in `fi_search.toml`, state HOLDING): after finding the star the server keeps it on the
  target pixel until `FS.stop`. The star tracker loop already removes what it can see, so this only follows
  the relation between the two cameras (Navis turning, bending), about one correction every 4 s, errors below
  3 pixels left alone. A spot gone for 20 s is looked for on a small spiral, at most three times in a row.
  It cannot remove Sinistra's jitter: that is what the piezos are for. It copes
  with the smaller camera window that the T/T servo uses. Unloading the piezos: see 7l.
- Tested, none of it on the real robots:
  - Search logic, simulated with the tracking jitter measured on 9 December, put on the target within 20":
    best part of that night (90 % of the time within 46") 100 of 100, worse part (97") 98 of 100, worst part
    (144") 83 of 100.
  - Holding for 10 minutes, simulated with a drift of 0.5 px/s: 59 of 60 held to the end; slow error 6, 8 and 13
    pixels (median) in the same three conditions. With the jitter the spot is within 33 pixels (about
    what the piezos can reach in every direction from 44 V) 42 %, 12 % and 6 % of the time: the tracking has to get steadier before the piezos can lock.
  - Detection on real FI pictures of 7 December (the LED spot found, 50 pictures without a star: no false alarm) and
    with stars added to them; `set_ref_offset` against solved Sinistra images of 9 December.
  - Shadow stack on Navis (real plate solver, robot_driver and search server; fake Teensys, simulated sky, fake
    FI camera, no wind): 25 of 25 searches found the star, 48 to 200 s each, 2" to 33" from the hidden pixel; 18
    fault checks (LEDs not updating, pupil off, plate solver stopped, camera stopped, Pause, Stop, RC.stop).
  - Holding in the shadow stack: 4 runs of 150 s with the spot drifting at 0.7 px/s (105 pixels in all): spot 16 to
    24 pixels from the target (median); window change, star hidden and back, pupil off, Stop and RC.stop
    all handled. The 18 fault checks pass again with this version.
  - 21 checks of the GUI buttons.
- **Not tested on the real robots or the sky.** Needs the new plate solver and robot_driver on Sinistra,
  the new plate solver on Navis, and the servers restarted.

## 7l. Tip/tilt servo on the piezos (T/T buttons): works again, and together with the search server (16 December)

Jonah's servo (`FiberInjectionServer.cpp`, gain and directions unchanged) had not moved a piezo since May 2025.

- **commander C++ client** (`commander/src/client/socket.cpp`): since `8044700` the server adds the brackets around the
  arguments; the client still sent its own, so every command *with arguments* from one C++ server to another
  failed ("Missing argument"). Fixed in the client. Besides `CA.receiveRelativeTipTiltPos` this concerns:
  - `CA.moveSDC` of the science camera server: its fringe scan moves the delay line again **once that
    server is rebuilt**.
  - `RC.receive_ST_angles` of the star tracker's centroid mode. Its target pixel is still the middle of the old
    camera and x/y are not turned into azimuth/altitude, so it would have driven the robot away from the star.
    Now only sent with `centroid_to_robot = true` in `[FineStarTracker]` (default false, i.e. as before).
- **Chief aux server**: `CA.centreTipTilt which` (1 Dextra, 2 Sinistra, 3 both) puts the piezos at 44 V, the middle;
  `CA.getTipTilt` tells the voltages without talking to the Teensy; `receiveRelativeTipTiltPos` answers with the
  voltages. At least 300 us between two packets to the Teensy (its receive buffer holds one).
- **FI server**:
  - `servers/libs/imageproc/spot.*` decides in every image whether there is a star (height over the noise, size,
    shape, also seen in the image before). Without one the piezos stay put, and after 3 s go to the middle.
  - `FI.enable_tiptiltservo` no longer needs `FI.enable_centroiding`; centres the piezos before and after; changes the
    camera window in one step and afterwards restores the one there was; never saves images while it runs.
    With one deputy the window is 204x204 around its target instead of 144x300.
  - `FI.stop` and `FI.disconnect` switch the servo off (it used to come back with the next Start).
  - `FI.tiptilt_status`: locked or not, rms distance, fraction of images with a star, voltages, at the limit.
  - One log line a second instead of 12 every 10 images. `sleep_time = 20000` in the config, so that Start, Stop
    and a new window take effect at once instead of after up to 1 s each.
- **Search server: coarse and fine lock together.** They have to run at the same time: the piezos take out the fast
  part but reach only about 33 pixels (22" on the sky) in every direction; turning the robot is slow but reaches
  everywhere. While the servo keeps the spot on the target, the camera alone no longer shows how far the telescope is
  off. So the search server subtracts what the piezos do (`[piezo]` in `fi_search.toml`, from the voltages)
  and turns the robot until the piezos are near the middle again. It centres them before a search. Order:
  Start Search, wait for HOLDING, then T/T; leave both on.
- **GUI**: the Fiber Injection tab shows how the servo is doing, and the T/T buttons follow the server.
- Install the FI and chief aux servers together (the reply of `receiveRelativeTipTiltPos` changed), and build commander first.
- Tested, none of it on the real hardware or the sky:
  - `findSpot`: the LED spot in the FI pictures of 7 December found at (633.8, 632.5), less than a pixel from the value by hand; nothing found in 50 real
    pictures without one; 4 of 20000 simulated images without a star (hence the second image), 0 of 1000
    with a hot pixel. 1.2 ms per image on Navis.
  - Real FI and chief aux servers with a fake camera and a fake Teensy: locks to 0.2 pixels from 20 pixels off in each
    direction, a 15 pixel jump is gone after 40 ms; with 5, 20 and 50 ms exposures, saturated stars, both
    deputies; holds still without a star and beside a glow; survives the chief aux server going away.
  - The whole chain (real search server, plate solver, robot_driver, FI and chief aux servers; fake hardware,
    simulated sky) with the two cameras drifting apart at 0.5 px/s: 4 of 4 runs locked all the time (star within 1" of the
    fibre 100 %), one of them with piezos 28 % stronger and one 25 % weaker than in the config. One run without the
    unloading: 41 %, piezos at their end 68 % of the time. Star hidden and back, T/T on and off while holding: handled.
  - The same with Sinistra's jitter of 9 December: star within 1" of the fibre 51 % and 61 % of the time (two stretches of that night); 32 %
    and 34 % with piezos 25 % weaker. Above about 1 Hz the jitter was not recorded, so reality may be worse.
  - 12 checks of the GUI.
- **Not known until there is light on the real camera**: whether the piezos still move the spot as in October 2023
  (direction and strength), and how long the real camera takes to change its window.

## 7m. From a chosen star to its light in the fibre: review of the whole chain (17 December)

All code along the way star -> plate solvers -> tracking -> pupil alignment -> spiral search -> coarse lock -> fine lock ->
fibre was read with one question: can it be walked from end to end? What was missing or broke the chain:

**New: the last step, finding the fibre** (`servers/fi_search/fibre_scan.py`, commands `FS.fibre`, `FS.fibre_stop`). The fine
lock keeps the star on a target pixel of the FI camera that was measured in the lab. The fibre accepts about 2 of these
pixels (1.5"), so a few pixels of error mean no light at all, and nothing in the chain would have shown it. While the fine lock
follows, the target is moved over a small grid (6 px radius, 1.5 px steps, about 1.5 minutes) and the science camera takes
a picture at each place. The light is recognised by coming and going with the target, wherever on the detector it is. Then
the best place is compared four times with a place next to it. Only then does it say `IN_FIBRE`; otherwise the target
goes back. The science camera gets its settings back. Result in `FS.status` (new target, and where the spectra are) and in
`servers/fi_search/data/*_fibre_*.json`. Nothing is written to a config.
- `FI.set_target index, x, y` (new): target pixel by number, also while the servo runs. Until the server is restarted.

**New: one command for the whole chain** (`tools/night/star_to_fibre.py`, output in Chinese): `run --target Achernar --go` walks
through nine steps (robots, target, stars, track, align, camera, search, lock, fibre), checks each before and after, skips what
is already done, and says why it stops. Without `--go` it only shows what it would do. `--from`/`--to` for a part; `status`,
`watch` (read-only) and `stop`. It refuses to turn a robot more than 45 degrees unless told so, and stops a robot whose
altitude offset grows (elevation direction the wrong way round).

**Search server**: takes the target pixel from the FI server instead of its own copy; starts where the star was last found
(less than 12 h ago) instead of at the calibration of 2025 (`FS.forget` to undo); gives a restarted plate solver its
offset again and waits for its first solved image before the next move; while the star is held and seen, gaps in Navis's
solves or in the LED positions no longer pause it.

**State machine**: one status request without an answer within 1 s put a tracking robot through a full reset (RC.stop, gains
zero), which also ended search and lock. Now the robot goes on tracking, the server is asked again for 30 s, and a plate
solver that stopped is started again without touching the robot. A robot that somebody else stopped is shown as STOP instead
of SLEW_CLOSE. A stop that the robot
controller does not confirm at once is repeated until it does. `goto_range` is refused while the deputy tracks.

**Plate solver**: goes on for 20 s without an answer from camera or robot, and with the last target if the target server does
not answer or has forgotten it (0, 0), instead of reporting DISCONNECTED at once.

**Robot controller** (C++): on 9 December at 21:10 Sinistra's loop was restarted by the watchdog, did not
recognise its motor board (asked for its ID once, got an old reply), went on without any board and levelled and turned on
nonsense readings. Now the old replies are thrown away and the ID is asked for up to ten times; without the
board the loop waits and looks again instead of running; if the board is silent for 0.5 s it is looked for again (a blind
slew is given up, closed-loop tracking goes on); accelerometer readings that cannot be true, random ones included, for 0.3 s stop tracking. The closed
loop is limited to 600"/s and 300"/s, so one wrong solve cannot throw the robot. `RC.status` has `link` and `fault`.

**Small things**: SIMBAD falls back to the mirrors in the GUI and in `pyxis_night.py`; the FI targets drawn in the GUI are
those of 8 December.

Tested, **none of it on the real robots or the sky**:
- The robot controller's own C++ code against simulated boards in virtual time on a Windows PC: the board found in 20 of
  20 restarts in the middle of a conversation (the old code missed it in 10); board lost and back under another name; readings
  zero or nonsense; no board at all; a solve 30 degrees off.
- `fibre_scan.py` in simulation, 30 runs each: with spectra of 300 counts per pixel (noise of one image: 139) the fibre was found
  30 times (median error 0.13 px, largest 1.0 px), at 150 counts 21 times, at 80 counts 4 times; never a false "found" without light.
- The whole chain with the real state machine, plate solvers (simulated sky), search server and `star_to_fibre.py`, and
  simulated robots, cameras and piezos: from everything off to light in the fibre
  in about 4 minutes; the same command again finds everything done. Over 3 minutes 62 to 89 % of the light went in (averages over 10 s).
  It came back by itself after: a server silent for 3 s (robot controller, target, star tracker, coarse metrology), the
  target lost, either plate solver restarted, the pupil pushed off by 25 mm, LEDs off for 10 s. Further: telescope leaning to the other
  side (stops after a few seconds, 0.7 degrees the wrong way, and says what to change), somebody else's `RC.stop`, a stop without an
  answer, star outside 4 rings (found with 8), no light from the fibre (says so, puts target and camera back).
  In this simulation the star tracker does not see the jitter (10" rms, slower than 0.3 Hz) and pupil errors cost no light.
- The Linux builds on Navis, in a test folder, on test ports, with fake boards and cameras:
  - `robot_driver`: the cases above, and the loop hanging again and again with replies on their way: in 33 restarts by the watchdog the
    old program lost the board 17 times and then showed a roll of exactly 90 degrees, as on 9 December; the new one 0 times.
  - `FI.set_target`: the star follows the target to 0.05 pixels while the servo runs; bad values are refused.
  - The tracking test of 7j with the new robot controller, state machine and plate solver: 13 of 13.
  - Tracking, search, coarse and fine lock and `FS.fibre` with the compiled servers: two runs, the
    fibre found every time, to 0.05 to 0.5 pixels; 87 % and 86 % of the light went in with 3" of jitter, 72 % and 60 % with Sinistra's
    jitter of 9 December (calm part), 36 % and 25 % (windy part).

## 7n. The star itself calibrates the star tracker pixel (17 December)

While the search server holds the star on the fibre's pixel of the FI camera, the place of the star on the deputy's star
tracker is the calibration that so far needed a laser in the lab (and is from October 2025). New `servers/fi_search/calibration.py`:
- It is measured by itself: the median over up to two minutes, once the star has been held steadily for 30 s; again
  after `FS.fibre` has seen the light behind the fibre (`in_fibre`). Noted down in `servers/fi_search/calibration.json` (not in git).
- It is only a proposal. `FS.calibration_save` makes it the default from which later searches start, instead of `[centre] pixel`
  in `fi_search.toml`; `FS.calibration_discard`, `FS.calibration_undo`; `FS.calibration` shows it, also in `FS.status`. The same on the
  control PC: `star_to_fibre.py calibration [--save | --discard | --undo]`; `run` reports the new pixel at its end.
- Other altitudes: carried over with `[centre] slope`, as before. Not used when the telescope leans to the other side (`el_dir`).
- Made with the simulated sky: marked, cannot be saved. The simulated sky no longer leaves a "where the star was last found" either.
- The plate solver's own reference pixel (`Sinistra_astrometry.toml`) stays as it is: tracking starts there, the search
  moves the star to the calibrated pixel with its first step.

Tested offline only, **not on the real robots or the sky**: `test_calibration.py` (23 checks), and the whole simulated chain with the
star 36 star tracker pixels (8.5') from where the calibration of 2025 expects it. The spiral needed 90 points to find it; the new pixel was
0.4 px (5") from the true one; after saving it and restarting the servers the next search found the star at its first point.

`tools/night/pyxis_night.py` (and with it `star_to_fibre.py`) now keeps one connection per server. With a new one for every request it
once hung for good in a test, inside libzmq on Windows; the robots and their servers were not affected.

## 7o. Robot View: a 3-D status view of the robots, with a dry run on any PC (18 December)

New folder `tools/view3d` (see its README): a window that shows where the robots are and what they point at, the stages from a chosen
star to its light in the fibre, the spiral search and the fibre camera as small plots, and the cameras. English or 中文 (button at the top right).

- It only reads: `links.py` has a list of the commands it may send, everything else is refused. "Track this star" starts
  `star_to_fibre.py`, and is switched off (`allow_tracking = false` in `view3d_config.toml`).
- `python dry_run.py`: the same window on a simulated Pyxis (`sim/`: the real state machine, plate solvers and search server,
  simulated robots and cameras, 127.0.0.1 only).
- It works without Dextra (`[robots]` in `view3d_config.toml`: `active`, `repair`, `absent`).
- `star_to_fibre.py run --name`: keeps the star's name when the target is given as RA,DEC.

Tested offline only (simulated robots; a replay of the logs of 9 December), **not on the real robots**.

## 7p. From the chosen star to the fibre by itself; the deputy put in place by hand (18 December)

Review of all the code for one goal (Shan): a star picked in the Robot View, and from there to its light in the fibre by
itself. The one step done by hand is putting the deputy near the place where Navis's coarse metrology camera sees its LEDs,
and moving it must not end the run. What stood in the way, and what changed:

**`tools/night/star_to_fibre.py`**
- The LED step gave 12 s for both LEDs to be in view, then failed. Now `run` waits, both robots tracking, until the camera has
  seen both LEDs at a possible distance (0.4 to 4 m) standing still (3 px) for 3 s; then the pupil alignment starts. At most 30
  minutes (`--place-wait`). An alignment left on while the LEDs are not seen is stopped first (the deputy goes on tracking), so
  that it does not push the deputy while people carry it.
- Moving the deputy does not end the run:
  - with the GUI's X, Y, Z buttons it goes on tracking (GUI below);
  - lifted or tipped, its robot controller stops tracking by itself (accelerometer readings that cannot be true, 7m). Once its
    LEDs have stood still for 10 s, the run solves a star image (refusing more than `--max-turn`), levels it, turns it to the
    star again and goes on. Lifted earlier, while it still turns to the star (the LEDs cannot tell then), the same once its
    roll and pitch have stood still (within 1°) for 10 s; at most 10 times (5 until 21 December);
  - stopped by somebody (Stop, `stop_STprocess`, `RC.stop`: no fault), it is left standing and the run ends, saying so: whoever
    stopped it wanted it to stop. Another fault ends the run too.
- Lost LEDs counted as "aligned": without both LEDs the server answers angles 0, 0 and -1, -1 mm, which is within 5 mm. Now ignored.
- Spiral search: just after `FS.start` the new search still says IDLE (the piezos are being centred), and FOUND lasts only until
  the hold begins; either could end the step as failed. A state now ends it only when the search no longer runs. The search
  server silent for 60 s fails the step.
- `--progress FILE`: the step and what the run waits for, as JSON, for the Robot View.

**Robot View (`tools/view3d`)**
- "Track this star into the fibre" runs the whole chain (`star_to_fibre.py run --go`, no `--to track` any more). The card shows
  ten steps (... Tracking, Deputy in place, Alignment, Search, Fine lock, Fibre) at its top; the bar at the bottom asks, in
  English or 中文, to move the deputy into its box (the dashed square), says when both LEDs are seen, and when a robot that was
  lifted is turned to the star again (hands off). Why a run stopped shows on the card, and Track can be pressed again: the
  run goes on from where it stopped.
- The check "the deputy would be N° off the camera axis after Navis turns" no longer refuses Track: the run waits for it.
- `dry_run.py`: Sinistra starts out of the camera's view; Enter in its console stands for people lifting it, carrying it into
  its box and setting it down a little turned (`--placed`: it starts in view).
- Still switched off for the real robots: `allow_tracking = false` in `view3d_config.toml`.

**GUI (`gui/classes/RobotControlWidget.py`)**: the X, Y and Z jog buttons and keys sent `RC.translate`, which ends tracking.
While the robot tracks a star (ROBOT_TRACK, ST_SLEW_CLOSE) they send `RC.track` with the velocity instead: it moves and goes on
tracking (robotThread.cpp `track()` adds the translation to the closed loop); letting go sends zero velocity. While it tracks,
roll, pitch, yaw and goniometer are refused with a message, and every jog while it levels or slews to the star (`RC.track`
would cut a blind slew short). A robot that does not track: as before.

**Simulation (`tools/view3d/sim/world.py`)**: a robot can be lifted (`RC.lift`: the controller's own stop, with its fault
text); the coarse metrology camera finds the LEDs only while the deputy is in its view, otherwise it answers as the real
server does; about 1.7 px per mm.

Tested offline only (the real state machine, plate solvers and search server; simulated robots, cameras and sky), **not on
the real robots**:
- `sim/test_chain.py manual` (new): the run waits at the LED step with both robots tracking; Sinistra moved 18 cm with the Y
  button and tracked all the time; lifted (it stopped itself), set down 6° turned: tracked again by itself; then alignment,
  search, lock and fibre (81 % of the light, 0.4 px from the fibre). Then Sinistra stopped by somebody while the run waits:
  the run ends and says why, Sinistra stands, Navis tracks on.
- `sim/test_chain.py early` (new): Sinistra lifted while it turns to the star: the run waits, turns it to the star again 10 s
  after it was set down, and goes on through the pupil alignment.
- `sim/test_jog.py` (new, 14 checks): the GUI's jog buttons against the simulated robot controller.
- `tests/test_command.py`: from the card to the light in the fibre in about 5 minutes; the bar and the card ask for
  Sinistra, both robots track while it waits; then Stop and the emergency stop as before.
- `tests/test_lang.py` parts 1 and 2: the same chain in Chinese (Enter in `dry_run.py`'s console carries Sinistra in);
  every text on the page is known to `i18n.js`.
- Also passed: `tests/test_stop_switch.py`, `test_card_clicks.py`, `test_page.py`, `test_checks.py`, `test_i18n_table.py`,
  `test_model.py`, `test_model_edges.py`, `test_geometry.py`, `test_links.py`; `sim/test_chain.py chain operator elevation
  far calibration faults`. The first check of `calibration` (the new pixel reported within 90 s of the hold) failed once
  while two other simulations ran on the same 4 cores, and passed run alone: the median is over up to 120 s.
- All of it on Linux (in the cloud). Not run, Windows only: `tests/test_command_edges.py` parts D to G,
  `tests/test_launcher.py`, and the last part of `tests/test_lang.py` (it needs the replay of 9 December).

## 7q. A deputy that somebody has stopped is not pushed by its pupil alignment any more (18 December)

Found while comparing with the `aggressive-optimisation` branch, then checked on its own: after the Stop on Sinistra's
Robot Control tab, its pupil alignment (Start Align; `star_to_fibre.py` leaves it on) set it moving again within 0.2 s and
went on. Each alignment step sends `RC.receive_AlignmentError`. In ROBOT_TRACK the robot controller only sets the sideways
and vertical velocities, but in any other state it calls `translate_robot` (`robotControllerServerFuncs.cpp`): a robot that
has been stopped is translated again, some 6 times a second. Nothing in the state machine looked whether the deputy still
tracked. Seen in the simulation on master ec2d7ad (the real `fsm.py`, `star_to_fibre.py` and `fi_search.py`):
- Stop 3 s after the alignment started (pupil 45 mm off): Sinistra moved another 41 mm within a minute, still moving. The
  run went on (the alignment "converged" by translating the stopped robot) and failed at the search.
- Stop when the spiral search started, or after the run (light in the fibre), or the state machine's own Stop
  (`stop_STprocess Sinistra`): 2 to 4 mm a minute, still moving after a minute; the alignment stayed on.
- Jogged with the Y button after a Stop: the alignment overrode the jog (0.6 mm instead of 18 mm), then moved it 4 mm.
- Lifted (its robot controller stops tracking by itself): the alignment drove its wheels in the air.
A move to a set distance (Go to distance, 7g) does the same: it sends a velocity every second.

**State machine (`gui/fsm.py`, `_cm_deputy_stopped`)**: once the deputy has tracked during its alignment, the alignment
does not move it while it does not track (RC.status `loop_status`, read every 0.5 s); a translation already sent is set to
zero. While its star tracker process is still on (the first 3 s after a Stop, or a reset that turns it back to the star),
the alignment waits and goes on once it tracks again. Once that process is STOP (stopped, or found not tracking for 3 s,
7m), the alignment is stopped as with Stop Align, and the event log says why; Start Align to go on. An alignment started on
a deputy that does not track (indoors, no star) works as before.

**GUI (`gui/classes/RobotControlWidget.py`)**: the Stop button of Sinistra or Dextra, after the Stop has gone to the robot,
sends `stop_CMalign` and `stop_range` to the state machine (3 s timeout; if it does not answer, the tab says so, and that
the alignment may still be on). Not for Navis, and not when a jog button is let go.

**`tools/night/star_to_fibre.py`**: while the run waits for the alignment, a robot that stops tracking (stopped, lifted, a
fault; after 3 s) ends the run, and the deputy's alignment is stopped; so does any run that ends while the deputy does not
track. With the state machine above this changes nothing; with an older one the deputy is pushed for some 3 s instead of
until somebody presses Stop Align. The step "robots" now also clears the fault a lift leaves (RC.start, then RC.stop, as
the GUI's Start button; nothing moves), so that the same command can be given again after a lift.

What changes for the operator: the state machine's Stop for a deputy (`stop_STprocess`) now also ends its alignment. After
a Stop, the same `run --go` brings the deputy back: it tracks again, its LEDs are seen standing still for 3 s, then the
alignment starts again.

Tested offline only (simulated robots; not on the real robots):
- `sim/test_chain.py stopped` (new, 13 checks). After the run, the Stop as a panel or an older GUI sends it (robot commands
  only): the state machine stopped the alignment after 3.7 s, Sinistra moved 0.00 mm in 30 s. `run --go` brought it back to
  the fibre. Lifted: alignment stopped after 3.8 s, no step that would move it in the air. Set down, run again (the fault
  cleared), Stop while it aligns: the run ended after 4.2 s and said why, Sinistra moved 0.02 mm. On master ec2d7ad the
  same test fails: 165 alignment steps in 30 s after the Stop, 80 while lifted, the alignment never stopped.
- `sim/test_jog.py`: 9 new checks (23 in all). Stop on Sinistra: the robot first, then `stop_CMalign` and `stop_range`;
  nothing for Navis or a jog button let go; state machine silent: the robot is stopped all the same, the tab waits 3 s and
  says so; the next Stop reaches it again.
- The real `RobotControlWidget` (Qt offscreen) on the simulated robots, Stop 3 s after the alignment started: one alignment
  step got through (0.16 s, 0.5 mm), the alignment was stopped after 0.3 s, the run ended and said why. Stop after the
  run, then the Y button held for 6 s: Sinistra moved the 17.9 mm asked, and not at all once it was let go. Only the new
  `star_to_fibre.py` with the old state machine: the run stopped the alignment after 3.5 s; Sinistra had moved 11 mm.
- Also passed: `sim/test_chain.py chain faults elevation operator far manual early calibration` (69 checks), and the
  Robot View's `tests/test_command.py` and `tests/test_stop_switch.py` (headless Chrome). All of it on Linux (in the cloud).

To use it: `git pull` on Navis and restart `fsm.py` (the main part); start the GUI on the control PC again.
`star_to_fibre.py` is read afresh at each run.

## 7r. Robot View: Stop for all robots or one at any time, and the X, Y, Z jog of Sinistra (20 December)

The window's only Stop showed while a run started from it went on. After a run (light in the fibre, or failed) both
robots go on tracking, and a switch to a star more than 3° away asks for a Stop first: neither had a button, so it took
`star_to_fibre.py stop` in a terminal or the GUI. Sinistra could be moved into its box only by hand or with the GUI's
X, Y and Z buttons.

**Robots panel (`tools/view3d/web/js/motion.js`, new)**, on the left above the camera strip, whenever the command program
runs (never in a replay): *Stop all robots* (the card's Stop, also with no run), a *Stop* on each robot's row, and the
jog of Sinistra. The card shows its Stop while any robot tracks. The jog moves only while a button is held with the
mouse: X (forward), Y (left), Z (up) at 1, 3 or 5 mm/s (Z at most 3); arrows X+ and Y+ on Sinistra in the 3-D view
while the mouse is over the buttons (not when its heading is not known). The page lets go on the mouse button going
up anywhere, the window losing the focus or being hidden or closed, old frames, an emergency stop, or the buttons
greying out; it greys them out, with the reason under them, for the same reasons the command program refuses.

**`tools/night/star_to_fibre.py stop --robot NAME`**: Sinistra: its tracking, pupil alignment, move to a distance and
LEDs; Navis goes on tracking. Navis: its tracking; Sinistra goes on tracking, its alignment and LEDs as they were. The
search and the fine lock stop in both cases. Another deputy than this run's: refused, nothing sent.

**Command program (`tools/view3d/view_command.py`)**: `/stop` takes a robot; `/jog` and `/jog_stop` (new). The jog
commands go straight to Sinistra's robot control through an allow-list (`links.JOG_COMMANDS`: `RC.status`,
`RC.get_movement`, `RC.stop`, `RC.track`/`RC.translate 1,x,y,z,0,0,0,0` with one axis at most 5 mm/s, the
`RC.translate 0,...` that ends the GUI's jog). Tracking in the closed loop: `RC.track` (it goes on tracking, as the
GUI's buttons since 7p); standing in ROBOT_TRANSLATE: `RC.translate`; anything else is refused (levelling or turning,
ROBOT_TRACK outside the closed loop, control loop idle, alignment or a move to a distance at work, Z at the top 40 mm
going up, the panel not running, an emergency stop, Track or Stop on its way). Let go: zero velocity, then the state
read again; a robot that somebody stopped meanwhile is not set tracking again. It lets go by itself with no keep-alive
from the page for 1 s, after 20 s held, when Sinistra's state changes (a Stop from anywhere, lifted), on the emergency
stop, Track, Stop, and when it closes (SIGINT/SIGTERM, atexit; `start_view.py` and `dry_run.py` ask `/jog_stop` before
they end it, as Windows' terminate() kills it outright). Every command sent is in its log.

**Switched off on the real robots**: `allow_jog = false` in `view3d_config.toml` (new `[jog]` section for robots, speeds,
Z limits, time-outs); the dry run and the tests (`--fake`) always have it. Stop is not switched off.

**Simulation**: `sim/world.py` answers `RC.get_movement` as the robot controller does (from the step counts);
`dry_run.py --near` starts Sinistra 60 mm beyond the edge of the camera's view, to be jogged in.

What changes for the operator: Stop is always in the window, for both robots or one. The jog does not work on the
real robots until `allow_jog = true` is set; first use: 1 mm/s on each axis while not tracking, check that it moves as
the arrows show and stands when let go; then while tracking; the emergency stop at hand.

Known limits: the robot controller has no time-out for a velocity: a command program killed outright, a PC that loses
power, or the network lost while a button is held leave Sinistra moving at the last speed (as with the GUI); the
emergency stop then. Z has an upper limit only, from the step counts (as the GUI). A Stop of one robot starts a python
process (1 to 2 s), as the old Stop; the jog's zero does not.

Tested offline only (simulated robots; not on the real robots), all of it on Linux (in the cloud):
- `sim/test_chain.py single` (new, 19 checks): stop --robot Sinistra / Navis stop that robot only and leave the other
  tracking; the run brings it back; a robot of another run refused with nothing sent. On master 3ef160c: 11 fail.
- `tests/test_jog_command.py` (new, 68 checks): refusals before any robot command, allow_jog = false, RC.translate and
  RC.track there and back, the keep-alive, 20 s held, Z top, emergency stop, somebody else's RC.stop, a lift, Stop during
  a jog, the whole chain with Sinistra jogged into the camera's view (the run went on by itself to the end of the
  alignment, both tracking throughout), SIGTERM during a jog.
- `tests/test_motion_panel.py` (new, headless Chrome, real mouse events, 61 checks): layout at 1366 x 768 and
  1920 x 1080 in both languages, Stop all / Stop Sinistra / Stop Navis, 40 of 40 presses, Y+ held 1.5 s and standing
  within 0.1 s of the release, also when the mouse leaves the button, the window loses the focus, the page is hidden,
  the buttons grey out; speeds; arrows against `geometry.body_to_world` (0.0° off); Chinese; a replay; #offline.
- `tests/test_links.py` (45 jog commands allowed or refused), `tests/test_i18n_table.py` (206 texts, 39 new).
- Also passed, as many checks as on master 3ef160c: `sim/test_jog.py`, `sim/test_chain.py stopped operator manual` and
  `chain faults elevation far calibration early`, `tests/test_command.py`, `tests/test_stop_switch.py`,
  `tests/test_card_clicks.py`, `tests/test_page.py`, and `tests/test_lang.py` parts 1 and 2 (the dry run in Chinese,
  the new panel included). `dry_run.py --near` by hand (headless): Sinistra jogged into view with Y -, the run went on
  by itself to the fibre, then Stop Sinistra, then Ctrl+C while a jog was held: the zero went out before the end.

To use it: `git pull` on the control PC, close the Robot View and open it again. Nothing on the robots.

## 7s. Robot View: the two safety switches are in the window (21 December)

Shan did not want to edit `view3d_config.toml` to switch on "Track this star" or the jog. They are now two buttons in
the Robots panel: "Track: OFF/ON" beside the panel's title and "Jog: OFF/ON" beside "Move Sinistra" (中文: 跟踪：关/开,
点动：关/开). Nothing else about what the robots may do has changed.

- Off every time the view is opened: `view_command.py` holds them in memory only and starts them from `allow_tracking`
  and `allow_jog` of the config, which stay `false` (`--fake`, the dry run and the tests: on, as before).
- Switching one on opens a dialog that says what it lets the robots do and asks to check that nobody and nothing is in
  the way and that the emergency stop is at hand. Cancel has the focus (Enter and Esc cancel, so does a click beside
  it); "Switch on" can be pressed only after 0.6 s. Off is one click, no question.
- `POST /switch {"name": "tracking"|"jog", "on", "confirmed"}`: on is refused without `"confirmed": true`; every switch
  is in `logs/view_command_<date>.log`. Jog off lets go of a jog going on (zero velocity, as a release), also one that
  was just beginning. Tracking off refuses every new Track and one being prepared is not started; a run already going
  on goes on (Stop ends it). Stop needs no switch.
- The command program sends the switches to the state program every second (`POST /api/switches`, with the token; it
  takes them only from a command program of its own mode, live or test, and forgets them 5 s after the last), so the
  card's check says "Tracking from this window is off: switch it on in the Robots panel" and hides Track.

Tested offline only (simulated robots, Linux in the cloud): `tests/test_switches.py` (new, 72 checks: the command
program, the jog switched off while held, a live command program starting with both off and its robot control getting
nothing until the jog is switched on, the page in English and Chinese with real mouse and key events, layout at
1366 x 768); TEST_RESULTS.

Also in 7s, from the first use on the laptop (21 December):
- The Robots panel lay 42 px over the view buttons' panel at the top left (window 1366 x 697, maximised), was cut off
  and could not be moved. It now goes just under that panel, down to the camera strip, or past it to the bottom of the
  window when it needs the room (the camera strip then moves to its right); in a window lower still it scrolls, Stop
  all at its top. Its title line drags it anywhere in the window (kept in that browser); a double click puts it back.
  `tests/test_panel_layout.py` (new, 86 checks): 1920 x 1080, 1366 x 768, 1366 x 697, 1366 x 650, 1280 x 600,
  1100 x 520, both languages, the drag with real mouse events.
- Navis's star tracker picture (3072 x 2048) takes some 0.55 s, more than the 0.5 s `slow_s` of all cameras, so
  `view_cams.py` slowed it down to one picture in 30 s. It has `slow_s = 1.5` of its own now (`[cams.Navis_ST]`), and
  no camera is asked again sooner than its last reply took (busy at most half the time). `tests/test_cams_slow.py`
  (new, 10 checks): 0.6 s replies: a picture every 2.0 s, not slowed; 1.2 s: every 2.7 s, not slowed; 2 s: slowed.
- On Windows, Track from a dry run never started: `dry_run.py` waits for Enter on its input, a pipe in the tests, and
  the guard (`track_guard.py`) inherited that pipe and hung as Python started, so `star_to_fibre.py` was never run
  (already so on master 49370b6). Nothing the view starts gets its input any more (`procs.popen`, `view_command.py`'s
  `star_to_fibre.py stop`, `start_view.py`, `dry_run.py`: `stdin=DEVNULL`).

## 7t. star_to_fibre.py: interrupted after the deputy is in place, the run tries again by itself (21 December)

Asked by Shan. Until now a robot lifted or bumped while it turned to the star was turned to it again at most 5 times,
and an interruption later on (the pupil alignment, the spiral search, the fine lock, the fibre) ended the run: the same
command, or Track in the Robot View, had to be given again by hand.

**`tools/night/star_to_fibre.py`**:
- `LIFTS_MAX` 5 -> 10: lifted while it turns to the star (also each new turn after a lift while the deputy is put in
  place), at most 10 times.
- From the pupil alignment on, these no longer end the run (new exception `Interrupted`): a robot lifted or tipped
  (accelerometer fault), the alignment not converging in 5 minutes, the search failing (the star lost, the deputy not
  tracking, the plate solver silent too long) or not starting, all rings searched without the star (clouds?), the fine
  lock not locked in 90 s or not switched on, the fibre scan with no light or failing, and any of these four steps not
  right just after it was done. The search, the fine lock and the fibre scan now also watch both robots every second
  (`still_tracking`, as the alignment did): a lift is noticed within 3 s, a Stop too.
- Then (`Night.recover`): a robot that somebody stopped (not tracking, no fault, for 3 s) or one with another fault still
  ends the run at once, as before. Otherwise: the deputy's pupil alignment is stopped (also when Navis was lifted: its
  camera measures the LEDs), the search and the fine lock too when the step was the search or later; a lifted robot is
  waited for until it stands still for 10 s (at most `--place-wait`); 5 s later the steps are done again from `--from`.
  Each step looks first at how things are now, so what is still right is skipped and what the interruption undid is
  done again. Nothing aligns the deputy before both robots track again and its LEDs stand still (`place`).
- At most `--recover` times (default 10; 0: as before) and for at most 60 minutes from the first interruption; then the
  run ends as before, saying so. Steps that need people (the legs at their end, a target too low, more than
  `--max-turn` to turn, the state machine or the search server silent, no LEDs within `--place-wait`) still end it.
- `--progress`: `wait: "recover"` with `recover: {n, max, step, why}`.

**Robot View (`tools/view3d/web/js/pick.js`)**: the bar at the bottom says "被打断了：…。程序自动重来（第 n 次，最多 10 次）。
别碰机器人。" while it does.

Tested offline only (simulated robots), on Linux: `sim/test_chain.py recover` (new, 24 checks, all pass): Sinistra lifted
while the fine lock holds the star (the run stops the alignment within 5 s, no alignment step moves it while it does not
track, it tracks again, and the run goes on to the fibre by itself, 83 % of the light in); the star hidden from the FI camera for 100 s
(a cloud) while the fine lock starts (the run tries again and goes on to the fibre); Navis lifted during the pupil
alignment (Sinistra's alignment stopped, both track again, aligned again, on to the search); with `--recover 1` a second
interruption ends the run; Sinistra stopped by somebody during the search ends the run at once, no try again, it is left
standing.

To use it: `git pull` on the control PC (the Robot View starts `star_to_fibre.py` from there). Nothing on the robots.

## 7u. star_to_fibre.py: level first, then turn; never push a leg further than it can go (21 December)

Asked by Shan after the night outside (21 December). The robot controller levels whenever it tracks, so the state
machine's `start_STprocess` levelled while it turned to the star. On sloping ground the levelling raised Sinistra's tube
by about 2.7 deg during the turn, the altitude error grew, and the check for an elevation direction the wrong way round
stopped it ("镜头倒向另一侧：发 RC.set_el_dir 1") although the direction was right. Where the legs could not level it, the
controller went on driving them. That night it was done by hand: lower the legs by 8 mm, level, and where levelling
could not finish, make the tilt it had the target.

**`tools/night/star_to_fibre.py`**:
- New step `level` after `target`, before `stars` (the star images are taken level). For each robot that does not
  track: the levelling target goes back to the configured one (a target set by an earlier run was for where the robot
  stood then); then `RC.set_st 0` and `RC.track 1,0,0,0,0,0,0,0` (the GUI's Level button: nothing but the levelling)
  until it is within 0.05 deg, or within 0.25 deg with the legs no longer moving, and `RC.stop`. While it levels no leg
  may go higher than it was before the step or more than 30 mm lower (heights as the GUI's "mm from bottom", step counts
  since the robot controller started: while they look like that, also not below 0 or above 40 mm, the GUI's top). When a leg gets within 1 mm of where it was, all three go down together (`RC.track 1,0,0,-1.0,...`, 1 mm/s, at most
  8 mm in all; only then, because a leg that goes down needs room too, and so that the legs do not walk down each time
  it is levelled again). A leg within 0.3 mm of where it may go (and no more lowering), or more than
  5 minutes, makes the tilt it has now the target (`RC.update_offsets 0,0,droll,dpitch`): the legs stay, the robot works
  tilted; a leg 1 mm beyond stops it. Lifted meanwhile: waits until it is set down, as when it turns. The step is done
  when every robot is within 0.25 deg of its target (or tracks already); a robot level already does not move.
- While it turns to the star (`track_once`) the same watch: a leg near where it may go makes the tilt the target again;
  1 mm beyond, `stop_STprocess` and `RC.stop`, and the step fails. Once it tracks (alignment, search, lock, fibre) a
  loose watch only: a leg 5 mm beyond those limits makes the tilt it has the target again, once per further 0.5 mm, and
  nothing is stopped (the pupil alignment and the jog move the legs on purpose; on a slope the levelling makes them
  creep as the sky turns).
- Decided after a review by Fable 5.2 (Shan asked for it where a choice was not clear): readings that do not look like
  "mm from bottom" (bottom unknown): no leg more than 10 mm lower, not 30. No answer from RC.status while the legs go
  down: lowering stopped at once (the review also suggested 0.5 mm/s instead of 1: tried, it could not keep up with a
  rising leg on the simulated slope, so 1 mm/s stays, and a leg 0.3 mm above where it was stops the lowering too), the step fails after 3 in a row; `RC.stop` is sent again until answered (about 30 s).
  A robot_driver older than this change does not report its target, so an earlier run's target is not known here:
  the tilt is then never made the target (it could push the target past the tilt and the legs to their ends): the
  robot is stopped and the step fails, asking for robot_driver to be built. Legs that read 0 (the controller just
  started): no room down, so not levelled; the tilt becomes the target and it says to raise the legs 10-15 mm in the
  GUI first if it should be level. A robot level already but left levelling (ROBOT_TRACK) is stopped.
- The check for a wrong elevation direction now leaves out what the tilt has changed since the turn started:
  `alt > first + 900" + d and alt > 1.3 first + d`, d the largest change of roll and pitch seen.
- A robot lifted and set down again (while it turns, or while the deputy is put in place) is levelled again before it
  turns.
- `--progress`: `wait: "level"` with the robot.
- Kept as they were after that review: done at 0.25 deg with the legs still; lowering only when needed (not 8 mm each
  time); 300 s; the target reset to the configured one first; working tilted without asking anybody.

**`servers/robot_controller` (robotControllerServerFuncs.cpp)**: `RC.status` also gives `roll_target`, `pitch_target`
(what the levelling works towards) and `roll_offset`, `pitch_offset` (what `RC.update_offsets` has added to them).
Without them (robot_driver not built again) star_to_fibre.py takes the targets from the configuration file on the
control PC plus what the same run has changed, and says so; a target changed by an earlier run is then not seen.

**Robot View (`tools/view3d/web/js/pick.js`)**: "Sinistra 在调平（只动腿），然后才转向星。手离开它。" while it does.

**`tools/view3d/sim/world.py`**: the simulated robots stand on ground with a slope, have legs (with ends if a test sets
them) and level in ROBOT_TRACK as robotThread.cpp does; the tilt moves the telescope's altitude if a test says so.

Tested offline only (simulated robots), on Linux: `sim/test_chain.py level` (new). On 8d467eb the first part stops
Sinistra with "发 RC.set_el_dir 1", as on the night; with this change it tracks. The other parts of `level`: the whole
run on a slope of 2.4 and 2.7 deg (Navis with an older robot_driver) levels both before the star images, no leg
higher than it was (+0.13 mm at most); legs too short (4.4 deg): the tilt becomes the target and it tracks; set down
elsewhere: back to the configured target, the legs lowered by one lowering at most; legs at 0: not levelled, said why
(older robot_driver: stopped). All other parts of `test_chain.py`, `test_limits.py` and the Robot View's tests
(page, cards, lookup, switches, layout, jog, motion panel, limits, i18n, links, command) pass on the same code.

To use it: `git pull` on the control PC. On the robots, robot_driver built again (for the levelling targets in
`RC.status`); without that it works with the configuration files.

## 7v. star_to_fibre.py: a short test of the tip/tilt piezos before the fine lock (21 December)

Asked by Shan after the night outside: the fine lock failed because the piezo driver in Navis's black box had no power.
About 50 V moved the spot on the FI camera by less than 2 px; nothing noticed, and the search turned Sinistra every
3-4 s after a spot that the piezos were meant to move. Once powered, both axes moved the spot as expected.

**`tools/night/star_to_fibre.py`**, step `lock`, before `FI.enable_tiptiltservo` (Sinistra only): the search, which
holds the star, is paused (`FS.pause`); `CA.moveTipTiltPiezo 2` (X), then `3` (Y), each pushed by 40 V from where it is
(down if that would pass 99 V) and back; the spot on the FI camera is found in 5 images before, while pushed and back
(`servers/fi_search/star_detect.py`, as the search does; opencv and numpy on the control PC), and the pushed place is
compared with the middle of before and back (the spot wanders by itself). Less than 8 px on either axis (about 24 px
expected from `[piezo] px_per_V`): the run ends, "压电没通电或没反应：X 推 +40 V 光斑动了 2.3 像素 …（正常约 24 像素，至少要 8）。
先查 Navis 黑盒子里压电驱动的电源"; nothing else needs a person there. The piezos go back to where they were and the search
holds again in any case. The star not seen on the FI camera: interrupted (the run tries again). `--no-piezo-test`
leaves it out. ChiefAux not answering: the step fails (the lock could not work either). A search that does not show PAUSED within 6 s:
no test this time (said), the lock goes on: the search would otherwise turn the robot after the pushed spot.

**`tools/view3d/sim/world.py`**: `CA.moveTipTiltPiezo`; `fi.dead` for a piezo driver without power.

## 7w. The spiral search starts where the star was on the sky on 21 December (21 December)

`servers/fi_search/fi_search.toml` `[centre] pixel` from [757.7, 555.9] (October 2025, in the lab) to [729.6, 519.5]:
with the slope kept, this gives (753.6, 547.5) at a tilt of 31.3 deg, where Sinistra's star tracker had the star while
it was on the fibre's target pixel on the night outside (Achernar at 58.7 deg, baseline 1.03 m, +-1 px; the laptop's
`Data\Night_2026-12-21\star_calibration_2026-12-21.json`), 10.9' from where the old line put it. A calibration saved
with `calibration --save` (calibration.json on Navis) still comes first. The simulated world keeps the star where it
was relative to the start. star_to_fibre.py names the default "fi_search.toml 里的标定（2026-12-21 Achernar 实测）".

## 7x. SIMBAD: the South African mirror first, and the one that answered last remembered (21 December)

Asked by Shan (it was the one that worked on 9 December). `gui/classes/simbad_mirror.py`: the order is
simbad.idia.ac.za, simbad.cds.unistra.fr, simbad.harvard.edu; the server that answered last is tried first, now also
after a restart: kept in `~/.pyxis/simbad_server.txt` (`PYXIS_SIMBAD_GOOD_FILE` for another place), shared by the GUI,
star_to_fibre.py, pyxis_night.py and the Robot View's lookup (`tools/view3d/lookup.py`, which keeps its limits of 8 s
a server and 25 s in all). That night none of the three answered (idia no connection, Harvard no data, CDS 404), so
this is tested with a stand-in for astroquery only (`tests/test_lookup.py`).

## 7y. Baseline limits: the deputies stay on their boards (21 December)

Shan: the three robots do not stand on the ground but on three small boards; moved a little too far, a deputy goes over
the edge. Nothing limited how far it was moved. Now each deputy has a distance from Navis it must stay within (min, max:
the coarse metrology distance `d_mm`, camera on Navis to its LEDs, the same number as `goto_range` and the Robot View's
"Baseline (m)").

- `gui/fsm.py` holds them: `baseline_limits` (JSON: the limits, the last distance measured, the last time a limit stopped
  something) and `set_baseline_limits <Dextra|Sinistra> <min_mm> <max_mm>` (500-2500 mm, at least 20 mm apart). Kept in
  `gui/baseline_limits.json` beside the config (not in git); without it `baseline_min_mm` / `baseline_max_mm` in the
  deputy's `CoarseMet` entry of `port_setup.toml`. **Not set, nothing more is limited than before (500-2500 mm, as
  `goto_range`)**: the size of the boards is not known, and a guessed narrow default could stop a night's run (decided
  on 21 December by a review with Fable 5.2, as Shan asked). The Robot View says "not set" and draws no arcs. Set them
  about 3 cm inside the edges: every stop goes some 3-15 mm past a limit.
- `goto_range` refuses a target outside them; a deputy that was put outside may only be brought back (10 mm further out
  and it is stopped).
- The pupil alignment sends no step while the distance it reads is outside, and stops after 3 s outside (the robot goes
  on tracking, as with Stop Align). A reading or two outside (a light taken for an LED, 21 December) only hold those
  steps.
- `star_to_fibre.py`: the deputy put down outside, the run waits at the LED step and says so; pushed outside later (the
  state machine stops its alignment), the run tries again by itself (7t) and waits the same way until it is back.
- Robot View: two lines under "Baseline (m)" (the limits, Set, where the deputy is now, red outside); two red arcs on the
  ground around Navis at the two distances. The X/Y/Z jog stops where the deputy leaves them; outside them it may go
  at most 3 mm further out than the least it has been outside since (the way that took it out is refused). The Robot
  View asks the state machine for the limits once in 12 s (four commands in turn, was three in 9 s). The command program sets them (`POST /limits`, `links.LIMIT_COMMANDS`).
- Not limited: the old GUI's own buttons on a Robot Control tab (the person pressing them sees the robot), and anything
  while the coarse metrology camera does not see the deputy's LEDs (then the distance is not known). **Sideways (across
  the baseline) is not limited**, and it is the way the automatic run moves a deputy: the pupil alignment only moves it
  sideways and up/down (`RC.receive_AlignmentError`), hardly changing the distance; the stray light of 21 December pushed
  Sinistra sideways. A sideways limit (e.g. from the wheel step counts, `RC.get_movement`) waits for the board width.
- Tests: `tools/view3d/sim/test_limits.py` (state machine, whole run), `tools/view3d/tests/test_limits_view.py` (command
  program, jog, page). The simulated coarse metrology now gives a distance that follows Sinistra's x travel, and two LEDs
  90 mm apart (the Robot View had never seen fresh LEDs in the simulation).

## 8. Still open / not verified

- The closed loop ran on Navis and Sinistra on 9 December with proportional gains only. The PI loop of 7j has
  not run on a real robot yet.
- Tracking gains: the yaw gains must be negative (yaw convention measured on 8 December; team notes
  from May-June 2025 also used -0.02 to -0.05). The elevation sign depends on the side of vertical and
  is now measured each night with `pyxis_night.py probe` (see 7e).
- The Teensy firmware has no "stop if no command arrives" timeout, and the goniometer limit switches
  are only reported, not acted on (see 7c). The pin-17 switch is not verified.
- The deputies need `git pull`, a rebuild, and restarted servers before they get any of this.
- CENTROIDING (fine-star-tracker centroid tracking) is still not reachable from the FSM.
- Putting the deputy in place by hand (7p) has not been tried with the real robots. Whether a deputy that is lifted level
  stops tracking by itself is not known: if it does not, it tracks on in the air and, set down, the closed loop brings it
  back to the star. The GUI on the control PC must be started again to have the new jog buttons.
- 7q (nothing pushes a stopped deputy) needs `fsm.py` on Navis pulled and restarted. Until then the new GUI's Stop stops
  the alignment through the old state machine's `stop_CMalign`, but a panel's stop, `RC.stop`, `stop_STprocess` or a lift
  leave it pushing the deputy (a run of the new `star_to_fibre.py` stops it after some 3 s).
- 7r: the Robot View's jog has not moved a real robot yet; it is off until it is switched on in the window (7s) for a
  first try at 1 mm/s. The Stop of one robot has not been used on the real robots either.
- 7v: the baseline limits do nothing until they are set in the Robot View (the boards not measured yet); sideways is
  not limited.
  `fsm.py` on Navis must be pulled and restarted to have them.

## Checklist for the next motion / on-sky test

0. `python tools/night/pyxis_night.py check` and fix what it lists. With the star tracker saving
   images: `pyxis_night.py probe <robot> --go` (elevation direction), then
   `pyxis_night.py where <robot> --set N` to choose a target.
1. Set the target on the Navis Target tab first (or with `where --set`, see 0).
2. Before START, check that `RC.status` answers and that the robot is idle.
3. Watch the first blind slew in each axis and be ready to stop it (GUI STOP, or `stop_STprocess`).
   Note whether it turns towards the star.
4. Try the closed loop with small gains first and note the sign that works. Please add it here.
5. For coarse-metrology alignment (Start Align), keep someone at the deputy, ready to press Stop Align (since 7q the
   Stop on the deputy's Robot Control tab stops its alignment too).
