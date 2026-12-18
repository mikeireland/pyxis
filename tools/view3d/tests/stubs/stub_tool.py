import sys, time, os
L = os.environ["STUB_LOG"]
def log(t):
    open(L, "a").write("%.2f %s\n" % (time.time(), t))
what = "stop" if "stop" in sys.argv else "run"
log(what + " begin")
if what == "stop":
    time.sleep(float(os.environ.get("STUB_STOP_S", "3")))
    log("stop end"); sys.exit(int(os.environ.get("STUB_STOP_CODE", "0")))
for i in range(int(os.environ.get("STUB_RUN_S", "6"))*10):
    time.sleep(0.1)
log("run end")
