"""Load the organisers' synthetic data into the shared Pydantic models.

Reads straight out of ``data.zip`` (nothing is extracted or edited) or from a folder holding the
same files. The engine itself is pure; this is the only module that touches the filesystem.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple, Union

from pydantic import ValidationError

from src.models import (
    BackupChains,
    BackupJob,
    BusinessImpact,
    ThirdPartyServices,
    InfrastructureOverlay,
    NetworkTopology,
    ReplicationMap,
    BackupPolicy,
    DependencyEdge,
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    Workload,
)

DATA_FILES = (
    "workloads.csv",
    "backup_policies.csv",
    "backup_history.csv",
    "recovery_points.csv",
    "dependencies.csv",
    "recovery_targets.csv",
    "scenarios.json",
)
ZIP_RELATIVE = Path("docs") / "Data and FAQs" / "data.zip"
OVERLAY_FILE = "infrastructure_overlay.json"  # optional: racks, hosts, clusters, compute, identity
TOPOLOGY_FILE = "network_topology.json"  # optional: network nodes, links, routes
REPLICATION_FILE = "replication_map.json"  # optional: where each replicated point really went
CHAINS_FILE = "backup_chains.json"  # optional: full / incremental / log chain manifests
THIRD_PARTY_FILE = "third_party_services.json"  # optional: external providers and who depends on them
BUSINESS_FILE = "business_impact.json"  # optional: business attributes and services
BUILTIN_DIR = Path(__file__).resolve().parents[1] / "adapters"
# Workload inventory (id|name|platform|size) of the organisers' data. Their extended scenarios and the
# synthetic overlay name their workload IDs, so both apply only to that inventory: in any other
# dataset the same IDs mean different workloads.
ORGANISER_INVENTORY_SHA256 = "e48ad72a56b6ddb30293403ae935c9696556827ac863a5cc1088ae6434b316d9"


def inventory_hash(workloads: Iterable[Workload]) -> str:
    rows = sorted(f"{w.workload_id}|{w.workload_name}|{w.platform}|{w.data_size_gb:g}" for w in workloads)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


class DatasetError(RuntimeError):
    """The data can't be used. The message names the file, row and column of every problem found."""


# file -> (model, primary key, must have at least one row)
TABLES: Dict[str, Tuple[type, str, bool]] = {
    "workloads.csv": (Workload, "workload_id", True),
    "backup_policies.csv": (BackupPolicy, "policy_id", False),
    "recovery_targets.csv": (RecoveryTarget, "target_id", True),
    "backup_history.csv": (BackupJob, "job_id", False),
    "recovery_points.csv": (RecoveryPoint, "recovery_point_id", False),
    "dependencies.csv": (DependencyEdge, "dependency_id", False),
}
# Values the trust rules know. Anything else is kept and treated fail-closed (not verified, not
# clean, not a successful job), with a warning naming the cell.
KNOWN_VALUES = {
    ("recovery_points.csv", "integrity_status"): ("VERIFIED", "NOT_VERIFIED", "FAILED", "CORRUPTED"),
    ("recovery_points.csv", "malware_scan_status"): ("CLEAN", "NOT_SCANNED", "SUSPICIOUS"),
    ("backup_history.csv", "status"): ("SUCCESS", "WARNING", "FAILED"),
}
# Free-text vocabularies, matched case-insensitively to the spelling the assumptions use.
PLATFORMS = ("Oracle", "SQL Server", "PostgreSQL", "MySQL", "MongoDB", "SAP HANA", "SAP", "VMware", "Kubernetes",
             "OpenShift", "Linux", "Windows")
TARGET_TYPES = ("Disk", "Object Storage", "DR Storage", "Isolated Vault")
SCENARIO_TYPES = (
    "RANSOMWARE", "DATACENTER_FAILURE", "STORAGE_FAILURE", "NETWORK_OUTAGE", "DATABASE_CORRUPTION",
    "ACCIDENTAL_DELETION", "OCP_VM_LOSS", "CAPACITY_SHORTAGE", "RACK_LOSS", "REGIONAL_OUTAGE",
    "MASS_CONCURRENT_RECOVERY", "IDENTITY_COMPROMISE",
)
_DATETIME_FIELDS = ("created_time", "start_time", "end_time", "incident_time", "compromise_start_time")
MAX_REPORTED_ERRORS = 25
# Optional overlay files: name -> (Dataset attribute, model). Each is the dataset's own file if it ships
# one, else the built-in synthetic file for the organisers' inventory, else absent.
OVERLAYS = {
    OVERLAY_FILE: ("overlay", InfrastructureOverlay),
    TOPOLOGY_FILE: ("topology", NetworkTopology),
    REPLICATION_FILE: ("replication", ReplicationMap),
    CHAINS_FILE: ("chains", BackupChains),
    THIRD_PARTY_FILE: ("third_party", ThirdPartyServices),
    BUSINESS_FILE: ("business", BusinessImpact),
}
_INT_FIELDS = {f: [n for n, fi in m.model_fields.items() if fi.annotation is int] for f, (m, _k, _r) in TABLES.items()}


def _canonical(value: str, known: Iterable[str]) -> str:
    return next((k for k in known if k.lower() == value.lower()), value)


def _utc(value: str) -> str:
    """A timestamp without a zone is read as UTC, so naive and aware times never meet."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value  # the model reports it with file, row and column
    return value if parsed.tzinfo else parsed.isoformat() + "+00:00"


def _normalise(fname: str, row: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
    row = {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}
    row = {k: (None if v == "" else v) for k, v in row.items()}
    for k in _DATETIME_FIELDS:
        if isinstance(row.get(k), str):
            row[k] = _utc(row[k])
    if row.get("platform"):
        row["platform"] = _canonical(row["platform"], PLATFORMS)
    if row.get("target_type"):
        row["target_type"] = _canonical(row["target_type"], TARGET_TYPES)
    if row.get("criticality"):
        m = re.fullmatch(r"tier[\s_-]*(\d+)", row["criticality"], re.IGNORECASE)
        row["criticality"] = f"Tier-{m.group(1)}" if m else row["criticality"]
    for (f, col) in KNOWN_VALUES:
        if f == fname and row.get(col):
            row[col] = row[col].upper()
    for k in _INT_FIELDS.get(fname, ()):  # "15.0" is a whole number
        if isinstance(row.get(k), str) and re.fullmatch(r"-?\d+\.0*", row[k]):
            row[k] = row[k].split(".")[0]
    return row


def _cell_errors(where: str, exc: ValidationError) -> List[str]:
    out = []
    for e in exc.errors():
        col = ".".join(str(x) for x in e["loc"]) or "?"
        got = "" if isinstance(e.get("input"), dict) else f" (got {e.get('input')!r})"
        out.append(f"{where}, column '{col}': {e['msg']}{got}")
    return out


def _parse_csv(fname: str, text: str, errors: List[str]) -> list:
    model, key, needs_rows = TABLES[fname]
    text = text.lstrip("\ufeff")
    if not text.strip():
        errors.append(f"{fname}: file is empty (no header row)")
        return []
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    lacking = [n for n, f in model.model_fields.items() if f.is_required() and n not in header]
    if lacking:
        errors.append(f"{fname}: missing column(s) {', '.join(lacking)} (header has: {', '.join(header)})")
        return []
    rows: list = []
    seen: Dict[str, int] = {}
    before = len(errors)
    for n, raw_row in enumerate(reader, start=2):  # row 1 is the header
        if None in raw_row:
            errors.append(f"{fname} row {n}: more values than columns")
            continue
        if not any((v or "").strip() for v in raw_row.values()):
            continue  # blank line
        try:
            item = model.model_validate(_normalise(fname, raw_row))
        except ValidationError as exc:
            errors.extend(_cell_errors(f"{fname} row {n}", exc))
            continue
        k = getattr(item, key)
        if k in seen:
            errors.append(f"{fname} row {n}, column '{key}': duplicate ID {k!r} (first on row {seen[k]})")
            continue
        seen[k] = n
        rows.append(item)
    if needs_rows and not rows and len(errors) == before:
        errors.append(f"{fname}: has a header but no rows")
    return rows


def _parse_scenarios(text: str, errors: List[str]) -> List[Scenario]:
    try:
        items = json.loads(text.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        errors.append(f"scenarios.json line {exc.lineno}, column {exc.colno}: invalid JSON ({exc.msg})")
        return []
    if not isinstance(items, list):
        errors.append("scenarios.json: expected a JSON array of scenarios")
        return []
    out: List[Scenario] = []
    seen = set()
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            errors.append(f"scenarios.json item {i}: expected an object")
            continue
        where = f"scenarios.json item {i} ({item.get('scenario_id')})"
        item = {k: v for k, v in item.items() if v is not None}
        for k in _DATETIME_FIELDS:
            if isinstance(item.get(k), str):
                item[k] = _utc(item[k])
        if isinstance(item.get("scenario_type"), str):
            item["scenario_type"] = re.sub(r"[\s-]+", "_", item["scenario_type"].strip()).upper()
        if isinstance(item.get("required_target_type"), str):
            item["required_target_type"] = _canonical(item["required_target_type"].strip(), TARGET_TYPES)
        try:
            scn = Scenario.model_validate(item)
        except ValidationError as exc:
            errors.extend(_cell_errors(where, exc))
            continue
        if scn.scenario_id in seen:
            errors.append(f"{where}, field 'scenario_id': duplicate ID {scn.scenario_id!r}")
            continue
        seen.add(scn.scenario_id)
        out.append(scn)
    if not out and not any(e.startswith("scenarios.json") for e in errors):
        errors.append("scenarios.json: no scenarios")
    return out


def _parse_overlay(name: str, text: Optional[str], workloads: List[Workload], errors: List[str]):
    """The dataset's own overlay file if it ships one, else the built-in synthetic one for the organisers' inventory."""
    model = OVERLAYS[name][1]
    if text is None:
        builtin = BUILTIN_DIR / name
        if inventory_hash(workloads) != ORGANISER_INVENTORY_SHA256 or not builtin.is_file():
            return None
        text = builtin.read_text(encoding="utf-8")
    try:
        return model.model_validate(json.loads(text.lstrip("\ufeff")))
    except json.JSONDecodeError as exc:
        errors.append(f"{name} line {exc.lineno}, column {exc.colno}: invalid JSON ({exc.msg})")
    except ValidationError as exc:
        errors.extend(_cell_errors(name, exc))
    return None


def parse_tables(raw: Dict[str, str]) -> Tuple[Dict[str, list], List[str]]:
    """Validate the seven files; return (models per file, warnings).

    Structural faults (missing or empty file, missing column, bad date or number, negative value,
    duplicate ID, bad JSON) raise one DatasetError listing every bad cell as file, row, column.
    Records that point at something missing get a defined treatment and a warning (``_cross_check``),
    so one stray row never takes down every scenario.
    """
    missing = [f for f in DATA_FILES if f not in raw]
    if missing:
        raise DatasetError(f"missing file(s): {', '.join(missing)}")
    errors: List[str] = []
    tables = {f: _parse_csv(f, raw[f], errors) for f in TABLES}
    tables["scenarios.json"] = _parse_scenarios(raw["scenarios.json"], errors)
    for name in OVERLAYS:
        tables[name] = _parse_overlay(name, raw.get(name), tables["workloads.csv"], errors)
    if errors:
        more = f"\n... and {len(errors) - MAX_REPORTED_ERRORS} more" if len(errors) > MAX_REPORTED_ERRORS else ""
        raise DatasetError(f"{len(errors)} problem(s) in the dataset:\n" + "\n".join(errors[:MAX_REPORTED_ERRORS]) + more)
    return tables, _cross_check(tables)


def _cross_check(t: Dict[str, list]) -> List[str]:
    """Fix references to things that don't exist (in place) and say what was done."""
    warn: List[str] = []
    wl = {w.workload_id for w in t["workloads.csv"]}
    targets = t["recovery_targets.csv"]
    tids = {x.target_id for x in targets}
    jobs = {j.job_id for j in t["backup_history.csv"]}

    for (fname, col), known in KNOWN_VALUES.items():
        for item in t[fname]:
            if getattr(item, col) not in known:
                warn.append(f"{fname} {getattr(item, TABLES[fname][1])}, column '{col}': unknown value "
                            f"{getattr(item, col)!r}, treated fail-closed (recognised: {', '.join(known)})")

    pols, by_wl = [], {}
    for p in t["backup_policies.csv"]:
        if p.workload_id not in wl:
            warn.append(f"backup_policies.csv {p.policy_id}: unknown workload {p.workload_id}; ignored")
        elif p.workload_id in by_wl:
            warn.append(f"backup_policies.csv {p.policy_id}: second policy for {p.workload_id}; "
                        f"the engine uses one per workload and keeps {by_wl[p.workload_id]}")
        else:
            by_wl[p.workload_id] = p.policy_id
            pols.append(p)
    t["backup_policies.csv"] = pols
    for w in sorted(wl - set(by_wl)):
        warn.append(f"workloads.csv {w}: no backup policy; retention (T3) and backup-frequency advice are skipped")

    for j in t["backup_history.csv"]:
        if j.target_id not in tids:
            warn.append(f"backup_history.csv {j.job_id}: unknown target {j.target_id}; that copy location is ignored")
    pts = []
    for p in t["recovery_points.csv"]:
        if p.workload_id not in wl:
            warn.append(f"recovery_points.csv {p.recovery_point_id}: unknown workload {p.workload_id}; ignored")
            continue
        if p.job_id not in jobs:
            warn.append(f"recovery_points.csv {p.recovery_point_id}: job {p.job_id} not in backup_history; "
                        f"the point is FAILED by rule T1")
        pts.append(p)
    t["recovery_points.csv"] = pts

    deps = []
    for d in t["dependencies.csv"]:
        if d.workload_id == d.depends_on_workload_id:
            warn.append(f"dependencies.csv {d.dependency_id}: {d.workload_id} depends on itself; ignored")
        elif d.workload_id not in wl or d.depends_on_workload_id not in wl:
            bad = d.workload_id if d.workload_id not in wl else d.depends_on_workload_id
            warn.append(f"dependencies.csv {d.dependency_id}: unknown workload {bad}; ignored")
        else:
            deps.append(d)
    t["dependencies.csv"] = deps

    ov = t.get(OVERLAY_FILE)
    if ov is not None:
        for w in sorted(set(ov.workloads) - wl):
            warn.append(f"{OVERLAY_FILE}: workload {w} is not in workloads.csv; ignored")
        for x in sorted((set(ov.target_compute) | set(ov.identity.repository_auth)) - tids):
            warn.append(f"{OVERLAY_FILE}: target {x} is not in recovery_targets.csv; ignored")
        for w in sorted(set(ov.identity.services) - wl):
            warn.append(f"{OVERLAY_FILE}: identity service {w} is not in workloads.csv; ignored")
    topo = t.get(TOPOLOGY_FILE)
    if topo is not None:
        for l in topo.links:
            for end in (l.a, l.b):
                if end not in topo.nodes:
                    warn.append(f"{TOPOLOGY_FILE}: link {l.link_id} ends at unknown node {end}; the link is unusable")
        for x, node in sorted(topo.attachments.items()):
            if node not in topo.nodes:
                warn.append(f"{TOPOLOGY_FILE}: {x} attaches to unknown node {node}; transfers to it have no route")
        if topo.dns_node and topo.dns_node not in topo.nodes:
            warn.append(f"{TOPOLOGY_FILE}: dns_node {topo.dns_node} is not a node; DNS is never down")
        for x in sorted(tids - set(topo.attachments)):
            warn.append(f"{TOPOLOGY_FILE}: target {x} has no attachment; transfers to or from it use a direct link")
    rmap = t.get(REPLICATION_FILE)
    if rmap is not None:
        pids = {p.recovery_point_id for p in t["recovery_points.csv"]}
        unknown_points = sorted({r.recovery_point_id for r in rmap.replicas} - pids)
        unknown_repos = sorted({x for r in rmap.replicas for x in (r.source_repository, r.destination_repository)} - tids)
        if unknown_points:
            warn.append(f"{REPLICATION_FILE}: {len(unknown_points)} replica(s) of unknown points (e.g. {unknown_points[0]}); ignored")
        if unknown_repos:
            warn.append(f"{REPLICATION_FILE}: unknown repositories {', '.join(unknown_repos)}; those replicas can't be used")
    tp = t.get(THIRD_PARTY_FILE)
    if tp is not None:
        provs = {x.provider_id for x in tp.services}
        for d in tp.dependencies:
            if d.workload_id not in wl or d.provider_id not in provs:
                warn.append(f"{THIRD_PARTY_FILE}: dependency {d.workload_id} -> {d.provider_id} names an unknown workload or provider; ignored")
    biz = t.get(BUSINESS_FILE)
    if biz is not None:
        for w in sorted(set(biz.workloads) - wl):
            warn.append(f"{BUSINESS_FILE}: workload {w} is not in workloads.csv; ignored")
        for svc in biz.services:
            for cap in svc.capabilities:
                for w in cap.workloads:
                    if w not in wl:
                        warn.append(f"{BUSINESS_FILE}: {svc.service_id}/{cap.capability} names unknown workload {w}")
    chains = t.get(CHAINS_FILE)
    if chains is not None:
        for ch in chains.chains:
            ids = {m.recovery_point_id for m in ch.members}
            if ch.workload_id not in wl:
                warn.append(f"{CHAINS_FILE}: chain {ch.chain_id} names unknown workload {ch.workload_id}")
            for m in ch.members:
                if m.parent and m.parent not in ids:
                    warn.append(f"{CHAINS_FILE}: {m.recovery_point_id} in {ch.chain_id} has parent {m.parent} outside the chain; it will be BROKEN")

    regions = {x.region for x in targets}
    types = {x.target_type for x in targets}
    for s in t["scenarios.json"]:
        sid = s.scenario_id
        unknown = [w for w in s.affected_workloads if w not in wl]
        if unknown:
            warn.append(f"scenarios.json {sid}: unknown affected workload(s) {', '.join(unknown)}; simulating it returns 400")
        for x in s.unavailable_targets:
            if x not in tids:
                warn.append(f"scenarios.json {sid}: unavailable target {x} does not exist; ignored")
        for r in s.unavailable_regions:
            if r not in regions:
                warn.append(f"scenarios.json {sid}: no target is in unavailable region {r}; no effect")
        if s.required_target_type and s.required_target_type not in types:
            warn.append(f"scenarios.json {sid}: no target has required type {s.required_target_type}; "
                        f"its workloads will be Blocked (NO_ELIGIBLE_TARGET)")
        if s.scenario_type not in SCENARIO_TYPES:
            warn.append(f"scenarios.json {sid}: scenario_type {s.scenario_type} is not recognised; generic rules apply "
                        f"(clean room only if required_target_type asks for one; no fault-at-incident rule A15)")
    for w in t["workloads.csv"]:
        if w.platform not in PLATFORMS:
            warn.append(f"workloads.csv {w.workload_id}: platform {w.platform!r} not in A17; default restore/validate profile")
    for x in targets:
        if x.target_type not in TARGET_TYPES:
            warn.append(f"recovery_targets.csv {x.target_id}: target_type {x.target_type!r} not in A2; default retrieve time")
    return warn


@dataclass
class Dataset:
    workloads: Dict[str, Workload]
    policies: Dict[str, BackupPolicy]  # keyed by workload_id
    targets: Dict[str, RecoveryTarget]
    jobs: Dict[str, BackupJob]
    recovery_points: List[RecoveryPoint]
    dependencies: List[DependencyEdge]
    scenarios: Dict[str, Scenario]
    warnings: List[str] = field(default_factory=list)  # data-quality notes from parse_tables
    overlay: Optional[InfrastructureOverlay] = None  # synthetic infrastructure, if any applies
    topology: Optional[NetworkTopology] = None
    replication: Optional[ReplicationMap] = None
    chains: Optional[BackupChains] = None
    third_party: Optional[ThirdPartyServices] = None
    business: Optional[BusinessImpact] = None
    _points_by_workload: Dict[str, List[RecoveryPoint]] = field(default_factory=dict, repr=False, init=False)
    _fingerprint: Optional[str] = field(default=None, repr=False, init=False)

    def __post_init__(self) -> None:
        index: Dict[str, List[RecoveryPoint]] = {}
        for rp in self.recovery_points:
            index.setdefault(rp.workload_id, []).append(rp)
        for points in index.values():
            points.sort(key=lambda p: (p.created_time, p.recovery_point_id), reverse=True)
        self._points_by_workload = index

    def with_scenarios(self, *scenarios: Scenario) -> "Dataset":
        """A copy with extra or replaced scenarios (custom scenarios, what-ifs, tests)."""
        merged = dict(self.scenarios)
        merged.update({s.scenario_id: s for s in scenarios})
        return replace(self, scenarios=merged)

    def points_for(self, workload_id: str) -> List[RecoveryPoint]:
        """Recovery points of one workload, newest first."""
        return list(self._points_by_workload.get(workload_id, []))

    def fingerprint(self) -> str:
        """Stable hash of the whole inventory, so a result can name the data it came from."""
        if self._fingerprint is not None:
            return self._fingerprint
        digest = hashlib.sha256()
        groups: Iterable[Iterable] = (
            self.workloads.values(),
            self.policies.values(),
            self.targets.values(),
            self.jobs.values(),
            self.recovery_points,
            self.dependencies,
            self.scenarios.values(),
        )
        for group in groups:
            for item in group:
                digest.update(item.model_dump_json().encode())
        self._fingerprint = digest.hexdigest()
        return self._fingerprint


def build_dataset(raw: Dict[str, str]) -> Dataset:
    """Build a Dataset from file name -> file text (useful for tests and uploads)."""
    t, warnings = parse_tables(raw)
    return Dataset(
        workloads={w.workload_id: w for w in t["workloads.csv"]},
        policies={p.workload_id: p for p in t["backup_policies.csv"]},
        targets={x.target_id: x for x in t["recovery_targets.csv"]},
        jobs={j.job_id: j for j in t["backup_history.csv"]},
        recovery_points=t["recovery_points.csv"],
        dependencies=t["dependencies.csv"],
        scenarios={s.scenario_id: s for s in t["scenarios.json"]},
        warnings=warnings,
        **{attr: t[name] for name, (attr, _m) in OVERLAYS.items()},
    )


def dataset_from_bundle(bundle) -> Dataset:
    """Use data already loaded by src.adapters.load_all_datasets (a DatasetBundle) in the engine."""
    return Dataset(
        workloads={w.workload_id: w for w in bundle.workloads},
        policies={p.workload_id: p for p in bundle.backup_policies},
        targets={t.target_id: t for t in bundle.recovery_targets},
        jobs={j.job_id: j for j in bundle.backup_history},
        recovery_points=list(bundle.recovery_points),
        dependencies=list(bundle.dependencies),
        scenarios={s.scenario_id: s for s in bundle.scenarios},
        warnings=list(getattr(bundle, "warnings", ())),
        **{attr: getattr(bundle, attr, None) for attr, _m in OVERLAYS.values()},
    )


def _read_zip(path: Path) -> Dict[str, str]:
    raw: Dict[str, str] = {}
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            base = name.rsplit("/", 1)[-1]
            if base in DATA_FILES or base in OVERLAYS:
                raw[base] = zf.read(name).decode("utf-8-sig")
    return raw


def _read_dir(path: Path) -> Dict[str, str]:
    raw: Dict[str, str] = {}
    for base in DATA_FILES + tuple(OVERLAYS):
        hits = sorted(path.rglob(base))
        if hits:
            raw[base] = hits[0].read_text(encoding="utf-8-sig")
    return raw


def default_data_path() -> Path:
    """Where the data lives, first match wins.

    RECOVERREADY_DATA_ZIP, DATA_ZIP or RECOVERREADY_DATA_DIR (a zip or folder; the last is the one
    src.adapters uses), then APP_DATA_DIR (the folder the Dockerfile and .env.example set) when it
    exists, then the organisers' zip found above this file.
    """
    for var in ("RECOVERREADY_DATA_ZIP", "DATA_ZIP", "RECOVERREADY_DATA_DIR"):
        if os.getenv(var):
            return Path(os.environ[var])
    app_dir = os.getenv("APP_DATA_DIR")
    if app_dir and Path(app_dir).exists():
        return Path(app_dir)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / ZIP_RELATIVE
        if candidate.exists():
            return candidate
    raise FileNotFoundError("data.zip not found: set RECOVERREADY_DATA_ZIP to its path")


def load_dataset(source: Union[str, Path, None] = None) -> Dataset:
    path = Path(source) if source is not None else default_data_path()
    return build_dataset(read_raw(path))


def read_raw(path: Path) -> Dict[str, str]:
    """File name -> text from a data.zip or a folder; DatasetError if that can't be read."""
    if not path.exists():
        raise DatasetError(f"data source does not exist: {path}")
    try:
        raw = _read_zip(path) if path.is_file() else _read_dir(path)
    except zipfile.BadZipFile as exc:
        raise DatasetError(f"{path}: not a readable zip ({exc})") from exc
    except UnicodeDecodeError as exc:
        raise DatasetError(f"{path}: a file is not UTF-8 text ({exc.reason} at byte {exc.start})") from exc
    missing = [f for f in DATA_FILES if f not in raw]
    if missing:
        raise DatasetError(f"{path}: missing file(s) {', '.join(missing)}")
    return raw
