"""Dependency graph: cycles, topological recovery waves and the critical path.

Edges point from a prerequisite to the workload that needs it, so a topological order is a valid
recovery order: ``DependencyEdge(workload_id=A, depends_on_workload_id=B)`` becomes ``B -> A``.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import networkx as nx

from src.models import DependencyEdge


def parse_edge(spec: str, edges: Sequence[DependencyEdge]) -> Tuple[str, str]:
    """Accept a dependency ID ("DEP003") or "A->B" meaning A depends on B; return (prerequisite, dependent)."""
    spec = spec.strip()
    for e in edges:
        if e.dependency_id == spec:
            return e.depends_on_workload_id, e.workload_id
    if "->" in spec:
        dependent, prerequisite = (s.strip() for s in spec.split("->", 1))
        return prerequisite, dependent
    raise ValueError(f"Unknown dependency edge '{spec}': use a dependency_id or 'WORKLOAD->DEPENDS_ON'")


def build_dependency_graph(
    edges: Sequence[DependencyEdge],
    nodes: Optional[Iterable[str]] = None,
    removed: Iterable[Tuple[str, str]] = (),
    extra: Iterable[Tuple[str, str]] = (),
) -> nx.DiGraph:
    """Directed graph prerequisite -> dependent. With ``nodes``, keep only edges inside that set."""
    keep: Optional[Set[str]] = set(nodes) if nodes is not None else None
    drop = set(removed)
    g = nx.DiGraph()
    if keep is not None:
        g.add_nodes_from(sorted(keep))
    pairs = [(e.depends_on_workload_id, e.workload_id, e.dependency_type, e.dependency_id) for e in edges]
    pairs += [(u, v, "Injected", f"{v}->{u}") for u, v in extra]
    for u, v, kind, dep_id in pairs:
        if (u, v) in drop:
            continue
        if keep is not None and (u not in keep or v not in keep):
            continue
        g.add_edge(u, v, dependency_type=kind, dependency_id=dep_id)
    return g


def _rotate(cycle: List[str]) -> List[str]:
    i = cycle.index(min(cycle))
    return cycle[i:] + cycle[:i]


def find_cycles(g: nx.DiGraph) -> List[List[str]]:
    """Every elementary cycle (networkx.simple_cycles), each rotated to start at its smallest ID."""
    return sorted((_rotate(list(c)) for c in nx.simple_cycles(g)), key=lambda c: (len(c), c))


def nodes_in_cycles(cycles: Iterable[Sequence[str]]) -> Set[str]:
    return {n for c in cycles for n in c}


def recovery_waves(g: nx.DiGraph) -> Dict[int, List[str]]:
    """Group workloads into waves (1, 2, ...): a wave needs only earlier waves.

    Members of a cycle are collapsed into one node first, so they share a wave.
    """
    cond = nx.condensation(g)
    waves: Dict[int, List[str]] = {}
    for i, generation in enumerate(nx.topological_generations(cond), start=1):
        members = sorted(n for c in generation for n in cond.nodes[c]["members"])
        waves[i] = members
    return waves


def wave_of(waves: Dict[int, List[str]]) -> Dict[str, int]:
    return {n: w for w, members in waves.items() for n in members}


def blocked_by_cycles(g: nx.DiGraph, cycles: Iterable[Sequence[str]]) -> Set[str]:
    """Cycle members, plus everything downstream of them (they can never come online)."""
    blocked = set(nodes_in_cycles(cycles))
    for n in list(blocked):
        blocked |= nx.descendants(g, n)
    return blocked


def critical_path(g: nx.DiGraph, durations: Dict[str, float]) -> Tuple[List[str], float]:
    """Longest path by summed node durations over the acyclic part of the graph.

    Nodes without a duration (blocked or out of scope) are left out.
    """
    dag = g.subgraph(n for n in g.nodes if n in durations).copy()
    if dag.number_of_nodes() == 0:
        return [], 0.0
    cyc = nodes_in_cycles(find_cycles(dag))
    dag.remove_nodes_from(cyc)
    best: Dict[str, float] = {}
    prev: Dict[str, Optional[str]] = {}
    for n in nx.lexicographical_topological_sort(dag):
        preds = sorted(dag.predecessors(n))
        if preds:
            p = max(preds, key=lambda x: (best[x], x))
            best[n] = best[p] + durations[n]
            prev[n] = p
        else:
            best[n] = durations[n]
            prev[n] = None
    if not best:
        return [], 0.0
    end = max(best, key=lambda x: (best[x], x))
    path: List[str] = []
    cur: Optional[str] = end
    while cur is not None:
        path.append(cur)
        cur = prev[cur]
    return list(reversed(path)), best[end]


def dependents(g: nx.DiGraph, node: str) -> Set[str]:
    """Everything that (directly or indirectly) needs ``node``."""
    return set(nx.descendants(g, node)) if node in g else set()


def prerequisites(g: nx.DiGraph, node: str) -> List[str]:
    return sorted(g.predecessors(node)) if node in g else []
