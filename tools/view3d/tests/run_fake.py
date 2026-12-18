"""For trying the view by hand: a simulated Pyxis (world.py), a fake panel file, and view_state.py on port 8770 (or
the first argument). Ctrl-C ends it.  python tests/run_fake.py [port] [--track]"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402

port = int(next((a for a in sys.argv[1:] if a.isdigit()), 8770))
W = fakes.world()
P = fakes.FakePanel(W)
env = {"PYXIS_VIEW_PANEL_STATUS": P.path}
p = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, env)
print("fake Pyxis in %s; view on http://127.0.0.1:%d; star %s" % (W.dir, port, W.star), flush=True)
if "--track" in sys.argv:
    tool = os.path.join(fakes.CFG["pyxis_repo"], "tools", "night", "autopilot.py")     # star to fibre, by itself
    subprocess.Popen([sys.executable, "-u", tool, "run", "--target", "%.5f,%.5f" % W.star, "--name", "Test star", "--go"], env=W.env())
try:
    while True:
        time.sleep(1)
except KeyboardInterrupt:
    pass
finally:
    p.kill()
    W.stop()
