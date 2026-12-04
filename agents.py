"""Four rule-based agents. They receive ONLY the role-filtered view, so they cannot leak denied fields.
Deterministic demo logic, not clinical advice and not an LLM."""
import re, uuid
from datetime import date, timedelta, datetime, timezone
import calendar

def _ts(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

class Trace:
    def __init__(self, agent, role, user, patient_id=None):
        self.d = {"trace_id": uuid.uuid4().hex, "agent": agent, "role": role, "user": user,
                  "patient_id": patient_id, "started": _ts(), "steps": [], "synthetic": True}
    def step(self, name, detail): self.d["steps"].append({"step": name, "detail": detail, "ts": _ts()})
    def finish(self, outcome):
        self.d["outcome"] = outcome; self.d["ended"] = _ts(); return self.d

def _age(dob, as_of):
    d = date.fromisoformat(dob)
    return as_of.year - d.year - ((as_of.month, as_of.day) < (d.month, d.day))

def _lab_line(l): return f"{l['test']} {l['value']} {l['unit']} ({l['flag']}, {l['date']})"

# ---------------------------------------------------------------- 1. Patient Summariser
def summarise(view, role, user, as_of):
    pid = view.get("patient_id")
    t = Trace("patient_summariser", role, user, pid)
    t.step("rbac_scope", f"role={role}; fields visible: {sorted(k for k in view if k != 'synthetic')}")
    lines, used = [], ["patient_id", "name"]
    name = view.get("name", pid)
    if role == "clinical":
        sex = {"M": "male", "F": "female"}.get(view.get("sex"), "patient")
        lines.append(f"{name} ({pid}), {_age(view['dob'], as_of)}-year-old {sex}.")
        lines.append("Conditions: " + "; ".join(f"{c['dx']} ({c['icd10']})" for c in view["conditions"]) + ".")
        al = view["allergies"]
        lines.append("Allergies: " + ("; ".join(f"{a['substance']} - {a['reaction']} ({a['severity']})" for a in al) if al else "none known") + ".")
        ab = [l for l in view["lab_reports"] if l["flag"] in ("H", "L")]
        lines.append("Abnormal results: " + ("; ".join(_lab_line(l) for l in ab) if ab else "none") + ".")
        v = sorted(view["visits"], key=lambda x: x["date"])[-1]
        lines.append(f"Last visit {v['date']} ({v['type']}): {v['assessment']} Plan: {v['plan']}")
        lines.append("Care goals: " + "; ".join(view["care_plan"]["goals"]) + ".")
        used += ["dob", "sex", "conditions", "allergies", "lab_reports", "visits", "care_plan"]
    elif role == "pharmacy":
        lines.append(f"{name} ({pid}) - medication profile.")
        al = view["allergies"]
        lines.append("Allergies: " + ("; ".join(f"{a['substance']} - {a['reaction']} ({a['severity']})" for a in al) if al else "none known") + ".")
        rx = view["prescriptions"]
        lines.append(f"Active prescriptions ({len(rx)}): " + "; ".join(f"{r['drug']} {r['dose']} {r['frequency']}" for r in rx) + ".")
        rl = view["lab_reports"]
        if rl: lines.append("Dosing-relevant labs: " + "; ".join(_lab_line(l) for l in rl) + ".")
        used += ["allergies", "prescriptions", "lab_reports"]
    elif role == "billing":
        vs = view["visits"]
        total = sum(v["charge_usd"] for v in vs)
        lines.append(f"{name} ({pid}) - billing profile. Plan {view['insurance_plan']}.")
        lines.append("Diagnosis codes: " + ", ".join(c["icd10"] for c in view["conditions"]) + ".")
        lines.append(f"Billable encounters: {len(vs)}, total charges ${total}; latest {max(v['date'] for v in vs)}.")
        used += ["insurance_plan", "conditions", "visits"]
    else:
        t.step("deny", "role has no patient access"); return {"error": "no patient access", "trace": t.finish("denied")}
    t.step("compose", f"{len(lines)} lines from fields {used}")
    return {"agent": "patient_summariser", "patient_id": pid, "role_scope": role,
            "summary": "\n".join(lines), "sources": used, "trace": t.finish("ok")}

# ---------------------------------------------------------------- 2. Medication Reconciliation
ALLERGY_RULES = [
    {"match": "penicillin", "direct": ["penicillin", "amoxicillin", "ampicillin", "piperacillin", "flucloxacillin"],
     "cross": ["cephalexin", "cefazolin", "ceftriaxone", "cefuroxime"], "note": "Cephalosporin: possible cross-reactivity with penicillin allergy; pharmacist review."},
    {"match": "sulfonamide", "direct": ["sulfamethoxazole", "sulfadiazine", "sulfasalazine"],
     "cross": ["hydrochlorothiazide", "furosemide", "chlorthalidone", "celecoxib"], "note": "Non-antibiotic sulfonamide: cross-reactivity with sulfonamide-antibiotic allergy is low; pharmacist review recommended."},
    {"match": "ace inhibitor", "direct": ["lisinopril", "enalapril", "ramipril", "captopril", "perindopril", "benazepril"],
     "cross": ["losartan", "valsartan", "sacubitril"], "note": "ARB/ARNI: angioedema risk lower but not zero after ACE-inhibitor angioedema; review."},
    {"match": "aspirin", "direct": ["aspirin"],
     "cross": ["ibuprofen", "naproxen", "diclofenac", "ketorolac", "celecoxib", "indomethacin"], "note": "NSAID cross-reactivity possible with aspirin-induced bronchospasm; review."},
    {"match": "codeine", "direct": ["codeine"], "cross": ["morphine", "hydrocodone", "oxycodone", "tramadol"], "note": "Opioid class cross-reactivity possible; review."},
    {"match": "morphine", "direct": ["morphine"], "cross": ["codeine", "hydrocodone", "oxycodone"], "note": "Opioid class cross-reactivity possible; review."},
]
NSAIDS = {"ibuprofen", "naproxen", "diclofenac", "ketorolac", "celecoxib", "indomethacin", "aspirin"}
CLASSES = {"ace_inhibitor": {"lisinopril", "enalapril", "ramipril", "captopril"}, "nsaid": NSAIDS - {"aspirin"},
           "statin": {"atorvastatin", "simvastatin", "rosuvastatin"}, "ppi": {"omeprazole", "pantoprazole", "esomeprazole"},
           "opioid": {"codeine", "morphine", "hydrocodone", "oxycodone", "tramadol"}, "ssri": {"sertraline", "fluoxetine", "citalopram"}}
INTERACTIONS = [({"apixaban"}, NSAIDS, "high", "Anticoagulant + NSAID/aspirin: increased bleeding risk."),
                ({"sertraline"}, NSAIDS, "moderate", "SSRI + NSAID/aspirin: increased GI bleeding risk."),
                ({"lisinopril", "enalapril", "ramipril"}, NSAIDS - {"aspirin"}, "moderate", "ACE inhibitor + NSAID: reduced renal function / blunted BP effect.")]

def _has(drug, token): return token in drug.lower()
def _latest(labs, test):
    c = [l for l in labs if l["test"] == test]
    return max(c, key=lambda l: l["date"]) if c else None
def _num(l):
    try: return float(l["value"])
    except Exception: return None

def reconcile(view, role, user, as_of, proposed=None):
    pid = view.get("patient_id")
    t = Trace("medication_reconciliation", role, user, pid)
    t.step("rbac_scope", f"role={role}; fields: {sorted(k for k in view if k != 'synthetic')}")
    meds = [{"drug": r["drug"], "dose": r["dose"], "frequency": r["frequency"], "proposed": False} for r in view["prescriptions"]]
    if proposed and proposed.strip():
        meds.append({"drug": proposed.strip(), "dose": "", "frequency": "", "proposed": True})
        t.step("proposed_drug", f"evaluating proposed drug: {proposed.strip()}")
    flags = []
    def flag(typ, sev, drug, detail, prop): flags.append({"type": typ, "severity": sev, "drug": drug, "detail": detail, "proposed": prop})
    # 1 allergy conflicts
    for a in view["allergies"]:
        s = a["substance"].lower()
        for rule in ALLERGY_RULES:
            if rule["match"] not in s: continue
            for m in meds:
                if any(_has(m["drug"], d) for d in rule["direct"]):
                    flag("allergy_conflict", "critical" if a["severity"] == "Severe" else "high", m["drug"],
                         f"Documented allergy to {a['substance']} ({a['reaction']}, {a['severity']}).", m["proposed"])
                elif any(_has(m["drug"], d) for d in rule["cross"]):
                    flag("allergy_cross_reactivity", "review", m["drug"], f"Allergy: {a['substance']}. {rule['note']}", m["proposed"])
    t.step("allergy_check", f"{sum(1 for f in flags if f['type'].startswith('allergy'))} allergy flag(s)")
    # 2 renal
    egfr, k = _latest(view["lab_reports"], "eGFR"), _latest(view["lab_reports"], "Potassium")
    ev, kv = (_num(egfr) if egfr else None), (_num(k) if k else None)
    for m in meds:
        d = m["drug"].lower()
        topical = "topical" in d or "gel" in d
        if ev is not None:
            if "metformin" in d and ev < 30: flag("renal_dosing", "critical", m["drug"], f"eGFR {ev:g}: metformin contraindicated below 30.", m["proposed"])
            elif "metformin" in d and ev < 45: flag("renal_dosing", "high", m["drug"], f"eGFR {ev:g}: review/reduce metformin dose.", m["proposed"])
            if any(_has(d, n) for n in NSAIDS - {"aspirin"}) and ev < 60:
                flag("renal_dosing", "moderate" if topical else "high", m["drug"], f"eGFR {ev:g}: avoid/limit NSAIDs" + (" (topical: low systemic exposure)." if topical else "."), m["proposed"])
            if "allopurinol" in d and ev < 60: flag("renal_dosing", "review", m["drug"], f"eGFR {ev:g}: confirm allopurinol dose is renally appropriate.", m["proposed"])
        if kv is not None and kv >= 4.9 and any(_has(d, x) for x in CLASSES["ace_inhibitor"] | {"spironolactone"}):
            flag("renal_dosing", "high", m["drug"], f"Potassium {kv:g} mmol/L: hyperkalemia risk.", m["proposed"])
    t.step("renal_check", f"eGFR={ev}, K={kv}")
    # 3 interactions
    names = [m["drug"].lower() for m in meds]
    for left, right, sev, msg in INTERACTIONS:
        for m in meds:
            if any(_has(m["drug"], x) for x in left):
                for o in meds:
                    if o is not m and any(_has(o["drug"], x) for x in right):
                        flag("interaction", sev, f"{m['drug']} + {o['drug']}", msg, m["proposed"] or o["proposed"])
    t.step("interaction_check", f"{sum(1 for f in flags if f['type']=='interaction')} interaction flag(s)")
    # 4 duplicates
    for cls, members in CLASSES.items():
        hit = [m["drug"] for m in meds if any(_has(m["drug"], x) for x in members)]
        if len(hit) > 1: flag("duplicate_therapy", "moderate", " + ".join(hit), f"More than one {cls.replace('_',' ')}.", True)
    seen = set()
    for n in names:
        if n in seen: flag("duplicate_therapy", "moderate", n, "Same drug listed twice.", True)
        seen.add(n)
    order = {"critical": 0, "high": 1, "moderate": 2, "review": 3}
    flags.sort(key=lambda f: order[f["severity"]])
    t.step("compose", f"{len(flags)} flag(s) total")
    return {"agent": "medication_reconciliation", "patient_id": pid, "status": "FLAGS" if flags else "NO_FLAGS",
            "medications_reviewed": meds, "flags": flags,
            "disclaimer": "Synthetic demo rules for a hackathon. Not clinical advice.", "trace": t.finish("ok")}

# ---------------------------------------------------------------- 3. Care Coordinator
def _add_months(d, n):
    m = d.month - 1 + n; y = d.year + m // 12; m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))

def coordinate(view, role, user, as_of):
    pid = view.get("patient_id")
    t = Trace("care_coordinator", role, user, pid)
    t.step("rbac_scope", f"role={role}; fields: {sorted(k for k in view if k != 'synthetic')}")
    cp = view["care_plan"]; last = max(v["date"] for v in view["visits"])
    m = re.match(r"\s*(\d+)\s*(week|month)", cp["follow_up"])
    n, unit = int(m.group(1)), m.group(2)
    due = date.fromisoformat(last) + timedelta(weeks=n) if unit == "week" else _add_months(date.fromisoformat(last), n)
    days = (due - as_of).days
    status = "overdue" if days < 0 else "due_soon" if days <= 14 else "upcoming"
    t.step("follow_up", f"last visit {last} + {n} {unit}(s) = {due} ({status}, {days} days)")
    tasks = [{"task": f"Schedule follow-up visit ({cp['follow_up']} after {last})", "type": "follow_up",
              "priority": "high" if status == "overdue" else "medium" if status == "due_soon" else "low",
              "due": due.isoformat(), "status": status, "source": "care_plan.follow_up"}]
    for a in cp["actions"]:
        ref = bool(re.search(r"referral|nephrolog|cardiolog|dietitian|physio|rehab|counsel", a, re.I))
        tasks.append({"task": a, "type": "referral" if ref else "care_plan_action", "priority": "medium" if ref else "low",
                      "due": None, "status": "open", "source": "care_plan.actions"})
    for l in view["lab_reports"]:
        if l["flag"] in ("H", "L"):
            tasks.append({"task": f"Review abnormal {l['test']} {l['value']} {l['unit']} ({l['flag']}) from {l['date']}", "type": "lab_review",
                          "priority": "medium", "due": None, "status": "open", "source": "lab_reports"})
    po = {"high": 0, "medium": 1, "low": 2}
    tasks.sort(key=lambda x: (po[x["priority"]], x["due"] or "9999"))
    t.step("compose", f"{len(tasks)} task(s)")
    return {"agent": "care_coordinator", "patient_id": pid, "as_of": as_of.isoformat(), "goals": cp["goals"],
            "next_follow_up": {"due": due.isoformat(), "status": status, "days_until_due": days},
            "tasks": tasks, "task_counts": {p: sum(1 for x in tasks if x["priority"] == p) for p in po}, "trace": t.finish("ok")}

# ---------------------------------------------------------------- 4. Access Auditor
def audit_review(events, user, as_of, deny_threshold=3, patient_threshold=6):
    t = Trace("access_auditor", "auditor", user)
    t.step("input", f"{len(events)} audit event(s)")
    by_user = {}
    for e in events:
        u = by_user.setdefault(e["user"], {"events": 0, "denied": 0, "patients": set(), "roles": set()})
        u["events"] += 1; u["roles"].add(e["role"])
        if e["outcome"] == "denied": u["denied"] += 1
        if e.get("patient_id") and e["outcome"] == "allowed": u["patients"].add(e["patient_id"])
    findings = []
    for name, u in sorted(by_user.items()):
        if u["denied"] >= deny_threshold:
            findings.append({"severity": "high", "user": name, "finding": f"{u['denied']} denied requests (threshold {deny_threshold}): possible probing outside role."})
        elif u["denied"] > 0:
            findings.append({"severity": "low", "user": name, "finding": f"{u['denied']} denied request(s)."})
        if len(u["patients"]) >= patient_threshold:
            findings.append({"severity": "medium", "user": name, "finding": f"Accessed {len(u['patients'])} distinct patients (threshold {patient_threshold}): review for need-to-know."})
    t.step("analyse", f"{len(findings)} finding(s)")
    return {"agent": "access_auditor", "total_events": len(events), "denied_events": sum(1 for e in events if e["outcome"] == "denied"),
            "users": {k: {"events": v["events"], "denied": v["denied"], "distinct_patients": len(v["patients"]), "roles": sorted(v["roles"])} for k, v in by_user.items()},
            "findings": findings, "trace": t.finish("ok")}
