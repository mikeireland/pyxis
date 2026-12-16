"""
Is there a star on the fibre injection (FI) camera image? (2026-12-16)

FI.enable_centroiding always reports a position, also with no star in the field, so it cannot
tell whether the star has arrived. detect() looks for one compact spot inside the part of the
sensor that the collecting lens can illuminate, and says why it rejected the best candidate.

Works on the 8-bit picture of FI.getlatestimage (raw / 256). All positions are full-sensor
pixels (window offset added), like target_x / target_y in NavisFiberInjection.toml.
"""
import cv2
import numpy as np

# Field seen through the Sinistra lens (full-sensor pixels x0, x1, y0, y1): half-brightness limits of
# the room light seen through it on 2026-12-08. The search area is a little larger.
DEFAULTS = {
    "field": [584, 837, 520, 737],
    "field_margin": 20,
    "snr_min": 8.0,
    "rms_min": 0.9,      # px; a hot pixel is smaller
    "rms_max": 7.0,      # px; glows are larger
    "elong_max": 2.5,    # the edge of a glow is a ridge
    "bg_sigma": 15.0,    # px; smooth light wider than this is removed
    "peak_min": 4.0,     # 8-bit counts above the smooth light
}


def without_piezos(d, volts, piezo):
    """
    Where the spot of detection d would be with Sinistra's tip/tilt piezos in the middle of their range.
    While the tip/tilt servo (fine lock) is on it keeps the spot on the target by itself, so only this tells
    how far the telescope is off, i.e. what the piezos have to make up for. volts: X, Y; piezo: centre_V and
    px_per_V from the config. Returns a copy with x, y changed and the real place in x_seen, y_seen.
    """
    if volts is None or d["x"] is None:
        return d
    u = [v - piezo["centre_V"] for v in volts]
    m = piezo["px_per_V"]
    return dict(d, x=d["x"] - m[0][0] * u[0] - m[0][1] * u[1], y=d["y"] - m[1][0] * u[0] - m[1][1] * u[1],
                x_seen=d["x"], y_seen=d["y"])


def detect(img, offset, cfg=None):
    """
    img: 2-D 8-bit image; offset: (x, y) of its first pixel on the sensor.
    Returns {found, x, y, snr, peak, rms, elong, saturated, why}; x, y of the best candidate even
    if it was rejected (None if there is nothing to measure).
    """
    c = dict(DEFAULTS)
    c.update(cfg or {})
    out = {"found": False, "x": None, "y": None, "snr": 0.0, "peak": 0.0, "rms": 0.0, "elong": 0.0,
           "saturated": 0, "why": ""}
    h, w = img.shape
    m = c["field_margin"]
    x0, x1, y0, y1 = c["field"]
    # cut with room for the smoothing, then look for the peak only inside the field
    pad = int(2 * c["bg_sigma"])
    cx0, cx1 = max(0, int(x0 - m - offset[0]) - pad), min(w, int(x1 + m - offset[0]) + pad)
    cy0, cy1 = max(0, int(y0 - m - offset[1]) - pad), min(h, int(y1 + m - offset[1]) + pad)
    fx0, fx1 = max(cx0, int(x0 - m - offset[0])), min(cx1, int(x1 + m - offset[0]))
    fy0, fy1 = max(cy0, int(y0 - m - offset[1])), min(cy1, int(y1 + m - offset[1]))
    if fx1 - fx0 < 20 or fy1 - fy0 < 20:
        out["why"] = "the camera window does not cover the field"
        return out
    cut = img[cy0:cy1, cx0:cx1].astype(np.float32)
    # A bright spot lifts its own smooth background; clipping it first keeps the spot's contrast.
    med = cv2.blur(cut, (61, 61))
    bg = cv2.GaussianBlur(np.minimum(cut, med + 3.0), (0, 0), c["bg_sigma"])
    hp = cut - bg
    sm = cv2.GaussianBlur(hp, (0, 0), 1.5)
    view = sm[fy0 - cy0:fy1 - cy0, fx0 - cx0:fx1 - cx0]
    py, px = np.unravel_index(int(np.argmax(view)), view.shape)
    centre = float(np.median(view))
    # 8-bit rounding can make the median deviation 0 on a dark field: floor of 0.15 counts
    noise = max(1.4826 * float(np.median(np.abs(view - centre))), 0.15)
    peak_sm = float(view[py, px]) - centre
    px, py = px + fx0 - cx0, py + fy0 - cy0
    out["snr"] = peak_sm / noise
    out["x"], out["y"] = float(px + cx0 + offset[0]), float(py + cy0 + offset[1])
    b = 14
    by0, by1, bx0, bx1 = max(0, py - b), min(hp.shape[0], py + b + 1), max(0, px - b), min(hp.shape[1], px + b + 1)
    box = hp[by0:by1, bx0:bx1]
    peak = float(box[max(0, py - by0 - 2):py - by0 + 3, max(0, px - bx0 - 2):px - bx0 + 3].max())
    out["peak"] = peak
    # the pixels above 25 % of the peak that hang together with it
    mask = (box > 0.25 * peak).astype(np.uint8)
    _, lab = cv2.connectedComponents(mask, connectivity=8)
    here = lab[py - by0, px - bx0]
    if here == 0 or peak <= 0:
        out["why"] = "nothing compact"
        return out
    ys, xs = np.nonzero(lab == here)
    f = box[ys, xs].astype(np.float64)
    tot = f.sum()
    mx, my = (f * xs).sum() / tot, (f * ys).sum() / tot
    mxx, myy = (f * (xs - mx) ** 2).sum() / tot, (f * (ys - my) ** 2).sum() / tot
    mxy = (f * (xs - mx) * (ys - my)).sum() / tot
    ev = np.linalg.eigvalsh([[mxx, mxy], [mxy, myy]])
    out["rms"] = float(np.sqrt(max((mxx + myy) / 2.0, 0.0)))
    out["elong"] = float(np.sqrt(ev[1] / max(ev[0], 0.05)))
    out["x"], out["y"] = float(mx + bx0 + cx0 + offset[0]), float(my + by0 + cy0 + offset[1])
    out["saturated"] = int((img[cy0 + by0:cy0 + by1, cx0 + bx0:cx0 + bx1] >= 250).sum())
    if out["snr"] < c["snr_min"] or peak < c["peak_min"]:
        out["why"] = "too faint"
    elif out["rms"] < c["rms_min"]:
        out["why"] = "single pixel"
    elif out["rms"] > c["rms_max"] * (1.4 if out["saturated"] > 20 else 1.0):  # a saturated star looks wider
        out["why"] = "too wide"
    elif out["elong"] > c["elong_max"]:
        out["why"] = "elongated"
    else:
        out["found"] = True
    return out
