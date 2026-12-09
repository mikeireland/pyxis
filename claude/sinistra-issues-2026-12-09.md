# Sinistra manual star-tracking test, 9 Dec 2026: errors and bugs

For Shan. Found while running Sinistra's star tracking by hand (no FSM driving Sinistra), about 20:55–21:17, on master `29c70ef`. Times are AEDT. The evidence is from `RC.status` on Sinistra (192.168.1.5:4300), `PS.status` (4307), `Sinistra_PS_log.txt` and `/dev/ttyACM*`.

The order is roughly most important first.

## 1. After the Teensy reset itself, the robot controller tracked on garbage readings

- At about 21:10, during a slew, the Teensy reset itself (`/dev/ttyACM0` was re-created at 21:10). The robot loop restarted inside the same `robot_driver` process (pid 12375, started 20:34): `loop_counter` went from 1.7 million back to about 75 000.
- After the reconnect, `RC.status` showed nonsense while still in ROBOT_TRACK / SLEW_CLOSE:
  - `delta_motors[1]` = 2130837504 (was 183932; the other step counts looked normal)
  - roll = 324000″ (exactly 90°), pitch = 0.0
  - `gonio_limits` = −1
- The levelling actuator step counts kept changing (by 130 to 480 steps between 21:09 and 21:11), so levelling was probably correcting a fake 90° roll.
- Mike had to reset or power-cycle the Teensy and reconnect. At 21:15 the readings were sane again.
- Likely causes:
  - The reconnect doesn't flush the port, so stale or partial replies are parsed as the ID reply and the data that follows. Phase 4 (branch `rc-refactor-phase4`) adds `tcflush` on open, a non-blocking port and write-error detection.
  - Nothing checks the readings, such as a step count jumping by about 2×10⁹ or roll at exactly 90°. A check should stop the robot, not track on them.
- Why did the Teensy reset at all? It happened mid-slew, so it's worth checking the motor-rail current and power at that time.

## 2. Sinistra's elevation direction is −1, but nothing makes that stick

- With `el_dir` +1 (the default, `el_dir_set: false`), the blind slew moved elevation the wrong way. The plate solver's altitude offset went from −1.9° (21:07:15) to −3.7° (21:07:33).
- After `RC.set_el_dir -1`, the blind slew corrected it: the altitude offset went from −3.5° to about −0.05°, and the elevation step count went from −74650 to +63379.
- `el_dir` is only set by command, so it goes back to +1 whenever `robot_driver` restarts. If Sinistra always needs −1, put it in `SinistraRobotControl.toml`, or have the FSM send it at startup.

## 3. Without the FSM, the tracking gains are 0, so SLEW_CLOSE holds still

- The gains start at `[0,0,0,0]`, and `RC.stop` zeroes them. Only the FSM's `_send_track_gains` sends `track_gains` from `port_setup.toml`.
- In a manual run the robot sat in SLEW_CLOSE and didn't follow the star until `RC.set_gains -0.02,0.02,0.0,0.0` was sent by hand at 21:16:34. After that, azimuth converged at about 19″/s.
- Suggestion: the robot controller loads default gains from its own TOML, so SLEW_CLOSE works without the FSM.

## 4. The elevation closed loop doesn't move for small errors

- With an elevation gain of 0.02 and altitude errors of 30″ to 80″, the elevation step count stayed at 63379 for at least 14 s (21:16:36–21:16:50).
- The commanded speed is about 1″/s, which may be below what the goniometer actually steps at. Check the minimum step rate. A larger elevation gain or a minimum speed may be needed.

## 5. The robot controller was left armed after an FSM STOP

- The plate solver said "IDLE Plate Solver due to FSM STOP", but Sinistra's robot controller was still ROBOT_TRACK / ST_READY_TO_SLEW.
- `stop_STprocess` (`fsm.py:977`) only sends `RC.stop` / `RC.set_st 0` if the FSM's robot controller socket is connected at that moment, and never retries.
- An armed robot controller blind-slews as soon as anything sends offsets. When the plate solver was started by hand, Sinistra slewed 18° in azimuth straight away.
- Suggestion: STOP should retry until `RC.status` confirms ST_IDLE, or at least log that it couldn't reach the robot controller.

## 6. One missed reply leaves the plate solver DISCONNECTED for good

- A single `TS.getCoordinates` that didn't get a reply within 1 s (`LazyPirateClient` timeout) put the plate solver in DISCONNECTED: "Could not communicate with target server".
- The main loop only works while RUNNING, so it never tries again; someone has to send `PS.set_ps_st 1`.
- The target server was fine when tested a minute later. It may have been restarting: its screen session started at 20:34.
- Suggestion: retry a few times, or keep trying while DISCONNECTED, before giving up.

## 7. Target server and Target tab

- **The target is lost on restart.** After the target server restarted at 20:34, it answered `{"RA":0,"DEC":0}` with an empty name until the target was set again.
- **The GUI fields are easy to misread.** In the Target tab, the "new target" fields showed Achernar while the server had 0,0. It was easy to take the picked star for the current target. The current-target fields should stand out more, or show a warning when the server has no target.

## 8. Smaller things

- **A `PS.set_ps_st 0` with no description.** At 21:08:02 the plate solver went to IDLE with an empty description, in the middle of a good run (85 images solved). The source is unknown. It wasn't the FSM, which always sends a description. A GUI button or command that sends `set_ps_st` with no reason makes the logs hard to follow.
- **IDLE shows stale readings.** In ROBOT_IDLE the loop doesn't read the Teensy (a known behaviour, decided 7 Dec to leave as is). Tonight, though, the garbage readings from item 1 stayed in `RC.status` after `RC.start`. It looked as though the link was still broken, when IDLE just wasn't reading. Perhaps `RC.status` could flag readings as stale in IDLE.

## 9. Navis in wind: plate solving fails, and the centroid mode isn't finished

Seen on Navis about 21:38–21:42, with the wind getting up:

- **Plate solving mostly failed.** Only 12 images solved in 4 minutes, with up to 24 failures in a row ("no stars found, or no match in the index files").
- **The cause is the wind.** The central star (Achernar) stays bright, but the fainter stars needed for a solve are blurred too much. Sinistra's coarse camera kept solving every image on the same sky.
- **Navis falls behind the sky.** Between solves, the robot controller keeps tracking on the last offset. At 0.02 gain that's only about 9″/s, while Achernar's azimuth moves about 30″/s near the meridian. The azimuth error grew from 459″ to 2289″ during one 70 s gap.

The centroid mode (`FST.switchCentroid`) is meant to handle this with a fast subarray around the bright star. That part isn't written yet. What exists in `servers/fine_star_tracker/src/FineStarTrackerServer.cpp`:

- **The exposure drops** from 250 ms to 10 ms, and images are no longer saved.
- **Every frame**, `FST_Callback` finds the star's centre of brightness over the **whole 3072×2048 frame** and sends `RC.receive_ST_angles (x−x0)·s, (y−y0)·s, 0` straight to Navis's robot controller (port 4100), where s = 7.5e-6 rad per pixel.
- **The robot controller only tracks these in ST_SLEW_CLOSE.** In ST_CENTROIDING (state 4) the tracking terms are zero, so the robot stops following the sky. So the plate solver must go to IDLE and the robot controller must stay in SLEW_CLOSE with the gains on. Note that the FSM's CENTROIDING state only puts the plate solver to IDLE, and nothing ever sets the robot controller to state 4.

To do before it can be used:

1. **Subarray around the star.** Find the star once in a full frame, then read out and centroid a small window around it, at a much higher frame rate.
2. **Target pixel.** `NavisStarTracker.toml` has `centroid_x_target = 720`, `centroid_y_target = 540`. That's the centre of a 1440×1080 frame, so probably left over from the old camera or the default config. The plate solver puts the star at (1536, 1024), from `ref_pix_x/y` in `Navis_astrometry.toml`. Switching mode now would command a jump of about 1260″ × 750″. The target should be the plate solver's reference pixel, or the fibre injection point if that's different.
3. **Axes and signs.** Pixel x/y are sent as azimuth/altitude with no rotation (camera position angle) and no sign check. Check the signs with a small offset before closing the loop, or rotate using the plate solver's position angle.
4. **Hand-over.** Switch to centroiding only when the plate solver has the star within a few hundred arcseconds of the target pixel, so it's in the field. Switch back to plate solving if the star is lost: a centre of brightness over an empty frame returns nonsense.
5. **The FSM's CENTROIDING state** should send `FST.switchCentroid`, keep the robot controller in SLEW_CLOSE with gains, and switch back to plate solving if the star is lost.

## 10. Proportional-only tracking settles about 0.4° behind the sky

- With `track_gains = [-0.02, 0.02, 0.0, 0.0]` (no integral term), the robot only turns at the sky's rate when the error is large enough. Achernar near the meridian (about 68° altitude) moves about 30″/s in azimuth, so the error settles at about 30/0.02 = 1500″ (0.4°).
- Both robots levelled off in that range tonight: Navis was at 1581″ and Sinistra at 1251″ at 21:42.
- A yaw integral gain is needed. The integral term adds 0.001 × offset each 1 ms loop, so `yi` ≈ −0.0007 gives about a 30 s integral time.
- The integral winds up while offsets are stale (no solves). It should freeze when no new offset has arrived for, say, 2 s. A velocity feed-forward from the target's azimuth/altitude rate would also remove most of the error.

## 11. The star isn't seen on the fibre injection camera

Seen about 21:45, with both robots tracking Achernar.

### a. A high-gain (sky) mode for the fibre injection camera

`NavisFiberInjection.toml` has `gain = 1` dB and `exposure_time = 5000` µs (5 ms) on a 500×600 subarray. That suits the lab LED back-injection, not a star.

- **What's needed:** a sky mode with high gain (the bounds allow up to 48 dB) and a longer exposure (e.g. 50–200 ms), chosen by command or by the FSM. The lab mode stays available.
- **To try by hand now**, on port 4105 (`FI.`), to see whether the star is in the field at all:
  ```
  FI.reconfigure_gain 40
  FI.reconfigure_exptime 100000
  ```
- **The fibre servo** probably needs different thresholds or gains at a different gain and exposure: the `WCOG_gain` and `servo_gain` entries in the config.

### b. A spiral search for Sinistra's target pixel

The star tracker centres the star at Sinistra's plate solver reference pixel, (707, 579) in `Sinistra_astrometry.toml`, also drawn on the GUI feed. But that pixel isn't known well enough to put the beam on the fibre injection camera's field.

- **What's needed:** a spiral search that steps the target pixel outward around (707, 579), holding at each step until tracking settles. At each step it checks the fibre injection camera for the star (or a flux threshold). When found, it stops and records the pixel as Sinistra's new `ref_pix_x/y`.
- **Step size:** about the fibre injection camera's field of view projected onto the star tracker (overlapping steps).
- **Settling** needs the robot to track tightly. Proportional-only tracking lags about 0.4° (item 10), far more than the fibre injection field, so the integral gain or a feed-forward is needed first.
- **Where the offset is applied:** in the plate solver (shift the reference pixel used for the offsets) or in the robot controller (`RC.update_offsets`, which adds to the az/alt targets). The plate solver is simpler, since the search is in pixels on the tracker feed.
- The same search will be needed for Dextra.

## Note on the robot controller refactor (phase 4)

Mike's phase 4 (local branch `rc-refactor-phase4`, not merged) fixes several of the same root causes as your 7–8 Dec fixes. That includes the watchdog restarts and fd leaks, the `usleep` wraparound, the velocity overflow, a non-blocking Teensy link, and flushing on reconnect (item 1 above). The two now conflict in `Globals.h`, `Decode.cpp`, `robotThread.cpp` and `robotControllerServerFuncs.cpp`, and need merging by hand. The plan is in `claude/robot-controller-refactor-plan.md`.
