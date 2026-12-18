"""Drives the page in a headless Chrome through the DevTools protocol, for the page tests (no Playwright on this
laptop). Chrome gets its own empty profile in a temporary folder and is closed at the end.

    with Page("http://127.0.0.1:8770/") as p:
        p.wait_for("window.PYXIS && window.PYXIS.frame")
        p.eval("document.getElementById('stage').textContent")
        p.shot("out.png")
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

CHROME = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
          "/usr/bin/google-chrome", "/usr/bin/chromium"]          # Linux: the tests of the aggressive-optimisation branch


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class _WS:
    """A minimal blocking WebSocket client (enough for the DevTools protocol on 127.0.0.1)."""

    def __init__(self, url):
        import hashlib  # noqa: F401
        host_port, path = url[len("ws://"):].split("/", 1)
        host, port = host_port.split(":")
        self.s = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host_port, key))
        self.s.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("websocket refused: %r" % head[:200])
        self.buf = b""

    def send(self, text):
        data = text.encode()
        n = len(data)
        hdr = bytearray([0x81])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += n.to_bytes(2, "big")
        else:
            hdr.append(0x80 | 127)
            hdr += n.to_bytes(8, "big")
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        parts = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = int.from_bytes(self._read(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read(8), "big")
            data = self._read(n)
            parts += data
            if b0 & 0x80:
                return parts.decode("utf-8", "replace")

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


class Page:
    def __init__(self, url, width=1366, height=768, headless=True, gpu=False, extra=(), lang="en"):
        # the tests read the English page, whatever the window was set to (lang=None: as the window was set)
        if lang and "lang=" not in url:
            url += ("&" if "?" in url else "?") + "lang=" + lang
        self.url = url
        self.width, self.height = width, height
        self.headless = headless
        self.gpu = gpu          # headless, but drawing on the graphics card (as the real window does), not in software
        self.extra = list(extra)

    def __enter__(self):
        exe = next(c for c in CHROME if os.path.exists(c))
        self.profile = tempfile.mkdtemp(prefix="view3d_chrome_")
        self.port = _free_port()
        mode = (["--headless=new", "--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"] if self.headless and self.gpu else
                ["--headless=new", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] if self.headless else [])
        self.proc = subprocess.Popen([exe, "--remote-debugging-port=%d" % self.port,
                                      "--user-data-dir=" + self.profile, "--no-first-run", "--no-default-browser-check",
                                      "--disable-extensions", "--window-size=%d,%d" % (self.width, self.height)] + mode + self.extra +
                                     (["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else []) + ["about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while True:
            try:
                tabs = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/json" % self.port, timeout=2).read())
                page = next(t for t in tabs if t.get("type") == "page")
                break
            except Exception:
                if time.time() - t0 > 20:
                    raise
                time.sleep(0.2)
        self.ws = _WS(page["webSocketDebuggerUrl"])
        self.n = 0
        self.console = []
        self.call("Runtime.enable")
        self.call("Page.enable")
        if self.headless:
            self.call("Emulation.setDeviceMetricsOverride", width=self.width, height=self.height, deviceScaleFactor=1, mobile=False)
        self.goto(self.url)
        return self

    def __exit__(self, *a):
        try:
            self.ws.close()
        finally:
            self.proc.kill()
            try:
                self.proc.wait(5)
            except Exception:
                pass
            shutil.rmtree(self.profile, ignore_errors=True)

    def call(self, method, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("method") == "Runtime.consoleAPICalled":
                self.console.append(" ".join(str(a.get("value", a.get("description", ""))) for a in m["params"]["args"]))
            elif m.get("method") == "Runtime.exceptionThrown":
                d = m["params"]["exceptionDetails"]
                self.console.append("EXCEPTION " + str(d.get("exception", {}).get("description", d.get("text"))))
            if m.get("id") == my:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})

    def goto(self, url):
        self.call("Page.navigate", url=url)

    def eval(self, expr, await_promise=True):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=await_promise)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r["result"].get("value")

    def wait_for(self, expr, timeout=20, every=0.2):
        t0 = time.time()
        wrapped = "(() => { const v = (%s); return (v && typeof v === 'object') ? true : v; })()" % expr
        while True:
            try:
                v = self.eval(wrapped)
            except RuntimeError:
                v = None
            if v:
                return v
            if time.time() - t0 > timeout:
                raise TimeoutError(expr)
            time.sleep(every)

    def shot(self, path):
        r = self.call("Page.captureScreenshot", format="png")
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
        return path

    def click(self, x, y):
        for t in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)

    def move(self, x, y):
        self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
