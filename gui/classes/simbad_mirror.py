"""SIMBAD queries that fall back to the mirrors when one server is down.

Local fix 2026-12-09 (night): on 2026-12-09 the main SIMBAD server (CDS, Strasbourg)
answered 404 to every query and the Harvard mirror timed out, while the South African
mirror worked. The GUI only ever used the main server, so the Target tab could not look
up any star. Now the servers are tried in turn and the one that worked is used first
next time.

2026-12-21 (Shan): the South African mirror first (it was the one that worked on 9 December), and the server that
answered last is kept on disk (GOOD_FILE, in the user's home; PYXIS_SIMBAD_GOOD_FILE for another place), so that it is
tried first after a restart too, by every program that uses this (the GUI, star_to_fibre.py, the 3-D view's lookup).
"""
import os
import time

SERVERS = ["simbad.idia.ac.za", "simbad.cds.unistra.fr", "simbad.harvard.edu"]
TIMEOUT_S = 10
GOOD_FILE = os.path.join(os.path.expanduser("~"), ".pyxis", "simbad_server.txt")

_good = None  # server that answered last time (None: not read from GOOD_FILE yet)


def _path():
    return os.environ.get("PYXIS_SIMBAD_GOOD_FILE") or GOOD_FILE


def good():
    """The server that answered last, here or in another program (GOOD_FILE), or None."""
    global _good
    if _good is None:
        try:
            with open(_path(), encoding="utf-8") as f:
                _good = f.read().strip() or ""
        except OSError:
            _good = ""
    return _good or None


def remember(server):
    """server answered: tried first from now on, also after a restart. A file that cannot be written changes nothing."""
    global _good
    _good = server
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".new", "w", encoding="utf-8") as f:
            f.write(server + "\n")
        os.replace(_path() + ".new", _path())
    except OSError:
        pass


def forget():
    """For tests: read GOOD_FILE again next time."""
    global _good
    _good = None


def order(servers=None):
    """servers (default SERVERS) in the order to try them: the one that answered last first."""
    servers = list(SERVERS if servers is None else servers)
    g = good()
    return ([g] if g in servers else []) + [s for s in servers if s != g]


def _order():
    return order()


def run(call, configure=None):
    """call(simbad) -> result, tried on each server until one does not raise.

    configure(simbad) is applied to each new Simbad instance (e.g. add_votable_fields);
    an exception in it is ignored. Returns (result, server). Raises RuntimeError with the
    reason from every server when all of them fail.
    """
    from astroquery.simbad import Simbad
    errors = []
    for server in _order():
        t0 = time.time()
        try:
            simbad = Simbad(timeout=TIMEOUT_S, simbad_server=server)
            if configure is not None:
                try:
                    configure(simbad)
                except Exception:
                    pass
            result = call(simbad)
        except Exception as error:
            errors.append("%s: %s (%.1f s)" % (server, str(error).splitlines()[0][:120], time.time() - t0))
            continue
        remember(server)
        return result, server
    raise RuntimeError("all SIMBAD servers failed - " + "; ".join(errors))
