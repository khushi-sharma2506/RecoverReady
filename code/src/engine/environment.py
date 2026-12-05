"""Simulation environment: one fault-domain graph, entity states and an ordered event log.

Containment comes from the overlays (region > data centre > rack > host / storage / repository >
workload, cluster > workload, network devices at their location) plus each target's and workload's
region from the organisers' files. A failure fails its descendants and nothing beside them, so a rack
loss never takes down the rest of its region. Every state change is an event; events sort by
(time, sequence) so identical inputs give the identical log.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

import networkx as nx

from src.models import InfrastructureOverlay, NetworkTopology, RecoveryTarget, Workload


@dataclass(frozen=True)
class Event:
    t: float  # minutes from the incident
    seq: int
    kind: str  # FAILURE_BEGINS, FAILURE_PROPAGATES, DEGRADATION_BEGINS, RESOURCE_RETURNS, BACKUP_UNAVAILABLE, ...
    subject: str
    detail: str

    def as_dict(self) -> Dict[str, object]:
        return {"t_minutes": round(self.t, 1), "kind": self.kind, "subject": self.subject, "detail": self.detail}


@dataclass
class Environment:
    """Entity states plus the events that produced them."""
    state: Dict[str, str] = field(default_factory=dict)  # entity -> AVAILABLE / FAILED / DEGRADED / ...
    events: List[Event] = field(default_factory=list)

    def emit(self, t: float, kind: str, subject: str, detail: str, state: Optional[str] = None) -> None:
        self.events.append(Event(t, len(self.events), kind, subject, detail))
        if state is not None:
            self.state[subject] = state

    def log(self) -> List[Dict[str, object]]:
        return [e.as_dict() for e in sorted(self.events, key=lambda e: (e.t, e.seq))]


def fault_graph(overlay: Optional[InfrastructureOverlay], topology: Optional[NetworkTopology],
                workloads: Dict[str, Workload], targets: Dict[str, RecoveryTarget]) -> nx.DiGraph:
    """Directed containment graph parent -> child over every known resource."""
    g = nx.DiGraph()
    placed: Set[str] = set()
    if overlay is not None:
        for child, parent in overlay.locations.items():
            g.add_edge(parent, child, relation="located_in")
        for rack, members in overlay.racks.items():
            for m in members:
                g.add_edge(rack, m, relation="in_rack")
                placed.add(m)
        for wid, w in overlay.workloads.items():
            if wid not in workloads:
                continue
            cluster = w.cluster or (overlay.hosts.get(w.host) if w.host else None)
            for parent, rel in ((w.host, "hosted_on"), (cluster, "runs_in_cluster")):
                if parent:
                    g.add_edge(parent, wid, relation=rel)
                    placed.add(wid)
            for sto in w.shared_storage:
                g.add_edge(sto, wid, relation="uses_storage")
                placed.add(wid)
    if topology is not None:
        for nid, node in topology.nodes.items():
            if node.location:
                g.add_edge(node.location, nid, relation="network_device_at")
            elif node.region:
                g.add_edge(node.region, nid, relation="network_device_in")
    # Anything not placed by an overlay still belongs to its region.
    for tid, t in targets.items():
        if tid not in placed:
            g.add_edge(t.region, tid, relation="region")
    for wid, w in workloads.items():
        if wid not in placed:
            g.add_edge(w.region, wid, relation="region")
    return g


def propagate(g: nx.DiGraph, failed: Iterable[str]) -> Dict[str, str]:
    """Every failed resource -> the root failure that took it down (itself for a root)."""
    cause: Dict[str, str] = {}
    for root in sorted(set(failed)):
        cause.setdefault(root, root)
        if root in g:
            for d in sorted(nx.descendants(g, root)):
                cause.setdefault(d, root)
    return cause


def common_mode_risks(g: nx.DiGraph, pairs: Iterable[tuple], regions: Set[str]) -> List[Dict[str, str]]:
    """For (workload, repository) pairs that look independent, the most specific failure domain they
    share below region level: one failure there loses the workload and its backup together."""
    out = []
    for wid, tid in sorted(set(pairs)):
        if wid not in g or tid not in g:
            continue
        shared = nx.ancestors(g, wid) & nx.ancestors(g, tid)
        shared -= regions  # sharing a region is expected; a regional outage is its own scenario
        if shared:
            deepest = max(sorted(shared), key=lambda n: len(nx.ancestors(g, n)))
            out.append({"workload_id": wid, "repository": tid, "shared_domain": deepest,
                        "risk": f"{deepest} holds both {wid} and its backup repository {tid}: one failure loses both"})
    return out
