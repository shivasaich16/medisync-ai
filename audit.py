"""Append-only audit log and execution traces (JSONL). Directory: $MEDISYNC_RUNTIME_DIR or ./runtime"""
import json, os, threading, uuid
from datetime import datetime, timezone
from pathlib import Path

_LOCK = threading.Lock()

def _dir():
    d = Path(os.environ.get("MEDISYNC_RUNTIME_DIR", Path(__file__).resolve().parent / "runtime"))
    d.mkdir(parents=True, exist_ok=True)
    return d

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _append(name, obj):
    with _LOCK, open(_dir() / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj) + "\n")

def _read(name):
    p = _dir() / name
    if not p.exists(): return []
    with _LOCK, open(p, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]

def log_event(user, role, action, outcome, patient_id=None, fields_returned=None,
              fields_denied=None, trace_id=None, status=200, detail=""):
    ev = {"id": uuid.uuid4().hex[:12], "ts": now(), "user": user, "role": role, "action": action,
          "outcome": outcome, "status": status, "patient_id": patient_id,
          "fields_returned": fields_returned or [], "fields_denied": fields_denied or [],
          "trace_id": trace_id, "detail": detail, "synthetic": True}
    _append("audit.jsonl", ev)
    return ev

def read_events(): return _read("audit.jsonl")
def save_trace(trace): _append("traces.jsonl", trace)
def read_traces(): return _read("traces.jsonl")
