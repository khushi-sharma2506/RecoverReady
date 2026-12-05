"""Lock the UI persona contract (state.js) to the backend roles; offline file parsing only."""

from __future__ import annotations

import re
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from src.models import Role  # noqa: E402

UI = CODE_DIR / "src" / "ui"
STATE = (UI / "assets" / "js" / "state.js").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")
API_JS = (UI / "assets" / "js" / "api.js").read_text(encoding="utf-8")


def _persona(key: str) -> tuple[str, str]:
    block = re.search(
        rf'\b{key}:\s*\{{\s*key:\s*"{key}".*?backendRole:\s*"([^"]+)",\s*actor:\s*"([^"]+)"', STATE, re.S
    )
    assert block, f"persona {key} not found in state.js"
    return block.group(1), block.group(2)


def test_personas_map_to_existing_backend_roles():
    valid = {r.value for r in Role}
    op_role, _ = _persona("operator")
    ap_role, _ = _persona("approver")
    assert op_role in valid and ap_role in valid
    assert (op_role, ap_role) == (Role.BACKUP_ENGINEER.value, Role.RECOVERY_APPROVER.value)


def test_actor_names_are_fixed_and_distinct():
    _, op_actor = _persona("operator")
    _, ap_actor = _persona("approver")
    assert (op_actor, ap_actor) == ("operator.one", "approver.one")
    assert op_actor != ap_actor


def test_only_simulate_whatif_dependencies_hidden_for_approver():
    tabs = re.findall(r'<a\b[^>]*data-hide-for="approver"[^>]*>(.*?)</a>', HTML, re.S)
    labels = {re.sub(r"<[^>]+>", "", t).strip() for t in tabs}
    assert len(tabs) == 3
    assert {l.lower().replace(" lab", "") for l in labels} == {"simulate", "what-if", "dependencies"}


def test_403_is_mapped_in_api_js():
    assert re.search(r"res\.status\s*===\s*403", API_JS)
    assert "ApiError(message, 403" in API_JS
    assert "rr:forbidden" in API_JS
