"""Role-based, field-level access control (minimum necessary). Edit POLICY to change permissions."""
RENAL = {"Creatinine", "eGFR", "Potassium"}

POLICY = {
    "clinical": {"label": "Clinical team", "datapack": "MediSync_Clinical_Team",
                 "fields": ["patient_id", "name", "dob", "sex", "conditions", "allergies", "lab_reports", "visits", "care_plan"],
                 "agents": ["summariser", "coordinator"], "audit": False,
                 "notes": "Full clinical record. No prescriptions detail, no insurance, no billing codes or charges."},
    "pharmacy": {"label": "Pharmacy team", "datapack": "MediSync_Pharmacy_Team",
                 "fields": ["patient_id", "name", "allergies", "prescriptions", "lab_reports"],
                 "agents": ["summariser", "medrec"], "audit": False,
                 "notes": "Allergies, prescriptions and renal-dosing labs (Creatinine, eGFR, Potassium) only."},
    "billing": {"label": "Billing team", "datapack": "MediSync_Billing_Team",
                "fields": ["patient_id", "name", "insurance_plan", "conditions", "visits"],
                "agents": ["summariser"], "audit": False,
                "notes": "Plan, ICD-10 codes only, encounter date/type/CPT/charge. No clinical notes."},
    "auditor": {"label": "Governance / audit", "datapack": "MediSync_AI_Patient_Context",
                "fields": [], "agents": ["auditor"], "audit": True,
                "notes": "No patient data. Audit log, traces and governance only."},
}

# Demo identities (fictional). Demo auth only: no passwords, not for production.
USERS = {
    "clinician_demo":  {"display": "Dr. Sample Clinician", "role": "clinical"},
    "pharmacist_demo": {"display": "Sample Pharmacist",    "role": "pharmacy"},
    "billing_demo":    {"display": "Sample Billing Analyst", "role": "billing"},
    "auditor_demo":    {"display": "Sample Governance Auditor", "role": "auditor"},
}

def _project(field, value, role):
    if role == "billing" and field == "conditions":
        return [{"icd10": c["icd10"], "synthetic": True} for c in value]
    if role == "billing" and field == "visits":
        return [{k: v[k] for k in ("date", "type", "cpt", "charge_usd", "synthetic")} for v in value]
    if role == "clinical" and field == "visits":
        return [{k: x for k, x in v.items() if k not in ("cpt", "charge_usd")} for v in value]
    if role == "pharmacy" and field == "lab_reports":
        return [x for x in value if x["test"] in RENAL]
    return value

def view_for(patient, role):
    """Return (view, fields_returned, fields_denied) for a role."""
    pol = POLICY[role]
    view = {"synthetic": True}
    for f in pol["fields"]:
        if f in patient:
            view[f] = _project(f, patient[f], role)
    returned = [k for k in view if k != "synthetic"]
    denied = [k for k in patient if k not in view and k != "synthetic"]
    return view, returned, denied

def can_run(role, agent):
    return agent in POLICY.get(role, {}).get("agents", [])
