# MediSync AI - Patient Context, Governed (Hackathon Challenge 06)

**100% synthetic data.** 10 fictional patients (SYN-0001..SYN-0010), role-based field-level access, four agents,
audit history, execution traces, and a web dashboard. Python 3.9+ standard library only. No database, no cloud cost.

## Run (3 commands)
```bash
cd medisync-ai
python3 tests/test_medisync.py        # 18 tests, expect "OK"
python3 server.py                     # http://127.0.0.1:8000   (MEDISYNC_PORT to change)
```
Open http://127.0.0.1:8000, pick an identity, **Sign in**. Demo auth only: no passwords, not for production.

## What it contains
| Piece | File | Notes |
|---|---|---|
| Synthetic data | `data/dataset.json` | History, allergies, prescriptions, labs, SOAP visit notes, care plans; every record `synthetic=true`; loader refuses anything else |
| Permissions | `rbac.py` | `POLICY` = field-level rules per role. Clinical / Pharmacy / Billing / Auditor |
| Agents | `agents.py` | Patient Summariser, Medication Reconciliation, Care Coordinator, Access Auditor (rule-based, deterministic, no LLM) |
| Audit + traces | `audit.py` | `runtime/audit.jsonl` (every request, allowed or denied, with fields returned/withheld) and `runtime/traces.jsonl` (agent steps) |
| API + server | `server.py` | `/api/login /me /patients /patients/{id} /agents/{summariser,medrec,coordinator,auditor} /kb/search /audit /traces /governance` |
| Dashboard | `static/index.html` | Patient search, record view, agent buttons, KB search, audit history, traces, governance |
| Meko bridge | `meko_bridge.py` | `export-traces`, `kb-manifest` |
| KB documents | `kb_documents/*.md` | One per team, for upload to Meko |

## Permission matrix
| Role | Sees | Never sees | Agents |
|---|---|---|---|
| clinical | demographics, conditions, allergies, labs, visit notes, care plan | prescriptions, insurance, CPT codes, charges | Summariser, Care Coordinator |
| pharmacy | name, allergies, prescriptions, Creatinine/eGFR/Potassium | conditions, notes, care plans, DOB, insurance | Summariser, Medication Reconciliation |
| billing | name, plan, ICD-10 codes, encounter date/type/CPT/charge | clinical notes, allergies, labs, prescriptions | Summariser |
| auditor | audit log, traces, governance | all patient data | Access Auditor |

Agents receive only the caller's role-filtered view, so they cannot expose withheld fields.
Search runs only over fields the role may see (e.g. billing searching "diabetes" returns nothing).

## Meko integration - what is real
**Done inside Meko (via MCP, verified):**
- Main datapack `22adb9ae-2c50-4d3c-b15a-d1b9c418b588` plus Clinical `f72c52fa-a931-4d2f-881e-b3d43d29c237`, Pharmacy `56c1805e-c9df-4b4b-9862-ae0e497fcc76`, Billing `9c9159c9-112b-4afe-afe4-73f0e180a1db`.
- 4 governance/schema memories (IDs in `data/governance_memory.json`); `memory_search` retrieval verified.
- Trace conversation `0749f11e152f477c8484dce9c703bf78` with 4 messages from a real test run. Meko returned `accepted` (queued); I did not read them back.

**Not done / not claimed:**
- **Knowledge-base upload:** not done. The sandbox cannot reach S3. `knowledgebase_search` on the clinical datapack returned 0 results. Upload manually (below).
- **The dashboard does not call Meko live.** Meko is reachable only through MCP, not a REST API I could verify. The dashboard reads a mirrored copy of the memories and uses a local keyword KB search as a stand-in. To sync new traces: `python3 meko_bridge.py export-traces`, then ask Claude to log `meko_export/traces_for_meko.jsonl` with `conversation_add_message`.
- **No AMP cluster, nothing purchased.**
- Per-team datapack separation is an organisation choice; Meko has no role-based access inside a datapack. Enforcement here is in `server.py`/`rbac.py`.

## Manual KB upload (Meko Cloud > datapack > Add Knowledge)
`python3 meko_bridge.py kb-manifest` prints each file's SHA-256 and target datapack. Upload `clinical_team_documents.md` -> Clinical, `pharmacy_team_documents.md` -> Pharmacy, `billing_team_documents.md` -> Billing. Then check indexing and search by asking Claude.

## Testing status (honest)
- 18 automated API tests pass: dataset integrity, per-role field filtering, 401/403/404, role-scoped search/KB, all four agents on known cases (e.g. SYN-0010 sulfonamide/HCTZ, SYN-0009 ACE-inhibitor + CKD, SYN-0001 amoxicillin, SYN-0005 overdue follow-up), audit capture, auditor findings, path traversal blocked.
- Live end-to-end run with real HTTP calls against the running server succeeded.
- **Dashboard UI was NOT browser-tested.** Its JavaScript passes a syntax check and the HTML is served, but I could not render or click through it here. Expect to fix small UI bugs.

## Limitations
- Agent logic is simple demo rules, **not clinical advice**. Reference: tiny allergy/renal/interaction tables in `agents.py`.
- Demo login has no passwords; tokens are in memory; audit log is a local append-only file, not tamper-proof.
- "As of" date defaults to 2026-12-04 (`MEDISYNC_AS_OF` to override).
