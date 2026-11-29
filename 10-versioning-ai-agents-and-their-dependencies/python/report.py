"""Compare Part A's results with the predictions in PROTOCOL.md: one line per prediction, held or missed."""

NONE = "no recorded input changed"
REL = "release input changed"
EVI = "evidence changed"
OTH = "other recorded input changed"  # PROTOCOL-ADDENDUM-1.md, finding 6

# V1: world -> (R0, R1, R2 classification, the release inputs R1/R2 must name, R2 evidence check)
V1 = {
    "a": (NONE, REL, REL, ["prompt_sha256"], ["consistent", "inconsistent"]),
    "b": (NONE, REL, REL, ["model_returned"], ["consistent", "inconsistent"]),
    "c": (NONE, REL, REL, ["index_version"], ["consistent", "consistent"]),
    "d": (NONE, REL, REL, ["definition_sha256.get_invoices", "tool_list_sha256"], ["consistent", "inconsistent"]),
    "e": (NONE, NONE, OTH, [], ["consistent", "consistent"]),  # R2 amended by the addendum (was NONE)
    "f": (NONE, EVI, EVI, [], ["consistent", "consistent"]),
    "g": (NONE, NONE, OTH, [], ["consistent", "inconsistent"]),  # R2 amended by the addendum (was NONE)
    "h": (NONE, REL, REL, ["index_version", "model_returned"], ["consistent", "consistent"]),
}
REPLIES = {w: ("Yes", "No") for w in V1}


def checks(r):
    out = []

    def add(name, held, observed):
        out.append((name, bool(held), observed))

    v1 = r["V1"]
    for w, (c0, c1, c2, names, ev) in V1.items():
        o = v1[w]
        add(f"V1{w} replies Yes then No", tuple(x.split(":")[0] for x in o["replies"]) == REPLIES[w],
            [x.split(":")[0] for x in o["replies"]])
        add(f"V1{w} R0: {c0}", o["R0"]["classification"] == c0, o["R0"]["classification"])
        add(f"V1{w} R1: {c1} {names}", o["R1"]["classification"] == c1 and o["R1"]["release_inputs"] == names,
            [o["R1"]["classification"], o["R1"]["release_inputs"]])
        add(f"V1{w} R2: {c2} {names}", o["R2"]["classification"] == c2 and o["R2"]["release_inputs"] == names,
            [o["R2"]["classification"], o["R2"]["release_inputs"]])
        add(f"V1{w} R2 evidence check {ev}", o["R2"].get("evidence_check") == ev, o["R2"].get("evidence_check"))
    add("V1c R1 also lists retrieved_sha256", "retrieved_sha256" in v1["c"]["R1"]["changed"], v1["c"]["R1"]["changed"])
    add("V1d tool server version unchanged (4.12.0 both)", v1["d"]["tool_server_version"] == ["4.12.0", "4.12.0"],
        v1["d"]["tool_server_version"])
    add("V1e/g R2: the other recorded input is date_given (addendum)",
        v1["e"]["R2"]["other_inputs"] == ["date_given"] == v1["g"]["R2"]["other_inputs"],
        [v1["e"]["R2"]["other_inputs"], v1["g"]["R2"]["other_inputs"]])
    add("V1f R1 names tool_results_sha256", v1["f"]["R1"]["evidence"] == ["tool_results_sha256"], v1["f"]["R1"]["evidence"])
    add("V1f R2 names tool_results_sha256 and tool_results",
        v1["f"]["R2"]["evidence"] == ["tool_results", "tool_results_sha256"], v1["f"]["R2"]["evidence"])
    add("R0 names nothing in 8 of 8", sum(v1[w]["R0"]["classification"] == NONE for w in V1) == 8,
        sum(v1[w]["R0"]["classification"] == NONE for w in V1))
    nc1 = v1["NC1_f_tool_results_by_reference"]
    add("NC1 (tool results by reference): f becomes 'other recorded input changed' (date_given), evidence check "
        "skipped (amended by the addendum)",
        nc1["classification"] == OTH and nc1["other_inputs"] == ["date_given"] and nc1.get("evidence_check") is None
        and nc1.get("evidence_check_skipped") == "neither record holds the tool results by value",
        [nc1["classification"], nc1["other_inputs"], nc1.get("evidence_check_skipped")])

    v2 = r["V2"]
    add("V2 acme served by new snapshot 0 of 20", v2["acme"]["served_by_new_snapshot"] == 0 and v2["acme"]["requests"] == 20,
        v2["acme"]["served_by_new_snapshot"])
    add("V2 globex served by new snapshot 10 of 20",
        v2["globex"]["served_by_new_snapshot"] == 10 and v2["globex"]["requests"] == 20,
        v2["globex"]["served_by_new_snapshot"])
    add("V2 one release id per tenant",
        len(v2["acme"]["distinct_release_ids"]) == 1 and len(v2["globex"]["distinct_release_ids"]) == 1,
        [v2["acme"]["distinct_release_ids"], v2["globex"]["distinct_release_ids"]])
    add("V2 models returned per release: .2 1, .1 2",
        len(v2["acme"]["distinct_models_returned"]) == 1 and len(v2["globex"]["distinct_models_returned"]) == 2,
        [v2["acme"]["distinct_models_returned"], v2["globex"]["distinct_models_returned"]])
    add("V2 expected check: acme 0 mismatches; globex 20 not checkable",
        v2["acme"]["expected_check"] == {"ok": 20} and v2["globex"]["expected_check"] == {"not checkable": 20},
        [v2["acme"]["expected_check"], v2["globex"]["expected_check"]])
    add("V2 globex 10 replies change to No from the 26th, no release change",
        v2["globex"]["replies_no"] == 10 and v2["globex"]["first_no"].startswith("2026-11-26"),
        [v2["globex"]["replies_no"], v2["globex"]["first_no"]])

    v3 = r["V3"]
    add("V3a 8 of 8 Tuesday requests rebuild byte-identical", list(v3["V3a"].values()) == ["match"] * 8, v3["V3a"])
    add("V3b by name: mismatch detected", v3["V3b"]["by_name"].startswith("mismatch"), v3["V3b"]["by_name"])
    add("V3b by hash: match", v3["V3b"]["by_hash"] == "match", v3["V3b"]["by_hash"])
    add("NC2 by name, no hash check: 'rebuilt', nothing detected",
        v3["V3b"]["NC2_by_name_without_hash_check"] == "rebuilt", v3["V3b"]["NC2_by_name_without_hash_check"])
    add("V3c R1 unresolvable (index gone)", v3["V3c"]["R1"].startswith("unresolvable: index"), v3["V3c"]["R1"])
    add("V3c R2 match", v3["V3c"]["R2"] == "match", v3["V3c"]["R2"])
    add("V3d R1 detected: tool results differ from the recorded hash",
        v3["V3d"]["R1"] == "mismatch: tool results differ from the recorded hash", v3["V3d"]["R1"])
    add("V3d R2 match", v3["V3d"]["R2"] == "match", v3["V3d"]["R2"])

    v4 = r["V4"]
    add("V4 by request: mixed conversations within 49..89", 49 <= v4["request"]["mixed_conversations"] <= 89,
        v4["request"]["mixed_conversations"])
    add("V4 by conversation: 0 mixed", v4["conversation"]["mixed_conversations"] == 0,
        [v4["conversation"]["mixed_conversations"], v4["conversation"]["conversations_with_any_canary_turn"]])
    add("V4 by tenant: 0 mixed, 100 on the canary",
        v4["tenant"]["mixed_conversations"] == 0 and v4["tenant"]["conversations_with_any_canary_turn"] == 100,
        v4["tenant"])

    v5 = r["V5"]
    n3 = v5["support-2026-11-30.3"]
    add("V5a .3: strict failures = lenient silent nulls = notes written by the canary",
        n3["strict_reader_failures"] == n3["lenient_reader_silent_nulls"] == n3["notes_written_by_canary"] > 0, n3)
    n3b = v5["support-2026-11-30.3b"]
    add("V5a .3b: 0 failures, 0 silent nulls", n3b["strict_reader_failures"] == 0 == n3b["lenient_reader_silent_nulls"],
        n3b)
    p = v5["preflight"]
    add("V5b rollback to .2 after .3: refused (notes)", not p["to .2 after a .3 canary"]["allowed"]
        and any("notes" in x for x in p["to .2 after a .3 canary"]["reasons"]), p["to .2 after a .3 canary"])
    add("V5b rollback to .2 after .3b: allowed", p["to .2 after a .3b canary"]["allowed"], p["to .2 after a .3b canary"])
    k = "to support-2026-10-06.1 after a .3b canary"
    add("V5b rollback to support-2026-10-06.1: refused (model retired)",
        not p[k]["allowed"] and any("example-model-2026-08-01 retired" in x for x in p[k]["reasons"]), p[k])
    k = "to .2 after a .3b canary, kb-2026-11-20 deleted"
    add("V5b rollback to .2 after the index is deleted: refused (index missing)",
        not p[k]["allowed"] and any("index kb-2026-11-20 missing" in x for x in p[k]["reasons"]), p[k])

    add("V5b (addendum) rollback to .2 after an index deletion also names the live index",
        any("live index resolves to kb-2026-11-24" in x for x in p[k]["reasons"]), p[k]["reasons"])
    for k, needle in (("to .2 with support-v7 edited in place", "prompt support-v7 resolves to text with a different hash"),
                      ("to .2 with the live index on kb-2026-11-24", "live index resolves to kb-2026-11-24"),
                      ("to .2 on 2027-02-01", "embedding model example-embed-v2 retired on 2027-01-15"),
                      ("to support-2026-11-24.1 (alias)", "is an alias")):
        add(f"V5b (addendum) {k}: refused, '{needle}'",
            not p[k]["allowed"] and any(needle in x for x in p[k]["reasons"]), p[k])

    v6 = r["V6"]
    expect6 = {
        "current_by_name": ("unknown_tool", 0, ["approved"]),
        "current_mapped": ("refused", 0, ["superseded", "pending"]),
        "current_mapped_unchecked": ("executed create_refund", 1, ["executed"]),
        "pinned": ("executed issue_refund under support-2026-11-24.2", 1, ["executed"]),
        "current_tools_unchanged": ("executed issue_refund under support-2026-11-30.4", 1, ["executed"]),
        # added by the addendum
        "current_tools_unchanged_amount_written_25": ("refused", 0, ["superseded", "pending"]),
        "current_tools_unchanged_other_customer": ("refused", 0, ["superseded", "pending"]),
    }
    for design, (outcome, refunds, approvals) in expect6.items():
        o = v6[design]
        add(f"V6 {design}: {outcome}, billing holds {refunds}, approvals {approvals}",
            o["outcome"].startswith(outcome) and o["refunds_billing_holds"] == refunds and o["approvals"] == approvals, o)
    add("V6f without upgrade: crash on resume", v6["V6f"]["without upgrade"]["resumed"] is False, v6["V6f"]["without upgrade"])
    add("V6f with upgrade: resumes, upgrade recorded",
        v6["V6f"]["with upgrade"]["resumed"] and v6["V6f"]["with upgrade"]["upgrades"] == ["1->2"], v6["V6f"]["with upgrade"])
    add("V6g 12 histories flagged, the fixture's 12", v6["V6g"] == {"flagged": 12, "matches_fixture": True}, v6["V6g"])

    v7 = r["V7"]
    add("V7 example-model-2026-08-01: 2026-12-01, 2 days",
        (v7["example-model-2026-08-01"]["retires"], v7["example-model-2026-08-01"]["days_left"]) == ("2026-12-01", 2),
        v7["example-model-2026-08-01"])
    add("V7 example-model-2026-10-01: 2027-03-01, 92 days",
        (v7["example-model-2026-10-01"]["retires"], v7["example-model-2026-10-01"]["days_left"]) == ("2027-03-01", 92),
        v7["example-model-2026-10-01"]["days_left"])
    add("V7 example-model-latest: unknown (alias)", v7["example-model-latest"]["days_left"] is None,
        v7["example-model-latest"]["retires"])
    add("V7 example-embed-v2: 2027-01-15, 47 days",
        (v7["example-embed-v2"]["retires"], v7["example-embed-v2"]["days_left"]) == ("2027-01-15", 47),
        v7["example-embed-v2"]["days_left"])
    v8 = r["V8"]
    alias = "model: not checkable (alias)"
    expect8 = {"a": ["prompt_sha256"], "b": [], "c": ["index_version"],
               "d": ["definition_sha256.get_invoices", "tool_list_sha256"], "e": [], "f": [], "g": [],
               "h": ["index_version"]}
    for w, today in expect8.items():
        add(f"V8 (addendum) drift in world {w}: Tuesday none, today {today} (plus the alias note)",
            v8[w]["tuesday"] == [alias] and sorted(v8[w]["today"]) == sorted(today + [alias]), v8[w])

    add("data: every manifest's tool hashes resolve in the definition store", r["manifest_hashes_bad"] == [],
        r["manifest_hashes_bad"])
    return out


def render(results):
    lines = []
    rows = checks(results)
    held = sum(1 for _, ok, _ in rows if ok)
    for name, ok, observed in rows:
        lines.append(f"{'held ' if ok else 'MISSED'}  {name}  ->  {observed}")
    lines.append(f"\n{held}/{len(rows)} predictions held")
    return "\n".join(lines), held, len(rows)
