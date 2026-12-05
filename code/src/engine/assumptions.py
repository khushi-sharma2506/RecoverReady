"""Every tunable number the engine uses, each with an ID the explanation trace can cite.

The engine never compares against a workload, recovery-point or target ID. Behaviour comes from
the supplied data plus these assumptions, and callers can override any of them per run
(``Assumptions().with_overrides(network_efficiency=0.7)``).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Dict, Tuple


def _retrieve_minutes() -> Dict[str, float]:
    return {"Disk": 2.0, "Object Storage": 15.0, "DR Storage": 10.0, "Isolated Vault": 30.0}


def _restore_profiles() -> Dict[str, Tuple[float, float]]:
    # (minutes per 100 GB, fixed platform steps in minutes)
    return {
        "database": (4.0, 15.0),
        "vm": (2.0, 10.0),
        "container": (2.0, 10.0),
        "server": (2.0, 5.0),
        "default": (3.0, 10.0),
    }


def _platform_family() -> Dict[str, str]:
    return {
        "Oracle": "database",
        "SQL Server": "database",
        "PostgreSQL": "database",
        "MySQL": "database",
        "MongoDB": "database",
        "SAP HANA": "database",
        "SAP": "database",
        "VMware": "vm",
        "Kubernetes": "container",
        "OpenShift": "container",
        "Linux": "server",
        "Windows": "server",
    }


def _validate_minutes() -> Dict[str, float]:
    return {"database": 15.0, "vm": 10.0, "container": 10.0, "server": 5.0, "default": 10.0}


def _compatibility() -> Dict[str, Tuple[str, ...]]:
    # platform -> destination target types it can be recovered onto; a platform not listed fits any type
    return {
        "SAP HANA": ("Disk", "DR Storage", "Isolated Vault"),  # clean-room recovery must be possible for every platform
        "Kubernetes": ("Disk", "DR Storage", "Isolated Vault"),
        "OpenShift": ("Disk", "DR Storage", "Isolated Vault"),
        "VMware": ("Disk", "DR Storage", "Isolated Vault"),
    }


def _tier_rank() -> Dict[str, int]:
    return {"Tier-1": 1, "Tier-2": 2, "Tier-3": 3}


def _tier_weight() -> Dict[str, float]:
    return {"Tier-1": 100.0, "Tier-2": 10.0, "Tier-3": 1.0}


def _dependency_class() -> Dict[str, str]:
    # organiser dependency_type -> operational class; the source value is kept, never rewritten
    return {"Identity": "IDENTITY", "Database": "DATABASE", "API": "HARD", "Application": "HARD", "Injected": "HARD"}


def _provision_minutes() -> Dict[str, float]:
    # rebuild a VM / recreate a cluster and its control plane before data can land
    return {"container": 45.0, "vm": 20.0, "database": 20.0, "server": 20.0, "default": 20.0}


def _startup_minutes() -> Dict[str, float]:
    return {"container": 10.0, "database": 10.0, "vm": 5.0, "server": 5.0, "default": 5.0}


# ID -> field name. The trace and the reports cite the ID.
ASSUMPTION_IDS: Dict[str, str] = {
    "A0": "recoverable_time_basis",
    "A1": "network_efficiency",
    "A2": "retrieve_minutes",
    "A3": "restore_profiles",
    "A4": "validate_minutes",
    "A5": "met_threshold",
    "A6": "capacity_headroom",
    "A7": "monte_carlo_runs",
    "A8": "monte_carlo_jitter",
    "A9": "transfer_volume_basis",
    "A10": "replica_target_type",
    "A11": "isolated_copy_target_type",
    "A12": "compatibility",
    "A13": "clean_room_scenario_types",
    "A14": "require_clean_scan_always",
    "A15": "fault_at_incident_types",
    "A16": "tier_rank",
    "A17": "platform_family",
    "A18": "tier_weight",
    "A19": "granular_families",
    "A20": "rebuild_scenario_types",
    "A21": "provision_minutes",
    "A22": "startup_minutes",
    "A23": "fair_share_min_streams",
    "A24": "dependency_class",
    "A25": "blocking_dependency_classes",
}


@dataclass(frozen=True)
class Assumptions:
    # A0: the moment a recovery point's data represents: "job_start" (conservative) or "created_time"
    recoverable_time_basis: str = "job_start"
    # A1: share of nominal link bandwidth usable for recovery traffic
    network_efficiency: float = 0.8
    # A2: fixed retrieval latency per source target type, minutes
    retrieve_minutes: Dict[str, float] = field(default_factory=_retrieve_minutes)
    default_retrieve_minutes: float = 10.0
    # A3: restore processing per platform family: (minutes per 100 GB, fixed steps)
    restore_profiles: Dict[str, Tuple[float, float]] = field(default_factory=_restore_profiles)
    # A4: validation minutes per platform family
    validate_minutes: Dict[str, float] = field(default_factory=_validate_minutes)
    # A5: a value at or below this share of its objective is "Met"; above it but within is "At risk"
    met_threshold: float = 0.8
    # A6: free space needed on a target, as a multiple of the recovery volume
    capacity_headroom: float = 1.1
    # A7 / A8: Monte Carlo modeled range (P50/P90): runs and +/- jitter applied to each RTO component
    monte_carlo_runs: int = 1000
    monte_carlo_jitter: float = 0.2
    # A9: volume moved in a recovery: "data_size" (full workload) or "backup_size" (the point's own size)
    transfer_volume_basis: str = "data_size"
    # A10 / A11: where extra copies live when a point is replicated / has an isolated copy
    replica_target_type: str = "DR Storage"
    isolated_copy_target_type: str = "Isolated Vault"
    # A12: platform -> allowed destination target types
    compatibility: Dict[str, Tuple[str, ...]] = field(default_factory=_compatibility)
    # A13: scenario types that need a clean room (an isolated destination)
    clean_room_scenario_types: Tuple[str, ...] = ("RANSOMWARE", "IDENTITY_COMPROMISE")
    # A14: security before data loss: require a CLEAN malware scan in every scenario
    require_clean_scan_always: bool = True
    # A15: scenario types where the fault happens at the incident time, so points at or after it are suspect
    fault_at_incident_types: Tuple[str, ...] = ("DATABASE_CORRUPTION",)
    # A16: recovery priority by criticality tier (lower runs first)
    tier_rank: Dict[str, int] = field(default_factory=_tier_rank)
    # A17: platform -> family used by A3, A4
    platform_family: Dict[str, str] = field(default_factory=_platform_family)
    # A18: weight of each tier when the scheduler decides how many parallel streams a target runs
    tier_weight: Dict[str, float] = field(default_factory=_tier_weight)
    # A19: platform families whose backups can restore a single file, table or record (granular)
    granular_families: Tuple[str, ...] = ("database", "server", "vm")
    # A20: scenario types that rebuild every affected workload's infrastructure when no overlay says which
    rebuild_scenario_types: Tuple[str, ...] = ("OCP_VM_LOSS", "RACK_LOSS")
    # A21 / A22: infrastructure rebuild and application start-up minutes per platform family
    provision_minutes: Dict[str, float] = field(default_factory=_provision_minutes)
    startup_minutes: Dict[str, float] = field(default_factory=_startup_minutes)
    # A23: fair_share policy: streams each waiting criticality tier is guaranteed per target
    fair_share_min_streams: int = 1
    # A24: operational class of each dependency type (HARD, SOFT, OPTIONAL, CONDITIONAL, NETWORK, IDENTITY,
    # STORAGE, DATABASE, THIRD_PARTY, INFRASTRUCTURE); an unknown type is HARD (fail-safe)
    dependency_class: Dict[str, str] = field(default_factory=_dependency_class)
    # A25: classes that block going online; the others (SOFT, OPTIONAL) leave the dependent degraded until ready.
    # CONDITIONAL blocks only when its prerequisite failed in this incident, which is the only case the run sees.
    blocking_dependency_classes: Tuple[str, ...] = ("HARD", "CONDITIONAL", "NETWORK", "IDENTITY", "STORAGE",
                                                    "DATABASE", "THIRD_PARTY", "INFRASTRUCTURE")

    def with_overrides(self, **overrides) -> "Assumptions":
        unknown = set(overrides) - set(self.__dataclass_fields__)
        if unknown:
            raise ValueError(f"Unknown assumption(s): {sorted(unknown)}")
        return replace(self, **overrides)

    def family(self, platform: str) -> str:
        return self.platform_family.get(platform, "default")

    def as_dict(self) -> Dict[str, object]:
        """Assumptions keyed by ID, for reports and the inputs hash."""
        values = asdict(self)
        out: Dict[str, object] = {aid: values[name] for aid, name in ASSUMPTION_IDS.items()}
        out["A2_default"] = self.default_retrieve_minutes
        return out


DEFAULT_ASSUMPTIONS = Assumptions()
