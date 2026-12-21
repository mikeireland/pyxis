"""Looking a star up by its name when the local list (web/data/stars.json) does not have it (2026-12-21, Shan: "the
local list first, the internet as the fallback").

The state program asks this in a thread when the page asks for a name (a WebSocket message {"type": "lookup"}); it
never sends anything to the robots. In turn:

1. the stars looked up before (lookups.json beside the config, kept between starts; not in git): found again without the internet,
   so a star looked up in the afternoon can be chosen at night on a network that has none;
2. SIMBAD, the three servers of gui/classes/simbad_mirror.py (the GUI's Target tab and star_to_fibre.py use it too) in
   turn, the one that answered last time first (2026-12-21: kept on disk; else the South African one first), each for at most PER_SERVER_S and all together TOTAL_S (2026-12-21:
   simbad_mirror.run itself has no limit that holds). Before that, a quick look (at most CONNECT_S) whether any of
   them can be reached at all, so that a network without the internet says so in 2 s.

What SIMBAD gives (ICRS, J2000, degrees, as the local list) is compared with the local list: a star of the list within
MATCH_ARCSEC is given back as that star (its name, magnitude and other names), with the name typed and the one SIMBAD
knows it by among its other names.

The answer: {"ok": True, "star": {...}, "from": "simbad"|"saved"|"local", "server": ...} or {"ok": False, "why": ...,
"detail": ...}, why one of: "empty" (no name), "not_found" (SIMBAD answered: no such object), "offline" (no SIMBAD server
could be reached), "servers" (they could be reached, but none gave an answer in time: an error such as 404, or none;
"detail" says which), "failed" (they answered, but not with coordinates), "no_astroquery". The page makes the words.

With the dry run and the tests (--fake), PYXIS_VIEW_FAKE_SIMBAD names a JSON file {name: {"ra", "dec", "main_id",
"mag"}} used instead of SIMBAD, or is "offline": no network is touched then.
"""
import json
import math
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))

CONNECT_S = 2.0          # the quick look whether any SIMBAD server can be reached
MATCH_ARCSEC = 30.0      # this close to a star of the local list: it is that star
MAX_NAME = 60            # view_command.py keeps 60 characters of a name
PER_SERVER_S = 8.0       # one SIMBAD server: an answer within this, or the next one is asked
TOTAL_S = 25.0           # all of them together; with CONNECT_S well below the page's 45 s (main.js LOOKUP_WAIT_S)


def norm(name):
    """The key of a name: case and runs of spaces do not matter ("alf  cma" = "Alf CMa")."""
    return " ".join(str(name).split()).lower()


def sep_arcsec(ra1, dec1, ra2, dec2):
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 3600.0


def _number(v):
    """A float from a table cell, None for a masked or missing one."""
    try:
        import numpy as np
        if v is None or np.ma.is_masked(v):
            return None
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def from_table(table):
    """(ra_deg, dec_deg, main_id, mag_V) from astroquery's SIMBAD table (new: degrees; older: "01 37 42.8")."""
    low = {c.lower(): c for c in table.colnames}
    ra, dec = table[low["ra"]][0], table[low["dec"]][0]
    if not isinstance(_number(ra), float) and " " in str(ra):
        from astropy.coordinates import SkyCoord
        p = SkyCoord(str(ra), str(dec), unit=("hourangle", "deg"))
        ra, dec = p.ra.deg, p.dec.deg
    ra, dec = _number(ra), _number(dec)
    if ra is None or dec is None:
        raise ValueError("no coordinates in the reply")
    main_id = None
    for k in ("main_id",):
        if k in low:
            main_id = table[low[k]][0]
            if isinstance(main_id, bytes):
                main_id = main_id.decode("utf-8", "replace")
            main_id = " ".join(str(main_id).split()) or None
    mag = None
    for k in ("v", "flux_v", "flux(v)"):
        if k in low:
            mag = _number(table[low[k]][0])
            break
    return ra % 360.0, dec, main_id, mag


class Lookup:
    def __init__(self, cfg, stars, fake=False):
        self.cfg = cfg
        self.stars = stars
        # a simulated Pyxis keeps its lookups in memory only, unless PYXIS_VIEW_LOOKUPS names a file (the tests)
        self.path = os.environ.get("PYXIS_VIEW_LOOKUPS") or (None if fake else os.path.join(
            os.path.dirname(cfg.get("_path") or os.path.join(HERE, "x")), "lookups.json"))
        self.fake = os.environ.get("PYXIS_VIEW_FAKE_SIMBAD") if fake else None
        self.lock = threading.Lock()
        self.saved = self._load()

    # ------------------------------------------------------------------ lookups.json
    def _load(self):
        if not self.path:
            return {}
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return {k: v for k, v in d.items() if isinstance(v, dict) and "ra" in v and "dec" in v}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self):
        if not self.path:
            return
        try:
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.saved, f, indent=1, ensure_ascii=False)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass                      # not kept: it is looked up again next time

    def known(self):
        """The stars looked up before, as the page's star list has them (for its name list)."""
        with self.lock:
            return [self._star(v) for v in self.saved.values() if not v.get("local")]

    def _star(self, v):
        """A star as the page's list has them, and how it was found ("looked_up"). Found in SIMBAD but in the local
        list too ("local": its name there): the local star, with the name that was typed among its other names."""
        info = {"server": v.get("server"), "t": v.get("t"), "main_id": v.get("main_id"), "typed": v.get("name")}
        if v.get("local"):
            for s in self.stars:
                if s.get("name") == v["local"]:
                    star = dict(s)
                    star["also"] = list(s.get("also") or []) + [n for n in (v.get("name"), v.get("main_id"))
                                                                  if n and n != s.get("name") and n not in (s.get("also") or [])]
                    star["looked_up"] = dict(info, local=True)
                    return star
        also = [n for n in [v.get("main_id")] if n and norm(n) != norm(v.get("name"))]
        return {"ra": v["ra"], "dec": v["dec"], "name": v["name"], "mag": v.get("mag"), "also": also, "looked_up": info}

    # ------------------------------------------------------------------ the local list
    def local_near(self, ra, dec):
        best, d_best = None, MATCH_ARCSEC
        for s in self.stars:
            try:
                d = sep_arcsec(ra, dec, float(s["ra"]), float(s["dec"]))
            except (KeyError, TypeError, ValueError):
                continue
            if d <= d_best:
                best, d_best = s, d
        return best

    # ------------------------------------------------------------------ SIMBAD
    def _reachable(self, servers):
        """True if one of the servers takes a connection within CONNECT_S (all tried at once). Behind a proxy
        (HTTPS_PROXY set) this says nothing: True."""
        if any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")):
            return True
        ok, done = threading.Event(), threading.Semaphore(0)

        def one(host):
            try:
                socket.create_connection((host, 443), timeout=CONNECT_S).close()
                ok.set()
            except OSError:
                pass
            done.release()
        for h in servers:
            threading.Thread(target=one, args=(h,), daemon=True).start()
        end = time.monotonic() + CONNECT_S + 0.5
        for _ in servers:            # True at the first that connects; False once all have failed, or at the end
            if not done.acquire(timeout=max(0.0, end - time.monotonic())):
                break
            if ok.is_set():
                return True
        return ok.is_set()

    def _simbad(self, name):
        """(ra, dec, main_id, mag, server); raises LookupFailed."""
        if self.fake == "offline":
            raise LookupFailed("offline", "PYXIS_VIEW_FAKE_SIMBAD=offline")
        if self.fake:
            try:
                with open(self.fake, encoding="utf-8") as f:
                    d = {norm(k): v for k, v in json.load(f).items()}
            except (OSError, ValueError) as e:
                raise LookupFailed("failed", str(e))
            v = d.get(norm(name))
            if not v:
                raise LookupFailed("not_found", "")
            return float(v["ra"]) % 360.0, float(v["dec"]), v.get("main_id") or name, v.get("mag"), "fake"
        try:
            sys.path.insert(0, os.path.join(self._repo(), "gui", "classes"))
            import simbad_mirror
            import astroquery.simbad  # noqa: F401
        except ImportError as e:
            raise LookupFailed("no_astroquery", str(e))
        if not self._reachable(simbad_mirror.SERVERS):
            raise LookupFailed("offline", "no SIMBAD server answers (%s)" % ", ".join(simbad_mirror.SERVERS))

        def fields(simbad):
            try:
                simbad.add_votable_fields("V")
            except Exception:
                simbad.add_votable_fields("flux(V)")
        table, server = self._ask_servers(simbad_mirror.order(), lambda simbad: simbad.query_object(name), fields,
                                          simbad_mirror.remember)
        if table is None or len(table) == 0:
            raise LookupFailed("not_found", server)
        try:
            ra, dec, main_id, mag = from_table(table)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            raise LookupFailed("failed", "%s; columns: %s" % (e, ", ".join(table.colnames)))
        return ra, dec, main_id or name, mag, server

    def _ask_servers(self, servers, call, configure, remember):
        """(table, server): simbad_mirror.run's servers in turn (2026-12-21: in simbad_mirror.order(): the one that
        answered last time first, kept on disk by remember(server), else the South African mirror first), but each given
        at most PER_SERVER_S and all of them TOTAL_S (2026-12-21, on the desktop: the main server answered 404 and both
        mirrors hung; simbad_mirror.run took 83-91 s, as astroquery's timeout does not hold for these queries). A
        server that raises (a 404 too) is left at once for the next. A query given up goes on in its thread, unused."""
        from astroquery.simbad import Simbad
        order = list(servers)
        deadline = time.monotonic() + TOTAL_S
        errors = []
        for server in order:
            left = deadline - time.monotonic()
            if left < 1.0:
                errors.append("%s: not tried (%.0f s used up)" % (server, TOTAL_S))
                continue
            budget = min(PER_SERVER_S, left)
            box = {}

            def work(server=server, box=box):
                try:
                    simbad = Simbad(timeout=int(PER_SERVER_S), simbad_server=server)
                    try:
                        configure(simbad)
                    except Exception:
                        pass
                    box["table"] = call(simbad)
                except Exception as e:      # a 404, a refused connection, a reply that is not a table
                    box["error"] = e
            t0 = time.monotonic()
            th = threading.Thread(target=work, daemon=True, name="simbad " + server)
            th.start()
            th.join(budget)
            if th.is_alive():
                errors.append("%s: no answer in %.0f s" % (server, budget))
                continue
            if "error" in box:
                text = (str(box["error"]).splitlines() or [type(box["error"]).__name__])[0][:120]
                errors.append("%s: %s (%.1f s)" % (server, text, time.monotonic() - t0))
                continue
            remember(server)
            return box.get("table"), server
        raise LookupFailed("servers", "; ".join(errors))

    def _repo(self):
        repo = self.cfg.get("pyxis_repo") or os.path.join(HERE, "..", "..")
        return repo if os.path.isabs(repo) else os.path.normpath(os.path.join(HERE, repo))

    # ------------------------------------------------------------------ the one call
    def find(self, name):
        name = " ".join(str(name or "").split())[:MAX_NAME]
        if not name:
            return {"ok": False, "why": "empty", "detail": ""}
        key = norm(name)
        with self.lock:
            v = self.saved.get(key)
        if v:
            return {"ok": True, "star": self._star(v), "from": "saved", "server": v.get("server")}
        try:
            ra, dec, main_id, mag, server = self._simbad(name)
        except LookupFailed as e:
            return {"ok": False, "why": e.why, "detail": e.detail}
        local = self.local_near(ra, dec)
        # SIMBAD's spelling of the same name ("HD 49798" for "hd 49798", "NAME Pyxis X" for "pyxis x"), else as typed
        bare = main_id[5:] if main_id and main_id.startswith("NAME ") else main_id
        if bare and norm(bare) == key:
            name = " ".join(bare.split())
        v = {"name": name, "main_id": main_id, "ra": round(ra, 6), "dec": round(dec, 6),
             "mag": None if mag is None else round(float(mag), 2), "server": server, "t": round(time.time())}
        if local is not None:
            v["local"] = local["name"]
        with self.lock:
            self.saved[key] = v
            self._save()
        return {"ok": True, "star": self._star(v), "from": "local" if local is not None else "simbad", "server": server}


class LookupFailed(Exception):
    def __init__(self, why, detail):
        super().__init__(why)
        self.why = why
        self.detail = str(detail)[:300]
