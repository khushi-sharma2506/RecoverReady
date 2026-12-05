"""Replication: where a replicated point really went, and whether that copy existed at the incident.

``replicated=true`` in recovery_points.csv does not say where the replica is, so it is never taken as
proof of a usable remote copy. With a replication map, a replica counts only if its replication
COMPLETED before the incident and its integrity didn't fail; every other replica is kept as a rejected
copy with its reason. Without a map the old A10 rule (replica on the DR Storage target) is used and
labelled an assumption.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

from src.models import ReplicaRecord, ReplicationMap


@dataclass
class ReplicationConditions:
    lag_minutes: Dict[str, float] = field(default_factory=dict)  # workload -> extra lag
    failed: Set[str] = field(default_factory=set)  # workload or point -> replication FAILED
    corrupt: Set[str] = field(default_factory=set)  # point or destination repository -> replica corrupted
    credentials_unavailable: bool = False  # replicas can't be read: their credentials are unavailable


class Replicas:
    def __init__(self, rmap: Optional[ReplicationMap], cond: Optional[ReplicationConditions] = None,
                 workload_of: Optional[Dict[str, str]] = None):
        self.map = rmap
        self.c = cond or ReplicationConditions()
        self.by_point: Dict[str, List[ReplicaRecord]] = {}
        wl = workload_of or {}
        for r in (rmap.replicas if rmap else []):
            w = wl.get(r.recovery_point_id)
            if w in self.c.lag_minutes and r.completion_time is not None:
                r = replace_record(r, completion_time=r.completion_time + timedelta(minutes=self.c.lag_minutes[w]))
            if r.recovery_point_id in self.c.failed or w in self.c.failed:
                r = replace_record(r, status="FAILED", completion_time=None, failure_reason="replication failure injected")
            if r.recovery_point_id in self.c.corrupt or r.destination_repository in self.c.corrupt:
                r = replace_record(r, integrity_status="FAILED")
            self.by_point.setdefault(r.recovery_point_id, []).append(r)

    @property
    def explicit(self) -> bool:
        return self.map is not None

    def usable(self, r: ReplicaRecord, incident: datetime) -> Optional[str]:
        """None if the replica existed and was sound at the incident, else why not."""
        if self.c.credentials_unavailable:
            return f"replica on {r.destination_repository}: replication credentials unavailable"
        if r.status != "COMPLETED":
            return f"replica on {r.destination_repository}: replication {r.status}" + (f" ({r.failure_reason})" if r.failure_reason else "")
        if r.completion_time is None or r.completion_time > incident:
            done = f"{r.completion_time:%Y-%m-%d %H:%M}" if r.completion_time else "never"
            return f"replica on {r.destination_repository}: replication completed {done}, after the incident"
        if r.integrity_status == "FAILED":
            return f"replica on {r.destination_repository}: replica integrity FAILED"
        return None


def replace_record(r: ReplicaRecord, **update) -> ReplicaRecord:
    return r.model_copy(update=update)


def lag_minutes(r: ReplicaRecord, created: datetime) -> Optional[float]:
    return None if r.completion_time is None else max(0.0, (r.completion_time - created).total_seconds() / 60.0)
