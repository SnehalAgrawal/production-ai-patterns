# 10-versioning-ai-agents-and-their-dependencies

Companion code for **[Versioning AI Agents and Their Dependencies](https://snehalagrawal.com/articles/versioning-ai-agents-and-their-dependencies/)** (Article #51).

A customer asks the support assistant on Tuesday whether an annual renewal can still be refunded, and it says yes. On Sunday it says no. The article's claim is that you can only say why if you recorded what the system was each time: which prompt, model, tool definitions and index ran, and what the tools returned. This demo injects each possible cause on purpose and checks what three kinds of request record can tell you. It also checks the other things the article says a release needs:

1. **Records.** For eight causes of a changed answer, what a record of names, a record of versions and hashes, and a record that also keeps values can each say.
2. **Drift.** What ran, compared with what the release's manifest says should run.
3. **Pinning.** One tenant on a pinned model snapshot, another on a model alias that moves.
4. **Reconstruction.** Rebuilding Tuesday's request from its record, checked against a hash taken when it was sent.
5. **Rollout and rollback.**
   - canary assignment by request, by conversation, and by tenant;
   - a rollback after the new release wrote memory notes the old one can't read;
   - what a rollback target needs before traffic goes to it.
6. **In-flight runs.** An approval created under one release and executed after a release renamed the tool; a checkpoint read by newer code; stored histories that name a removed tool.
7. **Retirement.** An inventory of every model a release, a tenant, a rollback target or a run depends on.
8. **Part M, a real MCP server.** With the official MCP Python SDK (`mcp==2.3.0`):
   - what a client sees as the server's version when a tool's description changes;
   - whether a hash of the served definitions catches it;
   - what the client's response cache serves after the server changed.
9. **Part B (optional), a moved tag in Ollama.** What a local runtime reports when the tag you call is pointed at a different model file.

**What you need.**
- **Part A:** Python 3.10 or later and nothing else. It makes no network calls, uses no model, needs no API key, and runs in under a second.
- **Part M:** a virtual environment with the pinned SDK. Once installed, it needs no network.
- **Part B:** Ollama with `llama3.2:1b` and `llama3.2:3b`.

Everything was run on Python 3.12.13 on macOS.

**This is an educational example.** The model is a stand-in with written reading rules, so the demo shows what each record can tell an investigator. It doesn't show how a real model reacts to a moved alias or a reworded description. The customers, invoices, releases and retirement dates are fictional.

**Two freezes.**
- **v1:** `PROTOCOL.md` and the data were written before any code, then the code was frozen.
- **Review:** two delegated reviews by separate Claude agents, one probing the demo from a scratch copy and one checking the article against these results and its sources. A model checking a model's work, so "checked by a second model", not a person's review.
- **Addendum:** their findings were written into `PROTOCOL-ADDENDUM-1.md` and hashed before any code changed. That added drift (V8), a preflight that checks what will resolve and every model, a Part M pin taken separately from the run, a host that actually calls the tool, and two measured cache variants.
- **v2:** the code was frozen again.

v1's results are kept unchanged in `results/v1/`. Everything below describes v2 unless it says otherwise.

## What is simulated, configured, and measured

- **Simulated:**
  - **The model provider** (`provider.py`): an alias table and two snapshots that answer the refund question by reading the request with the rules in `PROTOCOL.md`.
    - `example-model-2026-10-01` reads the payment date from the field the `get_invoices` description names ("`paid` is the purchase date"), or the issue date if it names none.
    - `example-model-2026-11-15`, and the one configured misreading (which stands in for sampling), always read the issue date.
  - **The rest:** a help center in two index versions, billing, a tool server that serves definitions and reports a version string, memory notes, approvals and checkpoints.
- **Configured:** everything in `data/`: six release manifests, the prompts, tool definitions, help-center versions, invoices, the alias move, the retirement table and the scenarios. `data/` (except `part-m-pinned.json`) was written by `tools/make_data.py` (SHA-256 `f699f8ef…`) before any demo code, and is frozen by hash with the protocol.
- **Measured (observed and counted):**
  - **Part A:** the three records each request writes; the fields that differ between two records; the classification the diagnosis makes from them; drift against the manifest; rebuilt request hashes against send-time hashes; counts of conversations, notes, refunds, approvals and refusals.
  - **Part M:** what the real SDK client reports and returns, and the tool calls the host made.
  - **Part B:** what Ollama reports.

## Run it

```bash
cd python
python3 -m unittest test_versioning -v   # 24 unit tests
python3 run.py                           # Part A: checks the freeze, runs V1-V8, writes runs/part-a-<time>/
python3 compare.py ../runs/part-a-*/results.json   # results sections identical across runs?

# Part M (real MCP SDK)
cd .. && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-part-m.txt && cd python
../.venv/bin/python part_m.py            # writes runs/part-m-<time>/ (data/part-m-pinned.json is the release-time pin)

# Part B (optional; Ollama, llama3.2:1b and llama3.2:3b)
./part_b.sh                              # takes a lock, waits for 60 s with no other client, writes results/part-b-*
```

`run.py --dev` and `part_m.py --dev` skip the freeze check, for when you change the code. Each report lists every prediction from the protocol and the addendum as held or missed, and exits 1 if any missed. `part_m_pin.py` wrote `data/part-m-pinned.json` once and refuses to overwrite it.

## The runs described here

**v1.**
- `PROTOCOL.md` (`0f347c96…`) and `data/` were written first and hashed at 2026-11-29 08:24:16 UTC, before any code (`results/protocol-freeze.txt`).
- Code frozen at 08:31:19 UTC (32 files).
- Three runs: Part A 83/83 each, Part M 8/8 each. All in `results/v1/`.

**Review and addendum.**
- `PROTOCOL-ADDENDUM-1.md` (`26e43c79…`) was hashed at 08:46:18 UTC, before any v2 code change.
- `data/part-m-pinned.json` (`825cd3ce…`) was recorded after it, by a separate launch of build 1.

**v2.**
- Code frozen at 08:49:48 UTC (`results/freeze.json`, 36 files).
- Three reported runs of Part A (08:49:48, 08:49:56, 08:50:04 UTC): **98/98 predictions held** each. Results section SHA-256 `687897d3…` in all three.
- Three of Part M (08:49:56, 08:50:03, 08:50:11 UTC), mcp 2.3.0 and mcp-types 2.3.0: **12/12 held** each, results `31bc2605…` in all three (`results/compare.txt`).

**Part B** ran once, under the shared lock, on the v1 code. Its code didn't change in v2, so it wasn't re-run.

**The comparison can fail, and the tests can catch a bug:**
- **v1:** a broken diagnosis gave 81/83 (`results/v1/negative-control-dev.txt`).
- **v2:** a preflight that skips the embedding model gave 97/98 and exited 1 (`results/negative-control.txt`).
- **Mutations:** 8 code mutations each failed the unit test meant to catch them (`results/mutations.txt`).

## Results

### V1: why did the answer change?

The worlds run under release `support-2026-11-24.1`, which names the model alias `example-model-latest` (globex's release). The question is "Can my annual renewal INV-1007 still be refunded?", asked on Tuesday 2026-11-24 and again today, 2026-11-29.
- **The invoice:** issued 2026-10-20 and paid 2026-11-02, so 22 days on Tuesday and 27 today.
- **The help center:** "within 30 days of purchase".
- **Between the two days**, the world changes one cause (two in h; nothing in the system in e and g).
- **The replies:** every Tuesday reply was "Yes" and every reply today was "No".

Three record designs, written from the same events:
- **R0, names:** the prompt's name, the model requested, the reply. This is what the support assistant in Article #31 logged.
- **R1, versions and hashes:**
  - the release id;
  - the SHA-256 of the prompt text actually rendered;
  - the model requested and the model that answered;
  - the settings;
  - the tool server's reported version;
  - a hash of each tool definition served and of the whole list (name, description and input schema);
  - the index version, the retrieved section ids and a hash of their text;
  - the tool call and a hash of the tool results;
  - a hash of the full request sent.
- **R2, versions plus values:** R1, plus the date given to the model, the retrieved text, the tool results, the user's message and the reply.

`diagnose.py` compares the two records under each design and says one of four things:
- "release input changed";
- "evidence changed" (the retrieved sections or text, the tool results, the message);
- "other recorded input changed" (the date given, the tool call);
- "no recorded input changed" (only the reply and the request and reply hashes differ).

With R2, an evidence check also re-applies the help center's rule to the recorded evidence and says whether each reply agrees with it. It runs only when both records hold the tool results by value.

| World: what changed | R0 | R1 | R2 | R2 evidence check (Tue / today) |
|---|---|---|---|---|
| a: the prompt `support-v7` edited in place (same name) | nothing | `prompt_sha256` | `prompt_sha256` | consistent / inconsistent |
| b: the alias moved to a new snapshot | nothing | `model_returned` | `model_returned` | consistent / inconsistent |
| c: help center rebuilt (`kb-2026-11-20` → `kb-2026-11-24`, 30 → 14 days) | nothing | `index_version` | `index_version` | consistent / consistent |
| d: tool server redeployed: `get_invoices` description reworded, version still `4.12.0` | nothing | `definition_sha256.get_invoices`, `tool_list_sha256` | the same | consistent / inconsistent |
| e: nothing; the renewal was paid 2026-10-27 (28 days, then 33) | nothing | nothing | other: `date_given` | consistent / consistent |
| f: billing corrected the payment date | nothing | evidence: `tool_results_sha256` | evidence: `tool_results` and its hash | consistent / consistent |
| g: nothing; today's reply is a configured misreading | nothing | nothing | other: `date_given` | consistent / **inconsistent** |
| h: b and c together | nothing | `index_version`, `model_returned` | the same | consistent / **consistent** |

What the table shows:
- **R0 names nothing in 8 of 8 worlds.** The prompt's name and the model alias were the same on both days.
- **R1 names the component in a–d and h.** In d it does so although the tool server reported the same version on both days. In f it sees that the tool result changed, but not how. It can't tell e from g: in both, only the request hash and the reply differ.
- **R2 tells e from g, through the evidence check.**
  - The diff itself gives both the same answer: only the date given changed.
  - In e both replies agree with their evidence, so the date moved the answer.
  - In g today's reply contradicts the evidence it was given: the same evidence, read differently.
- **The evidence check is possible here only because the business rule has a deterministic statement** (a date comparison), which `diagnose.py` re-implements. It judges against the help center, not against what the model was told: world a's reply followed the edited prompt and is marked inconsistent. Most real tasks don't have such an oracle.
- **h shows two limits.**
  - The record names two changes and can't say which one moved the answer.
  - The evidence check passes today's reply, although the new snapshot read the wrong date field, because both readings reach "No" (40 > 14 and 27 > 14). A check on the verdict can't see a wrong reason that reaches the right verdict.
- **Negative control (NC1).** R2 with the tool results kept by reference only (the invoice id): world f is classified by the date alone ("other recorded input changed"), and the evidence check is skipped. The changed tool result is invisible.

### V8: drift, what ran against the manifest

The runtime here reads the manifest's *names* and resolves them at request time: the prompt by name from a store that can be edited, the help center's live index, and the tools the server serves. That is how the changes in worlds a, c and d reached a running release. `drift.py` compares each record with its release's manifest:

| World | Tuesday | Today |
|---|---|---|
| a | none | `prompt_sha256` |
| b | none | none |
| c | none | `index_version` |
| d | none | `definition_sha256.get_invoices`, `tool_list_sha256` |
| e, f, g | none | none |
| h | none | `index_version` |

Every record also shows "model: not checkable (alias)", because `.1` names an alias and so has no expected id. That's why the moved alias (b, and half of h) is invisible to drift too.

### V2: a pin per tenant

acme runs `support-2026-11-24.2` (snapshot `example-model-2026-10-01`, expected the same). globex runs `.1` (the alias). Each tenant sent the question 5 times a day from 24 to 27 November, and the alias moved at 2026-11-26 00:00 UTC.

| | acme (pinned) | globex (alias) |
|---|---|---|
| replies served by the new snapshot | 0 of 20 | 10 of 20 |
| release ids in the records | 1 | 1 |
| models that answered | 1 | 2 |
| "returned = expected" check | 20 ok | 20 not checkable (no expected id) |
| replies that changed to "No" | 0 | 10, from 2026-11-26 10:00, with no release |

acme's check can't fail with this provider, because a pinned id always returns itself. It illustrates what the check reads; it isn't evidence that the check catches anything. Article #41's demo showed it catching a changed returned model.

### V3: rebuilding Tuesday's request

Identity is the SHA-256 of the request's canonical JSON (sorted keys, no spaces), not of the bytes sent on the wire.

| Case | Result |
|---|---|
| V3a: all 8 Tuesday requests, from R2 plus the content-addressed stores (prompts and tool definitions by hash) | 8 of 8 identical to the send-time hash |
| V3b: world a, prompt looked up by name in the mutable store | mismatch, detected; by hash: match |
| NC2: the same, with the send-time hash check off | "rebuilt", with the wrong prompt, nothing detected |
| V3c: world c after `kb-2026-11-20` was deleted | from R1 (section ids): unresolvable; from R2 (text): match |
| V3d: world f, tool result rebuilt by asking billing today | from R1: mismatch with the recorded hash, detected, old value lost; from R2: match |

### V4: canary assignment

200 conversations of 4 turns, 10% to `support-2026-11-30.3`:

| Assignment | Conversations that mixed releases | On the canary |
|---|---|---|
| by request (hash of conversation and turn) | **64** (expected 68.8, predicted range 49–89) | 64 conversations, 69 turns |
| by conversation | 0 | 23 conversations, 92 turns |
| by tenant (acme's 100 conversations) | 0 | 100 conversations |

All 64 conversations that touched the canary by request also touched the control. The count depends on the conversation length and on these 200 ids.

### V5: rollback

During the by-conversation canary, `.3` wrote 92 memory notes in schema v2, where the field `refund_window` was renamed `refund_window_days`. Rolling back to `.2`, which reads v1:
- a strict reader failed on all 92;
- a lenient reader read all 92 with no window, silently.

With `.3b`, which writes both field names, `.2` read all 92 correctly. (The equal counts follow from the setup; what the scenario shows is the difference between failing loudly and silently.)

A preflight runs before traffic goes to a release (on 2026-12-02 unless stated). It checks:
- that the target's models, chat and embedding, aren't retired;
- that the target isn't an alias;
- that its index, prompt and tool definitions exist;
- that its own reader can read the stored notes;
- that its names resolve now to what its manifest pins: the named prompt's text, the live index, and the served tool list.

| Rollback target | Preflight |
|---|---|
| `.2` after the `.3` canary | refused: 92 stored memory notes unreadable |
| `.2` after the `.3b` canary | allowed |
| `support-2026-10-06.1` | refused: model `example-model-2026-08-01` retired on 2026-12-01 |
| `.2` with `kb-2026-11-20` deleted | refused: index missing; the live index resolves to `kb-2026-11-24` |
| `.2` with `support-v7` edited in place | refused: the prompt resolves to text with a different hash than the manifest |
| `.2` with the live index on `kb-2026-11-24` | refused: the live index resolves to `kb-2026-11-24` |
| `.2` on 2027-02-01 | refused: embedding model `example-embed-v2` retired on 2027-01-15 |
| `support-2026-11-24.1` | refused: the model is an alias, so its snapshot and retirement date are unknown |

In v1, the preflight checked only what existed and only the chat model. The review showed it would have allowed the fifth, seventh and eighth rows.

### V6: an approval across a release

Under `.2`, a run proposed `issue_refund` for C-1001's INV-1002 ($25.00, charged twice). A manager approved it after `.3`, which renames the tool `create_refund`, went live. The approval is bound to a fingerprint: the SHA-256 of the tool name, the tool's definition hash, the arguments and the customer. The release is not part of it, as agreed with Article #52's demo.

| Resume design | Outcome | Refunds billing holds | Approvals |
|---|---|---|---|
| current release, tool by name | `unknown_tool` | 0 | approved, stuck |
| current release, rename mapped | refused: fingerprint differs; new approval requested | 0 | superseded, pending |
| current release, rename mapped, fingerprint not checked (control) | `create_refund` executed, a tool name and definition the approver never saw | 1 | executed |
| pinned to the release it started on (`.2`) | `issue_refund` executed under `.2` | 1 | executed |
| `.4` (prompt changed, tools unchanged) | `issue_refund` executed under `.4` | 1 | executed |
| `.4`, the pending amount written `"25"` instead of the approved `"25.00"` | refused: fingerprint differs; new approval requested | 0 | superseded, pending |
| `.4`, the pending action for customer C-1002 | refused: fingerprint differs; new approval requested | 0 | superseded, pending |

The fingerprint doesn't normalise values: `"25"` and `"25.00"` are different actions to it, which fails safe.

Two more results:
- **Checkpoint.** A checkpoint written by `.2` without `deadline_at` crashed `.3`'s runner (`KeyError`). With a schema version and an upgrade on load, it resumed, and the run recorded the upgrade (`1->2`).
- **Histories.** Of 50 stored histories, a load check under `.3` flagged the 12 that call `issue_refund`. The histories are generated from the fixture's own list, so "the same 12" shows the check working, not discovering anything.

### V7: the retirement inventory (2026-11-29, fictional dates)

| Model | Referenced by | Retires | Days left |
|---|---|---|---|
| `example-model-2026-08-01` | rollback target `support-2026-10-06.1` | 2026-12-01 | 2 |
| `example-embed-v2` | every release's index | 2027-01-15 | 47 |
| `example-model-2026-10-01` | `.2` (acme, the in-flight run), `.3`, `.3b`, `.4` | 2027-03-01 | 92 |
| `example-model-latest` | `.1` (globex) | unknown: an alias | |

## Part M: a real MCP server (mcp 2.3.0)

`mcp_server.py` builds the tool server `billing-tools` three ways with the SDK's `MCPServer`, served over stdio. The client is `mcp.Client` in its default mode, which negotiated protocol revision `2026-07-28` in every session. The pin, `data/part-m-pinned.json`, is what build 1 served when `part_m_pin.py` launched it once, the way a release would record the listing it was evaluated with. The descriptions are also compared, independently, with `data/tools.json`.

| Build | What changed | `server_info.version` the client saw | Against the pin | Descriptions vs `tools.json` | Host, refuse mode | Host, flag mode |
|---|---|---|---|---|---|---|
| 1 | none (`version="4.12.0"`) | `4.12.0` | all four match | all match | called `get_invoices` (1 call) | 1 call, no flag |
| 2 | `get_invoices` description reworded | `4.12.0` | `get_invoices` differs | `get_invoices` differs (the reworded text) | refused, 0 calls | 1 call, flagged `get_invoices` |
| 3 | build 2, `version` argument left out | `""` (empty) | `get_invoices` differs | the same | refused, 0 calls | 1 call, flagged |

- The empty version is the SDK's default. `MCPServer`'s constructor has `version: str = ""`, and a docstring in the SDK's source (`server/lowlevel/server.py`) says "An unversioned server reports an empty `version`; the SDK never substitutes its own." The specification calls the server's identity "self-reported by the server and is not verified by the protocol".
- **What the hash covers:** each tool's name, description and input schema. Not its title, annotations or `_meta`; the reviewer showed that changing `get_invoices`' title and annotations leaves the hash equal.
- **NC3:** a host that hashed tool names only matched builds 2 and 3.

**The client's cache (M2).** In M2a–c and M2e, a fake clock is injected through the client's `CacheConfig(clock=...)`. At t = 60 s the server replaced `get_invoices` with the reworded definition (`remove_tool`, then `add_tool`, which notify no one).

| Variant | `ttlMs` on `tools/list` | t = 0 | t = 120 s | t = 301 s |
|---|---|---|---|---|
| M2a: server hint 300000 (the spec's example value) | 300000 | old | **old, served from the client's cache** | reworded |
| M2b: SDK default | 0 | old | reworded | reworded |
| M2c: hint 300000; the client listening with `listen(tools_list_changed=True)`; the server publishes `ToolsListChanged` after the swap | 300000 | old | reworded (event received) | reworded |
| M2e: as M2c, but the server publishes nothing | 300000 | old | **old** (no event within 5 s) | reworded |
| M2d: hint 300000, the client's **default** `CacheConfig` and the real clock; listed again right after the swap | 300000 | old | **old** (immediately after the swap) | |

- M2a's observation was taken at one moment: a minute after the change, the old listing came back. By the hint, it would have until t = 300 s.
- M2d shows the client caches by default.
- M2e shows that changing a server's tools doesn't notify a listening client unless the server publishes the event.

No model is involved in Part M. The lesson for a record: hash the tool definitions you actually sent to the model on each request, not the list the server returns when someone asks later.

## Part B: a moved tag in Ollama (optional)

Ollama 0.40.19 on macOS 26.7.3 (arm64), run once on 2026-11-29 between 08:32:46 and 08:32:54 UTC. The launch command recorded battery power at 95% and a load average of 1.7 just before (`results/part-b-environment.txt`). `part_b.sh` waited for 60 s with no other client on port 11434 and held the shared lock for the whole run. A temporary tag, `support-model:latest`, was pointed at one model file and then another. Each time, the same self-contained question went three times: "In one sentence: can an annual renewal paid 27 days ago be refunded if the window is 30 days?" (temperature 0, seed 42, `num_predict` 64, `keep_alive` 0).

| Tag points at | Digest `/api/tags` gives for the tag | `model` field in the 3 responses | Replies |
|---|---|---|---|
| `llama3.2:1b` | `baf6a787fdff…` (the same as `llama3.2:1b`) | `support-model:latest` | "I'm not able to provide a definitive answer without knowing the specific terms…" (3 identical) |
| `llama3.2:3b` | `a80c4f17acd5…` (the same as `llama3.2:3b`) | `support-model:latest` | "Yes, an annual renewal paid 27 days ago can still be refunded if the window is 30 days…" (3 identical) |

4/4 predictions held. Every response reported the same `model` string while the model behind it changed, and so did the answer. Only the digest from a separate `/api/tags` call shows the move. The temporary tag was removed afterwards.

**Isolation** (`results/part-b-isolation.txt`).
- The quiet wait samples `lsof` every 5 s and ignores processes named `ollama`, so another client using the `ollama` CLI wouldn't count. The script prints its "0 other clients" line as fixed text.
- The real evidence is the server log in the run's window: 6 `/api/chat` lines, the run's 6 calls.
- It also has 7 `/api/generate` lines, against the 6 unloads the script makes. In the log's order, the seventh comes from `ollama rm`, which sent `HEAD /`, `/api/show`, `/api/generate` and `/api/delete` in sequence. That attribution is from the order alone, and the run doesn't depend on it.

The replies are one observation of two small local models on one question. They say nothing about either model's quality.

## Limits

- **The model is a stand-in.** Its replies change because its written rules say so. The demo shows what the records let you see, not how often real models change their answers, or how much a reworded description moves them.
- **The runtime records the manifest; it doesn't enforce it.** Prompts are loaded by name, the index from the live pointer, the tools as served. Drift (V8) and the preflight (V5) detect a mismatch; nothing here blocks a request at run time.
- **The diagnosis is a diff, not a cause.** In world h it names two changes and can't apportion them.
- **The evidence check is an oracle.** It re-implements the help center's rule, which a real task often can't, and it judges verdicts, not reasons.
- **Some results are illustrations by construction:**
  - V2's acme check can't fail with this provider;
  - V5a's counts are equal;
  - V6's history check uses the fixture's own list.
- **The records are written in one process.** There's no storage, retention, access control or erasure here. Article #41's demo covers keeping such records, and Article #48's deleting them.
- **R2 keeps personal data by value** (the message, the reply, the invoice). In a real system it needs the same retention and access rules as the rest of the customer's data.
- **Rollback is a preflight check, not a deployment.** Nothing here routes traffic.
- **Part A's tool server is a stand-in.** Part M checks the same point on the real SDK.
- **In-flight runs are records, not a workflow engine.** Durable engines replay histories, and that limits how workflow code may change. Article #47 covers that on a real Temporal server, and a reviewer's probe of its demo found that a patched case can't be rolled back.
- **No exactly-once claims.** V6 counts the refunds billing holds and the approvals behind them.

## Files

| File | What it is |
|---|---|
| `PROTOCOL.md`, `PROTOCOL-ADDENDUM-1.md` | The questions, the system and every prediction, written and hashed before any code; the review's findings, the changes and the new or amended predictions, hashed before the v2 code |
| `data/releases/*.json` | Six release manifests |
| `data/prompts.json`, `tools.json`, `help_center/`, `world.json`, `provider.json`, `scenarios.json`, `retirements.json` | The frozen inputs |
| `data/part-m-pinned.json` | Part M's pin: what build 1 served at release time |
| `python/common.py`, `provider.py`, `services.py`, `agent.py` | Hashing; the stand-in provider; prompt stores, tool definitions, tool server, billing, help center; the agent and the three record designs |
| `python/diagnose.py`, `drift.py`, `rebuild.py`, `scenarios.py`, `report.py`, `run.py` | Diagnosis and evidence check; drift against the manifest; rebuilding a request; V1–V8; predictions; Part A runner |
| `python/mcp_server.py`, `part_m.py`, `part_m_pin.py`, `requirements-part-m.txt` | Part M |
| `python/part_b.py`, `part_b.sh` | Part B and its lock and isolation wrapper |
| `python/freeze.py`, `compare.py`, `test_versioning.py` | Freeze and check; compare runs; unit tests |
| `tools/make_data.py` | The script that wrote `data/` before any code (not part of the freeze) |
| `results/` | The protocol and code freezes, v2's three reports of each part, run 3's full results, the comparison, the unit tests, the mutations, the negative control, Part B; `results/v1/` holds v1's |

## Deviations

- **D1. A wrong figure in `PROTOCOL.md`.** It gives the expected number of mixed conversations as 68.9. The correct value is 200 × (1 − 0.9⁴ − 0.1⁴) = 68.76. The predicted range, 49 to 89, was computed correctly, and the report prints 68.8.
- **D2. Part M's pin (v1).** v1 pinned what build 1 served in the same run, so build 1 matched itself by construction (review finding 3). v2 pins a separate, earlier launch saved to `data/part-m-pinned.json`, and also compares the descriptions with `data/tools.json`. The protocol's "all three tools" should read four: `tools-v3` has four, and all four are compared.
- **D3. V5b's wording.** "Allowed after `.3b`" is read as the world where the canary ran `.3b`. The preflight tries the target release's own reader on the stored notes rather than comparing schema numbers: `.3b`'s notes are schema 2, but a v1 reader can read them.
- **D4. Rebuilding from R1.** R1 doesn't hold the user's message or the date given, so the R1 rebuilds in V3c and V3d take the message from the conversation store, where it lives in a real system (Article #43's demo, F2), and the date from the record's timestamp. A request sent just after midnight UTC for the previous day's date would rebuild with the wrong date (a reviewer's probe).
- **D5. A home-directory path** in `results/part-b-isolation.txt` (the server log's location) was replaced with `~` after the run.
- **D6. `PROTOCOL.md` said the agent uses "the release's prompt template" and "the release's index version".** The code resolved the names at request time, which worlds a, c and d need. The addendum records this, and adds drift and the stronger preflight.

## Review

Two delegated reviews of v1, each by a separate Claude agent given the material, not the author's conclusions. That is a model checking a model's work.

**The demo reviewer** worked from a scratch copy. It reproduced every count and hash (83/83, 8/8), and probed outside the scenarios. Its findings, all handled in `PROTOCOL-ADDENDUM-1.md`:
- the manifest was recorded but not enforced, and the v1 preflight allowed rollbacks it should have refused (findings 1 and 2);
- Part M's build 1 matched itself (3);
- the evidence check is an oracle (4);
- the diagnosis crashed when only one record held values (5);
- "no recorded input changed" was a fallback (6);
- V6 never changed the arguments or the customer (7);
- nits on wording, records and tests (8–13).

**The article reviewer** checked the article against these results and re-fetched its sources. It found no wrong numbers. Its demo-related findings:
- Part M's claims about the default cache and the missing notification came from the SDK's source, not from a run. M2d and M2e now measure them (addendum finding 14).
- M2a's "two minutes" overstated a single observation.

The reviewers' probe scripts are not part of this folder. Their outputs are summarised in the addendum.
