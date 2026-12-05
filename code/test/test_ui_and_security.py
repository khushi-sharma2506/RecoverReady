"""Static UI serving, browser security headers, CORS default and the role matrix endpoint."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import src.api.routes as api_routes  # noqa: E402
from src.guardrails import ROLE_PERMISSIONS  # noqa: E402
from src.main import UI_DIR, app  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_sqlite_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "test_ui.db"))
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None
    yield
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None


def test_index_carries_strict_security_headers():
    res = client.get("/", headers={"Accept": "text/html"})
    assert res.status_code == 200
    assert "RecoverReady" in res.text
    csp = res.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "frame-ancestors 'none'" in csp
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "no-referrer"


def test_every_asset_the_ui_references_is_served():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    refs = set(re.findall(r'(?:href|src)="(/assets/[^"]+)"', html))
    js_dir = UI_DIR / "assets" / "js"
    refs |= {"/assets/js/" + p.relative_to(js_dir).as_posix() for p in js_dir.rglob("*.js")}
    assert "/assets/js/main.js" in refs and "/assets/css/app.css" in refs
    for ref in sorted(refs):
        res = client.get(ref)
        assert res.status_code == 200, ref
        if ref.endswith(".js"):
            assert "javascript" in res.headers["content-type"], ref


def test_ui_never_injects_html_or_runs_inline_code():
    """Data reaches the page through textContent only; no eval, no inline handlers or styles in markup."""
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and " style=" not in html and " onclick=" not in html
    for path in (UI_DIR / "assets" / "js").rglob("*.js"):
        src = path.read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            assert banned not in src, f"{banned} in {path.name}"


def test_cross_origin_requests_are_not_allowed_by_default():
    res = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers


def test_generated_reports_get_a_script_free_policy():
    sim = client.post("/api/v1/simulate", json={"scenario_id": "SCN003"}).json()
    res = client.get(f"/api/v1/reports/{sim['simulation_id']}/html")
    assert res.status_code == 200
    csp = res.headers["content-security-policy"]
    assert csp.startswith("default-src 'none'") and "script-src" not in csp


def test_roles_endpoint_mirrors_server_permissions():
    res = client.get("/api/v1/roles")
    assert res.status_code == 200
    body = res.json()
    served = {r["role"]: set(r["permissions"]) for r in body["roles"]}
    assert served == {role.value: {p.value for p in perms} for role, perms in ROLE_PERMISSIONS.items()}
    assert "approve_restore" not in served["Viewer"]
    assert "approve_restore" in served["RecoveryApprover"]
    assert "four_eyes" in body
