# Robot View: a 3-D status view of the robots

A window that shows where the robots are, what they point at, the search and fibre plots and the cameras, in English
or 中文 (button at the top right). It reads the robots; "Track this star into the fibre" stays switched off
(`allow_tracking` in `view3d_config.toml`) until it is released for use on the real robots.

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
  robots and cameras. `sim/test_chain.py` runs the whole chain on it.
- `tests/`: each file is run by itself. `test_replay.py` and the last part of `test_lang.py` need the replay of 9 December 2026,
  made by `tools/make_night.py` from that night's logs, which are not in git; `test_i18n_table.py` needs node.
- `web/vendor/three` is three.js 0.187.0 (MIT).

## Track this star into the fibre (18 December 2026)

The card's button starts `tools/night/star_to_fibre.py run --go` for the chosen star: the whole chain, from turning the
robots to the star to its light in the fibre. Its steps show on the card (Ready, Target, Star images, Turning, Tracking,
Deputy in place, Alignment, Search, Fine lock, Fibre), and the bar at the bottom says where it is.

One step is done by hand. Once both robots track, the run waits (at most 30 minutes) until people have put the deputy where
the coarse metrology camera on Navis sees both its LEDs (the dashed box). The bar and the card ask for it. Meanwhile:
- both robots go on tracking. Moving the deputy with the GUI's X, Y and Z buttons keeps it tracking (they jog it with
  `RC.track`). While it tracks, the turn and tilt buttons are refused instead of stopping it;
- a deputy that is lifted or tilted stops tracking by itself (its robot controller sees accelerometer readings that cannot
  be true). Once its LEDs have stood still for 10 s, the run levels it and turns it to the star again. Hands off it then.
  Lifted earlier, while it still turns to the star, it is turned to the star again once it has stood still for 10 s;
- a Stop (this window, the GUI, `stop_STprocess`, `RC.stop`) is respected: the run ends and says why, and nothing moves
  the stopped deputy afterwards (since 18 December its pupil alignment is stopped too; it used to translate it on).

After that, alignment, spiral search, fine lock and fibre run by themselves. The run's own words (in Chinese) are in
`logs/track_*.txt`, and why it stopped shows on the card. `python dry_run.py` shows all of it on the simulated robots:
press Enter in its console when the bar asks for the deputy.
