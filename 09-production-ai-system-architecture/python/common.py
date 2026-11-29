"""Shared helpers: data files, settings, a clock shared by every process in a scenario, deadlines, SQLite, crash points."""

import copy
import json
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
DATA = DEMO / "data"

CRASH_EXIT = 70  # the process "dies" at a crash point


def load_json(name):
    return json.loads((DATA / name).read_text())


def write_json(path, value):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True))
    os.replace(tmp, path)


def merge(base, override):
    """Deep-merge two settings dictionaries (override wins)."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def crash_point(name):
    """Exit at once, without cleanup, if this is the configured crash point."""
    if os.environ.get("CRASH_AT") == name:
        os._exit(CRASH_EXIT)


def connect(path):
    """A connection in autocommit mode: every multi-statement transaction is an explicit BEGIN ... COMMIT."""
    db = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=30000")
    return db


def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def window_start(t, window_s):
    """Fixed windows aligned on the epoch: 09:00:00-09:00:59 is one 60-second window."""
    return math.floor(round(t, 6) / window_s) * window_s


class Clock:
    """A fake clock in a file, so a crashed worker and its replacement share one timeline.

    In real mode (python edge.py serve) it reads the system clock, and advance() sleeps, so the
    scripted model's configured latencies are felt.
    """

    def __init__(self, directory, real=False):
        self.path = Path(directory) / "clock.json"
        self.real = real

    def start(self, at_text):
        write_json(self.path, {"now": parse_time(at_text)})

    def now(self):
        if self.real:
            return time.time()
        return json.loads(self.path.read_text())["now"]

    def advance(self, seconds):
        if seconds <= 0:
            return
        if self.real:
            time.sleep(seconds)
            return
        write_json(self.path, {"now": round(self.now() + seconds, 6)})

    def set(self, t):
        write_json(self.path, {"now": t})


class DeadlineExceeded(Exception):
    pass


class Deadline:
    """One deadline for the whole request. Every call below gets what is left of it, capped.

    With propagation switched off, each call gets the cap and nothing checks the deadline:
    that is the design the article's deadline section warns against (scenario C3).
    """

    def __init__(self, clock, seconds, propagate=True):
        self.clock = clock
        self.at = clock.now() + seconds
        self.propagate = propagate

    def remaining(self):
        if not self.propagate:
            return math.inf
        return round(self.at - self.clock.now(), 6)

    def timeout(self, cap):
        return min(cap, self.remaining())

    def check(self):
        if self.remaining() <= 0:
            raise DeadlineExceeded()


class Env:
    """Everything a component needs to know about where it runs: the directory, settings and clock.

    Settings are data/settings.json deep-merged with overrides.json in the scenario directory.
    """

    def __init__(self, directory, real_clock=False):
        self.dir = Path(directory)
        overrides = self.dir / "overrides.json"
        self.overrides = json.loads(overrides.read_text()) if overrides.exists() else {}
        self.settings = merge(load_json("settings.json"), self.overrides)
        self.clock = Clock(self.dir, real=real_clock)
        self.app_db = self.dir / "app.db"
        self.billing_db = self.dir / "billing.db"

    @classmethod
    def create(cls, directory, overrides=None, real_clock=False):
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        if overrides:
            write_json(d / "overrides.json", overrides)
        env = cls(d, real_clock=real_clock)
        if not real_clock:
            env.clock.start(env.settings["start_time"])
        return env
