# Robot Control (RC) server refactor plan

Code: `servers/robot_controller` (~1,950 lines C++). Terminology follows Olivia Anderson's ENGN4712 final report (Oct 2026): RC GSS (Global Server State) and RC ST (Star Tracker) state machines, ST&PO, Platform Levelling, Chief/Deputy.

**Workflow:** code changes are made in Claude Code on Mike's Mac (it can ssh to `pyxisuser@navis` to pull, build and test). Documentation changes are made in a Claude session with the `~/pyxis/sharepoint` folder connected, then uploaded to ANU SharePoint. Code plans live in this `claude/` folder.

## Related documentation (`~/pyxis/sharepoint`, a local copy of ANU SharePoint)

- `Olivia Project 2/`: `report.docx` (final report), `concept_of_operations.docx`, `FA_design_and_specification.docx`, `StarTracking_Control_Diagrams.pptx`, `control_diagrams/final_designs/`.
- `Current System Docs/6. Control System/`: `FSM functions.docx`, `PyxisSoftwareForJon.docx`, `Start-up.docx`, `systemctl start pyxis (no screen).docx`.
- `Current System Docs/2. Angular metrology/Implement slew blind in robot for star tracking.docx`.
- `Current System Docs/Old files (before Feb 2025)/File lists/Pyxis_Self_Leveling_System.pdf` (Platform Levelling background).
- The laser diode material is not relevant.

## Decisions (7 Dec 2026)

- SLEW_BLIND slews at **1°/s**, as the code does. The report's 0.5°/s is out of date.
- **Keep ROBOT_RESONANCE**: resonance tests are still wanted. The resonance code (`unambig`, `LogSteps`, `RC.file`) stays, tidied rather than deleted.
- **Keep ZMQ command names** for now. Names worth changing later are listed below.

## Bugs found while reading

1. ~~**FSM reads the wrong key.**~~ *Fixed 7 Dec.* `fsm.py` read `status["st_state"]`, but RC returns `st_status`, so the FSM never saw RC ST transitions. This explains two failures in the report: RC ST transitions never logged (Fig. 24) and the FSM stuck in READY_TO_SLEW, re-sending `FST.switchPlateSolve` every loop (Fig. 28).
2. ~~`fsm.py` labelled RC ST state 5 as "ST_SLEW_CLOSE"~~; it is now "ST_ERROR". *Fixed 7 Dec.*
3. ~~The GUI used old ST names with only 4 entries~~ (IndexError on ST_CENTROIDING/ST_ERROR). *Fixed 7 Dec:* the GUI and FSM now share `gui/classes/robot_states.py`.
4. ~~`PhysicalDoubleToVelocityBytes` scales by 32677, not 32768, and doesn't clamp, so out-of-range velocities wrap to the opposite sign.~~ *Fixed in phase 4: full scale 32767, clamped, NaN sent as 0 (commanded speeds 0.28% higher than before).*
5. The FSM still sends `FST.switchPlateSolve` on every loop while in READY_TO_SLEW. With bug 1 fixed, this now only lasts until the first offset arrives, but it should be sent once (report §9.1).
6. `LogSteps` writes a header with 11 columns but rows with 17 (the six step-count header names are commented out). Fix in ResonanceTest (phase 5).
7. The watchdog and `start_robot_loop` set `SCHED_RR` with a zero-initialised `sched_param` (priority 0), which Linux rejects, so the threads run at normal priority. *Phase 4: the robot loop asks for SCHED_RR priority 10 and prints whether it got it. On Navis it doesn't: `pyxisuser2` has rtprio 0 (only `@pipewire` has an rtprio limit). Real-time needs e.g. `pyxisuser2 - rtprio 20` in `/etc/security/limits.d/` (Mike's decision; not done).*
8. ~~`RC.start` doesn't start the loop if `RC.stop`/`RC.translate` was sent first. `start_robot_loop` checks `GLOBAL_SERVER_STATUS` rather than whether the watchdog thread exists, so with state ROBOT_TRANSLATE it only resets to ROBOT_IDLE and returns. Workaround: send `RC.start` twice. Seen on Navis 7 Dec (status `loop_status` 2, `loop_counter` 0). Fix: track the watchdog thread (`joinable()`), phase 4 or sooner.~~ *Fixed 7 Dec (uncommitted, builds on Navis, not yet run): `start_robot_loop` checks `watchdog_thread.joinable()`. This also stops a second Start in ROBOT_IDLE from overwriting the running thread (`std::terminate`). `disconnect()` now only joins if the thread exists.*
9. Seen in the Navis log before Phase 1 (7 Dec): repeated "Device ID 128 → killing → reconnect" cycles, i.e. the watchdog judged the loop hung straight after connecting and restarted it (the watchdog/FD-leak problem under Structural problems). Not seen in the Phase 1 test run. *Likely cause found in phase 4: the loop slept `usleep(start - now + 1000)`, which wraps to ~71 minutes whenever an iteration takes over 1 ms (a slow write, or the resonance test's `sleep(5)`), so the watchdog killed it. Fixed: `sleep_until`, and the watchdog no longer kills.*
11. Found in phase 4: `RC.move_actuator`/`RC.move_motor` before `RC.start` (or after `RC.disconnect`) crashed the server (null/deleted Teensy pointer). *Fixed: refused with an error.*
12. Found in phase 4, for ResonanceTest (phase 5): the resonance test can't currently work. `f` is a local reset to 0.5 Hz every call (the sweep never advances); ROBOT_RESONANCE never calls `PassAccelBytesToLeveller`/`UpdateStepCounts`, so the logged accelerations and step counts are stale; and `LogSteps` opens the file with `ios::out` each call, so the file only ever holds the last line.
10. In ROBOT_IDLE the robot loop only sleeps: it never reads the Teensy, so roll, pitch and step counts in `RC.status` stay at their last values (zeros after start) until the first `RC.stop`/`RC.translate`/`RC.track`. Long-standing, confirmed by Mike on Navis 7 Dec. **Decision 7 Dec: leave as is.** IDLE doesn't need to read the sensors.

## Structural problems

- **Thread safety:** the commander thread writes `g_vel`, `GLOBAL_SERVER_STATUS`, `st_status` and the gains without locks. `move_actuator` and `move_motor` drive the Teensy port directly while the robot loop also uses it, a race on the request buffer.
- **Watchdog:** it cancels the loop thread mid-serial-I/O, then constructs a new SerialPort without closing the old one, leaking the file descriptor.
- About 45 globals across three files. States are `#define` ints. Step-scale constants are duplicated (yaw arcsec/step twice, elevation 0.090 three times).
- Copy-paste code: 7 step-count fields, 6 accelerometer structs, and 13 near-identical config blocks in `main.cpp`. `translate()` and `track()` repeat the same read/level/send sequence.
- Dead code: `receive_LED`, `set_heading`, `PacketManager`, `ReadMessageAsync`, `StabiliserMatrices*/`, `check_accel.py`, `robot/server/*.o`, and large commented-out blocks.

## Target structure

| File / class | Responsibility |
|---|---|
| `RobotStates.h` | `enum class GssState` {ROBOT_IDLE, ROBOT_TRANSLATE, ROBOT_RESONANCE, ROBOT_TRACK, ROBOT_DISCONNECT} and `enum class StState` {ST_IDLE, ST_READY_TO_SLEW, ST_SLEW_BLIND, ST_SLEW_CLOSE, ST_CENTROIDING, ST_ERROR}, with `to_string`. Numeric values unchanged. |
| `RobotConfig` | One struct loaded from TOML: levelling gains and targets, accelerometer offsets, ports. |
| `Kinematics` | Body-frame velocities to wheel/actuator/goniometer velocities; step counts to x/y/z/az/el. All step constants in one place. |
| `Leveller` | Platform Levelling: robust mean, filtering, roll/pitch estimate. |
| `StarTracker` | ST&PO: offsets in, SLEW_BLIND targets (1°/s), SLEW_CLOSE PI control. The only writer of the RC ST state. |
| `ResonanceTest` | ROBOT_RESONANCE: the sinusoidal frequency sweep and its CSV log (was `unambig` / `LogSteps`). |
| `TeensyLink` (was SerialPort) | Arrays instead of numbered fields; table-driven parser. The byte protocol and firmware stay unchanged. |
| `RobotController` | Owns the loop thread; the only thread that touches the Teensy. Commands arrive as mutex-protected setpoints. |
| `RobotControlServer` | Thin commander registration only. |

## Phases (each builds and is tested on Navis before the next)

0. ~~Python quick fixes (bugs 1–3)~~ *Done 7 Dec.*
1. ~~Delete dead code and stale files. No behaviour change.~~ *Done 7 Dec, commit d546517; builds on Navis (scratch copy in `/tmp/rc_phase1`); non-moving hardware test passed 7 Dec (Teensy found, ~940 loops/s, accelerometers and step counts read in ROBOT_TRANSLATE, clean disconnect).* Removed `PacketManager`, `ReadMessageAsync` and the unused `init`/thread members; `RC.set_heading` (and its always-zero `h_gain*g_heading` yaw term) and `RC.receive_LED_positions`; `StabiliserMatrices*/`; untracked `robot/server/*.o`; commented-out blocks. **Kept `check_accel.py`**: it plots resonance-test CSVs, so it belongs with ResonanceTest (it expects 6 accelerometers; `LogSteps` writes 3).
2. ~~State enums in C++; `RC.status` also returns `gss_state` and `st_state` names (ints kept).~~ *Done 7 Dec, commit 69e8bc8, pushed and built on Navis.* New `include/RobotStates.h` (`GssState`, `StState`, `to_string`, `is_valid_st_state`) replaces the `#define`s; `GLOBAL_SERVER_STATUS` and `Status` use the enums. `RC.status` adds `"gss_state"` and `"st_state"` name strings; `loop_status`/`st_status` ints unchanged. `RC.set_st` now refuses numbers outside 0–5 with an error (previously stored anything). Tested on Navis on port 4199 without the Teensy (13/13 checks: names, set_st valid/invalid, stop, disconnect-before-start); robot loop not run with this build.
3. ~~Config struct and arrays in TeensyLink (mechanical).~~ *Done 7 Dec, commit 2136c27, pushed and built on Navis. Hardware test passed on Navis 7 Dec (one Start after Stop starts the loop, 943 loops/s, step counts and roll/pitch read near the -6400/-700 targets with nothing moving, clean disconnect).* `RobotConfig` (`include/RobotConfig.h`, `src/RobotConfig.cpp`) replaces 13 config globals and the 13 copy-paste blocks in `main.cpp` with one table-driven loader; `g_config` holds the values (checked on Navis: all `NavisRobotControl.toml` values load exactly; missing keys keep defaults with a message). `SerialPort` renamed `TeensyLink` (`git mv`), with arrays (`motor_velocity_out_[3][2]`, `accelerometer_in_[6]`, `step_count_in_[7][4]`, ...), a table-driven reply parser and packet builder, and command-byte tables (`kAccWr`, `kStepWr`, `kSetRawMotor`, ...); callers in `robotThread.cpp` use loops. **Byte protocol verified unchanged**: a harness built against the old `SerialPort` and new `TeensyLink` over a socket pair gives identical outgoing packets, decoded fields and diagnostics. Small fixes: `device_id_` starts at 0 (was uninitialised, so a stale 128 could end the device search early); replies cut off at the end of a packet are reported instead of read past the buffer. Makefile now tracks header dependencies (`-MMD -MP`).
4. ~~Threading: single Teensy owner, setpoints, watchdog fix, velocity clamp.~~ *Done 7 Dec, committed 9 Dec on local branch `rc-refactor-phase4` (5f625f7, WIP; not on master, not pushed), built on Navis in `/tmp/rc_phase4`; tested against a fake Teensy, not yet on hardware.*
   - **Locking:** `GLOB_STATUS_LOCK` protects all shared state (`g_vel`, state, gains/sums/targets, `g_config` targets, `g_status`, `g_filename`); every RC command takes it; the loop holds it while computing but not during serial I/O or sleeps. `loop_counter`, `alive_counter` atomic. Ownership documented in `Globals.h`.
   - **Single Teensy owner:** `RC.move_actuator`/`RC.move_motor` queue a `ManualMove` that the loop sends next iteration (any state, as before); refused with an error if the loop isn't running or the index isn't 0–2.
   - **Non-blocking link:** port opened `O_NONBLOCK | O_NOCTTY`, so a stuck Teensy can't block the loop (full buffer: packet dropped and counted); input flushed on open (stale replies after a reconnect were read as the ID reply); write errors recorded in `io_error_`; destructor closes the fd.
   - **Watchdog:** never kills the loop. The loop stops itself on `RC.disconnect` (sending zero velocities, closing the port) or on a Teensy write error; the watchdog restarts it after 2 s (reconnects, no fd leak) and only warns if it stalls for 1 s. Exceptions in the loop are caught (loop restarts) instead of terminating the process.
   - **Timing:** `sleep_until(start + 1 ms)` (bug 9). IDLE no longer adds `usleep(10)`: ~920–930 loops/s.
   - **Clamp** (bug 4); **SCHED_RR** request fixed and reported (bug 7).
   - **Test** (`phase4_fake_test.py` + `fake_tty_shim.so`, an `LD_PRELOAD` shim redirecting `/dev/ttyACM*` to a pty with a Python fake Teensy; copies in `/tmp/rc_phase4/test` on Navis): 37/37 checks — one Start after Stop, IDLE silent, manual moves via the loop, translate wheel velocities, clamp, 600 commands from 4 threads, stuck Teensy (loop keeps ~940/s), USB reset (reconnects, fds unchanged), resonance pause (warns, no restart), disconnect sends zeros, start again. ThreadSanitizer build: no reports in RC code (3 in libzmq internals, false positives). Control on the Phase 3 code: crash on move-before-start, then 19 failures and 36 TSAN reports in RC code (commander/loop Teensy race, `g_vel`, step counts), wrapped velocities, 561 loops in 3 s with a stuck Teensy, fd leaks.
   - **Hardware test attempt 7 Dec, 18:5x: aborted.** Window 7 had been stopped at 18:40, but at 18:46 a hot-patched driver was started there on the real Teensy (see below), with a 5-minute monitor (seemingly Shan's). The test build couldn't bind 4100 and exited; the test's commands went to that live driver: `RC.move_actuator 0,0.001` (actuator 0 at 1 mm/s for a few ms, then `RC.stop`), start/stop/get_movement, then `RC.disconnect`, which left it in ROBOT_DISCONNECT. Pitch read 80″ (target −700″). Mike is talking to Shan. `claude/rc_tests/rc_phase4_hw_test.py` now takes the test driver's PID and aborts unless it is the only `robot_driver` and is the one serving port 4100.
   - **Shan's local fix in `~/pyxis` on Navis (uncommitted, built 18:33):** `robotThread.cpp` closes the previous loop's port at the start of `robot_loop` and skips the negative `usleep`. Their notes: about 1000 watchdog restarts leaked 1000 fds, so the server stopped answering at the 1024 limit. Same root causes as bug 9; Phase 4 supersedes it, so the two need reconciling before `~/pyxis` on Navis is pulled.
   - Still to do: hardware test (`rc_phase4_hw_test.py <test driver pid>`, non-moving, then a move), then merge `rc-refactor-phase4` into master.
5. Split into Leveller / StarTracker / Kinematics / ResonanceTest.
6. Simulated Teensy (`--simulate`) so RC ST transitions can be tested without hardware. Then implement ST_CENTROIDING and ST_ERROR per the report.

## Names worth changing later

Wire names (ZMQ commands and status keys) need coordinated changes in every caller.

| Current name | Where | Suggested | Why |
|---|---|---|---|
| `RC.receive_ST_angles` | PS (`run_plate_solver.py`), FST server, RC | `RC.receive_offsets` | They are offsets (az, alt, position angle), not angles |
| `RC.receive_AlignmentError` | FSM, RC | `RC.receive_alignment_error` | Consistent snake_case |
| `RC.stop` | GUI, FSM, RC | `RC.halt` or `RC.translate_mode` | It doesn't stop the loop; it zeroes velocities and enters ROBOT_TRANSLATE |
| `RC.start` | GUI, RC | `RC.start_loop` | Also resets a running robot to ROBOT_IDLE |
| `RC.set_st` | GUI, FSM, RC | `RC.set_st_state` | Clarity |
| `RC.update_offsets` | RC | `RC.add_target_offsets` | It adds to the az/alt/roll/pitch targets |
| `RC.file` | GUI, RC | `RC.set_resonance_log` | It only sets the resonance-test log file |
| `RC.receive_LED_positions`, `RC.set_heading` | RC | remove | Placeholder / unused |
| `loop_status` (status key) | GUI, FSM, RC | `gss_state` | Matches the RC GSS name |
| `st_status` (status key) | GUI, FSM, RC | `st_state` | Matches RC ST, and is the key the FSM originally expected |
| `delta_motors` (status key) | GUI, RC | `step_counts` | They are absolute step counts |
| `GLOBAL_SERVER_STATUS` | RC | `gss_state` (member) | Matches the report |
| `g_az`, `g_alt` | RC | `az_offset`, `alt_offset` | They hold offsets, not positions |
| `unambig()` | RC | `resonance_step()` | Name says nothing about what it does |
| `UpdateBFFVelocityAngle()` | RC | `SetBodyVelocities()` | |
| `SerialPort` | RC | `TeensyLink` | |
| `StarTrackerState` (FSM enum) | FSM | `StpoState` | It is the FSM's ST&PO machine, not the star tracker |
| `CoarseMetState.AQUIRING` | FSM | `ACQUIRING` | Spelling; the report uses ACQUIRING |
| GUI labels "Robot:" / "Star track:" | GUI | "RC GSS:" / "RC ST:" | Match the report |
