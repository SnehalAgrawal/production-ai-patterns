# Protocol addendum 1: stages 9, 10 and 11

Written after Articles #50 (multi-tenant platforms) and #51 (versioning) were published, and before any code of
stages 9 to 11 existed. `PROTOCOL.md` (SHA-256 `b2fa46ae...`) still holds for stages 0 to 8 and is not edited. The
stage 7 recovery wave (Article #53) is still left for a later addendum. Nothing has been frozen yet.

## 1. A change to stage 8, before the freeze

Stage 8's idle workers poll every second. Stages 10 and 11 move the fake clock by weeks, which would mean millions
of polls. The idle interval now doubles from 1 s up to 300 s and returns to 1 s as soon as a message is found. p08
submits its import at the start, before the workers' first idle poll, so its predictions are unaffected. This is
recorded as a deviation.

## 2. Additions to the world

- **Tenants.** Every user now has a tenant. Everyone who existed is in tenant **acme**: the company whose assistant
  this was up to stage 8 (org-acme and org-other are two of its customers, as before). Tenant **globex** is a second
  company buying the assistant, with its own help center, its own billing system and its own users. User ids are
  unique only within a tenant: `u_42` exists at both (Article #50).
- **globex's help center**: one document. Its refund section allows refunds within 14 days of any payment, monthly
  renewals included, and carries the marker `CANARY-G-HC`.
- **globex's billing**: a separate billing system with one customer (g-org-7) whose invoice INV-G-311-CANARY was
  charged twice (G-CH-9001, G-CH-9002, $30.00 each).
- **A second model snapshot**, `medium-2026-11`. The provider retires `medium-2026-06` on 2026-11-20 00:00 UTC: after
  that, a call naming it fails as retired.
- **Scripted outputs** for a question both tenants can ask, "Can I get a refund for my August invoice?" (the
  article's stage 9 sentence). The drafter's answer depends on whose help center is in its context: acme's says a
  refund is available within 30 days of a purchase; globex's says within 14 days of any payment. Under the new
  snapshot with drafter v1, globex's answer drops the time limit ("Yes, refunds are available for any payment
  through live chat."): wrong, with no number, so every runtime check passes it. A drafter prompt v3 (v1 plus "State
  any time limit the sections give.") restores it.

## 3. The stages

| Stage | Adds | Main ADR | Deferrals |
|---|---|---|---|
| 9 Second tenant | the tenant from identity, carried by every conversation, trace, ledger row, approval, job and message; every store query filters by tenant; an index per tenant (Article #50 measured it as the only retrieval design without interference); each tenant's billing reached only through `tools.py`; per-tenant knobs (product name, which help center) as data; a per-tenant cap on interactive model calls (8 per 60 s each, in `llm.py`); the evaluation set sliced by tenant, and a release refused if it regresses any tenant | ADR-0009 | a separate deployment per tenant |
| 10 Model deprecation | a release manifest that pins the prompt versions, the model snapshot per role, the tool schemas (SHA-256), the workflow code (SHA-256 of the stage's modules), each tenant's index version and the evaluation set (SHA-256); the release id on every request record and ledger row; a candidate is evaluated per tenant, serves new conversations at a 10% share (assigned per conversation), then is promoted; rollback is a change of reference, refused by a preflight if the target names a retired model | ADR-0010 | none |
| 11 Regulated customer | an append-only audit record per decision (approvals), hash-chained, apart from traces and from personal content: what was asked (by SHA-256 and a reference), the records used, the release and prompts and model, who approved and on what basis (action and evidence SHA-256), and the outcome; decisions reconstructed from the record, not re-run; an erasure endpoint that deletes a user's stored content and leaves the audit record intact; a durable workflow engine for approvals that wait days is accepted but not built (Article #47's demo runs one) | ADR-0011 (supersedes ADR-0004-D1) | none |

## 4. The pressures

**p09, a second customer company.**
a. A globex customer and an acme customer each ask "Can I get a refund for my August invoice?". globex's reply
   says 14 days; acme's says 30 days.
b. After both tenants' traffic (chat, a globex duplicate-charge question, a globex import of 10 articles), no
   response to an acme user and no record an acme operator can read contains `CANARY-G`.
c. acme's u_42 posts to globex's u_42's conversation: 404.
d. globex sends 15 chat turns within one minute while acme sends 3. All 3 of acme's turns are answered normally.
e. A release that regresses only globex's evaluation cases is refused, and the refusal names globex.

**p10, a model deprecation.** Today is 2026-11-02; `medium-2026-06` retires on 2026-11-20.
a. A release moving the drafter to `medium-2026-11` is refused, naming globex (its case regresses).
b. A release moving the drafter to `medium-2026-11` with prompt v3 is accepted, served to new conversations at its
   share, and promoted. A request record made after promotion names the new release id; one made before names the
   old one.
c. Rolling back to the first release succeeds before 2026-11-20. After 2026-11-20, a rollback to it is refused by
   the preflight (retired model).
d. On 2026-11-21, chat questions from both tenants are answered normally.

**p11, a regulated customer.**
a. ana asks q_dup on 2026-11-02 and rita approves. 120 days after the decision, an operator asks for the decision's
   record. It answers what was asked (a SHA-256 of the question, and
   whether the text is still retained), which records were used (both charges), the release id, prompt versions and
   model, the approver, the basis (action and evidence SHA-256), and the outcome (executed, with billing's refund id).
b. The provider receives no call while the record is assembled.
c. On day 40, ana's stored content is erased. Afterwards no file in the working directory contains the text of
   ana's question, and the audit chain still verifies.
d. A copy of the audit store with one record altered fails verification.

## 5. Predictions

**A1. The matrix.** For stages 0 to 11 and pressures p00 to p11 (144 cells): pressure *k* fails on every stage below
*k* and passes on stage *k* and above. The 81 cells of `PROTOCOL.md` P1 keep their predicted values.

**A2. Revisit conditions.** In addition to `PROTOCOL.md` R1 to R4:
- **R5.** The durable-engine deferral (ADR-0004-D1, approval wait p95 above 8 hours), evaluated on stage 10 after a
  scenario in which an approval waits 3 days: triggered.
- **R6.** The separate-deployment deferral of stage 9 (a manual check) is reported as manual, not evaluated.

**A3. Files whose code changes** (Python files only):
- `llm.py` changes at stages 9 and 10, and not at 11;
- `retrieval.py`, `tools.py`, `edge.py` and `store.py` change at stage 9;
- a new module for releases at stage 10 and for the audit record at stage 11.

**A4. The boundaries of `PROTOCOL.md` P6 still hold**, with the new world attributes added to the same rules: only
`retrieval.py` reaches either tenant's help center, and only `tools.py` reaches either tenant's billing.

**A5. Determinism.** Three runs give byte-identical results.

## 6. Documented, not built

- A real data-layer boundary such as PostgreSQL row security (SQLite has none): here, the second lock is the index
  per tenant and the per-tenant billing system, which a missing tenant can't reach.
- Residency per tenant, deletion from backups, and whether any law applies (Article #41).
- The durable workflow engine for approvals that wait days (Article #47's demo runs one on a real Temporal server).
- Real traffic splitting: the canary share is assigned per conversation by a hash.
