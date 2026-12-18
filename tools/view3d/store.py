"""The latest reply of every server to every command, with its time. Filled by a source (sources/live.py,
sources/replay.py), read by the model. Times are those of the source: wall clock live, the recorded clock in a replay.
"""
import threading


def key_of(command):
    """Commands whose arguments change are stored under their name only."""
    if command.startswith("CM.getAlignmentError"):
        return "CM.getAlignmentError"
    return command


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.asked = {}             # (src, key) -> time of the last request (answered or not)
        self.answers = {}           # (src, key) -> (time, reply) of the last request that got a reply
        self.sent = []              # (time, src, command): every request, for the tests that count them
        self.keep_sent = False

    def put(self, t, src, command, reply, rtt=None):
        k = (src, key_of(command))
        with self.lock:
            self.asked[k] = t
            if reply is not None:
                self.answers[k] = (t, reply)
            if self.keep_sent:
                self.sent.append((t, src, command))

    def answer(self, src, command):
        """(time, reply) of the last answer, (None, None) if there has never been one."""
        with self.lock:
            return self.answers.get((src, key_of(command)), (None, None))

    def asked_at(self, src, command):
        with self.lock:
            return self.asked.get((src, key_of(command)))
