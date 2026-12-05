"""Platform-specific post-restore validation behind one interface.

Each platform family has its own validator (file system, database, PostgreSQL, VM, Kubernetes) and every
workload also gets the application validator. A check only says ``executed`` when a real validator ran
(the sandbox's controlled restore does that for files and SQLite); inside a simulation every check is
``simulated`` and says so. A FAILED check makes the restore a failure; DEGRADED does not, but the
workload is not fully operational. A restored file is never taken to mean the application works.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from src.models import InfrastructureOverlay, Scenario, Workload

from .assumptions import Assumptions

VALIDATORS: Dict[str, Tuple[str, ...]] = {
    "filesystem": ("file_count", "total_bytes", "sha256_hashes", "directory_structure", "canary_files", "permissions"),
    "database": ("database_startup", "integrity_check", "row_counts", "referential_integrity",
                 "transaction_log_consistency", "application_query"),
    "postgresql": ("database_available", "integrity_check", "expected_row_counts", "foreign_keys", "health_query"),
    "vm": ("vm_boot", "os_ready", "attached_disks", "network_configuration", "service_startup"),
    "kubernetes": ("cluster_available", "namespace_restored", "pods_ready", "deployments_ready",
                   "persistent_volume_integrity", "service_connectivity"),
    "application": ("health_endpoint", "dependencies_available", "authentication", "database_connectivity",
                    "functional_smoke_test"),
}
_DATA_CHECK = {"filesystem": "sha256_hashes", "database": "integrity_check", "postgresql": "integrity_check",
               "vm": "attached_disks", "kubernetes": "persistent_volume_integrity"}
_VOLUME_CHECK = {"kubernetes": "persistent_volume_integrity", "vm": "attached_disks",
                 "database": "database_startup", "postgresql": "database_available", "filesystem": "file_count"}


def validator_for(platform: str, a: Assumptions) -> str:
    if platform == "PostgreSQL":
        return "postgresql"
    return {"database": "database", "vm": "vm", "container": "kubernetes"}.get(a.family(platform), "filesystem")


def platform_validation(w: Workload, blocked: bool, scenario: Scenario, overlay: Optional[InfrastructureOverlay],
                        a: Assumptions, failures: Dict[str, Set[str]], identity_dependent: bool,
                        certificates_failed: Optional[str], clean_room: bool,
                        soft_prerequisite_down: bool = False) -> Tuple[str, List[Dict[str, str]]]:
    """('PASSED' | 'FAILED' | 'NOT_RUN', checks). ``failures`` maps workload -> injected failing checks
    ("*" = its data check)."""
    if blocked:
        return "NOT_RUN", []
    wid = w.workload_id
    family = validator_for(w.platform, a)
    injected = set(failures.get(wid, set()))
    if wid in scenario.validation_failures:
        injected.add("*")
    if "*" in injected:
        injected.add(_DATA_CHECK[family])
    has_volumes = bool(overlay and wid in overlay.workloads and overlay.workloads[wid].persistent_volumes)
    lost_volume = wid in scenario.volume_unavailable
    if lost_volume:
        injected.add(_VOLUME_CHECK[family])

    checks: List[Dict[str, str]] = []

    def add(validator: str, check: str, result: str, detail: str) -> None:
        checks.append({"validator": validator, "check": check, "result": result, "method": "simulated", "detail": detail})

    for check in VALIDATORS[family]:
        if check in injected:
            add(family, check, "FAILED", "persistent volume unavailable" if lost_volume and check == _VOLUME_CHECK[family]
                else "check fails (failure injected)")
        elif check == "persistent_volume_integrity" and not has_volumes:
            add(family, check, "PASSED", "no persistent volume to check")
        else:
            add(family, check, "PASSED", f"{family} validator, simulated: no live validator is connected")
    if clean_room:
        add("security", "malware_rescan", "PASSED", "rescanned in the clean room (simulated)")
    data_failed = any(c["result"] == "FAILED" for c in checks)
    for check in VALIDATORS["application"]:
        if check in injected:
            add("application", check, "FAILED", "check fails (failure injected)")
        elif check == "authentication" and identity_dependent and certificates_failed:
            add("application", check, "FAILED", certificates_failed)
        elif check == "authentication" and not identity_dependent:
            continue
        elif check == "database_connectivity" and a.family(w.platform) != "database":
            continue
        elif check in ("health_endpoint", "functional_smoke_test") and data_failed:
            add("application", check, "FAILED", "the application can't start on data that failed validation")
        elif check == "dependencies_available" and soft_prerequisite_down:
            add("application", check, "DEGRADED", "a soft prerequisite is not available: runs with reduced function")
        else:
            add("application", check, "PASSED", "simulated: no live validator is connected")
    return ("FAILED" if any(c["result"] == "FAILED" for c in checks) else "PASSED"), checks
