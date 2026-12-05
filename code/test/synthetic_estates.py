"""Synthetic estates in the organisers' 7-file format, plus the invariants every simulation must hold.

Used by test_hidden_data.py to stand in for an unseen grader dataset.
"""
import copy
import csv
import json
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

INCIDENT = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
SEV = {"Met": 0, "At risk": 1, "Failed": 2, "Blocked": 3}

WORKLOAD_COLS = ("workload_id workload_name application environment platform criticality data_size_gb rpo_minutes "
                 "rto_minutes business_owner region").split()
POLICY_COLS = ("policy_id workload_id policy_name backup_frequency interval_hours retention_days backup_type "
               "full_backup_day encryption_enabled immutability_enabled verification_enabled enabled").split()
JOB_COLS = ("job_id workload_id policy_id start_time end_time status backup_type backup_size_gb duration_minutes "
            "target_id error_code").split()
POINT_COLS = ("recovery_point_id workload_id job_id created_time backup_type backup_size_gb integrity_status "
              "malware_scan_status immutable replicated isolated_copy").split()
DEP_COLS = "dependency_id workload_id depends_on_workload_id dependency_type".split()
TARGET_COLS = ("target_id target_name target_type region capacity_tb used_tb available_tb bandwidth_mbps "
               "concurrent_recoveries isolated immutable enabled").split()


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def target(tid, ttype, region, available_tb=200, bandwidth=10000, slots=6, enabled=True):
    return dict(target_id=tid, target_name=f"{ttype} {tid}", target_type=ttype, region=region, capacity_tb=500,
                used_tb=500 - available_tb, available_tb=available_tb, bandwidth_mbps=bandwidth,
                concurrent_recoveries=slots, isolated=ttype == "Isolated Vault", immutable=True, enabled=enabled)


def workload(wid, platform, tier, size, rpo, rto, region="India", name=None):
    return dict(workload_id=wid, workload_name=name or f"App {wid}", application=f"App {wid}", environment="Production",
                platform=platform, criticality=tier, data_size_gb=size, rpo_minutes=rpo, rto_minutes=rto,
                business_owner="Ops", region=region)


def scenario(sid, typ, affected, **kw):
    return {**dict(scenario_id=sid, scenario_name=f"{typ} {sid}", description="synthetic", scenario_type=typ,
                   incident_time=iso(INCIDENT), affected_workloads=affected), **kw}


def estate(workloads, targets, deps, scenarios, interval_h=1.0, days=3, point_attrs=None, seed=7):
    """Build file name -> rows (dicts) / scenario list. Backups end 20 min before the incident and repeat."""
    workloads, targets, scenarios = copy.deepcopy((workloads, targets, scenarios))  # callers mutate the result
    rnd = random.Random(seed)
    enabled = [t["target_id"] for t in targets if t["enabled"]]
    pols, jobs, pts = [], [], []
    for k, w in enumerate(workloads):
        pid = f"POL{k + 1:04d}"
        pols.append(dict(policy_id=pid, workload_id=w["workload_id"], policy_name="Gold", backup_frequency="Hourly",
                         interval_hours=interval_h, retention_days=30, backup_type="Incremental", full_backup_day="Sunday",
                         encryption_enabled=True, immutability_enabled=True, verification_enabled=True, enabled=True))
        for i in range(int(days * 24 / interval_h)):
            start = INCIDENT - timedelta(hours=interval_h * i, minutes=30)
            jid = f"JOB{len(jobs) + 1:06d}"
            gb = round(w["data_size_gb"] * 0.04 * rnd.uniform(0.8, 1.2), 2)
            jobs.append(dict(job_id=jid, workload_id=w["workload_id"], policy_id=pid, start_time=iso(start),
                             end_time=iso(start + timedelta(minutes=10)), status="SUCCESS", backup_type="Incremental",
                             backup_size_gb=gb, duration_minutes=10.0, target_id=enabled[(k + i) % len(enabled)], error_code=""))
            created = start + timedelta(minutes=10)
            rp = dict(recovery_point_id=f"RP{len(pts) + 1:06d}", workload_id=w["workload_id"], job_id=jid,
                      created_time=iso(created), backup_type="Incremental", backup_size_gb=gb, integrity_status="VERIFIED",
                      malware_scan_status="CLEAN", immutable=True, replicated=True, isolated_copy=True)
            if point_attrs:
                rp.update(point_attrs(w["workload_id"], created, i))
            pts.append(rp)
    return {
        "workloads.csv": workloads,
        "backup_policies.csv": pols,
        "backup_history.csv": jobs,
        "recovery_points.csv": pts,
        "dependencies.csv": [dict(dependency_id=f"DEP{i + 1:04d}", workload_id=a, depends_on_workload_id=b, dependency_type=t)
                             for i, (a, b, t) in enumerate(deps)],
        "recovery_targets.csv": targets,
        "scenarios.json": scenarios,
    }


COLS = {"workloads.csv": WORKLOAD_COLS, "backup_policies.csv": POLICY_COLS, "backup_history.csv": JOB_COLS,
        "recovery_points.csv": POINT_COLS, "dependencies.csv": DEP_COLS, "recovery_targets.csv": TARGET_COLS}


def write(files, out: Path) -> Path:
    """Write an estate; a value that is already a str is written verbatim (for malformed files)."""
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        if isinstance(content, str):
            (out / name).write_text(content, encoding="utf-8")
        elif name == "scenarios.json":
            (out / name).write_text(json.dumps(content, indent=1), encoding="utf-8")
        else:
            with (out / name).open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=COLS[name], extrasaction="ignore")
                w.writeheader()
                w.writerows({k: (str(v) if isinstance(v, bool) else v) for k, v in r.items()} for r in content)
    return out


# ----------------------------------------------------------------------------- the estates

FAST = [target("TGT001", "Disk", "India"), target("TGT002", "Object Storage", "India", bandwidth=5000, slots=4),
        target("TGT003", "DR Storage", "US"), target("TGT004", "Isolated Vault", "India", available_tb=60, bandwidth=4000, slots=4)]
SMALL = [
    workload("WL001", "Oracle", "Tier-1", 150, 120, 240),
    workload("WL002", "Kubernetes", "Tier-1", 40, 120, 180),
    workload("WL003", "SQL Server", "Tier-1", 120, 120, 240),
    workload("WL004", "Windows", "Tier-1", 20, 120, 120),
    workload("WL005", "PostgreSQL", "Tier-2", 90, 240, 480),
    workload("WL006", "Linux", "Tier-2", 200, 240, 480),
    workload("WL007", "VMware", "Tier-3", 60, 1440, 1440, region="US"),
    workload("WL008", "SAP HANA", "Tier-1", 100, 120, 480),
]
DEPS = [("WL001", "WL004", "Identity"), ("WL002", "WL001", "Database"), ("WL003", "WL004", "Identity"),
        ("WL005", "WL001", "Database"), ("WL005", "WL002", "API")]
ALL = [w["workload_id"] for w in SMALL]
CYBER = dict(required_target_type="Isolated Vault", require_immutable=True, require_verified_integrity=True,
             require_clean_malware_scan=True)


def healthy():
    """Hourly backups, fast links, realistic objectives: the engine must be able to say Met."""
    return estate(SMALL, FAST, DEPS, [
        scenario("SYN101", "STORAGE_FAILURE", ALL[:4], unavailable_targets=["TGT001"]),
        scenario("SYN102", "DATACENTER_FAILURE", ALL[:7], unavailable_regions=["India"], required_target_type="DR Storage"),
        scenario("SYN103", "DATABASE_CORRUPTION", ["WL001", "WL003", "WL005"], require_verified_integrity=True),
        scenario("SYN104", "RANSOMWARE", ["WL004", "WL008"], compromise_start_time=iso(INCIDENT - timedelta(minutes=50)), **CYBER),
    ])


def ransomware():
    """Last 12 h suspicious; WL003 never immutable; WL002 never scanned; WL005 depends on WL002."""
    def dirty(wid, created, i):
        o = {}
        if created > INCIDENT - timedelta(hours=12):
            o["malware_scan_status"] = "SUSPICIOUS"
        if wid == "WL003":
            o["immutable"] = False
        if wid == "WL002":
            o["malware_scan_status"] = "NOT_SCANNED"
        return o
    return estate(SMALL, FAST, DEPS, [scenario("SYN201", "RANSOMWARE", ALL[:5] + ["WL008"],
                                               compromise_start_time=iso(INCIDENT - timedelta(hours=10)), **CYBER)],
                  interval_h=2, days=4, point_attrs=dirty)


def capacity():
    tight = [t if t["target_id"] != "TGT004" else target("TGT004", "Isolated Vault", "India", available_tb=0.3) for t in FAST]
    return estate(SMALL, tight, DEPS, [scenario("SYN301", "RANSOMWARE", ALL, compromise_start_time=iso(INCIDENT - timedelta(hours=2)),
                                                required_target_type="Isolated Vault", require_immutable=True)], days=2)


def cycle():
    return estate(SMALL, FAST, DEPS + [("WL001", "WL005", "Application")],
                  [scenario("SYN401", "STORAGE_FAILURE", ["WL001", "WL002", "WL005", "WL007"])], days=2)


def messy():
    """Same estate written the way another team might: odd case, naive times, '15.0' ints, unknown types."""
    ws = [dict(w) for w in SMALL]
    ws[0].update(platform="oracle", criticality="tier 1", rpo_minutes="120.0")
    ws[1].update(platform="Hadoop")  # not in A17
    ws[2].update(criticality="TIER-1")
    ts = [dict(t) for t in FAST] + [target("TGT005", "Tape Library", "US", bandwidth=500, slots=2)]
    ts[2]["target_type"] = "dr storage"
    files = estate(ws, ts, DEPS, [
        scenario("SYN501", "insider threat", ALL[:4], compromise_start_time="2026-11-25T12:00:00"),
        scenario("SYN502", "Storage-Failure", ALL[:3], incident_time="2026-11-25 18:00:00"),
    ], interval_h=0.5, days=1)
    for p in files["recovery_points.csv"][::7]:
        p["integrity_status"] = "verified"
    for j in files["backup_history.csv"]:
        j["start_time"] = j["start_time"].rstrip("Z")
    return files


def scale(n=150):
    rnd = random.Random(11)
    regions = ["India", "US", "Europe"]
    ws = []
    for i in range(n):
        tier = "Tier-1" if i < n // 8 else "Tier-2" if i < n // 2 else "Tier-3"
        obj = {"Tier-1": 480, "Tier-2": 1440, "Tier-3": 2880}[tier]
        ws.append(workload(f"WL{i + 1:04d}", rnd.choice(["Oracle", "SQL Server", "Linux", "Windows", "VMware", "SAP HANA"]),
                           tier, rnd.choice([20, 50, 100, 250]), obj, obj, region=regions[i % 3]))
    ts = [target(f"TGT{i + 1:03d}", ["Disk", "Object Storage", "DR Storage", "Isolated Vault"][i % 4], regions[i % 3],
                 available_tb=300, bandwidth=rnd.choice([2000, 5000, 10000]), slots=rnd.choice([4, 8])) for i in range(12)]
    ids = [w["workload_id"] for w in ws]
    deps = [(ids[i], ids[rnd.randrange(0, n // 8)], "Database") for i in range(n // 8, n, 3)]
    return estate(ws, ts, deps, [
        scenario("SYN601", "DATACENTER_FAILURE", ids, unavailable_regions=["India"], required_target_type="DR Storage"),
        scenario("SYN602", "RANSOMWARE", ids[: n // 3], compromise_start_time=iso(INCIDENT - timedelta(hours=8)), **CYBER),
    ], interval_h=4, days=5)


def extended():
    """Every extended-scenario field on a dataset with no infrastructure overlay: the engine must fall
    back to the seven files (identity from Identity edges, rebuild by scenario type, compute not assessed)."""
    vault_eu = dict(target_id="TGT-CR", target_name="Clean room (synthetic)", target_type="Isolated Vault", region="Europe",
                    capacity_tb=5, used_tb=4, available_tb=1.0, bandwidth_mbps=1000, concurrent_recoveries=2,
                    isolated=True, immutable=True, enabled=True)
    return estate(SMALL, FAST, DEPS, [
        scenario("SYN701", "ACCIDENTAL_DELETION", ["WL006"], granular_volume_fraction=0.1, deleted_objects=["table X"]),
        scenario("SYN702", "CAPACITY_SHORTAGE", ALL[:6], assess_compute=True, target_capacity_reduction_pct={"TGT001": 90},
                 target_slot_overrides={"TGT003": 1}),
        scenario("SYN703", "OCP_VM_LOSS", ["WL002", "WL007"], config_missing=["WL007"], volume_unavailable=["WL002"]),
        scenario("SYN704", "IDENTITY_COMPROMISE", ["WL004"], identity_failures=["IDP_OUTAGE", "CREDENTIAL_VAULT_UNAVAILABLE"],
                 compromise_start_time=iso(INCIDENT - timedelta(hours=3)), **CYBER),
        scenario("SYN705", "RANSOMWARE", ["WL001", "WL004"], unavailable_regions=["India"],
                 compromise_start_time=iso(INCIDENT - timedelta(hours=2)), restrict_sources_to_required_type=False,
                 cross_region_bandwidth_mbps=500, additional_targets=[vault_eu], **CYBER),
    ])


ESTATES = {"extended": extended, "healthy": healthy, "ransomware": ransomware, "capacity": capacity, "cycle": cycle, "messy": messy, "scale": scale}


# ----------------------------------------------------------------------------- invariants

def check_result(body, ds, scn, scope=None):
    """Return every invariant the simulation result breaks (empty list = consistent)."""
    bad = []
    plans = body["workload_plans"]
    counts = Counter(p["verdict"] for p in plans)
    for k, f in (("Met", "met_count"), ("At risk", "at_risk_count"), ("Failed", "failed_count"), ("Blocked", "blocked_count")):
        if counts.get(k, 0) != body[f]:
            bad.append(f"{f}={body[f]} but plans say {counts.get(k, 0)}")
    if plans and body["overall_verdict"] != max((p["verdict"] for p in plans), key=SEV.get):
        bad.append("overall verdict is not the worst plan verdict")
    missing = set(scope or scn.affected_workloads) - {p["workload_id"] for p in plans}
    if missing:
        bad.append(f"no plan for {sorted(missing)}")
    points = {p.recovery_point_id: p for p in ds.recovery_points}
    online = []
    for p in plans:
        w, v, b = p["workload_id"], p["verdict"], p["rto_breakdown"]
        if (v == "Blocked") != bool(p["blocker"]):
            bad.append(f"{w}: verdict {v} with blocker {p['blocker']}")
        if v != "Blocked":
            rpo, rto = p["rpo_estimated_minutes"], b["total_minutes"]
            online.append(p["online_minutes"])
            if v == "Met" and (rpo > 0.8 * p["rpo_objective_minutes"] or rto > 0.8 * p["rto_objective_minutes"]):
                bad.append(f"{w}: Met but RPO {rpo:.0f}/{p['rpo_objective_minutes']} RTO {rto:.0f}/{p['rto_objective_minutes']}")
            if v == "Failed" and rpo <= p["rpo_objective_minutes"] and rto <= p["rto_objective_minutes"]                     and p.get("validation_result") != "FAILED":
                bad.append(f"{w}: Failed although both estimates are within objective")
            parts = sum(b[k] for k in ("provision_minutes", "queue_minutes", "retrieve_minutes", "transfer_minutes", "restore_minutes", "startup_minutes",
                                       "dependency_wait_minutes", "validate_minutes"))
            if abs(parts - rto) > 0.6 or abs(p["online_minutes"] - rto) > 0.6:
                bad.append(f"{w}: RTO parts {parts:.1f} / online {p['online_minutes']:.1f} / total {rto:.1f} disagree")
            if b["p50_minutes"] > b["p90_minutes"] + 1e-6 or rpo < 0:
                bad.append(f"{w}: P50 > P90 or negative RPO")
        rp = points.get(p["selected_recovery_point_id"])
        if rp:
            if rp.workload_id != w or rp.created_time > scn.incident_time:
                bad.append(f"{w}: selected {rp.recovery_point_id} of {rp.workload_id} created {rp.created_time}")
            if scn.compromise_start_time and rp.created_time >= scn.compromise_start_time:
                bad.append(f"{w}: selected point inside the compromise window")
            if (scn.require_immutable and not rp.immutable) or rp.integrity_status in ("FAILED", "CORRUPTED") \
                    or rp.malware_scan_status != "CLEAN":
                bad.append(f"{w}: selected an untrustworthy point {rp.recovery_point_id}")
        t = ds.targets.get(p["selected_target_id"])
        if t and (t.target_id in scn.unavailable_targets or t.region in scn.unavailable_regions or not t.enabled
                  or (scn.required_target_type and t.target_type != scn.required_target_type)):
            bad.append(f"{w}: restores to unusable target {t.target_id}")
    for u in body["target_utilization"]:
        if u["used_by_run_gb"] > u["initial_free_gb"] + 1e-6:
            bad.append(f"{u['target_id']} over-committed")
    if online and abs(body["critical_path_minutes"] - max(online)) > 0.6:
        bad.append(f"critical path {body['critical_path_minutes']} != last online {max(online)}")
    return bad
