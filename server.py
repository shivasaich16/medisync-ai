
#!/usr/bin/env python3
"""MediSync AI - dashboard + JSON API. Python 3.9+ standard library only."""

import json
import os
import re
import secrets
import time

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import store
import rbac
import audit
import agents


BASE = Path(__file__).resolve().parent
SESSIONS = {}

AGENT_ROUTES = {
    "summariser": "summariser",
    "medrec": "medrec",
    "coordinator": "coordinator",
    "auditor": "auditor"
}

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript",
    ".css": "text/css",
    ".json": "application/json"
}


def kb_search(role, q, limit=5):
    """Local fallback retrieval over the role's knowledge-base document."""
    fname = {
        "clinical": "clinical_team_documents.md",
        "pharmacy": "pharmacy_team_documents.md",
        "billing": "billing_team_documents.md"
    }.get(role)

    if not fname:
        return []

    text = (BASE / "kb_documents" / fname).read_text(encoding="utf-8")

    terms = [
        w for w in re.findall(r"[a-z0-9\-\.]+", q.lower())
        if len(w) > 1
    ]

    out = []

    for seg in re.split(r"\n(?=## )", text):
        low = seg.lower()
        score = sum(low.count(w) for w in terms)

        if terms and score:
            m = re.search(r"SYN-\d{4}", seg)

            out.append({
                "patient_id": m.group(0) if m else None,
                "score": score,
                "passage": seg.strip()[:700],
                "source": fname
            })

    return sorted(out, key=lambda x: -x["score"])[:limit]


class Handler(BaseHTTPRequestHandler):

    server_version = "MediSync/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code, obj, ctype="application/json"):
        body = (
            json.dumps(obj)
            if ctype == "application/json"
            else obj
        )

        body = body.encode() if isinstance(body, str) else body

        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)

        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def _user(self):
        h = self.headers.get("Authorization", "")

        return (
            SESSIONS.get(h.split(" ")[-1])
            if h.startswith("Bearer ")
            else None
        )

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def _route(self, method):

        u = urlparse(self.path)
        path = u.path
        qs = parse_qs(u.query)

        try:

            if method == "GET" and not path.startswith("/api/"):
                return self._static(path)

            if path == "/api/health":
                return self._send(200, {
                    "ok": True,
                    "synthetic_only": True,
                    "patients": len(store.patients())
                })

            if path == "/api/users" and method == "GET":
                return self._send(200, {
                    "users": [
                        {"user": k, **v}
                        for k, v in rbac.USERS.items()
                    ]
                })

            if path == "/api/login" and method == "POST":

                name = self._json().get("user")

                if name not in rbac.USERS:
                    audit.log_event(
                        str(name),
                        "unknown",
                        "login",
                        "denied",
                        status=401,
                        detail="unknown user"
                    )

                    return self._send(401, {
                        "error": "unknown user"
                    })

                tok = secrets.token_hex(16)

                SESSIONS[tok] = {
                    "user": name,
                    **rbac.USERS[name]
                }

                audit.log_event(
                    name,
                    rbac.USERS[name]["role"],
                    "login",
                    "allowed"
                )

                return self._send(200, {
                    "token": tok,
                    "user": name,
                    **rbac.USERS[name]
                })

            me = self._user()

            if not me:
                audit.log_event(
                    "anonymous",
                    "none",
                    f"{method} {path}",
                    "denied",
                    status=401,
                    detail="no/invalid token"
                )

                return self._send(401, {
                    "error": "authentication required"
                })

            role = me["role"]
            user = me["user"]

            if path == "/api/me":
                return self._send(200, {
                    **me,
                    "agents": rbac.POLICY[role]["agents"],
                    "fields": rbac.POLICY[role]["fields"],
                    "audit": rbac.POLICY[role]["audit"]
                })

            if path == "/api/governance":

                with open(
                    BASE / "data" / "governance_memory.json",
                    encoding="utf-8"
                ) as f:
                    gov = json.load(f)

                gov["policy"] = rbac.POLICY

                return self._send(200, gov)

            if path == "/api/patients" and method == "GET":
                return self._patients(
                    me,
                    qs.get("q", [""])[0]
                )

            m = re.fullmatch(
                r"/api/patients/(SYN-\d{4})",
                path
            )

            if m and method == "GET":
                return self._patient(me, m.group(1))

            m = re.fullmatch(
                r"/api/agents/(\w+)",
                path
            )

            if m and method == "POST":
                return self._agent(
                    me,
                    m.group(1),
                    self._json()
                )

            if path == "/api/kb/search" and method == "GET":

                q = qs.get("q", [""])[0]

                if role not in (
                    "clinical",
                    "pharmacy",
                    "billing"
                ):
                    audit.log_event(
                        user,
                        role,
                        "kb_search",
                        "denied",
                        status=403
                    )

                    return self._send(403, {
                        "error": "role has no knowledge-base access"
                    })

                res = kb_search(role, q)

                audit.log_event(
                    user,
                    role,
                    "kb_search",
                    "allowed",
                    detail=f"q={q!r} hits={len(res)}"
                )

                return self._send(200, {
                    "query": q,
                    "role_scope": role,
                    "results": res
                })

            if path in (
                "/api/audit",
                "/api/traces"
            ) and method == "GET":

                if not rbac.POLICY[role]["audit"]:

                    audit.log_event(
                        user,
                        role,
                        f"GET {path}",
                        "denied",
                        status=403,
                        detail="audit access requires auditor role"
                    )

                    return self._send(403, {
                        "error": "auditor role required"
                    })

                if path == "/api/audit":

                    ev = audit.read_events()

                    for k in (
                        "user",
                        "outcome",
                        "patient_id",
                        "action"
                    ):
                        if qs.get(k):
                            ev = [
                                e for e in ev
                                if e.get(k) == qs[k][0]
                            ]

                    lim = int(
                        qs.get("limit", ["200"])[0]
                    )

                    return self._send(200, {
                        "events": ev[-lim:][::-1],
                        "total": len(ev)
                    })

                return self._send(200, {
                    "traces": audit.read_traces()[-50:][::-1]
                })

            return self._send(404, {
                "error": "not found"
            })

        except Exception as e:

            return self._send(500, {
                "error": f"{type(e).__name__}: {e}"
            })

    def _patients(self, me, q):

        role = me["role"]
        user = me["user"]

        if not rbac.POLICY[role]["fields"]:

            audit.log_event(
                user,
                role,
                "search",
                "denied",
                status=403,
                detail="role has no patient access"
            )

            return self._send(403, {
                "error": "role has no patient access"
            })

        res = []

        for pid, p in store.patients().items():

            view, _, _ = rbac.view_for(p, role)

            if not q or q.lower() in json.dumps(view).lower():

                res.append({
                    "patient_id": pid,
                    "name": view.get("name"),
                    "synthetic": True
                })

        audit.log_event(
            user,
            role,
            "search",
            "allowed",
            detail=f"q={q!r} results={len(res)}"
        )

        return self._send(200, {
            "patients": res
        })

    def _patient(self, me, pid):

        role = me["role"]
        user = me["user"]

        if not rbac.POLICY[role]["fields"]:

            audit.log_event(
                user,
                role,
                "view_patient",
                "denied",
                pid,
                status=403,
                detail="role has no patient access"
            )

            return self._send(403, {
                "error": "role has no patient access"
            })

        p = store.patients().get(pid)

        if not p:

            audit.log_event(
                user,
                role,
                "view_patient",
                "not_found",
                pid,
                status=404
            )

            return self._send(404, {
                "error": "patient not found"
            })

        view, ret, den = rbac.view_for(p, role)

        audit.log_event(
            user,
            role,
            "view_patient",
            "allowed",
            pid,
            ret,
            den
        )

        return self._send(200, {
            "patient": view,
            "fields_returned": ret,
            "fields_denied": den
        })

    def _agent(self, me, name, body):

        role = me["role"]
        user = me["user"]

        if name not in AGENT_ROUTES:
            return self._send(404, {
                "error": "unknown agent"
            })

        if not rbac.can_run(role, name):

            audit.log_event(
                user,
                role,
                f"agent:{name}",
                "denied",
                body.get("patient_id"),
                status=403,
                detail=f"role {role} may not run {name}"
            )

            return self._send(403, {
                "error": f"role '{role}' may not run agent '{name}'"
            })

        if name == "auditor":

            res = agents.audit_review(
                audit.read_events(),
                user,
                store.as_of()
            )

            ret, den, pid = [], [], None

        else:

            pid = body.get("patient_id")
            p = store.patients().get(pid)

            if not p:

                audit.log_event(
                    user,
                    role,
                    f"agent:{name}",
                    "not_found",
                    pid,
                    status=404
                )

                return self._send(404, {
                    "error": "patient not found"
                })

            view, ret, den = rbac.view_for(p, role)

            if name == "summariser":

                res = agents.summarise(
                    view,
                    role,
                    user,
                    store.as_of()
                )

            elif name == "medrec":

                res = agents.reconcile(
                    view,
                    role,
                    user,
                    store.as_of(),
                    body.get("proposed_drug")
                )

            else:

                res = agents.coordinate(
                    view,
                    role,
                    user,
                    store.as_of()
                )

        audit.save_trace(res["trace"])

        audit.log_event(
            user,
            role,
            f"agent:{name}",
            "allowed",
            pid,
            ret,
            den,
            trace_id=res["trace"]["trace_id"]
        )

        return self._send(200, res)

    def _static(self, path):

        rel = (
            "index.html"
            if path in ("/", "")
            else path.lstrip("/").removeprefix("static/")
        )

        f = (BASE / "static" / rel).resolve()

        if (
            BASE / "static" not in f.parents
            or not f.is_file()
        ):
            return self._send(404, {
                "error": "not found"
            })

        return self._send(
            200,
            f.read_bytes(),
            MIME.get(f.suffix, "application/octet-stream")
        )


# Render hosting configuration
def make_server(host="0.0.0.0", port=8000):
    return ThreadingHTTPServer(
        (host, port),
        Handler
    )


if __name__ == "__main__":

    # Render supplies PORT automatically.
    # Local development falls back to port 8000.
    port = int(
        os.environ.get(
            "PORT",
            os.environ.get("MEDISYNC_PORT", "8000")
        )
    )

    print(
        f"MediSync AI (synthetic data only) "
        f"running on port {port} - "
        f"{len(store.patients())} patients loaded"
    )

    make_server(
        host="0.0.0.0",
        port=port
    ).serve_forever()
