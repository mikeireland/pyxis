"""Where each robot stands, which way it faces, where its telescope points (plan section 5). Pure arithmetic,
no network, so that it can be tested against the numbers of 9 December (tests/test_geometry.py).

World: x east, y north, z up, metres, origin where Navis's turning axis meets the ground.
Azimuth from north, growing clockwise seen from above. Direction of (A, h) = (sin A cos h, cos A cos h, sin h).
Body: +x the RC.translate forward direction, +y to its left, +z up. Heading H = azimuth of +x.
Tube: tilts only in the plane across +x. tau = signed tilt: 0 vertical, positive towards the robot's left (+y).
    altitude = 90 - |tau|;  azimuth = H - 90 when tau > 0, H + 90 when tau < 0.
"""
import math

from sky import wrap180


# ----------------------------------------------------------------- tube and heading
def tube_pointing(heading_deg, tau_deg):
    """(alt, az) of a tube tilted by tau on a robot facing heading."""
    alt = 90.0 - abs(tau_deg)
    az = heading_deg - 90.0 if tau_deg >= 0 else heading_deg + 90.0
    return alt, az % 360.0


def heading_from_pointing(az_deg, side):
    """Heading of a robot whose tube points at azimuth az, leaning to side '+' (its left) or '-'."""
    return (az_deg + 90.0 if side == "+" else az_deg - 90.0) % 360.0


def tau_from_alt(alt_deg, side):
    return (90.0 - alt_deg) * (1.0 if side == "+" else -1.0)


def lean_side(orientation_deg, zenith_angle_deg, constant_deg, tolerance_deg=20.0):
    """'+' or '-' from a solved star image, None if neither fits (plan 5.2). With tau > 0 the image orientation minus
    the position angle of the zenith is constant_deg; with tau < 0 it should be 180 deg more (inference)."""
    if constant_deg is None or orientation_deg is None or zenith_angle_deg is None:
        return None
    v = orientation_deg - zenith_angle_deg - constant_deg
    if abs(wrap180(v)) <= tolerance_deg:
        return "+"
    if abs(wrap180(v - 180.0)) <= tolerance_deg:
        return "-"
    return None


def side_from_el_dir(el_dir):
    """el_dir = -1 belongs to tau > 0 (9 December: a rising goniometer count tilts the tube further left)."""
    if el_dir in (-1, 1):
        return "+" if el_dir == -1 else "-"
    return None


def pointing_from_offsets(target_alt, target_az, st_offsets):
    """Pointing = target - offset; st_offsets = [azimuth, altitude] in arcsec (target minus pointing)."""
    return target_alt - st_offsets[1] / 3600.0, (target_az - st_offsets[0] / 3600.0) % 360.0


def on_sky_arcsec(d_az_arcsec, d_alt_arcsec, alt_deg):
    """An offset in azimuth and altitude as an angle on the sky."""
    return math.hypot(d_az_arcsec * math.cos(math.radians(alt_deg)), d_alt_arcsec)


# ----------------------------------------------------------------- wheels
def wheel_sum(steps):
    return float(steps[0]) + float(steps[1]) + float(steps[2])


def body_move_mm(d_steps, mm_per_step=0.000295):
    """(forward x, left y) in mm from changes of the three wheel counts: get_movement() of robotControllerServerFuncs.cpp."""
    c30 = math.cos(math.radians(30.0))
    x = -mm_per_step * c30 * (2.0 / 3) * d_steps[1] + mm_per_step * c30 * (2.0 / 3) * d_steps[2]
    y = -mm_per_step * (2.0 / 3) * d_steps[0] + mm_per_step * (1.0 / 3) * d_steps[1] + mm_per_step * (1.0 / 3) * d_steps[2]
    return x, y


def body_to_world(x_m, y_m, heading_deg):
    """(east, north) of a body-frame vector (forward, left)."""
    h = math.radians(heading_deg)
    return x_m * math.sin(h) - y_m * math.cos(h), x_m * math.cos(h) + y_m * math.sin(h)


# ----------------------------------------------------------------- coarse metrology (servers/libs/imageproc/src/image.cpp)
def led_angles(led1, led2, size=(1440, 1080), pix_per_rad=2202.898):
    # angle_to_center(): the centre is ((w - 1) / 2, (h - 1) / 2) = (719.5, 539.5), not (720, 540). The values the
    # state machine sent to Sinistra on 9 December (RC.receive_AlignmentError) agree with this to 0.003 mm.
    cx, cy = (size[0] - 1) / 2.0, (size[1] - 1) / 2.0
    a1 = ((led1[0] - cx) / pix_per_rad, (led1[1] - cy) / pix_per_rad)
    a2 = ((led2[0] - cx) / pix_per_rad, (led2[1] - cy) / pix_per_rad)
    return a1, a2


def led_distance_mm(a1, a2, separation_mm=90.0):
    """estimate_d(): uncorrected distance from the camera to the LEDs."""
    d = math.hypot(a1[0] - a2[0], a1[1] - a2[1])
    return separation_mm / d if d > 0 else None


def alignment_error(a1, a2, d_mm, beta, gamma, x0, alpha_c):
    """getAlignmentError(): (up/down, left/right) in mm = dlt_p (x, y). d_mm is the UNCORRECTED distance, as on
    the server. x > 0: the deputy is too low; y > 0: it is too far to the left seen from Navis."""
    r1, r2 = (-a1[1], a1[0]), (-a2[1], a2[0])          # R90
    t = (beta * a2[0] + gamma * r2[0] + (1.0 - beta) * a1[0] - gamma * r1[0],
         beta * a2[1] + gamma * r2[1] + (1.0 - beta) * a1[1] - gamma * r1[1])
    e = ((x0[0] + alpha_c[0] * d_mm) / d_mm, (x0[1] + alpha_c[1] * d_mm) / d_mm)
    return (t[0] - e[0]) * d_mm, (t[1] - e[1]) * d_mm


def deputy_bearing(cm_axis_az_deg, led_mid_y, size=(1440, 1080), pix_per_rad=2202.898):
    """Azimuth from Navis to the deputy: the image's +y is to the left seen from Navis (Navis turning 1.71 deg moved the
    LEDs 67 pixels, 9 December), so a larger y is a smaller azimuth."""
    return (cm_axis_az_deg - math.degrees((led_mid_y - (size[1] - 1) / 2.0) / pix_per_rad)) % 360.0


def deputy_place(bearing_deg, d_mm, led_behind_m=0.055, camera_m=0.0):
    """(east, north) of the deputy's turning axis: d_mm from the camera to its LEDs, the axis led_behind_m further."""
    r = camera_m + d_mm / 1000.0 + led_behind_m
    b = math.radians(bearing_deg)
    return r * math.sin(b), r * math.cos(b)


# ----------------------------------------------------------------- the ideal places (plan 5.5)
def ideal_places(star_az_deg, d_m, deputies, led_behind_m=0.055, camera_m=0.0):
    """{deputy: (east, north, heading)}: the baseline across the star's azimuth A. Sinistra at A - 90 facing A + 90
    (fixed because Navis leans one way only; on 9 December the star was south and Sinistra east); Dextra the mirror
    image (inference). d_m is the coarse metrology distance (camera to LEDs), as the state machine's goto_range."""
    out = {}
    for name in deputies:
        b = star_az_deg - 90.0 if name == "Sinistra" else star_az_deg + 90.0
        h = star_az_deg + 90.0 if name == "Sinistra" else star_az_deg - 90.0
        e, n = deputy_place(b, d_m * 1000.0, led_behind_m, camera_m)
        out[name] = (e, n, h % 360.0)
    return out


# ----------------------------------------------------------------- reach (plan 6.2, 6.3)
def common_min_alt(robots, min_target_alt=45.0):
    """Lowest altitude every robot can reach after turning its body: 90 - the smallest max tilt, and the
    control programs' own minimum (autopilot.py and star_to_fibre.py: 45 deg)."""
    tilts = [r["max_tilt_deg"] for r in robots]
    return max(min_target_alt, 90.0 - min(tilts)) if tilts else min_target_alt


def turn_to(star_az, pointing_az):
    """The control programs turn the azimuth difference wrapped to +-180 and never tip over the zenith."""
    return wrap180(star_az - pointing_az)


def minutes_left(site, ra, dec, t, limit_deg):
    """Minutes until (ra, dec) sinks below limit_deg, from the hour angle where it does (same formulas as the
    plate solver). None if it never gets that high; 0 if it is already below."""
    alt = site.altaz(ra, dec, t)[0]
    if alt < limit_deg:
        return 0.0
    d = math.radians(dec)
    c = (math.sin(math.radians(limit_deg)) - site.sin_lat * math.sin(d)) / (site.cos_lat * math.cos(d))
    if c <= -1.0:
        return None                  # always above the limit
    h_lim = math.degrees(math.acos(max(-1.0, min(1.0, c))))
    h_now = wrap180(site.lst_deg(t) - ra)
    rate = 15.0 + 0.9856473662862001 / 24.0    # deg of hour angle per hour (lst_deg: 15 per hour plus the daily term)
    return max(0.0, (h_lim - h_now) / rate * 60.0)


def path_points(a_from, a_to, step_deg=1.0):
    """(alt, az) every step_deg along the way the control program goes (both axes at once; equal parts here)."""
    d_az = wrap180(a_to[1] - a_from[1])
    d_alt = a_to[0] - a_from[0]
    n = max(1, int(math.ceil(max(abs(d_az), abs(d_alt)) / step_deg)))
    return [(a_from[0] + d_alt * i / n, (a_from[1] + d_az * i / n) % 360.0) for i in range(n + 1)]


def baseline_move_m(d_m, turn_deg):
    """How far a deputy moves around Navis when the baseline turns by turn_deg: 2 d sin(turn / 2)."""
    return 2.0 * d_m * abs(math.sin(math.radians(turn_deg) / 2.0))
