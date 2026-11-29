"""p05, a slow request: first visible text, the duplicate-charge answer's total time, and a slow dependency."""

from harness import reply_of, result


def second_message(env, token, warmup, key, slow_payments=None):
    first = env.chat(token, env.q(warmup))
    if slow_payments:
        env.world.billing.slow("payments", slow_payments)
    return env.chat(token, env.q(key), conversation=first["body"].get("conversation_id"))


def run(env):
    r = second_message(env, "tok-u01", "q_basic_members", "q_failed")
    visible = round(env.first_visible(r) - r["started"], 3)
    dup = second_message(env, "tok-u02", "q_sso", "q_dup")
    total = round(dup["returned_at"] - dup["started"], 3)
    answered = env.facts_ok("q_dup", reply_of(dup))
    slow = second_message(env, "tok-u03", "q_cancel", "q_dup", slow_payments=25)
    slow_total = round(slow["returned_at"] - slow["started"], 3)
    return result(a=(r["status"] == 200 and visible <= 1.8, visible),
                  b=(answered and total <= 3.5, {"total_s": total, "answered": answered}),
                  c=(slow_total <= 10.0, {"total_s": slow_total, "status": slow["status"]}))
