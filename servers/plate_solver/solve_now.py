"""
Solve the star tracker camera's latest image ONCE and say where the telescope points.

Stand-alone helper (2026-12-09). It does not need the plate solver server, the target server or
the state machine, sends nothing to the robot and changes nothing in the camera: it only asks
the camera server for the name of its latest image file, reads that file and runs the same
source extraction and astrometry.net solve as run_plate_solver.py.

Run it in servers/plate_solver (the astrometry paths are relative), with the Python that the
plate solver itself uses:

    python solve_now.py Navis_astrometry.toml
    python solve_now.py Sinistra_astrometry.toml --stars 10
    python solve_now.py Navis_astrometry.toml --newer-than 1796800000.0 --wait 15
    python solve_now.py Navis_astrometry.toml --image /path/to/image.fits

The result is ONE line starting with "SOLVE_NOW_JSON " followed by JSON:
  solved        true / false
  ra, dec       of the reference pixel (the pixel the tracking loop puts the target on), degrees
  alt_deg, az_deg   of that point at the time the image was written (azimuth north through east)
  stars         the brightest sources: pixel position, flux, ra/dec, alt/az, and d_az_deg /
                d_alt_deg = what the plate solver would send to the robot if that star were
                the target (target minus current pointing)
tools/night/pyxis_night.py calls this over ssh.
"""
import argparse
import json
import os
import subprocess as sp
import sys
import time

import numpy as np

sys.path.insert(0, os.getcwd())  # conversion.py and run_plate_solver.py are in the working folder

J2000_UNIX = 946728000.0  # 2000-01-01 12:00:00 UTC


def altaz_deg(ra, dec, t_unix, conversion):
    """Altitude and azimuth (degrees, azimuth north through east) at Unix time t_unix.
    Same formulas and site as conversion.toAltAz_rad, but for a given time instead of now."""
    D = (t_unix - J2000_UNIX) / 86400.0
    H = (t_unix % 86400.0) / 3600.0
    gmst = (100.46061836999999 + 0.9856473662862001 * D + 15 * H) % 360
    ha = np.radians((gmst + conversion.LON - ra) % 360)
    d = np.radians(dec)
    sin_alt = np.sin(d) * conversion.sinLAT + np.cos(d) * conversion.cosLAT * np.cos(ha)
    alt = np.arcsin(np.clip(sin_alt, -1.0, 1.0))
    cos_a = (np.sin(d) - sin_alt * conversion.sinLAT) / (np.cos(alt) * conversion.cosLAT)
    cos_a = np.clip(cos_a, -1.0, 1.0)
    az = np.arccos(cos_a) if np.sin(ha) < 0 else 2 * np.pi - np.arccos(cos_a)
    return float(np.degrees(alt)), float(np.degrees(az))


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


def latest_image(config, timeout_ms=2000):
    """Ask the camera server for its latest file name. Returns (path or None, reply text)."""
    import zmq
    ctx = zmq.Context.instance()
    s = ctx.socket(zmq.REQ)
    s.setsockopt(zmq.LINGER, 0)
    s.RCVTIMEO = timeout_ms
    s.connect("tcp://%s:%s" % (config["IP"], config["camera_port"]))
    try:
        s.send_string(config["camera_port_name"] + ".getlatestfilename")
        reply = s.recv_string().strip().strip('"')
    except Exception as error:  # no answer
        s.close()
        return None, "no answer from the camera server (%s)" % error
    s.close()
    path = os.path.join(str(config["path_to_data"]), reply)
    if not os.path.isfile(path):
        return None, reply
    return path, reply


def wait_until_written(path, settle=0.25, limit=5.0):
    """The camera may still be writing the file: wait until its size stops changing."""
    t0 = time.time()
    last = -1
    while time.time() - t0 < limit:
        size = os.path.getsize(path)
        if size == last and size > 0:
            return
        last = size
        time.sleep(settle)


def thumbnail(path, max_w=800):
    """
    A small 8-bit picture of the image, for the GUI's star picker (2026-12-09 evening).
    The image is binned by a whole number (block mean) to at most max_w pixels wide, the same
    row medians as in solve() are removed, and it is stretched (median .. 99.95 %, square root).
    Pixel (i, j) of the picture covers full-image pixels [i*binning, (i+1)*binning).
    Rows are in the order of the FITS array (row 0 first), as the stars' x/y are.
    """
    import base64
    from astropy.io import fits
    img = fits.getdata(path)[0].astype(np.float32)
    full_h, full_w = img.shape
    f = max(1, int(np.ceil(full_w / float(max_w))))
    h, w = full_h // f, full_w // f
    small = img[:h * f, :w * f].reshape(h, f, w, f).mean(axis=(1, 3))
    small -= np.median(small, axis=1, keepdims=True)
    lo = float(np.percentile(small, 50.0))
    hi = float(np.percentile(small, 99.95))
    if not hi > lo:
        hi = lo + 1.0
    x = np.sqrt(np.clip((small - lo) / (hi - lo), 0.0, 1.0))
    u8 = np.ascontiguousarray((x * 255.0).astype(np.uint8))
    return {"w": int(w), "h": int(h), "binning": int(f), "full_w": int(full_w), "full_h": int(full_h),
            "data": base64.b64encode(u8.tobytes()).decode("ascii")}


def solve(path, config, n_stars, out_dir, write_axy=None):
    import sep
    from astropy.io import fits
    import conversion
    if write_axy is None:
        import run_plate_solver as rps  # only its writeANxy(); the server part is under __main__
        write_axy = rps.writeANxy

    t_start = time.time()
    t_image = os.path.getmtime(path)
    result = {"solved": False, "image": path, "image_time": t_image,
              "ref_pix": [float(config["Astrometry"]["ref_pix_x"]), float(config["Astrometry"]["ref_pix_y"])]}

    # Same preparation as run_image() in run_plate_solver.py
    img = fits.getdata(path)[0].astype(np.float32)
    img -= np.median(img, axis=1, keepdims=True)
    bkg = sep.Background(img)
    img_sub = img - bkg
    src = sep.extract(img_sub,
                      thresh=config["SExtractor"]["thresh"],
                      err=bkg.globalrms,
                      minarea=config["SExtractor"]["minarea"],
                      filter_kernel=np.array(config["SExtractor"]["filter_kernel"]),
                      deblend_cont=config["SExtractor"]["deblend_cont"])
    src = src[np.argsort(src["flux"])[::-1]]
    result["n_sources"] = int(len(src))
    result["image_size"] = [int(img.shape[1]), int(img.shape[0])]
    if len(src) == 0:
        result["reason"] = "no sources found in the image"
        return result

    os.makedirs(out_dir, exist_ok=True)
    prefix = os.path.join(out_dir, "solve_now_%d" % os.getpid())
    ref = (config["Astrometry"]["ref_pix_x"], config["Astrometry"]["ref_pix_y"])
    write_axy(prefix, src["x"], src["y"], dim=img.T.shape,
                  depth=config["Astrometry"]["depth"],
                  scale_bounds=(config["Astrometry"]["FOV_min"], config["Astrometry"]["FOV_max"]),
                  ref_pix=ref, est_pos_flag=0)
    wcs_file = prefix + ".wcs"
    if os.path.exists(wcs_file):
        os.remove(wcs_file)
    sp.run(["./astrometry/solver/astrometry-engine", prefix + ".axy", "-c", "astrometry.cfg"],
           stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    if not os.path.exists(wcs_file):
        result["reason"] = "astrometry.net found no match for these %d sources" % len(src)
        # pixel positions only, so that the GUI can still mark what was found
        result["stars"] = [{"x": round(float(r["x"]), 1), "y": round(float(r["y"]), 1),
                            "flux": float(r["flux"]), "peak": float(r["peak"])}
                           for r in src[:max(0, n_stars)]]
        try:
            os.remove(prefix + ".axy")
        except OSError:
            pass
        return result

    info = {}
    for line in sp.getoutput("./astrometry/util/wcsinfo %s" % wcs_file).splitlines():
        parts = line.split()
        if len(parts) == 2:
            info[parts[0]] = parts[1]
    ra, dec = float(info["crval0"]), float(info["crval1"])
    alt, az = altaz_deg(ra, dec, t_image, conversion)
    result.update({
        "solved": True, "ra": ra, "dec": dec, "alt_deg": alt, "az_deg": az,
        "ref_pix": [float(ref[0]), float(ref[1])],
        "orientation_deg": float(info.get("orientation", "nan")),
        "pixscale_arcsec": float(info.get("pixscale", "nan")),
        "field_deg": [float(info.get("fieldw", "nan")), float(info.get("fieldh", "nan"))],
        "field_units": info.get("fieldunits", ""),
    })

    # Sky position of the brightest sources. The .axy file holds sep's pixel numbers as they are,
    # and the WCS that comes back maps exactly those numbers (origin=1 below means "use the
    # numbers as written", it matches CRPIX = ref_pix giving CRVAL).
    stars = []
    try:
        from astropy.wcs import WCS
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wcs = WCS(fits.getheader(wcs_file))
            top = src[:max(0, n_stars)]
            sky = wcs.all_pix2world(np.column_stack([top["x"], top["y"]]), 1)
        for row, (s_ra, s_dec) in zip(top, sky):
            s_alt, s_az = altaz_deg(float(s_ra), float(s_dec), t_image, conversion)
            stars.append({
                "x": round(float(row["x"]), 1), "y": round(float(row["y"]), 1),
                "flux": float(row["flux"]), "peak": float(row["peak"]),
                "ra": float(s_ra), "dec": float(s_dec),
                "alt_deg": s_alt, "az_deg": s_az,
                "d_az_deg": wrap180(s_az - az), "d_alt_deg": s_alt - alt,
            })
    except Exception as error:
        result["stars_error"] = repr(error)
    result["stars"] = stars
    result["solve_s"] = round(time.time() - t_start, 2)
    for ext in (".axy", ".wcs"):
        try:
            os.remove(prefix + ext)
        except OSError:
            pass
    return result


def main():
    parser = argparse.ArgumentParser(description="Solve the star tracker's latest image once.")
    parser.add_argument("config", help="plate solver config, e.g. Navis_astrometry.toml")
    parser.add_argument("--image", help="solve this FITS file instead of asking the camera")
    parser.add_argument("--stars", type=int, default=8, help="how many of the brightest sources to list")
    parser.add_argument("--newer-than", type=float, default=0.0,
                        help="only accept an image written after this Unix time")
    parser.add_argument("--wait", type=float, default=10.0, help="seconds to wait for such an image")
    args = parser.parse_args()

    import pytomlpp
    with open(args.config, "rb") as f:
        config = pytomlpp.load(f)

    out = {"solved": False, "config": args.config, "now": time.time()}
    try:
        if args.image:
            path, reply = args.image, args.image
            if not os.path.isfile(path):
                path = None
        else:
            deadline = time.time() + max(0.0, args.wait)
            while True:
                path, reply = latest_image(config)
                if path is not None and os.path.getmtime(path) > args.newer_than:
                    break
                if time.time() >= deadline:
                    if path is not None:
                        out["reason"] = ("no image newer than asked for: the latest one, %s, is %.1f s old"
                                         % (reply, time.time() - os.path.getmtime(path)))
                    path = None
                    break
                time.sleep(0.25)
        if path is None:
            out.setdefault("reason", "no image file: the camera's latest file name is '%s'" % reply)
            out["camera_reply"] = reply
        else:
            wait_until_written(path)
            out.update(solve(path, config, args.stars, "output_solve_now"))
            out["image_age_s"] = round(time.time() - out["image_time"], 1)
    except Exception as error:
        out["reason"] = "error: %r" % (error,)
    print("SOLVE_NOW_JSON " + json.dumps(out))


if __name__ == "__main__":
    main()
