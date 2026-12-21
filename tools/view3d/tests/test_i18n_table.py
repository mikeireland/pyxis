"""English / 中文: one example of every text the programs can send to the page (checks.py, model.py, panel_rules.py,
view_command.py with its Stop of one robot and jog, view_cams.py, raw.py, the panel's emergency stop), put through
web/js/i18n.js with node, in Chinese.

    python tests/test_i18n_table.py       (a few seconds; needs node)

Fails on a text i18n.js does not know, or a translation with an English word left in it. tests/test_lang.py does the
same on what really shows during a dry run and a replay; this one also covers what did not happen there (emergency
stop, lost robots, batteries, refusals ...).
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = os.path.dirname(HERE)

SAMPLES = [
    # model.stage, panel_rules.SEARCH_TEXT
    "Emergency stop", "Light into the fibre", "Alignment", "Moving Sinistra to 1300 mm", "Tracking", "Setting up",
    "Searching", "Search paused", "Checking a spot", "Centring the star", "Star found", "Holding the star", "No star found",
    "Search failed", "Moving one step", "Search stopped",
    # model warnings, panel
    "SIMULATED SKY on Navis", "Panel not running: the emergency stop is not at hand", "Sinistra: no reply",
    "Target server not answering for 12 s: the target shown may be old",
    "Navis leans to its left, but el_dir says right: the elevation would turn the wrong way",
    "Sinistra: step counts went back to 0 (motor board restarted); its place is an estimate",
    "Panel not running", "EMERGENCY STOP 21:46:54: stopping", "EMERGENCY STOP 21:46:54: holding",
    "EMERGENCY STOP 21:46:54: stopped", "EMERGENCY STOP 21:46:54: failed", "stopping", "holding", "stopped", "failed",
    "recording switched off in the config", "less than 20 GB free on the disk: recording stopped",
    # RobotJudge labels and subs
    "Connecting", "No reply", "Control is off", "Control stuck", "Still turning", "Tracking, old image", "On the star",
    "Tracking, behind", "Slewing", "Ready", "Centroiding", "Error", "Levelling", "Moving", "Not tracking", "Lost", "In repair",
    "never connected", "no new data for 12 s", "no new data for 3 min 05 s", "no new data for 1 h 2 min",
    "control loop not started", "control loop has stopped", "no new star image yet", "solved just now", "solved 4 s ago",
    "solver off, robot still on", "blind slew", "state just changed", "waiting for a star image", "tracking state is ERROR",
    "roll 120″, pitch -45″", "not tracking a star", "standing still", "stopped tracking", "solving, but not tracking",
    "gain is 0, it cannot move", "not solved for 2 min 10 s", "drifting off the star",
    # places, alignment, plots, cameras
    "distance measured; direction from Navis's typed-in heading", "distance measured; direction from Navis's carried heading",
    "distance measured; direction from Navis's estimated heading", "carried? waiting for the LEDs", "LEDs not updating",
    "search program not answering", "no star", "no reply", "command not allowed", "no picture", "picture could not be read",
    "starting", "Camera not running!", "Camera Not Connected!", "Camera Waiting", "Camera Not Connected or Currently Connecting!",
    "Camera Running! Saving 0 frames per file", '{"error": "_Map_base::at"}',
    "Sinistra star tracker", "Dextra star tracker", "Navis star tracker", "Navis camera on Sinistra", "Navis camera on Dextra",
    "Fibre camera", "Science camera",
    # checks.py: star_state
    "below the horizon", "lower than 55° (Navis tilts at most 35°; tracking needs 45°)", "Sinistra: pointing unknown",
    "Navis turns +12°, then tilts -3°", "Navis turns +12°, then tilts -3°; Sinistra turns -4°, then tilts +1°",
    # checks.py: card
    "Tracking from this window is on", "Tracking from this window is off: switch it on in the Robots panel",
    "TEST: no tracking from here", "REPLAY: no tracking from here",
    "Panel running, emergency stop not pressed", "Emergency stop pressed",
    "Fresh readings from Navis and Sinistra", "No fresh reading from Navis, Sinistra",
    "Out of reach: below the horizon", "Out of reach: lower than 55° (Navis tilts at most 35°; tracking needs 45°)",
    "Can be tracked for hours", "Can be tracked for 163 min", "Only 7 min left above 55°",
    "Navis: pointing unknown; star_to_fibre.py looks first and refuses more than 45°", "Sinistra turns 12° (at most 45°)",
    "Target server not answering: cannot tell which star the robots track now",
    "Switching from alf Eri: pointing of Navis and Sinistra unknown, so the turn cannot be told (up to 3° allowed)",
    "Switching from alf Eri: turn 1.2° (up to 3° allowed)",
    "Switching from alf Eri needs 9°: more than 3° needs the formation turn, not built yet. Stop, move Sinistra to the new box, then track",
    "Switching from the present star needs 9°: more than 3° needs the formation turn, not built yet. Stop, move the deputies to the new box, then track",
    "Already the target", "Running now: alignment of Sinistra, moving Sinistra to a distance, the spiral search",
    "Cannot tell whether these run: alignment (the state machine does not answer); move to a distance (the state machine "
    "does not answer); the spiral search (the search program does not answer); alignment of Sinistra (its state unknown)",
    "Nothing else running",
    "Sinistra battery CRITICAL; Navis motor power HIGH", "Sinistra battery unknown (no recent reading)",
    "Sinistra battery unknown (the state machine does not answer); Navis motor power unknown (no recent reading)",
    "Navis motor power OVER", "Navis motor power OFF", "Batteries and motor power read and fine",
    "Sinistra battery low: change the battery soon",
    "Navis, Sinistra: el_dir does not fit the side the tube leans to: the elevation would turn the wrong way",
    "Sinistra: el_dir not reported (robot control)", "el_dir fits the side each tube leans to",
    "el_dir fits the side each tube leans to (Sinistra: side from el_dir, no star image yet)",
    "Sinistra: lean side not seen in a star image yet; star_to_fibre.py stops if the tilt goes the wrong way",
    "Navis would tilt 40° (at most 35°); Sinistra would tilt 47° (at most 45°)",
    "Every robot stays within its tilt limit all the way",
    "Sinistra: place unknown, cannot tell whether its LEDs stay in view",
    "Sinistra stays 3° from the camera axis after Navis turns",
    "Sinistra would be 14° off the camera axis after Navis turns (at most 10°): the run will wait for you to move it into its box",
    "Another tracking command is running", "Track Test star.", "Track alf Eri.",
    "This stops tracking alf Eri. Alignment, search and injection start again from the beginning. Then track Test star.",
    # view_command.py, the page's own message list
    "Not started: tracking was switched off while it was being prepared",
    "Another command from this window is still running", "The panel is not running",
    "The state program does not answer the checks (timed out)", "The state program runs in replay mode, not test",
    "Not allowed: Panel not running: the emergency stop is not at hand; Sinistra turns 50° (at most 45°)",
    "The old star's stop could not confirm that the robots stand: nothing new started",
    "Not started: stopped from the window while it was being prepared",
    "Not started: emergency stop pressed while it was being prepared",
    "Not started: the panel stopped running while it was being prepared",
    "Started", "Stopped", "Stopped.", "refused", "The command program does not answer.",
    "star_to_fibre.py stop could not confirm every robot stands: look", "checking", "stopping the old star",
    # view_command.py: Stop of one robot and the jog (2026-12-20), and the Robots panel's own reasons
    "bad robot", "bad jog", "Moving", "Released", "Stopped Sinistra", "Stopped Navis", "Sinistra stopped from the window",
    "Navis stopped from the window", "Not started: Sinistra stopped from the window while it was being prepared",
    "Jog from this window is off: switch it on in the Robots panel",
    "Switched on", "Switched off", "Not confirmed", "bad switch", "Jog switched off",
    # the baseline limits (2026-12-21): the jog, /limits, and the state machine refusing a value
    "Sinistra is 1.36 m from Navis: further than its baseline limits (1.00-1.36 m, its board)",
    "Sinistra is 0.98 m from Navis: closer than its baseline limits (1.00-1.36 m, its board): jog it the other way",
    "Limits: 0.5 to 2.5 m, the smaller first", "The state machine does not answer", "The state machine's address cannot be read",
    "Set", "Not set: the largest distance must be at least 20 mm more than the smallest.", "Not set: give two distances in mm.",
    "Not set: the limits must be between 500 and 2500 mm.",
    "No jog: the addresses of the robots cannot be read", "No jog: no robot or no speed for it in the config",
    "Another jog is still on", "Emergency stop pressed", "Not connected",
    "Sinistra's robot control does not answer", "Sinistra's robot control did not answer the jog command",
    "Sinistra: the link to its motor board is not ok", "Sinistra is levelling or turning to its star: wait until it tracks",
    "Sinistra is in ROBOT_TRACK but not in the closed loop", "Sinistra's control loop is idle: Track starts it",
    "Sinistra is in ROBOT_RESONANCE: it cannot be jogged now", "Sinistra is in ROBOT_DISCONNECT: it cannot be jogged now",
    "Sinistra is in state 7: it cannot be jogged now", "Pupil alignment is moving Sinistra",
    "Sinistra is being moved to a distance", "Sinistra does not say how high it is", "Sinistra is at the top (40 mm)",
    "no keep-alive from the page for 1 s", "no keep-alive from the page for 1.5 s", "held for 20 s: press again",
    "emergency stop", "Stop pressed", "Track pressed", "the command program is closing", "Sinistra stopped tracking",
    "Sinistra's state changed", "Could not confirm that Sinistra stopped: look at it", "not confirmed yet",
    # view_state baseline box
    "not a number", "0.5 to 2.5 m",
]
# words that may stay as they are in Chinese: names, file names, codes
KEEP = {"Navis", "Sinistra", "Dextra", "Test", "star", "alf", "Eri", "el_dir", "star_to_fibre.py", "allow_tracking", "false",
        "view3d_config.toml", "ERROR", "GB", "mm", "Map_base", "at", "timed", "out", "replay", "test", "stop", "LED",
        "allow_jog", "ROBOT_TRACK", "ROBOT_RESONANCE", "ROBOT_DISCONNECT"}

JS = r"""
globalThis.document = { documentElement: {}, querySelectorAll: () => [] };
const m = await import(process.argv[1]);
m.setLang('zh');
const items = JSON.parse(await new Promise(r => { let s = ''; process.stdin.on('data', d => s += d); process.stdin.on('end', () => r(s)); }));
console.log(JSON.stringify(items.map(s => [s, m.known(s), m.tr(s)])));
"""


def main():
    url = "file:///" + os.path.join(VIEW, "web", "js", "i18n.js").replace("\\", "/")
    r = subprocess.run(["node", "--input-type=module", "-e", JS, url], input=json.dumps(SAMPLES), capture_output=True,
                       text=True, encoding="utf-8")
    if r.returncode != 0:
        print(r.stderr)
        sys.exit(1)
    fails = 0
    for s, known, zh in json.loads(r.stdout):
        left = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9_.'-]*", zh) if len(w) >= 2 and w not in KEEP]
        good = known and not left and zh != s
        fails += not good
        print(("PASS  " if good else "FAIL  ") + "%s\n        %s%s" % (s, zh, ("    <- still English: %s" % left) if left else ""))
    print("\n%d of %d failed" % (fails, len(SAMPLES)) if fails else "\nall %d passed" % len(SAMPLES))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
