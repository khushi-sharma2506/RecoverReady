"""Stand-in for an unseen grader: other estates, broken files, odd values and the API error contract.

Well-formed input must give a consistent answer (synthetic_estates.check_result); bad input must give
a 4xx JSON error that names the problem; nothing may give a raw 500.
"""
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import synthetic_estates as se
from src.api import routes
from src.engine.dataset import DatasetError, load_dataset
from src.main import app

client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "rr.db"))
    yield
    for f in (routes.get_bundle, routes.get_dataset, routes.get_catalog_dataset):
        f.cache_clear()


def use(files, tmp_path, monkeypatch):
    path = se.write(files, tmp_path / "data")
    monkeypatch.setenv("RECOVERREADY_DATA_DIR", str(path))
    for f in (routes.get_bundle, routes.get_dataset, routes.get_catalog_dataset):
        f.cache_clear()
    return path


def simulate(**body):
    return client.post("/api/v1/simulate", json=body)


def stable(body):
    """A result minus what legitimately differs run to run (its ID and the wall-clock scheduler time)."""
    out = {k: v for k, v in body.items() if k != "simulation_id"}
    out["schedule_stats"] = {k: v for k, v in body.get("schedule_stats", {}).items() if k != "scheduler_execution_ms"}
    return out


# ----------------------------------------------------------------------------- well-formed estates

@pytest.mark.parametrize("name", sorted(se.ESTATES))
def test_every_scenario_of_every_estate_is_consistent(name, tmp_path, monkeypatch):
    path = use(se.ESTATES[name](), tmp_path, monkeypatch)
    ds = load_dataset(path)
    for sid, scn in ds.scenarios.items():
        t0 = time.perf_counter()
        r = simulate(scenario_id=sid)
        assert r.status_code == 200, (sid, r.text[:300])
        assert time.perf_counter() - t0 < 10, f"{sid} too slow"
        body = r.json()
        assert se.check_result(body, ds, scn) == [], sid
        again = simulate(scenario_id=sid).json()
        assert stable(again) == stable(body)
        if name == "scale":
            continue
        fast = client.post("/api/v1/what-if", json={"scenario_id": sid, "bandwidth_mbps_override": 100000}).json()
        assert se.check_result(fast, ds, scn) == []
        base = {p["workload_id"]: p["rto_breakdown"]["total_minutes"] for p in body["workload_plans"] if p["blocker"] is None}
        for p in fast["workload_plans"]:
            if p["workload_id"] in base and p["blocker"] is None:
                assert p["rto_breakdown"]["total_minutes"] <= base[p["workload_id"]] + 0.6
        loose = client.post("/api/v1/what-if", json={"scenario_id": sid, "rto_target_override_minutes": 10 ** 6,
                                                     "rpo_target_override_minutes": 10 ** 6}).json()
        assert not [p for p in loose["workload_plans"] if p["verdict"] in ("Failed", "At risk")
                    and p["validation_result"] != "FAILED"]  # a failed validation stays Failed at any objective


def verdicts(sid):
    return {p["workload_id"]: (p["verdict"], p["blocker"]) for p in simulate(scenario_id=sid).json()["workload_plans"]}


def test_healthy_estate_is_met_and_sap_hana_recovers_into_the_vault(tmp_path, monkeypatch):
    use(se.healthy(), tmp_path, monkeypatch)
    for sid in ("SYN101", "SYN102", "SYN103", "SYN104"):
        assert {v for v, _ in verdicts(sid).values()} == {"Met"}, sid


def test_ransomware_estate_blocks_for_the_right_reasons(tmp_path, monkeypatch):
    use(se.ransomware(), tmp_path, monkeypatch)
    v = verdicts("SYN201")
    assert v["WL003"] == ("Blocked", "NO_IMMUTABLE_POINT")
    assert v["WL002"] == ("Blocked", "NO_TRUSTED_POINT")
    assert v["WL005"] == ("Blocked", "DEPENDENCY_BLOCKED")
    assert v["WL008"][1] is None  # SAP HANA is not blocked by platform rules in a clean room


def test_capacity_and_cycle_estates(tmp_path, monkeypatch):
    use(se.capacity(), tmp_path, monkeypatch)
    assert "CAPACITY_SHORTFALL" in {b for _, b in verdicts("SYN301").values()}
    use(se.cycle(), tmp_path / "c", monkeypatch)
    v = verdicts("SYN401")
    assert v["WL001"] == v["WL005"] == ("Blocked", "CIRCULAR_DEPENDENCY")
    assert v["WL007"][0] == "Met"


def test_messy_values_are_normalised_and_reported(tmp_path, monkeypatch):
    use(se.messy(), tmp_path, monkeypatch)
    ds = routes.get_dataset()
    assert ds.workloads["WL001"].platform == "Oracle" and ds.workloads["WL001"].criticality == "Tier-1"
    assert ds.workloads["WL001"].rpo_minutes == 120 and ds.targets["TGT003"].target_type == "DR Storage"
    assert ds.scenarios["SYN501"].scenario_type == "INSIDER_THREAT"
    assert ds.scenarios["SYN501"].compromise_start_time.tzinfo is not None
    notes = client.get("/api/v1/data-quality").json()["items"]
    assert any("INSIDER_THREAT is not recognised" in n for n in notes)
    assert any("'Hadoop' not in A17" in n for n in notes) and any("'Tape Library' not in A2" in n for n in notes)
    body = simulate(scenario_id="SYN501").json()
    assert any("INSIDER_THREAT" in n for n in body["data_warnings"])


def test_extended_pack_is_only_offered_on_the_organisers_data(tmp_path, monkeypatch):
    use(se.healthy(), tmp_path, monkeypatch)  # reuses WL001.. IDs for different workloads
    assert simulate(scenario_id="SCN006").status_code == 400
    ids = {s["scenario_id"] for s in client.get("/api/v1/scenarios?include_extended=true").json()["items"]}
    assert ids == {"SYN101", "SYN102", "SYN103", "SYN104"}
    monkeypatch.delenv("RECOVERREADY_DATA_DIR")
    for f in (routes.get_bundle, routes.get_dataset, routes.get_catalog_dataset):
        f.cache_clear()
    assert "SCN006" in routes.get_catalog_dataset().scenarios


# ----------------------------------------------------------------------------- malformed files -> 422 naming the cell

def _mutate(fn):
    files = se.healthy()
    fn(files)
    return files


def _csv_text(files, name):
    import csv
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=se.COLS[name], extrasaction="ignore")
    w.writeheader()
    w.writerows({k: (str(v) if isinstance(v, bool) else v) for k, v in r.items()} for r in files[name])
    return buf.getvalue()


def _set(name, i, **kw):
    return lambda f: f[name][i].update(kw)


def _drop_column(name, col):
    def fn(f):
        f[name] = _csv_text(f, name).replace(col, "renamed_" + col, 1)
    return fn


MALFORMED = {
    "missing file": (lambda f: f.pop("dependencies.csv"), "dependencies.csv"),
    "empty file": (lambda f: f.update({"recovery_targets.csv": ""}), "recovery_targets.csv: file is empty"),
    "header only": (lambda f: f.update({"workloads.csv": ",".join(se.WORKLOAD_COLS) + "\n"}), "workloads.csv: has a header but no rows"),
    "wrong header": (_drop_column("recovery_points.csv", "created_time"), "missing column(s) created_time"),
    "bad date": (_set("recovery_points.csv", 3, created_time="25/11/2026 18:00"), "recovery_points.csv row 5, column 'created_time'"),
    "non-numeric size": (_set("workloads.csv", 1, data_size_gb="big"), "workloads.csv row 3, column 'data_size_gb'"),
    "negative bandwidth": (_set("recovery_targets.csv", 0, bandwidth_mbps=-5), "recovery_targets.csv row 2, column 'bandwidth_mbps'"),
    "zero interval": (_set("backup_policies.csv", 0, interval_hours=0), "backup_policies.csv row 2, column 'interval_hours'"),
    "bad boolean": (_set("recovery_points.csv", 0, immutable="maybe"), "recovery_points.csv row 2, column 'immutable'"),
    "blank required": (_set("workloads.csv", 0, region=""), "workloads.csv row 2, column 'region'"),
    "duplicate workload": (lambda f: f["workloads.csv"].append(dict(f["workloads.csv"][0])), "duplicate ID 'WL001'"),
    "duplicate scenario": (lambda f: f["scenarios.json"].append(dict(f["scenarios.json"][0])), "duplicate ID 'SYN101'"),
    "invalid json": (lambda f: f.update({"scenarios.json": '[{"scenario_id": "X",}]'}), "scenarios.json line 1"),
    "json not a list": (lambda f: f.update({"scenarios.json": '{"scenario_id": "X"}'}), "expected a JSON array"),
    "scenario missing field": (lambda f: f["scenarios.json"][0].pop("incident_time"), "scenarios.json item 1 (SYN101), column 'incident_time'"),
    "extra cell": (lambda f: f.update({"dependencies.csv": _csv_text(f, "dependencies.csv") + "DEP9,WL001,WL002,API,oops\n"}),
                   "dependencies.csv row 7: more values than columns"),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_malformed_dataset_gives_a_422_naming_the_problem(case, tmp_path, monkeypatch):
    fn, expected = MALFORMED[case]
    use(_mutate(fn), tmp_path, monkeypatch)
    for r in (simulate(scenario_id="SYN101"), client.get("/health"), client.get("/api/v1/workloads")):
        assert r.status_code == 422, (case, r.status_code, r.text[:300])
        body = r.json()
        text = body["detail"] + "\n" + "\n".join(body.get("errors", []))
        assert expected in text, (case, text)
        assert "Traceback" not in r.text


def test_every_bad_cell_is_reported_at_once(tmp_path):
    files = _mutate(lambda f: [f["workloads.csv"][i].update(data_size_gb="x") for i in range(3)])
    with pytest.raises(DatasetError) as exc:
        load_dataset(se.write(files, tmp_path))
    assert all(f"workloads.csv row {n}" in str(exc.value) for n in (2, 3, 4))


def test_unreadable_files_are_dataset_errors(tmp_path):
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(DatasetError, match="not a readable zip"):
        load_dataset(tmp_path / "bad.zip")
    path = se.write(se.healthy(), tmp_path / "latin")
    (path / "workloads.csv").write_bytes((path / "workloads.csv").read_bytes().replace(b"App WL001", b"App \xe9"))
    with pytest.raises(DatasetError, match="not UTF-8"):
        load_dataset(path)


# ----------------------------------------------------------------------------- references to missing things

def test_dangling_references_get_a_defined_result(tmp_path, monkeypatch):
    def fn(f):
        f["recovery_points.csv"][0]["job_id"] = "JOB-GONE"  # newest point of WL001
        f["recovery_points.csv"].append(dict(f["recovery_points.csv"][1], recovery_point_id="RP-ORPHAN", workload_id="WL-GONE"))
        f["dependencies.csv"] += [dict(dependency_id="DEP-X", workload_id="WL001", depends_on_workload_id="WL-GONE", dependency_type="API"),
                                  dict(dependency_id="DEP-SELF", workload_id="WL006", depends_on_workload_id="WL006", dependency_type="API")]
        f["backup_policies.csv"] = [p for p in f["backup_policies.csv"] if p["workload_id"] != "WL006"]
        f["recovery_points.csv"][5]["integrity_status"] = "PARTIAL"
        f["scenarios.json"] += [
            se.scenario("SYN801", "STORAGE_FAILURE", ["WL001", "WL006"], unavailable_targets=["TGT-GONE"], unavailable_regions=["Mars"]),
            se.scenario("SYN802", "RANSOMWARE", ["WL004"], required_target_type="Clean Room"),
            se.scenario("SYN803", "STORAGE_FAILURE", ["WL001", "WL-GONE"]),
        ]
    use(_mutate(fn), tmp_path, monkeypatch)
    notes = "\n".join(client.get("/api/v1/data-quality").json()["items"])
    for expected in ("job JOB-GONE not in backup_history", "RP-ORPHAN: unknown workload WL-GONE; ignored",
                     "DEP-X: unknown workload WL-GONE; ignored", "WL006 depends on itself; ignored",
                     "workloads.csv WL006: no backup policy", "unknown value 'PARTIAL', treated fail-closed",
                     "unavailable target TGT-GONE does not exist", "unavailable region Mars",
                     "no target has required type Clean Room", "unknown affected workload(s) WL-GONE"):
        assert expected in notes, expected

    body = simulate(scenario_id="SYN801").json()
    plans = {p["workload_id"]: p for p in body["workload_plans"]}
    assert plans["WL001"]["selected_recovery_point_id"] != "RP000001"  # its job is missing: T1 FAILED
    assert plans["WL006"]["verdict"] in ("Met", "At risk", "Failed")  # no policy and a self-loop still recover
    assert any("TGT-GONE" in n for n in body["data_warnings"])
    assert verdicts("SYN802")["WL004"] == ("Blocked", "NO_ELIGIBLE_TARGET")
    r = simulate(scenario_id="SYN803")
    assert r.status_code == 400 and "WL-GONE" in r.json()["detail"]


# ----------------------------------------------------------------------------- boundary values

def test_boundary_values_never_crash(tmp_path, monkeypatch):
    def fn(f):
        f["workloads.csv"][3]["data_size_gb"] = 0  # WL004
        f["recovery_targets.csv"][1].update(bandwidth_mbps=0, concurrent_recoveries=0)
        f["scenarios.json"] += [
            se.scenario("SYN901", "STORAGE_FAILURE", ["WL004"]),
            se.scenario("SYN902", "STORAGE_FAILURE", ["WL001"], incident_time=se.iso(se.INCIDENT - timedelta(days=30))),
            se.scenario("SYN903", "STORAGE_FAILURE", ["WL001", "WL002"], unavailable_targets=["TGT001", "TGT003", "TGT004"]),
            se.scenario("SYN904", "STORAGE_FAILURE", []),
        ]
    use(_mutate(fn), tmp_path, monkeypatch)
    ds = routes.get_dataset()
    assert verdicts("SYN901")["WL004"][0] == "Met"  # nothing to move
    assert verdicts("SYN902")["WL001"] == ("Blocked", "NO_TRUSTED_POINT")  # incident before the first backup
    r = simulate(scenario_id="SYN903")  # only the 0 Mbps, 0-slot target is left
    assert r.status_code == 200, r.text[:300]
    for p in r.json()["workload_plans"]:
        assert p["blocker"] == "NO_ELIGIBLE_TARGET"
        assert any("0 Mbps" in x for t in p["target_checks"] for x in t["reasons"])
    assert se.check_result(r.json(), ds, ds.scenarios["SYN903"]) == []
    for flag in ("available_tb:TGT001=0", "bandwidth:TGT001=0"):
        r = simulate(scenario_id="SYN101", condition_flags=[flag])
        assert r.status_code in (200, 400), (flag, r.text[:200])
    r = simulate(scenario_id="SYN904")
    assert r.status_code == 400 and "no affected workloads" in r.json()["detail"]


def test_large_estate_is_fast(tmp_path, monkeypatch):
    use(se.scale(600), tmp_path, monkeypatch)
    t0 = time.perf_counter()
    r = simulate(scenario_id="SYN601")
    assert r.status_code == 200 and len(r.json()["workload_plans"]) == 600
    assert time.perf_counter() - t0 < 20


# ----------------------------------------------------------------------------- error contract

def test_error_contract():
    cases = [
        (simulate(scenario_id="NOPE"), 400),
        (simulate(scenario_id="SCN002", workload_ids=["WL999"]), 400),
        (simulate(scenario_id="SCN002", bandwidth_mbps_override=0), 422),
        (simulate(), 422),
        (client.post("/api/v1/simulate", content=b"{not json", headers={"Content-Type": "application/json"}), 422),
        (simulate(scenario_id="SCN002", condition_flags=["nonsense"]), 400),
        (client.get("/api/v1/recovery-points/WL999"), 404),
        (client.get("/api/v1/backup-history/WL999"), 404),
        (client.get("/api/v1/simulations/SIM-NOPE"), 404),
        (client.get("/api/v1/reports/SIM-NOPE"), 404),
        (client.get("/api/v1/restore/RST-NOPE"), 404),
    ]
    for r, status in cases:
        assert r.status_code == status, (r.request.url, r.status_code, r.text[:200])
        assert "detail" in r.json() and "Traceback" not in r.text


def test_unexpected_errors_are_json_500_without_a_traceback(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internals")
    monkeypatch.setattr(routes, "run_engine", boom)
    r = simulate(scenario_id="SCN002")
    assert r.status_code == 500 and r.json()["detail"].startswith("Internal error (ref ")
    assert "secret internals" not in r.text and "Traceback" not in r.text


def test_organiser_data_has_no_structural_problems():
    ds = load_dataset()
    assert len(ds.workloads) == 20 and not [w for w in ds.warnings if "A17" not in w]
