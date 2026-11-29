"""Component checks run inside one stage (its modules share names with every other stage's, so each stage gets its
own process). Which checks run depends on what the stage has. Exit 1 on the first failure."""

import argparse
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", type=int, required=True)
    stage = DEMO / "stages" / f"stage-{parser.parse_args().stage:02d}"
    sys.path[:0] = [str(stage), str(DEMO / "world"), str(DEMO / "tools")]
    import checks
    import fitness
    import llm
    import retrieval
    from world import World

    ran = []
    assert checks.numbers("retry 1, 3 and 7 days, $20.00") == {"1", "3", "7", "20.00"}
    assert retrieval.sections_of("g", "# T\n## Failed payments\nx\n## Refunds\ny")[0]["id"] == "g#failed-payments"
    ran.append("checks, sections")

    with tempfile.TemporaryDirectory() as tmp:  # the boundary check must catch a provider call outside llm.py
        copy = Path(tmp) / stage.name
        shutil.copytree(stage, copy, ignore=shutil.ignore_patterns("__pycache__"))
        app = copy / "app.py"
        app.write_text(app.read_text() + "\n\ndef side_door(world):\n    return world.provider.log\n")
        assert fitness.check(copy) == ["app.py refers to provider"], fitness.check(copy)
    ran.append("boundary mutation caught")

    if hasattr(llm, "price"):
        assert llm.price("medium-2026-06", 10, 5) == 10 * 1000 + 5 * 4000
        ran.append("price")

    if hasattr(llm, "Breaker"):
        b = llm.Breaker(failures=4, open_s=30)
        for t in range(3):
            assert b.admit(t) == "closed"
            b.record(t, overloaded=True)
        b.probing = False  # a rate limit: the count of consecutive overloads is kept
        assert b.failures == 3 and b.admit(3) == "closed"
        b.record(3, overloaded=True)
        assert b.admit(10) is None and b.admit(32.9) is None  # opened at t=3 for 30 s
        assert b.admit(33) == "probe" and b.admit(33) is None  # one probe at a time
        b.record(33, overloaded=True)
        assert b.admit(40) is None and b.admit(63) == "probe"
        assert b.record(63, overloaded=False) is True  # closing after being open: the provider recovered
        assert b.admit(64) == "closed" and b.failures == 0 and b.record(64, overloaded=False) is False
        ran.append("breaker")

    world = World()
    if (stage / "store.py").exists():
        import json

        from store import Store
        settings = json.loads((stage / "settings.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(world, Path(tmp) / "app.db", settings)
            if hasattr(store, "create_approval"):
                row = {"conversation_id": "c", "customer": "org-acme", "charge_id": "CH-5502", "amount_cents": 2000,
                       "action": {"charge_id": "CH-5502"}, "action_sha256": "x", "evidence": {}}
                columns = {r[1] for r in store.db.execute("PRAGMA table_info(approvals)")}
                if "tenant" in columns:  # since stage 9 an approval without a tenant is refused
                    try:
                        store.create_approval(row)
                        raise AssertionError("an approval without a tenant was accepted")
                    except sqlite3.IntegrityError:
                        pass
                    row["tenant"] = "acme"
                first = store.create_approval(row)
                try:
                    store.create_approval(row)
                    raise AssertionError("a second open approval for one charge was accepted")
                except sqlite3.IntegrityError:
                    pass
                assert store.set_approval(first, ("pending",), status="rejected")
                store.create_approval(row)  # after a rejection, a new approval is allowed
                ran.append("one open approval per charge")
            if hasattr(store, "admit_turn"):  # the recovery wave, PROTOCOL-ADDENDUM-2.md
                ramp = settings["recovery"]["ramp"]
                t0 = world.rt.now()

                def admitted(n):
                    return [store.admit_turn(ramp)[0] for _ in range(n)]

                assert admitted(3) == [True] * 3  # no ramp: everything is admitted
                store.recovered(ramp)
                assert admitted(2) == [True, False]  # 1 a second
                world.rt.run(until=t0 + 1)
                assert admitted(3) == [True, True, False]  # a quiet second: 2
                store.rate_limited(t0 + 31, ramp)
                assert store.pause_left() == 30.0 and store.admit_turn(ramp) == (False, 30.0)  # paused, for everyone
                world.rt.run(until=t0 + 31)
                assert store.pause_left() == 0.0 and admitted(2) == [True, False]  # halved to 1, no growth while paused
                world.rt.run(until=t0 + 40)
                assert admitted(20) == [True] * 20  # 1 + 9 quiet seconds reaches the end: the ramp is over
                assert store._admission("ramp") is None
                ran.append("ramp and pause")
            if hasattr(store, "tenant_paused"):  # since stage 9: one tenant's share running out pauses only that tenant
                ramp = settings["recovery"]["ramp"]
                store.tenant_paused("globex", world.rt.now() + 20)
                assert store.admit_turn(ramp, "globex") == (False, 20.0) and store.admit_turn(ramp, "acme")[0]
                world.rt.run(until=world.rt.now() + 20)
                assert store.admit_turn(ramp, "globex")[0]
                ran.append("tenant pause")
            if (stage / "jobs.py").exists():
                import inspect

                from jobs import Queue
                queue = Queue(store, settings)
                tenanted = "tenant" in inspect.signature(queue.submit).parameters

                def submit(payloads):
                    return queue.submit("acme", "import", payloads, "ops") if tenanted else \
                        queue.submit("import", payloads, "ops")

                def job_of(message):
                    return queue.job(message["job_id"], "acme") if tenanted else queue.job(message["job_id"])

                def scenario():
                    submit([{"id": "kb-1"}])
                    first = queue.lease("w1")
                    assert queue.lease("w2") is None
                    world.rt.sleep(settings["jobs"]["lease_s"])
                    second = queue.lease("w2")
                    assert second and second["token"] != first["token"] and second["attempts"] == 2
                    assert not queue.complete(first), "a worker past its lease completed the message"
                    assert queue.complete(second)
                    job = job_of(first)
                    assert job["done"] == 1 and job["status"] == "done", job
                    submit([{"id": "kb-2"}])
                    for _ in range(settings["jobs"]["max_attempts"]):
                        message = queue.lease("w1")
                        queue.fail(message, "boom")
                        world.rt.sleep(settings["jobs"]["retry_backoff_s"])
                    assert queue.lease("w1") is None
                    return job_of(message)

                job = world.rt.run_task(world.rt.spawn(scenario))
                assert job["dead"] == 1 and job["dead_letters"][0]["last_error"] == "boom", job
                ran.append("queue: lease expiry, token, dead letter")
    print(f"{stage.name}: " + "; ".join(ran))


if __name__ == "__main__":
    main()
