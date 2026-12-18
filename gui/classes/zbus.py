"""
Same file as tools/night/zbus.py (copied here so that the state machine needs nothing outside gui/).

Many request/reply conversations at once, on one I/O thread (aggressive-optimisation branch, 2026-12-18).

Every Pyxis server is a ZeroMQ REP socket that answers one text command with one text reply. The old clients ask them
one after the other with a blocking REQ socket each: a server that does not answer holds everybody else up for the
whole timeout. Here one thread owns all the REQ sockets and a zmq.Poller over them, so

  - requests to different servers are in flight at the same time: a round of N questions takes the slowest answer,
    not the sum of all answers, and a dead server costs nobody else anything;
  - at most one request per server is in flight (that is what REQ allows); the next one waits in a queue;
  - a request that is not answered in time gets None, and its socket is thrown away and made again on the next
    request (the "lazy pirate" pattern): a late answer can never be taken for the answer to the next question;
  - the time limit counts from the moment of asking: a request that waited its whole time behind a slow one (a camera
    connecting) is never sent, so no pile of stale questions builds up in a busy server;
  - counters: requests, replies, timeouts, bytes, latency.

    bus = Bus()
    reply = bus.ask("127.0.0.1:4100", "RC.status", 1.0)                 # blocking, from any thread
    reply = await bus.aask("127.0.0.1:4100", "RC.status", 1.0)          # from asyncio
    replies = bus.ask_many([(ep, cmd, timeout), ...])                    # all at once, blocking

The thread is a daemon; bus.close() ends it. Only pyzmq and the standard library.
"""
import asyncio
import collections
import concurrent.futures
import itertools
import threading
import time

import zmq


class Stats(object):
    __slots__ = ("requests", "replies", "timeouts", "expired", "bytes_out", "bytes_in", "lat_sum", "lat_max", "by_endpoint")

    def __init__(self):
        self.requests = self.replies = self.timeouts = self.expired = self.bytes_out = self.bytes_in = 0
        self.lat_sum = self.lat_max = 0.0
        self.by_endpoint = collections.defaultdict(lambda: [0, 0, 0.0])     # replies, timeouts, last latency

    def as_dict(self):
        return {"requests": self.requests, "replies": self.replies, "timeouts": self.timeouts, "expired": self.expired,
                "bytes_out": self.bytes_out, "bytes_in": self.bytes_in,
                "mean_latency_ms": round(1000.0 * self.lat_sum / max(self.replies, 1), 2),
                "max_latency_ms": round(1000.0 * self.lat_max, 1)}


class _Endpoint(object):
    __slots__ = ("address", "socket", "queue", "current", "sent_at", "deadline")

    def __init__(self, address):
        self.address = address
        self.socket = None
        self.queue = collections.deque()
        self.current = None        # (future, command, timeout) in flight
        self.sent_at = 0.0
        self.deadline = 0.0


class Bus(object):
    """One I/O thread, any number of servers. Thread safe."""

    def __init__(self, context=None, name="zbus"):
        self.ctx = context or zmq.Context.instance()
        self.stats = Stats()
        self._eps = {}
        self._inbox = collections.deque()
        self._lock = threading.Lock()
        self._wake_addr = "inproc://zbus-wake-%d-%d" % (id(self), next(_counter))
        self._wake_rx = self.ctx.socket(zmq.PULL)
        self._wake_rx.bind(self._wake_addr)
        self._wake_tx_local = threading.local()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ asking
    def submit(self, address, command, timeout_s=1.0):
        """A concurrent.futures.Future with the reply text, or None if there was no answer in time."""
        fut = concurrent.futures.Future()
        if self._closed:
            fut.set_result(None)
            return fut
        with self._lock:
            self._inbox.append((address, command, float(timeout_s), fut, time.monotonic()))
        self._wake()
        return fut

    def ask(self, address, command, timeout_s=1.0):
        """Blocking. The reply text, or None."""
        return self.submit(address, command, timeout_s).result()

    def ask_many(self, items):
        """[(address, command, timeout_s), ...] -> [reply or None, ...], all in flight at once."""
        futs = [self.submit(a, c, t) for a, c, t in items]
        return [f.result() for f in futs]

    async def aask(self, address, command, timeout_s=1.0):
        """From asyncio: the reply text, or None."""
        return await asyncio.wrap_future(self.submit(address, command, timeout_s))

    def close(self):
        self._closed = True
        self._wake()
        self._thread.join(2.0)

    # ------------------------------------------------------------------ the I/O thread
    def _wake(self):
        tx = getattr(self._wake_tx_local, "s", None)
        if tx is None:
            tx = self._wake_tx_local.s = self.ctx.socket(zmq.PUSH)
            tx.setsockopt(zmq.LINGER, 0)
            tx.connect(self._wake_addr)
        try:
            tx.send(b"", zmq.NOBLOCK)
        except zmq.ZMQError:
            pass                    # a wake-up already queued is as good

    def _socket(self, ep):
        if ep.socket is None:
            s = self.ctx.socket(zmq.REQ)
            s.setsockopt(zmq.LINGER, 0)
            s.connect("tcp://" + ep.address)
            ep.socket = s
        return ep.socket

    def _drop(self, ep):
        if ep.socket is not None:
            try:
                ep.socket.close(0)
            except zmq.ZMQError:
                pass
            ep.socket = None

    def _send_next(self, ep, now):
        while ep.current is None and ep.queue:
            fut, command, timeout, asked = ep.queue.popleft()
            if fut.cancelled():
                continue
            if now >= asked + timeout:      # waited behind a slow request for its whole time: never sent
                self.stats.expired += 1
                fut.set_result(None)
                continue
            try:
                self._socket(ep).send_string(command, zmq.NOBLOCK)
            except zmq.ZMQError:
                self._drop(ep)
                self.stats.timeouts += 1
                fut.set_result(None)
                continue
            self.stats.requests += 1
            self.stats.bytes_out += len(command)
            ep.current, ep.sent_at, ep.deadline = (fut, command, timeout), now, asked + timeout

    def _run(self):
        poller = zmq.Poller()
        poller.register(self._wake_rx, zmq.POLLIN)
        registered = {}             # socket -> endpoint, for the sockets with a request in flight
        while not self._closed:
            now = time.monotonic()
            # new requests
            with self._lock:
                new = list(self._inbox)
                self._inbox.clear()
            for address, command, timeout, fut, asked in new:
                ep = self._eps.get(address)
                if ep is None:
                    ep = self._eps[address] = _Endpoint(address)
                ep.queue.append((fut, command, timeout, asked))
            # timeouts first (their socket is thrown away), then send what waits
            for ep in self._eps.values():
                if ep.current is not None and now >= ep.deadline:
                    fut = ep.current[0]
                    if ep.socket in registered:
                        poller.unregister(ep.socket)
                        del registered[ep.socket]
                    self._drop(ep)
                    ep.current = None
                    self.stats.timeouts += 1
                    self.stats.by_endpoint[ep.address][1] += 1
                    if not fut.done():
                        fut.set_result(None)
                self._send_next(ep, now)
                if ep.current is not None and ep.socket not in registered:
                    poller.register(ep.socket, zmq.POLLIN)
                    registered[ep.socket] = ep
            # wait for replies, a wake-up, or the next deadline
            deadlines = [ep.deadline for ep in registered.values()]
            wait_ms = 1000 if not deadlines else max(0, int(1000 * (min(deadlines) - time.monotonic())) + 1)
            try:
                events = dict(poller.poll(min(wait_ms, 1000)))
            except zmq.ZMQError:
                events = {}
            if self._wake_rx in events:
                try:
                    while True:
                        self._wake_rx.recv(zmq.NOBLOCK)
                except zmq.Again:
                    pass
            now = time.monotonic()
            for sock, ep in list(registered.items()):
                if sock not in events:
                    continue
                try:
                    text = sock.recv_string(zmq.NOBLOCK)
                except zmq.ZMQError:
                    continue
                fut = ep.current[0]
                lat = now - ep.sent_at
                ep.current = None
                poller.unregister(sock)
                del registered[sock]
                st = self.stats
                st.replies += 1
                st.bytes_in += len(text)
                st.lat_sum += lat
                st.lat_max = max(st.lat_max, lat)
                be = st.by_endpoint[ep.address]
                be[0] += 1
                be[2] = lat
                if not fut.done():
                    fut.set_result(text)
                self._send_next(ep, now)
                if ep.current is not None:
                    poller.register(ep.socket, zmq.POLLIN)
                    registered[ep.socket] = ep
        for ep in self._eps.values():
            self._drop(ep)
            for fut, _, _, _ in ep.queue:
                if not fut.done():
                    fut.set_result(None)
            if ep.current is not None and not ep.current[0].done():
                ep.current[0].set_result(None)
        self._wake_rx.close(0)


_counter = itertools.count()
