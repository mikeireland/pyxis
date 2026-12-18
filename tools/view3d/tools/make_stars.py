"""Star list for the view, from the plate solver's own bright star catalogue (servers/plate_solver/astrometry/catalogs/
brightstars.fits, 3344 stars) and its constellation lines (stellarium-constellations.c). Run once; the view then needs
neither astropy nor the network.  python tools/make_stars.py
"""
import codecs
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from links import load_config    # noqa: E402


def unescape(text):
    """The catalogue writes Greek letters as the six characters \\u03b1."""
    text = text.strip()
    try:
        return codecs.decode(text, "unicode_escape") if "\\u" in text else text
    except UnicodeDecodeError:
        return text


def main():
    from astropy.io import fits
    cfg = load_config()
    cat = os.path.join(cfg["pyxis_repo"], "servers", "plate_solver", "astrometry", "catalogs")
    with fits.open(os.path.join(cat, "brightstars.fits")) as h:
        d = h[1].data
        stars = []
        for r in d:
            n1 = [unescape(x) for x in str(r["name1"]).split(" / ") if x.strip()]
            n2 = [unescape(x) for x in str(r["name2"]).split(" / ") if x.strip()]
            name = n2[0] if n2 else (n1[0] if n1 else "HIP %d" % r["hip"])
            stars.append({"ra": round(float(r["ra"]), 5), "dec": round(float(r["dec"]), 5), "mag": round(float(r["vmag"]), 2),
                          "name": name, "also": [x for x in n2[1:] + n1 if x != name][:4], "hip": int(r["hip"])})
    stars.sort(key=lambda s: s["mag"])
    with open(os.path.join(cat, "stellarium-constellations.c"), encoding="utf-8") as f:
        c = f.read()
    pos = [float(v) for v in re.search(r"star_positions\[\] = \{([^}]*)\}", c).group(1).split(",") if v.strip()]
    lines = []
    for m in re.finditer(r"constellation_lines_\d+\[\] = \{([^}]*)\}", c):
        idx = [int(v) for v in m.group(1).split(",") if v.strip()]
        for a, b in zip(idx[0::2], idx[1::2]):
            lines.append([round(pos[2 * a], 4), round(pos[2 * a + 1], 4), round(pos[2 * b], 4), round(pos[2 * b + 1], 4)])
    out = {"source": "brightstars.fits and stellarium-constellations.c of the astrometry.net suite in the Pyxis repository (BSD)",
           "stars": stars, "lines": lines}
    path = os.path.join(HERE, "web", "data", "stars.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("%d stars, %d constellation lines -> %s (%d kB)" % (len(stars), len(lines), path, os.path.getsize(path) // 1024))


if __name__ == "__main__":
    main()
