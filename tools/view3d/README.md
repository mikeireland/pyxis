# Robot View: a 3-D status view of the robots

A window that shows where the robots are, what they point at, the search and fibre plots and the cameras, in English
or 中文 (button at the top right). It reads the robots; "Track this star into the fibre" and the X/Y/Z jog can be used only
once they are switched on in the window (Robots panel, **Safety switches**, below), and they are off again every time
the view is opened.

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

## A star that is not in the local list (21 December 2026)

The star name box looks in the local list first (`web/data/stars.json`, 3344 stars). When a name is not there:
- the last line of the list offers to look it up in SIMBAD (Enter or a click; nothing is asked while typing). The state
  program asks it (`lookup.py`) through `gui/classes/simbad_mirror.py`, as the GUI's Target tab and `star_to_fibre.py`
  do: its three servers in turn. A star found opens the same card, checks and Track button as one of the list; the card
  says where it came from and shows its RA and Dec. A star SIMBAD finds within 30″ of a star of the list is that star;
- a star found is kept on this PC (`lookups.json` beside the config, not in git) and is found again as typed, also on
  a network with no internet ("looked up before" in the list). So stars for the night can be looked up beforehand;
- no internet: the window says so within about 2 s (the servers are tried for a connection first) and offers to type
  RA and Dec. Each server gets at most 8 s and all three 25 s; a server that answers with an error (the main one gave
  404 on 9 and 21 December) is left at once for the next, and the one that answered is asked first next time. None
  answering, not found, or astroquery missing: it says which, with each server's reason;
- RA and Dec can be typed into the same box, J2000: `101.2872 -16.7161` (degrees), `06:45:08.9 -16:42:58`,
  `06 45 08.9 -16 42 58`, `6h45m08.9s -16d42m58s` (RA in hours). The first line of the list shows them as read; the
  card shows them both ways, in yellow, so that hours taken for degrees are seen before Track.

The dry run (`--fake`) looks names up in SIMBAD too but keeps them in memory only. Tests: `tests/test_lookup.py`
(SIMBAD stood in for by `PYXIS_VIEW_FAKE_SIMBAD`, a JSON file or `offline`).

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

## The Robots panel: Stop and the X, Y, Z jog (20 December 2026)

A panel on the left, always there while the command program runs (not in a replay). It goes just under the panel at
the top left, down to the camera strip, or past it to the bottom of the window when it needs the room (the camera strip
then moves to its right); in a lower window it scrolls, Stop all at its top. Drag it by its title line anywhere in the
window (kept in that browser); a double click on the title line puts it back (2026-12-21).

**Stop**, at any time, with or without a run from this window, nothing to confirm:
- *Stop all robots* ends a run started from this window and runs `star_to_fibre.py stop`: both robots stop
  (`RC.stop`), the state machine's processes, pupil alignment, move to a distance, the spiral search and the fine lock
  stop, the deputy's LEDs go off. It is the same Stop as the card's and the bottom bar's.
- *Stop* on a robot's row runs `star_to_fibre.py stop --robot NAME`. Sinistra: its tracking, pupil alignment, move to a
  distance and LEDs, plus the search and the fine lock; Navis goes on tracking. Navis: its tracking, plus the search and
  the fine lock; Sinistra goes on tracking, its alignment and LEDs as they were (it reports the LEDs lost once Navis has
  drifted off; Stop all stops everything). A run started from this window ends in both cases.
- The card shows Stop while any robot tracks, also when no run goes on.

**The jog** moves Sinistra along its own X (forward), Y (left) or Z (up), at 1, 3 or 5 mm/s (Z at most 3 mm/s), only
while a button is held down with the mouse. Hold the mouse over the buttons and arrows X+ and Y+ show on Sinistra in
the 3-D view (not when its heading is not known). While Sinistra tracks in the closed loop it is jogged with `RC.track`
and goes on tracking, as with the GUI's buttons; standing (`ROBOT_TRANSLATE`), with `RC.translate`, as the GUI.
- Let go: zero velocity at once (the GUI's commands back), then the robot's state is read again. Also when the mouse
  button goes up anywhere, the window loses the focus or is hidden or closed, the frames stop, an emergency stop shows,
  or the buttons grey out.
- The command program gives up by itself: no keep-alive from the page for 1 s, a press held for 20 s (press again),
  Sinistra's state changing (somebody's Stop, lifted), the emergency stop, Track or Stop pressed, the command program
  closing (`start_view.py` and `dry_run.py` ask it to let go before they end it).
- Greyed out, with the reason under it: the jog switch off, the panel not running, an emergency stop, a Track or Stop
  from this window on its way, Sinistra not answering or its motor board link not ok, levelling or turning to its star,
  in `ROBOT_TRACK` outside the closed loop, its control loop idle, pupil alignment or a move to a distance moving it,
  Z at the top (40 mm, as the GUI) going up. Never Navis, no turn or tilt, no keys.
- The commands go straight from the command program to Sinistra's robot control, through an allow-list
  (`links.JOG_COMMANDS`: `RC.status`, `RC.get_movement`, `RC.stop`, `RC.track`/`RC.translate 1,x,y,z,0,0,0,0` with one
  axis at most 5 mm/s, `RC.translate 0,...`). Everything sent is in `logs/view_command_<date>.log`.
- The robot controller has no time-out of its own: a command program killed outright, a PC that loses power or its
  network while a button is held leaves Sinistra moving at the last speed (as with the GUI). The emergency stop is
  the way out then.

**Safety switches** (2026-12-21: in the window, no more editing the config). Two buttons in the Robots panel:
"Track: OFF/ON" beside its title (the card's Track button) and "Jog: OFF/ON" beside "Move Sinistra" (the X/Y/Z jog):
- Off every time the view is opened (the command program starts them from `allow_tracking` and `allow_jog` in
  `view3d_config.toml`, which stay `false`; the dry run and the tests, `--fake`, start them on).
- Switching one on opens a dialog that says what it lets the robots do and asks to check that nobody and nothing is in
  the way and that the emergency stop is at hand; "Switch on" can be pressed only after 0.6 s, Cancel has the focus,
  Esc or a click beside the dialog cancels. Off is one click, at once.
- Jog off lets go of a jog going on (zero velocity). Tracking off refuses every new Track, and a Track being prepared
  is not started; a run already going on goes on (Stop ends it). Stop needs no switch.
- The command program holds them (memory only) and is the one that refuses; it sends them to the state program every
  second, so that the card's checks say the same ("Tracking from this window is off: switch it on in the Robots
  panel"). Every switch is written in `logs/view_command_<date>.log`.

Settings in `[jog]`: `robots`, `speeds_mm_s`, `default_mm_s`, `z_max_mm_s`,
`z_top_mm`, `hold_timeout_s`, `max_hold_s`.

The command program (127.0.0.1 only, the page's token and origin):

| request | what it does |
|---|---|
| `POST /stop {"robot"?}` | Stop all, or one robot (`Navis` or the deputy) |
| `POST /jog {"id", "robot", "axis", "dir", "speed"}` | the first request with an id starts a jog, the same id every 0.2 s keeps it going |
| `POST /jog_stop {"id"?}` | let go (without id: any jog) |
| `POST /status` | as before, plus `stop_robots`, `jog` (allowed or why not, speeds, the jog going on, how the last one ended) and `switches` |
| `POST /switch {"name", "on", "confirmed"?}` | a safety switch, `tracking` or `jog`; on needs `"confirmed": true` (the page's dialog) |

`python dry_run.py --near` starts Sinistra only 60 mm beyond the edge of the camera's view, to try the jog: when the
bar asks for Sinistra, choose 5 and hold Y - about 12 s; the run goes on by itself.
