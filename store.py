"""Synthetic patient store. Loads data/dataset.json and refuses non-synthetic records."""
import json, html, os
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent

def as_of():
    return date.fromisoformat(os.environ.get("MEDISYNC_AS_OF", "2026-12-04"))

def _clean(o):
    if isinstance(o, str): return html.unescape(o)
    if isinstance(o, list): return [_clean(x) for x in o]
    if isinstance(o, dict): return {k: _clean(v) for k, v in o.items()}
    return o

def _check_synthetic(o, path="record"):
    """Every record (and nested record) must carry synthetic=true."""
    if isinstance(o, dict):
        if "synthetic" in o and o["synthetic"] is not True:
            raise ValueError(f"non-synthetic flag at {path}")
        for k, v in o.items(): _check_synthetic(v, f"{path}.{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o): _check_synthetic(v, f"{path}[{i}]")

_PATIENTS = None
def patients():
    global _PATIENTS
    if _PATIENTS is None:
        with open(BASE / "data" / "dataset.json", encoding="utf-8") as f:
            raw = json.load(f)
        out = {}
        for p in raw["patients"]:
            p = _clean(p)
            if p.get("synthetic") is not True or not p["patient_id"].startswith("SYN-"):
                raise ValueError("refusing non-synthetic patient")
            _check_synthetic(p, p["patient_id"])
            out[p["patient_id"]] = p
        _PATIENTS = out
    return _PATIENTS
