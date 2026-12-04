#!/usr/bin/env python3
"""Meko bridge. Meko is exposed to Claude through MCP; this repo does NOT call Meko over the network.
Commands:
  python3 meko_bridge.py export-traces   -> meko_export/traces_for_meko.jsonl (one conversation turn per trace)
  python3 meko_bridge.py kb-manifest     -> sha256/size of KB documents + target datapacks for manual upload"""
import hashlib, json, sys
from pathlib import Path
import audit
BASE = Path(__file__).resolve().parent
AGENT_ID = {"patient_summariser": "medisync_clinical", "medication_reconciliation": "medisync_pharmacy",
            "care_coordinator": "medisync_clinical", "access_auditor": "medisync_governance"}
MAIN = "22adb9ae-2c50-4d3c-b15a-d1b9c418b588"
KB = {"clinical_team_documents.md": ("MediSync_Clinical_Team", "f72c52fa-a931-4d2f-881e-b3d43d29c237"),
      "pharmacy_team_documents.md": ("MediSync_Pharmacy_Team", "56c1805e-c9df-4b4b-9862-ae0e497fcc76"),
      "billing_team_documents.md": ("MediSync_Billing_Team", "9c9159c9-112b-4afe-afe4-73f0e180a1db")}

def export_traces():
    out = BASE / "meko_export"; out.mkdir(exist_ok=True); n = 0
    with open(out / "traces_for_meko.jsonl", "w") as f:
        for t in audit.read_traces():
            steps = " | ".join(f"{s['step']}: {s['detail']}" for s in t["steps"])
            f.write(json.dumps({"datapack_id": MAIN, "agent_id": AGENT_ID.get(t["agent"], "medisync_governance"),
                "user": f"[{t['role']}] {t['user']} ran {t['agent']} on {t.get('patient_id') or 'audit log'} (trace {t['trace_id']})",
                "assistant": f"outcome={t['outcome']}; steps: {steps}", "synthetic": True}) + "\n"); n += 1
    print(f"exported {n} trace(s) -> meko_export/traces_for_meko.jsonl")

def kb_manifest():
    for fn, (dp, did) in KB.items():
        b = (BASE / "kb_documents" / fn).read_bytes()
        print(f"{fn}\n  size={len(b)} sha256={hashlib.sha256(b).hexdigest()}\n  upload to datapack {dp} ({did})")

if __name__ == "__main__":
    {"export-traces": export_traces, "kb-manifest": kb_manifest}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
