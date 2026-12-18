# Robot View: a 3-D status view of the robots

A window that shows where the robots are, what they point at, the search and fibre plots and the cameras, in English
or 中文 (button at the top right). It reads the robots; "Track this star" stays switched off (`allow_tracking` in
`view3d_config.toml`) until it is released for use on the real robots.

On the aggressive-optimisation branch, "Track this star" starts `tools/night/autopilot.py`, which goes from the star to
its light in the fibre by itself (robots ready, target, both robots tracking, the deputy's LEDs seen, pupil aligned,
spiral search, fine lock, fibre) and then keeps it there. The one thing a person may have to do is bring the deputy
near the place where Navis's coarse metrology camera sees its LEDs; the page says so in yellow. The GUI's X, Y and Z
buttons move a tracking robot without ending its tracking (as on master since b331c43). A robot driven while it does not
track, or carried, is left alone until it has been still for 8 s, then the autopilot carries on by itself; one that was
lifted and stopped itself ("the accelerometer readings make no sense") is cleared and turned to the star again. A robot
that somebody stops (its Robot Control tab's Stop, RC.stop, stop_STprocess) ends the run: the card says so, and Track
starts again. What trying again would make worse (the elevation direction set the wrong way, a blind turn of more than
45 deg, a pupil alignment that pushes the deputy away) is stopped and waits for a person; the page says what to do.
"Stop tracking" ends it and stops both robots (`autopilot.py stop`).

Install (Windows, Python 3.11 or later, made and tested with 3.13.7; Chrome or Edge):

    pip install -r tools/view3d/requirements.txt

Start, in this folder:

    pythonw start_view.py     the real robots, on the Pyxis network
    python dry_run.py         simulated robots on this PC (127.0.0.1 only), no robot needed

Desktop icons: shortcuts to these two commands, "Start in" this folder.

- Paths are relative to this folder, so the clone can be anywhere. Settings: `view3d_config.toml`.
- The panel's emergency stop and alignment status come from `~/pyxis_panel/status.json`, a separate program that is not
  in this repository. Without it the view says that the panel is not running; the dry run does not need it.
- `sim/` is the simulated Pyxis: real state machine, plate solvers and search server of this repository, simulated
  robots and cameras. `sim/test_chain.py` runs the whole chain on it; `sim/test_autopilot.py` the autopilot (from
  nothing to the fibre, the LEDs out of view, noise taken for LEDs, a robot driven, stopped, carried or lifted by hand,
  servers that stop answering, a wrong elevation direction, a pupil alignment with the wrong sign);
  `sim/test_jog.py` the GUI's jog buttons on a tracking robot;
  `sim/compare_faults.py` master's star_to_fibre.py and the autopilot with the same disturbance; `sim/bench_fsm.py`
  how fast the state machine answers.
- `tests/`: each file is run by itself. `test_replay.py` and the last part of `test_lang.py` need the replay of 9 December 2026,
  made by `tools/make_night.py` from that night's logs, which are not in git; `test_i18n_table.py` needs node.
- `web/vendor/three` is three.js 0.187.0 (MIT).
