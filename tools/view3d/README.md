# Robot View: a 3-D status view of the robots

A window that shows where the robots are, what they point at, the search and fibre plots and the cameras, in English
or 中文 (button at the top right). It reads the robots; "Track this star" stays switched off (`allow_tracking` in
`view3d_config.toml`) until it is released for use on the real robots.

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
