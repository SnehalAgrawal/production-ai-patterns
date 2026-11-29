# Protocol addendum 1

Written on 2026-11-29 after two delegated reviews of v1 (the demo, frozen 08:31:19 UTC, with its three reported runs; and the article written from it), and before any code changed. Its SHA-256 and the time it was written are recorded in `results/protocol-freeze.txt` and the README. `PROTOCOL.md` is not edited; where this addendum and the protocol differ, this addendum applies to v2. The v1 results are kept unchanged in `results/v1/`.

Each reviewer was a separate Claude agent given the material, not the author's conclusions; the demo reviewer probed from a scratch copy, the article reviewer re-fetched the sources and recounted the results. That is a model checking a model's work; it is recorded as "checked by a second model", not as a person's review.

## Findings and what changes

### 1. The manifest is recorded but not enforced, and the protocol contradicts itself about it

`PROTOCOL.md` says the agent renders "from the release's prompt template" and retrieves "from the release's index version". The v1 agent loads the prompt **by name** from a store that can be edited, searches the help center's **live** pointer, and sends whatever tool definitions the server serves. Worlds a, c and d need exactly that (an edit in place, a rebuilt index and a redeployed server can only reach a running release that way), so the protocol's sentence was wrong, not the code.

The reviewer showed the consequence. After `support-v7` was edited in place, the preflight allowed a rollback to `.2`. `.2` then ran with a prompt, an index and a tool list that weren't its manifest's, while its records said `release: support-2026-11-24.2`.

**Change.**
- The behaviour stays as it is, and is stated: the runtime reads the manifest's *names* and resolves them at request time.
- A new check, `drift.py`, compares each R1 record with its release's manifest: `prompt_sha256` with `prompt.sha256`; `model_returned` with `model.expected` ("not checkable" when `expected` is null); `index_version` with `knowledge.index_version`; each `definition_sha256` and `tool_list_sha256` with the manifest's; `tool_server_version` with `tool_server.version`.
- The preflight also checks what the release's names **will resolve to** now: the named prompt's text hash, the live index, and the served tool list, each against the manifest.

**New scenario V8 (drift).** Every V1 record, Tuesday and today, against `support-2026-11-24.1`'s manifest. Predicted drift (beyond `model: not checkable (alias)`, which every V1 record shows, because `.1` names an alias):

| World | Tuesday | Today |
|---|---|---|
| a | none | `prompt_sha256` |
| b | none | none (the moved alias is invisible to drift too) |
| c | none | `index_version` |
| d | none | `definition_sha256.get_invoices`, `tool_list_sha256` (`tool_server_version` matches) |
| e, f, g | none | none |
| h | none | `index_version` |

**New V5b cases** (on 2026-12-02 unless stated):
- to `.2`, with `support-v7` edited in place in the named store: refused; a reason names the prompt resolving to a different hash;
- to `.2` with the live index pointing at `kb-2026-11-24`: refused; a reason names the live index;
- to `.2` on 2027-02-01: refused; a reason names `example-embed-v2` retired on 2027-01-15 (finding 2);
- to `support-2026-11-24.1`: refused; a reason says the model is an alias, so its snapshot and retirement are unknown (finding 2).

The four v1 cases keep their outcomes, and their v1 reasons still appear. The "index deleted" case also gains the live-index reason, because the live pointer then names `kb-2026-11-24`.

### 2. The preflight checked only the chat model

It now also checks `knowledge.embedding.model` against the retirement table, and refuses an alias target (the new V5b cases above).

### 3. Part M's "build 1 matches the pinned hashes" compared build 1 with itself

In v1, `pinned = out[1]`, and "refuse/flag mode" was only a label.

**Change.**
- **The pin.** A separate script, `part_m_pin.py`, is run once after this addendum is hashed and before the v2 code freeze. It launches build 1, as a release process would at evaluation time, and writes its listing (name, description, input schema per tool, and their hashes) to `data/part-m-pinned.json`, which the v2 freeze covers. `part_m.py` compares every build with that file.
- **An independent check.** Each build's tool descriptions are compared with `data/tools.json` (`tools-v3`, and the reworded variant).
- **The host acts.** In `refuse` mode it calls `get_invoices` only if the served hashes match the pin, and the number of tool calls it made is counted. In `flag` mode it calls the tool and records what differed.

**Predictions.**
- Build 1 matches the pinned file for all four tools.
- Descriptions against `data/tools.json`: build 1 matches all four; builds 2 and 3 differ for `get_invoices` only, and equal the reworded variant.
- Tool calls in refuse mode: 1, 0, 0. In flag mode: 1, 1, 1, with flags `[]`, `["get_invoices"]`, `["get_invoices"]`.
- M1a, NC3 and M2a–c are unchanged.

### 4. The evidence check is an oracle written from the same rule

`diagnose.expected_verdict` re-applies the help center's rule, which is also the rule the stand-in follows when it doesn't misread. It can do that only because this task's rule is a date comparison with a deterministic statement. It judges against the help center, not against what the model was told (world a's reply followed the edited prompt). This is a limit, now stated in the README and the article; no code change.

### 5. The diagnosis crashed or skipped silently outside the frozen worlds

- The evidence check now runs only when **both** records hold tool results by value. Otherwise `evidence_check` is `null` and `evidence_check_skipped` gives the reason.
- Retrieved text with no "within N days" gives `can't check: no refund window in the retrieved text` for that record, instead of raising.
- The reply's verdict is read as its first word, stripped of punctuation (`Yes,` and `Yes:` both read as Yes).

### 6. "No recorded input changed" was a fallback, not a check

A change to `date_given`, `tool_calls` or `retrieved_section_ids` alone fell through to "no recorded input changed".

**Change.**
- `retrieved_section_ids` joins the evidence fields.
- A third bucket, "other recorded input changed", covers `date_given` and `tool_calls`.
- "No recorded input changed" now means that only the reply and the hashes derived from the request and the reply differ.

**Predictions that change from v1.**
- V1 e and g under R2: "other recorded input changed: `date_given`" (was "no recorded input changed").
- NC1 (world f, R2 with tool results by reference): "other recorded input changed: `date_given`", evidence check skipped (was "no recorded input changed", evidence check `null`). It still shows the failure: the tool result's change is invisible.
- R0 and R1 are unchanged in every world. R1 holds no `date_given`, so e and g stay "no recorded input changed" there.

### 7. V6 never changed the arguments or the customer

New V6 cases:
- **V6h:** resume on `.4` with the pending action's amount written `"25"` instead of the approved `"25.00"`: refused, a new approval requested, 0 refunds. The fingerprint is strict; it doesn't normalise amounts, and that fails safe.
- **V6i:** resume on `.4` with the customer changed to `C-1002`: refused, 0 refunds.

The V6c wording becomes "a tool name and definition the approver never saw" (`create_refund` has the same description and schema; only the name differs).

### 8 to 13. Wording, records and tests (no change to results)

The README and the article will:
- say which results are illustrations by construction (V6g's fixture match, V2's acme check that can't fail with this provider, V5a's equal counts);
- complete D4 (an R1 rebuild takes the date from the record's timestamp);
- say "identical canonical JSON", not "byte-identical";
- name the fields the tool hash covers (name, description, input schema; not title or annotations);
- correct what Part B's quiet check measures: `lsof` sampled every 5 s, ignoring processes named `ollama`; the log counts are the isolation evidence.

Two records will be added:
- `results/mutations.txt`: three code mutations, each failing its unit test, re-run for v2;
- `results/part-b-environment.txt`: power and load as printed when Part B started.

The data generator is added as `tools/make_data.py` (SHA-256 `f699f8ef…`); it isn't part of the freeze.

The unit tests gain:
- rebuild tests: a match, a by-name mismatch, an unresolvable index, and a tool-result mismatch;
- world h;
- a fingerprint test with changed arguments and with a changed customer;
- the diagnosis cases from findings 5 and 6.

Each new test is mutation-checked.


### 14. Part M claims that came from reading the SDK, not from running it (article review)

The article said the client honours `ttlMs` "by default" and that changing a server's tools "doesn't send" the notification on its own. Both came from the SDK's source: every M2 client was given `CacheConfig(clock=...)`, and M2a's client wasn't listening. Two variants make them measured:

- **M2d, the default cache.** A client built with no `cache` argument (the SDK's default `CacheConfig()`, real clock), against a server with `ttlMs` 300000: list, swap `get_invoices`, list again immediately. Predicted: the second listing is the old description (served from the cache; the run takes well under 300 s).
- **M2e, listening without a notification.** As M2c (fake clock, hint 300000, the client inside `listen(tools_list_changed=True)`), but the server only swaps (`remove_tool`, `add_tool`) and publishes nothing. Predicted: at t = 120 s, the old description, and no event within 5 s.

Every M2 variant now also records the negotiated protocol version, as M1 does.

M2a's observation is stated as it was taken: at t = 120 s, a minute after the change, the cached old listing was returned; by the hint it would have been until t = 300 s. No model is involved in Part M.

## Runs for v2

The code is frozen again (`results/freeze.json` for v2; v1's moves to `results/v1/`). Then three reported runs of Parts A and M, each held against the v1 predictions as amended above, plus the new ones. Part B is not re-run: its code doesn't change, and its result stands.
