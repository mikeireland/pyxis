"""SIMBAD queries that fall back to the mirrors when one server is down.

Local fix 2026-12-09 (night): on 2026-12-09 the main SIMBAD server (CDS, Strasbourg)
answered 404 to every query and the Harvard mirror timed out, while the South African
mirror worked. The GUI only ever used the main server, so the Target tab could not look
up any star. Now the servers are tried in turn and the one that worked is used first
next time.
"""
import time

SERVERS = ["simbad.cds.unistra.fr", "simbad.idia.ac.za", "simbad.harvard.edu"]
TIMEOUT_S = 10

_good = None  # server that answered last time


def _order():
    if _good in SERVERS:
        return [_good] + [s for s in SERVERS if s != _good]
    return list(SERVERS)


def run(call, configure=None):
    """call(simbad) -> result, tried on each server until one does not raise.

    configure(simbad) is applied to each new Simbad instance (e.g. add_votable_fields);
    an exception in it is ignored. Returns (result, server). Raises RuntimeError with the
    reason from every server when all of them fail.
    """
    global _good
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
        _good = server
        return result, server
    raise RuntimeError("all SIMBAD servers failed - " + "; ".join(errors))
