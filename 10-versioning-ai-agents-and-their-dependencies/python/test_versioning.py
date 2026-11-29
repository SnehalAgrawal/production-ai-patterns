"""Unit tests for the pieces the results rest on: hashing, the provider's reading rules, diagnosis, the evidence
check, rebuild checks, the approval fingerprint, drift, and the data.

    python -m unittest test_versioning -v
"""

import unittest

from common import canon, definition_hash, load, load_release, sha, tool_list_hash
from diagnose import changed_fields, classify, evidence_check
from drift import drift
from provider import Provider
from rebuild import Unresolvable, check, rebuild
from scenarios import QUESTION, fingerprint, run_world
from services import ToolDefinitions


class Hashing(unittest.TestCase):
    def test_canonical_json_ignores_key_order(self):
        self.assertEqual(canon({"b": 1, "a": [1, 2]}), canon({"a": [1, 2], "b": 1}))

    def test_definition_hash_changes_with_description_only(self):
        d = ToolDefinitions()
        old = next(t for t in d.toolsets["tools-v3"] if t["name"] == "get_invoices")
        new = d.variants["get_invoices_reworded"]
        self.assertEqual(old["input_schema"], new["input_schema"])
        self.assertNotEqual(definition_hash(old), definition_hash(new))

    def test_tool_list_hash_ignores_served_order(self):
        defs = ToolDefinitions().toolsets["tools-v3"]
        self.assertEqual(tool_list_hash(defs), tool_list_hash(list(reversed(defs))))

    def test_manifests_hash_their_prompts(self):
        prompts = load("prompts.json")
        for rid in ("support-2026-11-24.1", "support-2026-11-24.2", "support-2026-11-30.3"):
            rel = load_release(rid)
            self.assertEqual(sha(prompts["named"][rel["prompt"]["name"]]), rel["prompt"]["sha256"])


class ProviderRules(unittest.TestCase):
    def test_alias_moves_at_the_configured_time(self):
        p = Provider(alias_move_at="2026-11-26T00:00:00Z")
        self.assertEqual(p.resolve("example-model-latest", "2026-11-25T23:59:59Z"), "example-model-2026-10-01")
        self.assertEqual(p.resolve("example-model-latest", "2026-11-26T00:00:00Z"), "example-model-2026-11-15")
        self.assertEqual(p.resolve("example-model-2026-10-01", "2027-01-01T00:00:00Z"), "example-model-2026-10-01")

    def test_world_replies(self):
        expected = {"a": "27 days ago; refunds are possible within 14", "b": "2026-10-20, 40 days",
                    "c": "within 14 days", "d": "2026-10-20, 40 days", "e": "2026-10-27, 33 days",
                    "f": "2026-10-20, 40 days", "g": "2026-10-20, 40 days", "h": "40 days ago; refunds are possible within 14"}
        for world, fragment in expected.items():
            replies = run_world(world)["replies"]
            self.assertTrue(replies[0].startswith("Yes"), world)
            self.assertTrue(replies[1].startswith("No"), world)
            self.assertIn(fragment, replies[1], world)


class Diagnosis(unittest.TestCase):
    def test_ignores_ids_and_timestamps(self):
        self.assertEqual(changed_fields({"request_id": "1", "at": "x", "a": 1}, {"request_id": "2", "at": "y", "a": 1}),
                         [])

    def test_release_input_wins_over_evidence(self):
        r = classify({"index_version": "a", "retrieved_sha256": "1"}, {"index_version": "b", "retrieved_sha256": "2"})
        self.assertEqual(r["classification"], "release input changed")
        self.assertEqual(r["release_inputs"], ["index_version"])

    def test_per_tool_definition_names(self):
        r = classify({"definition_sha256": {"x": "1", "y": "1"}}, {"definition_sha256": {"x": "1", "y": "2"}})
        self.assertEqual(r["release_inputs"], ["definition_sha256.y"])

    def test_evidence_check_uses_help_center_not_prompt(self):
        rec = {"retrieved_text": "within 30 days of purchase", "user_message": "INV-1007?", "date_given": "2026-11-29",
               "tool_results": [{"id": "INV-1007", "paid": "2026-11-02", "status": "paid"}],
               "reply": "No: because the prompt said 14 days"}
        self.assertEqual(evidence_check(rec), "inconsistent")
        rec["reply"] = "Yes: ..."
        self.assertEqual(evidence_check(rec), "consistent")


class DiagnosisEdges(unittest.TestCase):
    """PROTOCOL-ADDENDUM-1.md, findings 5 and 6."""

    def setUp(self):
        self.t, self.n = (r["R2"] for r in run_world("f")["records"])

    def test_date_only_is_other_input(self):
        r = classify({"date_given": "2026-11-24"}, {"date_given": "2026-11-29"})
        self.assertEqual(r["classification"], "other recorded input changed")

    def test_section_ids_are_evidence(self):
        r = classify({"retrieved_section_ids": ["a"]}, {"retrieved_section_ids": ["b"]})
        self.assertEqual(r["classification"], "evidence changed")

    def test_one_side_by_reference_skips_check(self):
        after = dict(self.n, tool_results={"by_reference": ["INV-1007"]})
        for a, b in ((self.t, after), (after, self.t)):
            r = classify(a, b)
            self.assertIsNone(r["evidence_check"])
            self.assertIn("only one", r["evidence_check_skipped"])

    def test_missing_window_cant_check(self):
        rec = dict(self.t, retrieved_text="No numbers here.")
        self.assertTrue(evidence_check(rec).startswith("can't check"))

    def test_verdict_first_word(self):
        rec = dict(self.t, reply="Yes, it can.")
        self.assertEqual(evidence_check(rec), "consistent")


class Rebuild(unittest.TestCase):
    def test_match_by_hash_and_mismatch_by_name(self):
        w = run_world("a")
        prompts, defs, billing, hc = w["env"]
        rec = w["records"][0]["R2"]
        self.assertEqual(check(rec, rebuild(rec, prompts, defs, hc, billing, "C-1001")), "match")
        self.assertTrue(check(rec, rebuild(rec, prompts, defs, hc, billing, "C-1001", prompt_lookup="name"))
                        .startswith("mismatch"))

    def test_unresolvable_index_from_r1(self):
        w = run_world("c")
        prompts, defs, billing, hc = w["env"]
        hc.delete("kb-2026-11-20")
        with self.assertRaises(Unresolvable):
            rebuild(w["records"][0]["R1"], prompts, defs, hc, billing, "C-1001", use_values=False, question=QUESTION)

    def test_tool_result_hash_mismatch_from_r1(self):
        w = run_world("f")
        prompts, defs, billing, hc = w["env"]
        rec = w["records"][0]["R1"]
        req = rebuild(rec, prompts, defs, hc, billing, "C-1001", use_values=False, question=QUESTION)
        self.assertEqual(check(rec, req), "mismatch: tool results differ from the recorded hash")


class Drift(unittest.TestCase):
    def test_edited_prompt_and_alias(self):
        today = run_world("a")["records"][1]["R1"]
        self.assertEqual(drift(today), ["prompt_sha256", "model: not checkable (alias)"])

    def test_pinned_release_mismatch(self):
        rec = dict(run_world("e")["records"][0]["R1"], release="support-2026-11-24.2",
                   model_returned="example-model-2026-11-15")
        self.assertIn("model_returned", drift(rec))


class Fingerprint(unittest.TestCase):
    def test_arguments_and_customer_change_it(self):
        args = {"invoice_id": "INV-1002", "amount": "25.00"}
        base = fingerprint("issue_refund", "a" * 64, args, "C-1001")
        self.assertNotEqual(base, fingerprint("issue_refund", "a" * 64, dict(args, amount="25"), "C-1001"))
        self.assertNotEqual(base, fingerprint("issue_refund", "a" * 64, args, "C-1002"))

    def test_release_is_not_part_of_it(self):
        t2 = next(t for t in load_release("support-2026-11-24.2")["tools"] if t["name"] == "issue_refund")
        t4 = next(t for t in load_release("support-2026-11-30.4")["tools"] if t["name"] == "issue_refund")
        args = {"invoice_id": "INV-1002", "amount": "25.00"}
        self.assertEqual(fingerprint("issue_refund", t2["definition_sha256"], args, "C-1001"),
                         fingerprint("issue_refund", t4["definition_sha256"], args, "C-1001"))

    def test_reworded_definition_same_name_changes_it(self):
        args = {"invoice_id": "INV-1002", "amount": "25.00"}
        self.assertNotEqual(fingerprint("issue_refund", "a" * 64, args, "C-1001"),
                            fingerprint("issue_refund", "b" * 64, args, "C-1001"))

    def test_rename_changes_it(self):
        t3 = next(t for t in load_release("support-2026-11-30.3")["tools"] if t["name"] == "create_refund")
        t2 = next(t for t in load_release("support-2026-11-24.2")["tools"] if t["name"] == "issue_refund")
        args = {"invoice_id": "INV-1002", "amount": "25.00"}
        self.assertNotEqual(fingerprint("issue_refund", t2["definition_sha256"], args, "C-1001"),
                            fingerprint("create_refund", t3["definition_sha256"], args, "C-1001"))


if __name__ == "__main__":
    unittest.main()
