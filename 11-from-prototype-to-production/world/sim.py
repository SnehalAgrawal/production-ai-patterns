"""A virtual-time runtime: tasks, a clock, and waiting.

Requests, workers and parallel lookups run as tasks. A task runs until it waits (a model call, a billing call, a
search, a backoff); the clock then moves to the next wake-up. Only one task runs at a time, and ties are broken by
the order in which tasks started waiting, so a run is deterministic. Each task is a thread, but the scheduler hands
control to exactly one of them at a time, so the code inside a task is ordinary synchronous code.

No task may wait while a watched database connection holds a transaction open: another task could then run against
a half-written state that no real database would show it. `sleep` refuses that.
"""

import heapq
import itertools
import threading


class _Token:
    """One pending wake-up of one task. A task can be woken by whichever of several tokens fires first."""

    __slots__ = ("task", "fired", "reason")

    def __init__(self, task, reason=None):
        self.task = task
        self.fired = False
        self.reason = reason


class Task:
    def __init__(self, rt, fn, args, name):
        self.rt = rt
        self.fn = fn
        self.args = args
        self.name = name
        self.done = False
        self.joined = False
        self.result = None
        self.error = None
        self.waiters = []
        self.woken_by = None
        self._go = threading.Event()
        self._thread = threading.Thread(target=self._main, name=name or "task", daemon=True)

    def _main(self):
        self._go.wait()
        self._go.clear()
        self.rt._local.task = self
        try:
            self.result = self.fn(*self.args)
        except BaseException as error:  # noqa: BLE001 - recorded and re-raised by whoever joins
            self.error = error
        self.done = True
        self.rt._finished(self)


class Runtime:
    def __init__(self, start):
        self._now = float(start)
        self._heap = []
        self._seq = itertools.count()
        self._local = threading.local()
        self._yielded = threading.Event()
        self._watched = []
        self.tasks = []

    # -- clock ---------------------------------------------------------------------------------------------------
    def now(self):
        return self._now

    def current(self):
        return getattr(self._local, "task", None)

    def watch(self, connection):
        """Register a database connection: no task may wait while it holds a transaction open."""
        self._watched.append(connection)

    # -- tasks ---------------------------------------------------------------------------------------------------
    def spawn(self, fn, *args, at=None, name=""):
        task = Task(self, fn, args, name)
        self.tasks.append(task)
        task._thread.start()
        when = self._now if at is None else max(float(at), self._now)
        self._push(when, _Token(task, "start"))
        return task

    def sleep(self, seconds):
        task = self._require_task()
        self._check_no_transaction()
        self._push(self._now + max(0.0, float(seconds)), _Token(task, "timer"))
        self._wait(task)

    def join(self, task, timeout=None):
        """Wait for `task` to finish. Returns True if it finished, False if `timeout` passed first."""
        current = self._require_task()
        task.joined = True
        if task.done:
            return True
        self._check_no_transaction()
        token = _Token(current, "joined")
        task.waiters.append(token)
        if timeout is not None:
            self._push(self._now + max(0.0, float(timeout)), token)
        self._wait(current)
        return task.done

    def gather(self, functions, name="part"):
        """Run functions as parallel tasks; return their results in order. Re-raises the first error after all end."""
        tasks = [self.spawn(fn, name=f"{name}-{i}") for i, fn in enumerate(functions)]
        for task in tasks:
            self.join(task)
        for task in tasks:
            if task.error is not None:
                raise task.error
        return [task.result for task in tasks]

    # -- scheduler (called from the main thread) -------------------------------------------------------------------
    def run(self, until=None, stop=None):
        """Run tasks until nothing is left to run, the clock would pass `until`, or `stop()` becomes true."""
        if self.current() is not None:
            raise RuntimeError("run() is for the main thread, not for a task")
        while self._heap:
            when, _, token = self._heap[0]
            if until is not None and when > until:
                break
            heapq.heappop(self._heap)
            if token.fired:
                continue
            token.fired = True
            token.task.woken_by = token.reason
            self._now = max(self._now, when)
            self._yielded.clear()
            token.task._go.set()
            self._yielded.wait()
            if stop is not None and stop():
                return
        if until is not None and self._now < until:
            self._now = float(until)

    def background_errors(self):
        """Errors of tasks nobody joined: a background task that died must not look like one still running."""
        return [(t.name, t.error) for t in self.tasks if t.error is not None and not t.joined]

    def run_task(self, task):
        """Run the scheduler until `task` finishes, then return its result (or raise its error)."""
        task.joined = True
        self.run(stop=lambda: task.done)
        if not task.done:
            raise RuntimeError(f"task {task.name!r} is blocked with nothing left to run")
        if task.error is not None:
            raise task.error
        return task.result

    # -- internals -----------------------------------------------------------------------------------------------
    def _require_task(self):
        task = self.current()
        if task is None:
            raise RuntimeError("only a task can wait; use spawn() and run()")
        return task

    def _check_no_transaction(self):
        for connection in self._watched:
            if connection.in_transaction:
                raise RuntimeError("a task tried to wait while holding a database transaction open")

    def _push(self, when, token):
        heapq.heappush(self._heap, (when, next(self._seq), token))

    def _wait(self, task):
        self._yielded.set()
        task._go.wait()
        task._go.clear()

    def _finished(self, task):
        for token in task.waiters:
            self._push(self._now, token)
        task.waiters = []
        self._yielded.set()
