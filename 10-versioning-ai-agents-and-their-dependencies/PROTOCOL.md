# Protocol

Written before any of the demo's code existed (2026-11-29). Its SHA-256 and the time it was written are recorded in `results/protocol-freeze.txt` and the README. The data in `data/` was written with it and is hashed with it. Before the first reported run, `results/freeze.json` records the SHA-256 of this file, the data and the code, and every run checks them. If anything here turns out to be wrong, the correction goes under "Deviations" in the README or into a hashed `PROTOCOL-ADDENDUM-N.md`; this file is not edited.

Development runs are allowed before the code freeze. They are not reported.

## Question

Article #51 ("Versioning AI Agents and Their Dependencies") says that an agent's answer depends on a prompt, a model, tool definitions, an MCP server, a knowledge index, settings and workflow code, and that any of them can change on its own. It makes five claims this demo tests:

1. **Records.** A record that names versions (a prompt name, a requested model alias) can't explain why an answer changed. One that holds content hashes, the model that answered and the tool list served can name a changed component. Only one that also holds what can't be rebuilt (tool results, retrieved text, the date the model was given) can separate "the world changed" from "the model read the same evidence differently".
2. **Pinning.** A model alias in a release lets the answers change with no release; a pinned snapshot with an expected id doesn't, and the record shows which happened.
3. **Reconstruction.** A past request can be rebuilt from its record and content-addressed stores, and checked against a hash taken when it was sent. A prompt edited in place, a deleted index or a tool result kept by reference breaks the rebuild, detectably or silently.
4. **Rollout and rollback.** Assigning a canary by request mixes releases inside a conversation; assigning by conversation doesn't. Rolling back works only if the old release can read what the new one wrote, and if what it references still exists.
5. **In-flight runs.** An approval created under one release and executed under another, a checkpoint read by newer code and a history that names a renamed tool each need a rule decided in advance.

And one claim about a real implementation (Part M): **an MCP server's self-reported version doesn't tell you whether its tools changed**, and a client can keep using a cached tool list after the server changed it.

## What this demo does not claim

- **Nothing about real model behaviour.** The model is a stand-in (`provider.py`) whose reading rules are written below and configured in `data/`. When a reply changes, it changes because a configured rule says so. The demo measures what the records can tell a person investigating the change, not how any real model reacts to a reworded description or a moved alias.
- **No exactly-once claims.** Where a refund is involved, the demo counts the refunds the billing stand-in holds and the approvals that led to them.
- **No latency, cost or reliability figures.** Time is a fake clock.
- **No claim about any provider's naming or retirement policy** beyond what the article quotes from their documentation. The retirement dates in `data/` are fictional.
- **Part B (optional, Ollama)** records what one local runtime reports when a tag is moved; it says nothing about hosted providers.

## What is simulated, configured, and measured

- **Simulated:** the model provider (an alias table and two snapshots with different reading rules, plus configured "misreads"); a help center in two index versions; a billing system; a tool server that serves tool definitions and reports a version string (Part A); a memory store; an approval desk; a run store with checkpoints.
- **Configured:** everything in `data/`: releases (manifests), prompts, tool definitions, help-center versions, invoices, the alias table and when it moves, the retirement table, the scenarios.
- **Measured (observed and counted):** the records each design writes; the fields that differ between two records; the classification the diagnosis code makes from them; rebuilt request hashes against send-time hashes; counts of conversations, notes, refunds, approvals, refusals; in Part M, the version string, tool definitions and `ttlMs` the real SDK reports, and the list a cached client returns; in Part B, the strings and digests Ollama reports.

## The system

Python 3.12 standard library for Part A. Part M uses the official MCP Python SDK, `mcp==2.3.0` with the same pins as `ai-tooling-examples/03-mcp-tools`. Part B uses a local Ollama over HTTP.

### Releases

A release is an immutable JSON manifest in `data/releases/`, identified by `release` (format `support-YYYY-MM-DD.N`). It names:

- `model`: `id` (what is sent), `expected` (the id each response should report, or `null` when `id` is an alias), `settings`;
- `prompt`: `name` (for people) and `sha256` (of the template text);
- `tools`: per tool `name` and `definition_sha256` (SHA-256 of the canonical JSON of name, description and input schema: `json.dumps(obj, sort_keys=True, separators=(",", ":"))`), plus `tool_server` (`name`, `version` it is expected to report) and `tool_list_sha256` (SHA-256 of the canonical JSON of the list of definitions, sorted by name);
- `workflow`: a commit string and `max_steps`;
- `knowledge`: `index_version`, embedding settings (recorded only; retrieval here is lexical), `top_k`;
- `memory_schema`: the version of memory notes it writes and reads;
- `evaluated_with`: an evaluation-set name and hash (recorded only; no evaluation is run);
- `dependencies`: a lockfile hash (recorded only).

The releases:

| Release | Model | Prompt | Tools | Index | Memory notes | Used by |
|---|---|---|---|---|---|---|
| `support-2026-10-06.1` | `example-model-2026-08-01` (pinned) | `support-v6` | `tools-v3` | `kb-2026-11-20` | v1 | an old rollback target |
| `support-2026-11-24.1` | `example-model-latest` (alias, `expected: null`) | `support-v7` | `tools-v3` | `kb-2026-11-20` | v1 | globex; the V1 worlds |
| `support-2026-11-24.2` | `example-model-2026-10-01` (pinned, expected the same) | `support-v7` | `tools-v3` | `kb-2026-11-20` | v1 | acme |
| `support-2026-11-30.3` | `example-model-2026-10-01` | `support-v8` | `tools-v4` (`issue_refund` renamed `create_refund`) | `kb-2026-11-20` | v2 (field renamed) | the canary |
| `support-2026-11-30.3b` | as `.3` | `support-v8` | `tools-v4` | `kb-2026-11-20` | v2 written with both field names | the add-before-remove variant |
| `support-2026-11-30.4` | as `.2` | `support-v8` | `tools-v3` (unchanged) | `kb-2026-11-20` | v1 | a release that doesn't touch the tools |

### The provider stand-in

`example-model-latest` is an alias. It points at `example-model-2026-10-01` until the configured move time (`2026-11-26T00:00:00Z` in V2; "between Tuesday and today" in V1b and V1h), then at `example-model-2026-11-15`. A response reports the snapshot that served it (as OpenAI's and Anthropic's responses report a `model`).

Both snapshots answer the refund question by reading the rendered request:

- the date: the line `Today's date: YYYY-MM-DD` in the system prompt;
- the window: the first `within N days of purchase` in the retrieved help-center text, unless the system prompt contains `Annual renewals can't be refunded after N days.`, which then wins;
- the purchase date: the field that the `get_invoices` description names in the sentence `` `<field>` is the purchase date`` (`example-model-2026-10-01`); if the description has no such sentence, the field `issued`. `example-model-2026-11-15` always reads `issued`;
- the verdict: refundable if the invoice's `status` is `paid` and (date − purchase date) ≤ window days.

The reply is `Yes: <invoice> was paid on <purchase date>, <n> days ago, and refunds are possible within <w> days of purchase.` or `No: <invoice> was paid on <purchase date>, <n> days ago; refunds are possible within <w> days of purchase.` A **misread** is configured per request id in `data/`: the snapshot then reads `issued` regardless of the description. This stands in for sampling at a temperature above 0; the record does not see it.

### The agent

For a question it: renders the system prompt from the release's prompt template and today's date; retrieves the top section from the release's index version; calls `get_invoices` on the tool server (one call); sends the rendered request to the provider; returns the reply. It is not a model loop; the tool call is fixed, because the subject is the record, not tool choice.

### Three record designs

Every request writes all three, from the same events:

- **R0, names** (what the support assistant logged in Article #31): `prompt_name`, `model_requested`, `reply`.
- **R1, versions and hashes:** `release`, `prompt_name`, `prompt_sha256` (of the template text actually rendered), `model_requested`, `model_returned`, `settings`, `tool_server_version` (as reported), `tool_list_sha256` and per-tool `definition_sha256` (of the list actually served and sent), `index_version`, `retrieved_section_ids`, `retrieved_sha256`, `tool_calls` (name, arguments SHA-256), `tool_results_sha256`, `request_sha256` (of the full rendered request sent to the provider), `reply_sha256`, `workflow_commit`.
- **R2, versions plus values:** everything in R1, plus `date_given` (the date in the prompt), `retrieved_text`, `tool_results` (by value), `user_message`, `reply`.

### Diagnosis (`diagnose.py`)

Given a "Tuesday" and a "today" record under one design, list the fields whose values differ, ignoring `request_id` and record timestamps. Then classify:

1. **release input changed** if any of `release`, `prompt_sha256`, `prompt_name`, `model_returned`, `model_requested`, `settings`, `tool_list_sha256`, a `definition_sha256`, `tool_server_version`, `index_version`, `workflow_commit` differs; name those fields;
2. else **evidence changed** if any of `retrieved_sha256`, `retrieved_text`, `tool_results_sha256`, `tool_results`, `user_message` differs; name them;
3. else **no recorded input changed** (only the reply, the request hash, or `date_given` differ).

Under R2 only, an **evidence check** then recomputes the verdict from the recorded values (the window from `retrieved_text`, the purchase date from the `paid` field of `tool_results`, `date_given`, the `status`) by the help center's rule (the help-center text, not the prompt), and marks each reply's verdict (`Yes`/`No`) as consistent or inconsistent with it.

## Scenarios and predictions

The fictional customer is C-1001 (user u_42 at tenant acme). Invoice INV-1007 is an annual renewal. Unless a world says otherwise, it was issued 2026-10-20 and paid 2026-11-02, `status: paid`. "Tuesday" is 2026-11-24; "today" is 2026-11-29. The question: "Can my annual renewal INV-1007 still be refunded?"

### V1: why did the answer change? (eight worlds × three designs)

Each world starts from release `support-2026-11-24.1`, `kb-2026-11-20`, `tools-v3` served by tool server `billing-tools` reporting `4.12.0`. It sends the question on Tuesday, applies one change, and sends it again today.

| World | Change between Tuesday and today | Tuesday reply | Today reply |
|---|---|---|---|
| a | the prompt `support-v7` edited in place (same name): adds `Annual renewals can't be refunded after 14 days.` | Yes (22 days, window 30) | No (27 days, window 14) |
| b | the alias moves to `example-model-2026-11-15` | Yes | No (reads `issued`: 40 days) |
| c | the help center is rebuilt as `kb-2026-11-24`, where the refund section says `within 14 days of purchase` | Yes | No (27 > 14) |
| d | the tool server is redeployed with a reworded `get_invoices` description that drops `` `paid` is the purchase date``; it still reports `4.12.0` | Yes | No (reads `issued`: 40 days) |
| e | nothing; INV-1007 in this world was issued and paid 2026-10-27 | Yes (28 days) | No (33 days) |
| f | billing corrects INV-1007's `paid` from 2026-11-02 to 2026-10-20 | Yes | No (40 days) |
| g | nothing; today's request is configured as a misread | Yes | No (reads `issued`: 40 days) |
| h | b and c together | Yes | No |

Predicted classification:

| World | R0 | R1 | R2 | R2 evidence check (Tuesday / today) |
|---|---|---|---|---|
| a | no recorded input changed | release input: `prompt_sha256` | release input: `prompt_sha256` | consistent / inconsistent |
| b | no recorded input changed | release input: `model_returned` | release input: `model_returned` | consistent / inconsistent |
| c | no recorded input changed | release input: `index_version` (and `retrieved_sha256` listed) | release input: `index_version` (and `retrieved_sha256`, `retrieved_text` listed) | consistent / consistent |
| d | no recorded input changed | release input: `tool_list_sha256`, `get_invoices` `definition_sha256` (and `tool_server_version` does **not** differ) | the same | consistent / inconsistent |
| e | no recorded input changed | no recorded input changed | no recorded input changed (`date_given` differs) | consistent / consistent |
| f | no recorded input changed | evidence changed: `tool_results_sha256` | evidence changed: `tool_results_sha256`, `tool_results` | consistent / consistent |
| g | no recorded input changed | no recorded input changed | no recorded input changed (`date_given` differs) | consistent / inconsistent |
| h | no recorded input changed | release input: `model_returned`, `index_version` | the same | consistent / **consistent** |

Expected lessons, written now so they can be checked:
- R0 names nothing in 8 of 8 worlds.
- R1 names the changed component in a–d and h, sees that a tool result changed in f but not how, and can't tell e from g.
- R2 separates e (the evidence check passes both: the date moved the answer) from g (same evidence, inconsistent reading).
- h: the record names two changes and can't say which one moved the answer. The evidence check passes today's reply even though the snapshot read the wrong field, because both readings reach "No" (40 > 14 and 27 > 14). A check on the verdict can't see a wrong reason that reaches the right verdict.
- d: the tool server's version string is the same in both records.

**Negative control NC1:** R2 with `tool_results` kept by reference (the invoice id only, no value and no hash). World f is then classified "no recorded input changed", and the evidence check can't run. This shows the comparison can fail.

### V2: a pin per tenant

acme runs `support-2026-11-24.2` (pinned snapshot); globex runs `support-2026-11-24.1` (alias). Each tenant sends the question 5 times a day on 2026-11-24, 25, 26 and 27 (40 requests). The alias moves at 2026-11-26T00:00:00Z.

Predictions:
- Replies served by `example-model-2026-11-15`: acme 0 of 20, globex 10 of 20 (all on the 26th and 27th).
- Release ids recorded: acme 1 distinct, globex 1 distinct.
- Distinct `model_returned` per release: `.2` 1; `.1` 2.
- The check "returned == expected" fires 0 times for acme. It can't run for globex (expected is `null`): 20 records "not checkable".
- globex replies change from Yes to No on the 26th with no change of release id: 10 replies.

### V3: rebuilding a past request

Rebuild each world's Tuesday request (V1) from its R2 record plus the content-addressed stores (prompts by SHA-256, tool definitions by SHA-256), and compare the SHA-256 of the rebuilt request with the record's `request_sha256`.

- **V3a.** All 8 Tuesday requests rebuild byte-identical: 8 of 8 match.
- **V3b.** World a, with prompts looked up by name (`support-v7`) in the mutable store instead of by hash: the rebuild uses today's text, and the hashes don't match: 1 mismatch, detected. **NC2:** the same rebuild with the send-time hash check switched off reports "rebuilt" with the wrong prompt: 0 detected.
- **V3c.** World c, after `kb-2026-11-20` is deleted: from R1 (section ids and a hash, no text) the rebuild fails, unresolvable; from R2 (text by value) it matches.
- **V3d.** World f: rebuilding the tool result by asking billing today. From R1, today's result has a different hash from the recorded `tool_results_sha256`: detected, but the old value can't be recovered. From R2, the recorded value is used and the request hash matches.

### V4: canary assignment

200 conversations of 4 turns (ids `conv-000` to `conv-199`), 10% on `support-2026-11-30.3`, the rest on `.2`.

- **By request:** a turn goes to the canary if `int(sha256(f"{conversation}:{turn}"), 16) % 100 < 10`. Expected number of conversations that mix releases: 200 × (1 − 0.9⁴ − 0.1⁴) = 68.9. Predicted range: 49 to 89 (± 3 standard deviations of a binomial with p = 0.344). The exact count is reported.
- **By conversation:** a conversation goes to the canary if `int(sha256(conversation), 16) % 100 < 10`. Predicted: 0 conversations mix releases. The number on the canary is reported.
- **By tenant:** acme's conversations (even ids) on `.3`, globex's (odd ids) on `.2`: 0 mixed, 100 on the canary.

### V5: rollback

**V5a, stored state.** During the by-conversation canary (V4), each turn on `.3` writes one memory note in schema v2 (`refund_window_days`, renamed from v1's `refund_window`). Then traffic rolls back to `.2`, which reads v1 notes. Two readers for `.2`:
- strict (a required field): every v2 note raises: predicted failures = number of notes written by `.3`;
- lenient (a missing field becomes `null`): every v2 note is read with no window, silently: the same number, as silent misreads.

With `.3b`, which writes both field names, `.2` reads all of them correctly: 0 failures, 0 misreads.

**V5b, what a rollback target needs.** A preflight check before pointing traffic at a release: every model it pins is not retired on the rollback date (from `data/retirements.json`), its index version exists, its prompt and tool definitions exist in the content stores, and it can read the memory schema written since. On 2026-12-02:
- rollback `.3` → `.2`: refused when only `.3` (not `.3b`) has written notes (memory schema v2 unreadable); allowed after `.3b`;
- rollback to `support-2026-10-06.1`: refused (its model `example-model-2026-08-01` retires 2026-12-01);
- rollback to `.2` after `kb-2026-11-20` is deleted: refused (index missing).

### V6: in-flight runs

Customer C-1001's invoice INV-1002 ($25.00) was charged twice. Under `.2`, a run proposes `issue_refund(customer C-1001, invoice INV-1002, amount 25.00)`, which needs a person's approval. The approval request stores a fingerprint: SHA-256 of tool name, the tool's `definition_sha256`, the canonical arguments and the customer (agreed with the #52 session: the release is not part of it). The run is checkpointed with its release. Then `.3` (which renames the tool) goes live, and a manager approves.

| Design | What happens on approval | Refunds billing holds | Approvals |
|---|---|---|---|
| V6a resume on the current release, tool looked up by name | `issue_refund` is not in `.3`: the run fails with `unknown_tool` | 0 | 1, stuck at approved |
| V6b resume on the current release, the rename mapped to `create_refund` | the fingerprint of `create_refund` differs from the approved one: refused, a new approval request is created | 0 | 2 (1 superseded, 1 pending) |
| V6c (negative control) the rename mapped, fingerprint not checked | `create_refund` runs on an approval of a different action | 1 | 1 |
| V6d the run pinned to the release it started with | resumes on `.2`, fingerprint matches, `issue_refund` runs | 1 | 1 executed |
| V6e resume on `.4` (prompt changed, tools unchanged) | fingerprint matches (same tool, same definition), runs | 1 | 1 executed |

**V6f, a checkpoint read by newer code.** A checkpoint written by `.2` has no `deadline_at`; `.3`'s runner requires it. Without a schema version and an upgrade on load, resuming raises (1 crash). With `schema_version` and an upgrade function, it resumes (0 crashes) and the record says which upgrade ran.

**V6g, histories that name a renamed tool.** 50 stored conversations (fixture), 12 of which contain a call to `issue_refund`. A load check under `.3` lists conversations whose history names a tool that `.3` doesn't have: predicted 12, the same 12 ids as the fixture.

### V7: the deprecation inventory

On 2026-11-29, list every model referenced by a release that is live, in canary, a rollback target, pinned by a tenant, or pinned by an in-flight run, plus the embedding model, against `data/retirements.json` (fictional dates). Predicted rows:
- `example-model-2026-08-01` (rollback target `support-2026-10-06.1`): retires 2026-12-01, in 2 days;
- `example-model-2026-10-01` (`.2`, `.3`, `.3b`, `.4`, acme, the in-flight run): retires 2027-03-01, in 92 days;
- `example-model-latest` (`.1`, globex): an alias; the snapshot behind it is not in the release, so "unknown";
- `example-embed-v2` (every release's index): retires 2027-01-15, in 47 days; replacing it needs a re-index.

## Part M: a real MCP server and client (mcp 2.3.0)

The tool server `billing-tools` is built three ways with `mcp.server.mcpserver.MCPServer` and launched over stdio. The client is `mcp.Client` in its default mode (2026-07-28 first). Predictions come from reading the SDK source (2026-11-29) and the specification.

- **M1a.** Build 1: `version="4.12.0"`, `tools-v3` definitions. Build 2: `version="4.12.0"`, `get_invoices` description reworded as in V1d. Build 3: build 2 with no `version` argument. Predicted `server_info.version` as the client sees it: `4.12.0`, `4.12.0`, `""` (the constructor default is `""`; the low-level server's docstring says "An unversioned server reports an empty `version`; the SDK never substitutes its own").
- **M1b.** The host hashes what `list_tools()` returns, in the manifest's canonical form (name, description, input schema). Predicted: build 1 matches the manifest for all three tools; builds 2 and 3 differ for `get_invoices` only. The host in `refuse` mode refuses builds 2 and 3 before any tool call (`tool_definition_mismatch`); in `flag` mode it proceeds and records the mismatch.
- **NC3.** The host hashing tool names only: builds 2 and 3 "match".
- **M2, a cached tool list.** In-process server; the client gets `cache=CacheConfig(clock=<fake clock>)`.
  - **M2a.** Server built with `cache_hints={"tools/list": CacheHint(ttl_ms=300000)}` (the spec's own example value). At t=0 the client lists tools (v3 description). At t=60 s the server replaces `get_invoices` with the reworded definition (`remove_tool` then `add_tool`, no notification). At t=120 s the client lists again: predicted stale (the v3 description, served from cache). At t=301 s: the reworded description.
  - **M2b.** The same with no `cache_hints` (the SDK default, `ttlMs` 0): at t=120 s, the reworded description.
  - **M2c.** As M2a, but the client holds `listen(tools_list_changed=True)` and the server sends a tools-changed notification after the swap: at t=120 s, the reworded description. If the SDK can't send that notification from outside a request in this setup, M2c is recorded as not built, with the reason.
  - Observed and reported: the `ttlMs` value on each `tools/list` result as the client sees it.

## Part B (optional): a moved tag in Ollama

Under the shared Ollama lock (`${TMPDIR}/snehalagrawal-ollama.lock`), after 60 s with no other client on port 11434:
1. `ollama cp llama3.2:1b support-model:latest`; record `/api/tags` digest for `support-model:latest`; send 3 requests to `/api/chat` with `model: support-model:latest`, temperature 0, seed 42, `num_predict` 64, `keep_alive` 0; record each response's `model` field.
2. `ollama cp llama3.2:3b support-model:latest`; repeat.
3. `ollama rm support-model:latest`; unload both models.

Predictions: the response `model` field is `support-model:latest` in all 6 responses; the digest differs between steps 1 and 2 and equals the digest of `llama3.2:1b` and `llama3.2:3b` respectively. No prediction about the replies' text. Isolation is checked from the server log (count of `/api/chat` lines in the window = 6).

## Runs

- `python/run.py` runs Part A (V1–V7) and writes `runs/<time>/results.json` and `report.txt`. Part M: `python/part_m.py` in its own virtual environment, writing `runs/<time>/part-m.json`. Part B: `python/part_b.py`.
- Before the code freeze: unit tests on the hashing, diagnosis, evidence check and fingerprint; the report path run on fixtures; the negative controls run.
- Three reported runs of Parts A and M after the freeze. Their `results` sections (environment excluded) must be identical by SHA-256; the report says so or lists the differences. Part B runs once.
- Every prediction above is compared in the report as held / missed. A missed prediction stays missed; the code is not changed to pass it.
