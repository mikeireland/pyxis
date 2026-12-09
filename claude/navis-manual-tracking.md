# Navis: star tracking by hand (no FSM)

Written 9 Dec 2026 for master `29c70ef` and later, from the commands the FSM sends (`gui/fsm.py`, READY_TO_SLEW) and from the Sinistra test the same night (`claude/sinistra-issues-2026-12-09.md`).

## Servers on Navis (192.168.1.3)

| Server | Port | Prefix |
|---|---|---|
| Robot controller | 4100 | `RC.` |
| Star tracker camera (fine star tracker) | 4102 | `FST.` |
| Plate solver | 4107 | `PS.` |
| Target server | 4130 | `TS.` |

Open one terminal per server from `gui/`, for example:

```
python3 ZMQ_speak 4100 192.168.1.3
```

**Emergency stop:** `RC.stop` on port 4100. It zeroes all velocities and the gains, and puts the robot in ROBOT_TRANSLATE.

## 0. Make sure the FSM leaves Navis alone

- The FSM runs on Navis (`fsm.py` in the `NavisServers` screen). Its star-tracker process for Navis must be stopped. Nobody should press Start/Stop ST, SOFT_RESET or Stop in any GUI during the test.
- Any FSM STOP or SOFT_RESET sends `RC.stop`, `RC.set_st 0` and `PS.set_ps_st 0`, which ends the manual run.
- The battery or motor-current safety stop does the same, but only while the FSM thinks the ST process is running.

## 1. Check the robot controller is healthy

Port 4100:

```
RC.status
```

You want to see:

- **The loop running:** `loop_status` 1 (IDLE), 2 (TRANSLATE) or 4 (TRACK), with `loop_counter` rising between two reads.
- **Sensible step counts.** Six- or seven-digit values or 0, not around 2×10⁹.
- **Roll and pitch** near Navis's levelling targets (about −6400″ / −700″), not exactly 324000 and 0.
- **`gonio_limits`** 3, not −1.

If the loop isn't running, send `RC.start`, then `RC.stop`. That puts it in TRANSLATE with zero velocity. In IDLE the loop doesn't read the Teensy, so the readings stay at their last values and you can't judge the link.

If the readings are garbage (as on Sinistra tonight after the Teensy reset itself), send `RC.disconnect`, reset or power-cycle the Teensy, then `RC.start` and `RC.stop`, and check again.

## 2. Target

Port 4130:

```
TS.getCoordinates
TS.setCoordinates 24.4288,-57.2367
TS.getCoordinates
```

The `setCoordinates` line is only needed if the target isn't set. It takes RA,Dec in degrees, with no brackets. The example is Achernar.

- RA = Dec = 0 means no target, and the plate solver won't send offsets.
- The target must be above 45° (the GUI's limit) and above `min_target_altitude_deg` if Navis's plate solver config sets one.
- In the GUI's Target tab, the *current* fields are what the server has. The *new target* fields are only what was picked.

Optional, to see where Navis points and which bright stars are in the field (read-only): `python tools/night/pyxis_night.py where Navis`

## 3. Star tracker camera to plate-solving mode

Port 4102:

```
FST.switchPlateSolve
```

It stops, reconfigures and restarts the camera, which takes a few seconds. The reply should be `"Switched to Plate Solving Mode"`. `FST.switchCentroid` switches back.

## 4. Elevation direction (`el_dir`)

In `RC.status`, look at `"el_dir"` and `"el_dir_set"`. Tonight Navis had `el_dir` 1 with `el_dir_set: false`, meaning nobody has set it.

- **Sinistra needed −1.** With the wrong sign, the blind slew moves elevation away from the target and doubles the error.
- **To measure it**, run `python tools/night/pyxis_night.py probe Navis` (shows what it would do), then `... probe Navis --go`. This moves the goniometer and the wheels by about 0.3° and back, then sends `RC.set_el_dir`.
- **If you already know it**, send `RC.set_el_dir 1` or `RC.set_el_dir -1` on port 4100. It's refused during a blind slew.
- **It isn't saved.** It goes back to +1 whenever `robot_driver` restarts.

## 5. Optional: check the plate solver without moving anything

Port 4107:

```
PS.solve_now
PS.solve_result
```

Repeat `PS.solve_result` until `running` is false. It solves one image and shows the pointing and the brightest stars. It works while the plate solver is IDLE and doesn't talk to the robot.

## 6. Arm the robot controller

Port 4100:

```
RC.track 0, 0, 0, 0, 0, 0, 0, 0
RC.set_st 1
RC.status
```

`RC.track` puts it in ROBOT_TRACK, and `RC.set_st 1` gives ST_READY_TO_SLEW. In `RC.status` you want `"gss_state":"ROBOT_TRACK"` and `"st_state":"ST_READY_TO_SLEW"`.

**From here, the first offsets the robot receives move it.** If the target is more than 0.5° away in either axis, it blind-slews at 1°/s in azimuth and about 0.7°/s in elevation. Otherwise it goes straight to closed-loop tracking.

## 7. Start the plate solver

Port 4107:

```
PS.set_ps_st 1, "manual start"
PS.status
```

You want `state` 1 (RUNNING) and `solved` going up.

- If it goes to 2 (DISCONNECTED), one server didn't answer within 1 s. The description says which one. Send `PS.set_ps_st 1, "manual start"` again.
- "No target…" means step 2 wasn't done.

Watch `RC.status` on port 4100:

- **`st_state` goes ST_SLEW_BLIND (2), then ST_SLEW_CLOSE (3).**
- **`st_offsets`** are [az, alt] in arcsec, the latest from the plate solver.
- **After the blind slew, both offsets should be small** (under about 0.5° = 1800″).

If the altitude offset grew instead, `el_dir` is wrong:

1. `RC.stop`
2. `RC.set_el_dir -1` (or 1)
3. Go back to step 6.

## 8. Tracking gains

Once `st_state` is ST_SLEW_CLOSE, send on port 4100:

```
RC.set_gains -0.02,0.02,0.0,0.0
RC.status
```

The order is yaw, elevation, yaw integral, elevation integral; these are `track_gains` from `gui/port_setup.toml`.

- **Without gains, SLEW_CLOSE holds still** and the star drifts away. The FSM normally sends them; by hand you have to.
- **The yaw gain must be negative.** The elevation gain is positive, because `el_dir` takes care of the direction.
- **`RC.stop` zeroes the gains**, so send them again after any stop.
- **Expect** the azimuth offset to shrink with a time constant of about 50 s (it fights the sky drift).
- **Elevation may not move at all** for errors under about 100″: 0.02 × 50″ = 1″/s, which may be below the goniometer's minimum step rate. A larger elevation gain may be needed.

## 9. Stop

```
PS.set_ps_st 0, "manual stop"     (port 4107)
RC.stop                           (port 4100)
RC.set_st 0                       (port 4100)
```

Optionally, `FST.switchCentroid` on port 4102.

`RC.stop` leaves the robot in ROBOT_TRANSLATE with zero velocity. `RC.set_st 0` disarms it (ST_IDLE), so a later plate solver start can't make it slew.
