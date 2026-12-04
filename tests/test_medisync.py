import os, sys, json, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
os.environ["MEDISYNC_RUNTIME_DIR"] = tempfile.mkdtemp()
os.environ["MEDISYNC_AS_OF"] = "2026-12-04"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import store, rbac, audit, server

def call(base, method, path, body=None, token=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(port=0); cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.tok = {u: call(cls.base, "POST", "/api/login", {"user": u})[1]["token"] for u in rbac.USERS}
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()
    def c(self, role_user, method, path, body=None): return call(self.base, method, path, body, self.tok[role_user])

    # data
    def test_dataset_is_10_synthetic_patients(self):
        ps = store.patients(); self.assertEqual(sorted(ps), [f"SYN-{i:04d}" for i in range(1, 11)])
        for p in ps.values():
            self.assertIs(p["synthetic"], True)
            for k in ("conditions", "allergies", "prescriptions", "lab_reports", "visits"):
                for r in p[k]: self.assertIs(r["synthetic"], True)
            self.assertIs(p["care_plan"]["synthetic"], True); self.assertTrue(p["prescriptions"]); self.assertTrue(p["lab_reports"])
    def test_no_html_escapes(self): self.assertNotIn("&gt;", json.dumps(store.patients()))

    # auth + rbac
    def test_unauthenticated_rejected_and_logged(self):
        s, _ = call(self.base, "GET", "/api/patients"); self.assertEqual(s, 401)
        self.assertTrue(any(e["user"] == "anonymous" and e["outcome"] == "denied" for e in audit.read_events()))
    def test_clinical_view_fields(self):
        s, d = self.c("clinician_demo", "GET", "/api/patients/SYN-0001"); self.assertEqual(s, 200)
        self.assertNotIn("prescriptions", d["patient"]); self.assertNotIn("insurance_plan", d["patient"])
        self.assertIn("prescriptions", d["fields_denied"]); self.assertIn("insurance_plan", d["fields_denied"])
        for v in d["patient"]["visits"]: self.assertNotIn("charge_usd", v); self.assertNotIn("cpt", v)
        self.assertIn("allergies", d["patient"]); self.assertIn("care_plan", d["patient"])
    def test_pharmacy_view_fields(self):
        s, d = self.c("pharmacist_demo", "GET", "/api/patients/SYN-0009"); self.assertEqual(s, 200)
        p = d["patient"]; self.assertIn("prescriptions", p); self.assertIn("allergies", p)
        for k in ("visits", "care_plan", "conditions", "dob", "insurance_plan"): self.assertNotIn(k, p)
        self.assertTrue({l["test"] for l in p["lab_reports"]} <= rbac.RENAL)
    def test_billing_view_fields(self):
        s, d = self.c("billing_demo", "GET", "/api/patients/SYN-0003"); self.assertEqual(s, 200)
        p = d["patient"]; self.assertEqual(set(p) - {"synthetic"}, {"patient_id", "name", "insurance_plan", "conditions", "visits"})
        for c in p["conditions"]: self.assertEqual(set(c), {"icd10", "synthetic"})
        for v in p["visits"]: self.assertNotIn("subjective", v); self.assertNotIn("plan", v); self.assertIn("charge_usd", v)
    def test_auditor_cannot_read_patients(self):
        self.assertEqual(self.c("auditor_demo", "GET", "/api/patients/SYN-0001")[0], 403)
        self.assertEqual(self.c("auditor_demo", "GET", "/api/patients")[0], 403)
    def test_non_auditor_cannot_read_audit(self):
        for u in ("clinician_demo", "pharmacist_demo", "billing_demo"):
            self.assertEqual(self.c(u, "GET", "/api/audit")[0], 403)
            self.assertEqual(self.c(u, "GET", "/api/traces")[0], 403)
    def test_agent_permissions(self):
        pid = {"patient_id": "SYN-0001"}
        self.assertEqual(self.c("clinician_demo", "POST", "/api/agents/medrec", pid)[0], 403)
        self.assertEqual(self.c("pharmacist_demo", "POST", "/api/agents/coordinator", pid)[0], 403)
        self.assertEqual(self.c("billing_demo", "POST", "/api/agents/summariser", pid)[0], 200)
        self.assertEqual(self.c("billing_demo", "POST", "/api/agents/medrec", pid)[0], 403)
        self.assertEqual(self.c("clinician_demo", "POST", "/api/agents/auditor", {})[0], 403)
    def test_search_is_role_scoped(self):
        n = lambda u, q: len(self.c(u, "GET", "/api/patients?q=" + q)[1]["patients"])
        self.assertGreaterEqual(n("clinician_demo", "diabetes"), 1); self.assertEqual(n("billing_demo", "diabetes"), 0)
        self.assertGreaterEqual(n("pharmacist_demo", "apixaban"), 1); self.assertEqual(n("clinician_demo", "apixaban"), 0)
        self.assertEqual(n("billing_demo", "SYN-0004"), 1); self.assertEqual(n("billing_demo", "Penhallow"), 1)
    def test_kb_search_scoped_and_denied(self):
        s, d = self.c("pharmacist_demo", "GET", "/api/kb/search?q=penicillin"); self.assertEqual(s, 200)
        self.assertTrue(all(r["source"] == "pharmacy_team_documents.md" for r in d["results"]) and d["results"])
        self.assertEqual(self.c("auditor_demo", "GET", "/api/kb/search?q=x")[0], 403)

    # agents
    def test_summariser_per_role(self):
        s, d = self.c("clinician_demo", "POST", "/api/agents/summariser", {"patient_id": "SYN-0001"})
        self.assertIn("Type 2 diabetes", d["summary"]); self.assertNotIn("Metformin", d["summary"]); self.assertIn("58-year-old", d["summary"])
        s, d = self.c("pharmacist_demo", "POST", "/api/agents/summariser", {"patient_id": "SYN-0001"})
        self.assertIn("Metformin", d["summary"]); self.assertNotIn("diabetes", d["summary"].lower())
        s, d = self.c("billing_demo", "POST", "/api/agents/summariser", {"patient_id": "SYN-0001"})
        self.assertIn("SYN-PLAN-", d["summary"]); self.assertIn("$305", d["summary"]); self.assertNotIn("Penicillin", d["summary"])
    def flags(self, pid, proposed=None):
        s, d = self.c("pharmacist_demo", "POST", "/api/agents/medrec", {"patient_id": pid, "proposed_drug": proposed}); self.assertEqual(s, 200); return d
    def test_medrec_known_cases(self):
        d = self.flags("SYN-0010"); self.assertTrue(any(f["type"] == "allergy_cross_reactivity" and "hydrochlorothiazide" in f["drug"].lower() for f in d["flags"]))
        d = self.flags("SYN-0001", "Amoxicillin"); f = [x for x in d["flags"] if x["type"] == "allergy_conflict"]
        self.assertTrue(f and f[0]["proposed"] and f[0]["severity"] == "high")
        d = self.flags("SYN-0009", "Lisinopril"); self.assertTrue(any(x["type"] == "allergy_conflict" and x["severity"] == "critical" for x in d["flags"]))
        self.assertTrue(any(x["type"] == "renal_dosing" and "allopurinol" in x["drug"].lower() for x in d["flags"]))
        d = self.flags("SYN-0006", "Ibuprofen"); self.assertTrue(any(x["type"] == "allergy_cross_reactivity" for x in d["flags"]))
        d = self.flags("SYN-0003", "Ibuprofen"); self.assertTrue(any(x["type"] == "interaction" and x["severity"] == "high" for x in d["flags"]))
        d = self.flags("SYN-0009", "Naproxen"); self.assertTrue(any(x["type"] == "renal_dosing" and x["severity"] == "high" and "naproxen" in x["drug"].lower() for x in d["flags"]))
        d = self.flags("SYN-0001", "Lisinopril"); self.assertTrue(any(x["type"] == "duplicate_therapy" for x in d["flags"]))
    def test_medrec_clean_patient(self):
        d = self.flags("SYN-0004"); self.assertEqual(d["status"], "NO_FLAGS"); self.assertEqual(d["flags"], [])
    def test_coordinator_follow_up_status(self):
        g = lambda pid: self.c("clinician_demo", "POST", "/api/agents/coordinator", {"patient_id": pid})[1]
        self.assertEqual(g("SYN-0005")["next_follow_up"], {"due": "2026-11-16", "status": "overdue", "days_until_due": -18})
        self.assertEqual(g("SYN-0002")["next_follow_up"]["status"], "due_soon")
        self.assertEqual(g("SYN-0001")["next_follow_up"]["status"], "upcoming")
        t = g("SYN-0005")["tasks"]; self.assertEqual(t[0]["priority"], "high"); self.assertTrue(any(x["type"] == "lab_review" for x in t))
        self.assertTrue(any(x["type"] == "referral" for x in g("SYN-0009")["tasks"]))
    def test_unknown_patient_and_agent(self):
        self.assertEqual(self.c("clinician_demo", "GET", "/api/patients/SYN-0099")[0], 404)
        self.assertEqual(self.c("clinician_demo", "POST", "/api/agents/summariser", {"patient_id": "SYN-0099"})[0], 404)
        self.assertEqual(self.c("clinician_demo", "POST", "/api/agents/nope", {})[0], 404)

    # audit + traces
    def test_audit_trail_and_auditor_agent(self):
        for _ in range(3): self.c("billing_demo", "POST", "/api/agents/medrec", {"patient_id": "SYN-0002"})
        s, d = self.c("auditor_demo", "GET", "/api/audit?outcome=denied&user=billing_demo"); self.assertEqual(s, 200)
        self.assertGreaterEqual(d["total"], 3); self.assertTrue(all(e["outcome"] == "denied" for e in d["events"]))
        s, a = self.c("auditor_demo", "POST", "/api/agents/auditor", {}); self.assertEqual(s, 200)
        self.assertTrue(any(f["user"] == "billing_demo" and f["severity"] == "high" for f in a["findings"]))
        self.c("clinician_demo", "GET", "/api/patients/SYN-0002")
        ev = [e for e in audit.read_events() if e["action"] == "view_patient" and e["role"] == "clinical"]
        self.assertTrue(ev and "prescriptions" in ev[0]["fields_denied"])
        s, tr = self.c("auditor_demo", "GET", "/api/traces"); self.assertTrue(tr["traces"] and tr["traces"][0]["steps"])
        runs = [e for e in audit.read_events() if e["action"].startswith("agent:") and e["outcome"] == "allowed"]
        self.assertTrue(all(e["trace_id"] for e in runs))
    def test_static_and_health(self):
        with urllib.request.urlopen(self.base + "/") as r: self.assertIn(b"MediSync AI", r.read())
        self.assertEqual(call(self.base, "GET", "/api/health")[1]["patients"], 10)
        self.assertEqual(call(self.base, "GET", "/../server.py")[0], 404)

if __name__ == "__main__": unittest.main(verbosity=2)
