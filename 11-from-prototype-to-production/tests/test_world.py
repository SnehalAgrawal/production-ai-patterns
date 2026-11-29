"""Unit tests for the world: the runtime, the scripted provider, the SDK stand-in, billing and search."""

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "world"))

from billing import BillingTimeout, KeyReused  # noqa: E402
from provider import NoScript, Overloaded, RateLimited  # noqa: E402
from sim import Runtime  # noqa: E402
from world import World  # noqa: E402


def run(world, fn):
    return world.rt.run_task(world.rt.spawn(fn))


class RuntimeTests(unittest.TestCase):
    def test_tasks_run_in_wake_up_order_and_ties_in_order_of_waiting(self):
        rt, seen = Runtime(0), []

        def task(name, delay):
            rt.sleep(delay)
            seen.append((name, rt.now()))

        for name, delay in [("a", 2), ("b", 1), ("c", 1)]:
            rt.spawn(task, name, delay)
        rt.run()
        self.assertEqual(seen, [("b", 1), ("c", 1), ("a", 2)])

    def test_join_with_timeout_returns_false_and_the_task_keeps_running(self):
        rt = Runtime(0)
        slow = rt.spawn(lambda: rt.sleep(10) or "done")
        out = rt.run_task(rt.spawn(lambda: (rt.join(slow, timeout=3), rt.now())))
        self.assertEqual(out, (False, 3))
        rt.run()
        self.assertEqual(slow.result, "done")

    def test_gather_runs_in_parallel(self):
        rt = Runtime(0)
        out = rt.run_task(rt.spawn(lambda: (rt.gather([lambda: rt.sleep(2) or 1, lambda: rt.sleep(3) or 2]), rt.now())))
        self.assertEqual(out, ([1, 2], 3))

    def test_waiting_inside_a_transaction_is_refused(self):
        rt = Runtime(0)
        db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        db.execute("CREATE TABLE t (x)")
        rt.watch(db)

        def bad():
            db.execute("BEGIN")
            db.execute("INSERT INTO t VALUES (1)")
            rt.sleep(1)

        with self.assertRaises(RuntimeError):
            rt.run_task(rt.spawn(bad))


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.drafter = next(p for p in __import__("json").loads((Path(self.world.helpcenter.folder).parent /
                                                                  "prompts.json").read_text())
                            if p["role"] == "drafter" and p["version"] == "v1")["text"]

    def ask(self, question, **kwargs):
        messages = [{"role": "system", "content": self.drafter}, {"role": "user", "content": f"Question: {question}"}]
        return run(self.world, lambda: self.world.provider.complete(model="medium-2026-06", messages=messages,
                                                                    **kwargs))

    def test_rate_limit_counts_accepted_calls_per_fixed_window(self):
        for _ in range(20):
            self.ask("What happens if my card payment fails?")
        with self.assertRaises(RateLimited) as caught:
            self.ask("What happens if my card payment fails?")
        self.assertGreater(caught.exception.retry_after, 0)

    def test_overloaded_window(self):
        self.world.provider.overload(self.world.rt.now(), self.world.rt.now() + 60)
        with self.assertRaises(Overloaded):
            self.ask("What happens if my card payment fails?")
        self.assertEqual(self.world.provider.log[-1]["outcome"], "overloaded")

    def test_unknown_prompt_or_question_has_no_script(self):
        with self.assertRaises(NoScript):
            self.ask("Something nobody scripted?")

    def test_follow_up_depends_on_history(self):
        sso = self.world.provider.questions["q_sso"]
        follow = self.world.provider.questions["q_followup"]
        with_history = [{"role": "system", "content": self.drafter}, {"role": "user", "content": sso},
                        {"role": "assistant", "content": "Yes."}, {"role": "user", "content": follow}]
        out = run(self.world, lambda: self.world.provider.complete(model="medium-2026-06", messages=with_history))
        self.assertIn("Single sign-on", out["content"])
        self.assertIn("which feature", self.ask(follow)["content"])

    def test_sdk_retries_twice_by_default(self):
        self.world.provider.overload(self.world.rt.now(), self.world.rt.now() + 60)
        client = self.world.sdk()
        messages = [{"role": "system", "content": self.drafter}, {"role": "user", "content": self.world.provider.questions["q_failed"]}]
        with self.assertRaises(Overloaded):
            run(self.world, lambda: client.create(model="medium-2026-06", messages=messages))
        self.assertEqual(client.attempts, 3)


class BillingAndSearchTests(unittest.TestCase):
    def test_key_replays_the_first_result_and_refuses_another_request(self):
        world = World()
        first = run(world, lambda: world.billing.refund("CH-5502", 2000, key="k"))
        second = run(world, lambda: world.billing.refund("CH-5502", 2000, key="k"))
        self.assertFalse(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual(len(world.billing.refunds), 1)
        with self.assertRaises(KeyReused):
            run(world, lambda: world.billing.refund("CH-5502", 1000, key="k"))

    def test_commit_then_timeout_leaves_the_refund_in_billing(self):
        world = World()
        world.billing.commit_then_timeout_next = True
        with self.assertRaises(BillingTimeout):
            run(world, lambda: world.billing.refund("CH-5502", 2000, key="k", timeout=5))
        self.assertEqual(len(world.billing.refunds), 1)

    def test_add_appends_and_upsert_replaces(self):
        world = World()
        for method in (world.search.add, world.search.add, world.search.upsert):
            method("i", {"id": "a", "text": "x"})
        self.assertEqual(len(world.search.sections("i")), 2)
        world.search.put("j", [])
        world.search.upsert("j", {"id": "a", "text": "x"})
        world.search.upsert("j", {"id": "a", "text": "y"})
        self.assertEqual(world.search.sections("j"), [{"id": "a", "text": "y"}])


if __name__ == "__main__":
    unittest.main()
