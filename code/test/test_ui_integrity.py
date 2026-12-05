"""Static integrity checks on the shipped UI (no browser)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from src.main import app  # noqa: E402

UI = CODE_DIR / "src" / "ui"
client = TestClient(app)
HTML = (UI / "index.html").read_text(encoding="utf-8")


def _ui_files():
    return [p for p in UI.rglob("*") if p.is_file() and p.suffix in {".html", ".js", ".css", ".json", ".svg"}]


def test_no_merge_conflict_markers_in_ui():
    pat = re.compile(r"^(<{7}( |$)|={7}$|>{7}( |$))", re.M)
    assert _ui_files()
    for p in _ui_files():
        assert not pat.search(p.read_text(encoding="utf-8")), f"conflict marker in {p}"


def test_no_html_injection_sinks_in_ui_js():
    banned = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")
    for p in UI.rglob("*.js"):
        src = p.read_text(encoding="utf-8")
        for b in banned:
            assert b not in src, f"{b} in {p.name}"


def test_every_link_and_script_in_index_is_served():
    refs = re.findall(r'<(?:link|script)\b[^>]*?(?:href|src)="([^"]+)"', HTML)
    assert refs
    for ref in refs:
        assert not ref.startswith(("http://", "https://", "//")), f"external resource {ref}"
        assert client.get(ref).status_code == 200, ref


def test_index_has_subtitle_and_simulation_only_pill():
    assert "Data Protection &amp; Recovery Simulator" in HTML
    assert re.search(r"Simulation[- ]only", HTML, re.I)
