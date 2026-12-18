"""The numbers of plan 5.6 (9 December, Achernar), and a few made-up cases. Run: python tests/test_geometry.py"""
import calendar
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import geometry as g                     # noqa: E402
from sky import Site, wrap180            # noqa: E402

site = Site()
ACH = (24.4285, -57.2368)
SIN = {"beta": 0.7, "gamma": 0.0, "x0": [48.66, 55.98], "alpha_c": [-0.0079, -0.0265]}
fails = []


def aedt(text):
    return calendar.timegm(time.strptime("2026-12-09 " + text, "%Y-%m-%d %H:%M:%S")) - 11 * 3600


def check(ok, what):
    print("%s  %s" % ("PASS" if ok else "FAIL", what))
    if not ok:
        fails.append(what)


def near(a, b, tol):
    return abs(a - b) <= tol


# --- altitude and azimuth, the plate solver's formulas
alt, az = site.altaz(31.151, -52.893, aedt("20:56:53"))
check(near(alt, 69.57, 0.01) and near(az, 153.87, 0.01), "20:56:53 Sinistra's first solved image: alt %.3f az %.3f" % (alt, az))
alt, az = site.altaz(*ACH, aedt("21:30:00"))
check(near(alt, 68.08, 0.01) and near(az, 180.38, 0.01), "21:30:00 Achernar: alt %.3f az %.3f" % (alt, az))
alt, az = site.altaz(*ACH, aedt("21:46:50"))
check(near(alt, 67.88, 0.01) and near(az, 186.45, 0.01), "21:46:50 Achernar: alt %.3f az %.3f" % (alt, az))

# --- pointing from offsets, heading from it (tau > 0: heading = azimuth + 90)
t = aedt("21:46:53")
talt, taz = site.altaz(*ACH, t)
palt, paz = g.pointing_from_offsets(talt, taz, [1249.6, 211.7])
h = g.heading_from_pointing(paz, "+")
check(near(palt, 67.82, 0.02) and near(paz, 186.12, 0.02) and near(h, 276.1, 0.02),
      "21:46:53 Sinistra points at alt %.3f az %.3f, heading %.2f" % (palt, paz, h))
check(g.tube_pointing(h, g.tau_from_alt(palt, "+")) == (palt, paz) or
      (near(g.tube_pointing(h, g.tau_from_alt(palt, "+"))[0], palt, 1e-9) and near(g.tube_pointing(h, g.tau_from_alt(palt, "+"))[1], paz, 1e-9)),
      "tube_pointing() undoes heading_from_pointing()")

# --- coarse metrology: the LEDs at 21:46:49 (the plan says 21:46:50; led_positions.txt has this pair at :49)
a1, a2 = g.led_angles((686.91, 574.29), (835.63, 576.89))
d_raw = g.led_distance_mm(a1, a2)
d_mm = d_raw * 1.023
ud, lr = g.alignment_error(a1, a2, d_raw, **SIN)
check(near(d_raw, 1332.9, 0.1) and near(d_mm, 1363.6, 0.1), "distance %.1f mm, corrected %.1f mm" % (d_raw, d_mm))
# The plan expected +1.19 / +4.84 mm with the image centre at (720, 540); image.cpp uses (719.5, 539.5), and what the
# state machine really sent to Sinistra at 21:46:49 was RC.receive_AlignmentError 5.142, 1.496 (FSM_to_Sinistra log).
check(near(ud, 5.142, 0.01) and near(lr, 1.496, 0.01), "alignment error up/down %+.3f, left/right %+.3f mm (sent that second: 5.142, 1.496)" % (ud, lr))

# --- where Sinistra stands, with Navis pointing at azimuth 186.08
cm_axis = 186.08 - 89.1
b = g.deputy_bearing(cm_axis, (574.29 + 576.89) / 2.0)
e, n = g.deputy_place(b, d_mm)
check(near(b, 96.1, 0.2) and near(e, 1.41, 0.01) and near(n, -0.15, 0.01), "Sinistra at bearing %.2f: east %.3f m, north %.3f m" % (b, e, n))

# --- Navis turns 21:38:27 -> 21:38:35: Sinistra must stay where it is on the ground
places = []
for when, off_az_rad, leds in (("21:38:27", 0.028920344875834836, ((684.29, 558.07), (832.53, 560.57))),
                               ("21:38:35", -1.8036555760048145e-05, ((710.40, 624.72), (858.39, 626.99)))):
    tt = aedt(when)
    ta, tz = site.altaz(*ACH, tt)
    navis_az = (tz - math.degrees(off_az_rad)) % 360.0
    a1, a2 = g.led_angles(*leds)
    d = g.led_distance_mm(a1, a2) * 1.023
    b = g.deputy_bearing(navis_az - 89.1, (leds[0][1] + leds[1][1]) / 2.0)
    places.append((navis_az,) + g.deputy_place(b, d))
moved = math.hypot(places[1][1] - places[0][1], places[1][2] - places[0][2])
turned = wrap180(places[1][0] - places[0][0])
check(abs(turned) > 1.5 and moved < 0.03, "Navis turned %.2f deg, Sinistra moved %.1f cm on the ground" % (turned, 100 * moved))

# --- lean side: orientation minus the zenith's position angle (Sinistra 89.29 on 9 December)
q = site.zenith_angle_deg(palt, paz, t)
check(g.lean_side(89.29 + q, q, 89.29) == "+" and g.lean_side(89.29 + q + 180, q, 89.29) == "-" and g.lean_side(89.29 + q + 90, q, 89.29) is None,
      "lean side +, - and unknown")
check(g.side_from_el_dir(-1) == "+" and g.side_from_el_dir(1) == "-", "el_dir -1 is the left side")

# --- the other side, made up: a tube leaning right points at heading + 90
check(g.tube_pointing(0.0, -20.0) == (70.0, 90.0) and g.tube_pointing(0.0, 20.0) == (70.0, 270.0), "tau < 0 looks to the right")
check(near(g.heading_from_pointing(90.0, "-"), 0.0, 1e-9), "and back")

# --- ideal places: star south, Sinistra east facing west
ip = g.ideal_places(180.0, 1.3, ["Sinistra", "Dextra"])
check(near(ip["Sinistra"][0], 1.355, 0.001) and near(ip["Sinistra"][1], 0.0, 1e-6) and near(ip["Sinistra"][2], 270.0, 1e-9),
      "ideal Sinistra (star south, 1.3 m): east %.3f, heading %.0f" % (ip["Sinistra"][0], ip["Sinistra"][2]))
check(near(ip["Dextra"][0], -1.355, 0.001) and near(ip["Dextra"][2], 90.0, 1e-9), "ideal Dextra: the mirror image")

# --- time left: 21:30 Achernar, 239 min to 45 deg and 163 min to 55 deg (plan 6.3), within 1 minute
t = aedt("21:30:00")
m45, m55 = g.minutes_left(site, *ACH, t, 45.0), g.minutes_left(site, *ACH, t, 55.0)
s45, s55 = site.minutes_above(*ACH, t, 45.0), site.minutes_above(*ACH, t, 55.0)
check(near(m45, 239, 1.0) and near(m55, 163, 1.0) and near(m45, s45, 1.0) and near(m55, s55, 1.0),
      "time left: %.1f / %.1f min (minute steps: %d / %d)" % (m45, m55, s45, s55))

# --- wheels: a pure turn moves nothing; +y is to the left
check(g.body_move_mm([1000, 1000, 1000]) == (0.0, 0.0), "equal wheel counts: a turn on the spot")
x, y = g.body_move_mm([-13494, 6747, 6747])          # 8 December: Sinistra +y 4 mm moved the wheels like this
check(near(y, 3.98, 0.05) and near(x, 0.0, 1e-9), "wheels of the +4 mm sideways test: %.2f mm left" % y)
e, n = g.body_to_world(0.0, 1.0, 270.0)              # facing west, left is south
check(near(e, 0.0, 1e-9) and near(n, -1.0, 1e-9), "left of a robot facing west is south")

check(near(g.baseline_move_m(1.3, 20.0), 0.4515, 0.001), "1.3 m, 20 deg: the deputy moves %.2f m" % g.baseline_move_m(1.3, 20.0))

print("\n%d failures" % len(fails))
sys.exit(1 if fails else 0)
