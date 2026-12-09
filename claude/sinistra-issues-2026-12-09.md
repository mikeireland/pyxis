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

## Note on the robot controller refactor (phase 4)

Mike's phase 4 (local branch `rc-refactor-phase4`, not merged) fixes several of the same root causes as your 7–8 Dec fixes. That includes the watchdog restarts and fd leaks, the `usleep` wraparound, the velocity overflow, a non-blocking Teensy link, and flushing on reconnect (item 1 above). The two now conflict in `Globals.h`, `Decode.cpp`, `robotThread.cpp` and `robotControllerServerFuncs.cpp`, and need merging by hand. The plan is in `claude/robot-controller-refactor-plan.md`.
