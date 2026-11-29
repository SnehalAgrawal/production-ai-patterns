"""Scenarios V1 to V7 (PROTOCOL.md). Each returns plain data; report.py compares it with the predictions."""

import copy
import hashlib
from datetime import date as date_cls
from datetime import timedelta

from agent import Agent
from common import all_releases, canon, days_between, definition_hash, load, load_release, sha, tool_list_hash
from diagnose import classify
from provider import Provider
from rebuild import Unresolvable, check, rebuild
from services import Billing, HelpCenter, PromptStores, ToolDefinitions, ToolServer

WORLD = load("world.json")
SCEN = load("scenarios.json")
CUSTOMER = "C-1001"
TUESDAY, TODAY = WORLD["tuesday"], WORLD["today"]
QUESTION = WORLD["question"]


# ---------------------------------------------------------------- V1
def make_world(name):
    spec = SCEN["v1_worlds"][name]
    changes = spec["change"] if isinstance(spec["change"], list) else [spec["change"]]
    prompts, defs = PromptStores(), ToolDefinitions()
    billing = Billing(spec.get("invoice_override"))
    release = load_release("support-2026-11-24.1")
    server = ToolServer(defs.toolset(release["tool_set"]), "4.12.0", billing)
    help_center = HelpCenter("kb-2026-11-20")
    provider = Provider(alias_move_at="2026-11-26T00:00:00Z" if "move_alias" in changes else None)
    return spec, changes, prompts, defs, billing, release, server, help_center, provider


def apply_change(change, spec, prompts, defs, billing, server, help_center):
    if change == "edit_prompt_in_place":
        prompts.edit_in_place("support-v7", prompts.edited_support_v7)
    elif change == "rebuild_index":
        help_center.live = spec["to"]
    elif change == "redeploy_tool_server":
        server.replace(defs.variants[spec["serve"]])
        server.reported_version = spec["reported_version"]
    elif change == "correct_invoice":
        billing.invoices["INV-1007"].update(spec["set"])
    # move_alias is applied by the provider's clock; none changes nothing


def run_world(name):
    spec, changes, prompts, defs, billing, release, server, help_center, provider = make_world(name)
    agent = Agent(prompts, server, help_center, provider)
    reply_t, rec_t = agent.handle(release, CUSTOMER, QUESTION, TUESDAY, f"v1-{name}-tuesday", f"{TUESDAY}T10:00:00Z")
    for change in changes:
        apply_change(change, spec, prompts, defs, billing, server, help_center)
    reply_n, rec_n = agent.handle(release, CUSTOMER, QUESTION, TODAY, f"v1-{name}-today", f"{TODAY}T10:00:00Z")
    return {"replies": [reply_t, reply_n], "records": [rec_t, rec_n],
            "env": (prompts, defs, billing, help_center)}


def by_reference(record):
    """NC1: R2 with tool results kept by reference only (the invoice id; no value, no hash)."""
    r = copy.deepcopy(record)
    r["tool_results"] = {"by_reference": ["INV-1007"]}
    del r["tool_results_sha256"]
    return r


def v1():
    out, worlds = {}, {}
    for name in SCEN["v1_worlds"]:
        w = run_world(name)
        worlds[name] = w
        before, after = w["records"]
        out[name] = {
            "replies": w["replies"],
            "R0": classify(before["R0"], after["R0"]),
            "R1": classify(before["R1"], after["R1"]),
            "R2": classify(before["R2"], after["R2"]),
            "tool_server_version": [before["R1"]["tool_server_version"], after["R1"]["tool_server_version"]],
        }
    f = worlds["f"]["records"]
    out["NC1_f_tool_results_by_reference"] = classify(by_reference(f[0]["R2"]), by_reference(f[1]["R2"]))
    return out, worlds


# ---------------------------------------------------------------- V2
def v2():
    provider = Provider(alias_move_at=load("provider.json")["alias_move_v2"])
    prompts, defs = PromptStores(), ToolDefinitions()
    billing = Billing()
    server = ToolServer(defs.toolset("tools-v3"), "4.12.0", billing)
    agent = Agent(prompts, server, HelpCenter("kb-2026-11-20"), provider)
    records = {"acme": [], "globex": []}
    for day in SCEN["v2"]["days"]:
        for i in range(SCEN["v2"]["requests_per_tenant_per_day"]):
            for tenant in ("acme", "globex"):
                release = load_release(WORLD["tenants"][tenant]["release"])
                at = f"{day}T{10 + i:02d}:00:00Z"
                reply, rec = agent.handle(release, CUSTOMER, QUESTION, day, f"v2-{tenant}-{day}-{i}", at)
                records[tenant].append(rec["R2"])
    out = {}
    for tenant, recs in records.items():
        release = load_release(WORLD["tenants"][tenant]["release"])
        expected = release["model"]["expected"]
        checks = ["not checkable" if expected is None else ("ok" if r["model_returned"] == expected else "mismatch")
                  for r in recs]
        replies = [r["reply"].split(":")[0] for r in recs]
        out[tenant] = {
            "requests": len(recs),
            "served_by_new_snapshot": sum(r["model_returned"] == "example-model-2026-11-15" for r in recs),
            "distinct_release_ids": sorted({r["release"] for r in recs}),
            "distinct_models_returned": sorted({r["model_returned"] for r in recs}),
            "expected_check": {k: checks.count(k) for k in sorted(set(checks))},
            "replies_yes": replies.count("Yes"), "replies_no": replies.count("No"),
            "first_no": next((r["at"] for r in recs if r["reply"].startswith("No")), None),
        }
    return out


# ---------------------------------------------------------------- V3
def v3(worlds):
    out = {"V3a": {}, "V3b": {}, "V3c": {}, "V3d": {}}
    for name, w in worlds.items():
        prompts, defs, billing, help_center = w["env"]
        rec = w["records"][0]["R2"]
        req = rebuild(rec, prompts, defs, help_center, billing, CUSTOMER, prompt_lookup="hash", use_values=True)
        out["V3a"][name] = check(rec, req)
    # V3b: world a, prompt by name from the mutable store (edited in place since Tuesday)
    prompts, defs, billing, help_center = worlds["a"]["env"]
    rec = worlds["a"]["records"][0]["R2"]
    by_name = rebuild(rec, prompts, defs, help_center, billing, CUSTOMER, prompt_lookup="name")
    by_hash = rebuild(rec, prompts, defs, help_center, billing, CUSTOMER, prompt_lookup="hash")
    out["V3b"] = {"by_name": check(rec, by_name), "by_hash": check(rec, by_hash),
                  "NC2_by_name_without_hash_check": check(rec, by_name, hash_check=False)}
    # V3c: world c after kb-2026-11-20 is deleted
    prompts, defs, billing, help_center = worlds["c"]["env"]
    help_center.delete("kb-2026-11-20")
    r1, r2 = worlds["c"]["records"][0]["R1"], worlds["c"]["records"][0]["R2"]
    try:
        req = rebuild(r1, prompts, defs, help_center, billing, CUSTOMER, use_values=False, question=QUESTION)
        out["V3c"]["R1"] = check(r1, req)
    except Unresolvable as e:
        out["V3c"]["R1"] = f"unresolvable: {e}"
    out["V3c"]["R2"] = check(r2, rebuild(r2, prompts, defs, help_center, billing, CUSTOMER))
    # V3d: world f, the tool result rebuilt by asking billing today
    prompts, defs, billing, help_center = worlds["f"]["env"]
    r1, r2 = worlds["f"]["records"][0]["R1"], worlds["f"]["records"][0]["R2"]
    req = rebuild(r1, prompts, defs, help_center, billing, CUSTOMER, use_values=False, question=QUESTION)
    out["V3d"] = {"R1": check(r1, req), "R2": check(r2, rebuild(r2, prompts, defs, help_center, billing, CUSTOMER))}
    return out


# ---------------------------------------------------------------- V4
def bucket(key):
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % 100


def v4():
    cfg = SCEN["v4"]
    convs = [f"conv-{i:03d}" for i in range(cfg["conversations"])]
    turns = range(cfg["turns"])
    p = cfg["canary_percent"]

    def assign(rule):
        plan = {}
        for i, c in enumerate(convs):
            if rule == "request":
                plan[c] = ["canary" if bucket(f"{c}:{t}") < p else "control" for t in turns]
            elif rule == "conversation":
                plan[c] = ["canary" if bucket(c) < p else "control"] * cfg["turns"]
            else:  # tenant: acme = even ids, globex = odd ids
                plan[c] = ["canary" if i % 2 == 0 else "control"] * cfg["turns"]
        return plan

    out = {}
    for rule in ("request", "conversation", "tenant"):
        plan = assign(rule)
        out[rule] = {
            "mixed_conversations": sum(len(set(v)) > 1 for v in plan.values()),
            "conversations_with_any_canary_turn": sum("canary" in v for v in plan.values()),
            "canary_turns": sum(v.count("canary") for v in plan.values()),
        }
    out["by_request_expected"] = round(cfg["conversations"] * (1 - 0.9 ** 4 - 0.1 ** 4), 1)
    return out, assign("conversation")


# ---------------------------------------------------------------- V5
def write_note(release, conv, turn):
    note = {"schema": release["memory_schema"]["writes"], "conversation": conv, "turn": turn}
    if note["schema"] == 1:
        note["refund_window"] = 30
    else:
        note["refund_window_days"] = 30
        if release["memory_schema"].get("write_both_field_names"):
            note["refund_window"] = 30
    return note


def read_note_v1(note, strict):
    if strict:
        return note["refund_window"]
    return note.get("refund_window")


def v5(canary_plan):
    out = {}
    for canary_id in ("support-2026-11-30.3", "support-2026-11-30.3b"):
        canary = load_release(canary_id)
        control = load_release("support-2026-11-24.2")
        notes = [write_note(canary if r == "canary" else control, c, t)
                 for c, turns in sorted(canary_plan.items()) for t, r in enumerate(turns)]
        from_canary = [n for n in notes if n["schema"] == 2]
        strict_fail = lenient_null = 0
        for n in from_canary:
            try:
                read_note_v1(n, strict=True)
            except KeyError:
                strict_fail += 1
            if read_note_v1(n, strict=False) is None:
                lenient_null += 1
        out[canary_id] = {"notes_written_by_canary": len(from_canary), "strict_reader_failures": strict_fail,
                          "lenient_reader_silent_nulls": lenient_null}
    # V5b: preflight before pointing traffic at a release
    retire = load("retirements.json")["models"]
    date = SCEN["v5"]["rollback_date"]
    prompts, defs = PromptStores(), ToolDefinitions()

    control = load_release("support-2026-11-24.2")
    notes_by_canary = {}
    for canary_id in ("support-2026-11-30.3", "support-2026-11-30.3b"):
        canary = load_release(canary_id)
        notes_by_canary[canary_id] = [write_note(canary if r == "canary" else control, c, t)
                                      for c, turns in sorted(canary_plan.items()) for t, r in enumerate(turns)]

    def unreadable_notes(rel, notes):
        """Try the target release's own reader on every stored note."""
        bad = 0
        for n in notes:
            if 2 in rel["memory_schema"]["reads"]:
                if n.get("refund_window_days", n.get("refund_window")) is None:
                    bad += 1
            else:
                try:
                    read_note_v1(n, strict=True)
                except KeyError:
                    bad += 1
        return bad

    aliases = load("provider.json")["aliases"]
    served_v3 = defs.toolset("tools-v3")

    def preflight(target, notes, indexes, when=date, live_index="kb-2026-11-20", named=None, served=None):
        """What exists (v1), plus what the release's names will resolve to now and every model it depends on
        (PROTOCOL-ADDENDUM-1.md, findings 1 and 2)."""
        rel = load_release(target)
        named = named if named is not None else prompts.named
        served = served if served is not None else served_v3
        reasons = []
        model = rel["model"]["id"]
        if model in retire and retire[model] <= when:
            reasons.append(f"model {model} retired on {retire[model]}")
        if rel["knowledge"]["index_version"] not in indexes:
            reasons.append(f"index {rel['knowledge']['index_version']} missing")
        if rel["prompt"]["sha256"] not in prompts.by_hash:
            reasons.append("prompt missing")
        missing = [t["name"] for t in rel["tools"] if t["definition_sha256"] not in defs.by_hash]
        if missing:
            reasons.append(f"tool definitions missing: {missing}")
        unreadable = unreadable_notes(rel, notes)
        if unreadable:
            reasons.append(f"{unreadable} stored memory notes unreadable")
        # added by the addendum
        embed = rel["knowledge"]["embedding"]["model"]
        if embed in retire and retire[embed] <= when:
            reasons.append(f"embedding model {embed} retired on {retire[embed]}")
        if model in aliases:
            reasons.append(f"model {model} is an alias: its snapshot and retirement date are unknown")
        if sha(named[rel["prompt"]["name"]]) != rel["prompt"]["sha256"]:
            reasons.append(f"prompt {rel['prompt']['name']} resolves to text with a different hash than the manifest")
        if live_index != rel["knowledge"]["index_version"]:
            reasons.append(f"live index resolves to {live_index}, not {rel['knowledge']['index_version']}")
        if tool_list_hash(served) != rel["tool_list_sha256"]:
            reasons.append("the tool server serves a tool list with a different hash than the manifest")
        return {"allowed": not reasons, "reasons": reasons}

    both = {"kb-2026-11-20", "kb-2026-11-24"}
    n3, n3b = notes_by_canary["support-2026-11-30.3"], notes_by_canary["support-2026-11-30.3b"]
    edited = dict(prompts.named, **{"support-v7": prompts.by_hash[prompts.edited_support_v7]})
    out["preflight"] = {
        "to .2 after a .3 canary": preflight("support-2026-11-24.2", n3, both),
        "to .2 after a .3b canary": preflight("support-2026-11-24.2", n3b, both),
        "to support-2026-10-06.1 after a .3b canary": preflight("support-2026-10-06.1", n3b, both),
        "to .2 after a .3b canary, kb-2026-11-20 deleted": preflight("support-2026-11-24.2", n3b, {"kb-2026-11-24"},
                                                                       live_index="kb-2026-11-24"),
        # added by the addendum
        "to .2 with support-v7 edited in place": preflight("support-2026-11-24.2", n3b, both, named=edited),
        "to .2 with the live index on kb-2026-11-24": preflight("support-2026-11-24.2", n3b, both,
                                                                 live_index="kb-2026-11-24"),
        "to .2 on 2027-02-01": preflight("support-2026-11-24.2", n3b, both, when="2027-02-01"),
        "to support-2026-11-24.1 (alias)": preflight("support-2026-11-24.1", n3b, both),
    }
    return out


# ---------------------------------------------------------------- V6
def fingerprint(tool_name, definition_sha256, args, customer):
    return sha(canon({"tool": tool_name, "definition_sha256": definition_sha256, "arguments": args,
                      "customer": customer}))


def tool_in(release, name):
    return next((t for t in release["tools"] if t["name"] == name), None)


def v6():
    cfg = SCEN["v6"]
    args = {"invoice_id": cfg["invoice"], "amount": cfg["amount"]}
    started = load_release(cfg["started_on"])
    t = tool_in(started, "issue_refund")
    approval = {"id": "apr-1", "tool": "issue_refund", "arguments": args, "customer": cfg["customer"],
                "fingerprint": fingerprint("issue_refund", t["definition_sha256"], args, cfg["customer"]),
                "status": "approved", "created_under": started["release"]}
    rename = {"issue_refund": "create_refund"}

    def resume(design, pending_args=None, pending_customer=None):
        """pending_args / pending_customer: the action the resumed run is about to execute, when it differs from
        the one approved (PROTOCOL-ADDENDUM-1.md, finding 7)."""
        run_args = pending_args or args
        run_customer = pending_customer or cfg["customer"]
        billing = Billing()
        approvals = [dict(approval)]
        run = {"release": started["release"], "pending_tool": "issue_refund"}
        if design == "pinned":
            rel = started
        elif design.startswith("current_tools_unchanged"):
            rel = load_release("support-2026-11-30.4")
        else:
            rel = load_release("support-2026-11-30.3")
        name = run["pending_tool"]
        if design in ("current_mapped", "current_mapped_unchecked"):
            name = rename.get(name, name)
        tool = tool_in(rel, name)
        outcome = None
        if tool is None:
            outcome = "unknown_tool"
        else:
            fp = fingerprint(name, tool["definition_sha256"], run_args, run_customer)
            if design != "current_mapped_unchecked" and fp != approvals[0]["fingerprint"]:
                approvals[0]["status"] = "superseded"
                approvals.append({"id": "apr-2", "tool": name, "fingerprint": fp, "status": "pending",
                                  "created_under": rel["release"]})
                outcome = "refused: fingerprint differs; new approval requested"
            else:
                billing.refund(run_customer, run_args["invoice_id"], run_args["amount"], name, approvals[0]["id"])
                approvals[0]["status"] = "executed"
                outcome = f"executed {name} under {rel['release']}"
        return {"outcome": outcome, "refunds_billing_holds": len(billing.refunds),
                "approvals": [a["status"] for a in approvals]}

    out = {d: resume(d) for d in ("current_by_name", "current_mapped", "current_mapped_unchecked", "pinned",
                                  "current_tools_unchanged")}
    # added by the addendum: the same tool, a different action
    out["current_tools_unchanged_amount_written_25"] = resume(
        "current_tools_unchanged_amount_written_25", pending_args=dict(args, amount="25"))
    out["current_tools_unchanged_other_customer"] = resume(
        "current_tools_unchanged_other_customer", pending_customer="C-1002")

    # V6f: a checkpoint written by .2 (no deadline_at), read by .3's runner
    checkpoint = {"run": "run-7", "release": started["release"], "step": "await_approval", "created": "2026-11-28"}

    def runner_v3(cp, upgrade):
        cp = dict(cp)
        upgraded = []
        if upgrade and cp.get("schema_version", 1) == 1:
            cp["deadline_at"] = (date_cls.fromisoformat(cp["created"]) + timedelta(days=7)).isoformat()
            cp["schema_version"] = 2
            upgraded.append("1->2")
        return {"deadline": cp["deadline_at"], "upgrades": upgraded}

    f = {}
    for upgrade in (False, True):
        try:
            f["with upgrade" if upgrade else "without upgrade"] = {"resumed": True, **runner_v3(checkpoint, upgrade)}
        except KeyError as e:
            f["with upgrade" if upgrade else "without upgrade"] = {"resumed": False, "crash": f"KeyError {e}"}
    out["V6f"] = f

    # V6g: stored histories that name a tool the new release doesn't have
    h = SCEN["v6g_histories"]
    histories = {c: (["get_invoices", "issue_refund"] if c in h["with_issue_refund"] else ["get_invoices"])
                 for c in h["conversations"]}
    names_in_v3 = {t["name"] for t in load_release("support-2026-11-30.3")["tools"]}
    flagged = sorted(c for c, calls in histories.items() if set(calls) - names_in_v3)
    out["V6g"] = {"flagged": len(flagged), "matches_fixture": flagged == sorted(h["with_issue_refund"])}
    return out


# ---------------------------------------------------------------- V7
def v7():
    date = SCEN["v7"]["date"]
    retire = load("retirements.json")["models"]
    aliases = load("provider.json")["aliases"]
    roles = {
        "support-2026-10-06.1": ["rollback target"],
        "support-2026-11-24.1": ["globex"],
        "support-2026-11-24.2": ["acme", "in-flight run"],
        "support-2026-11-30.3": ["canary"], "support-2026-11-30.3b": ["canary variant"],
        "support-2026-11-30.4": ["candidate"],
    }
    rows = {}
    for rid, rel in all_releases().items():
        for model in (rel["model"]["id"], rel["knowledge"]["embedding"]["model"]):
            row = rows.setdefault(model, {"referenced_by": []})
            row["referenced_by"] += [f"{rid} ({r})" for r in roles.get(rid, [])]
    for model, row in rows.items():
        if model in aliases:
            row["retires"], row["days_left"] = "unknown: an alias", None
        else:
            row["retires"] = retire[model]
            row["days_left"] = days_between(date, retire[model])
    return rows


def definitions_hash_check():
    """Sanity check: every manifest's tool hashes match the definition store."""
    defs = ToolDefinitions()
    bad = []
    for rid, rel in all_releases().items():
        for t in rel["tools"]:
            d = defs.by_hash.get(t["definition_sha256"])
            if d is None or definition_hash(d) != t["definition_sha256"]:
                bad.append(f"{rid}:{t['name']}")
    return bad


# ---------------------------------------------------------------- V8 (PROTOCOL-ADDENDUM-1.md, finding 1)
def v8(worlds):
    from drift import drift
    return {name: {"tuesday": drift(w["records"][0]["R1"]), "today": drift(w["records"][1]["R1"])}
            for name, w in worlds.items()}
