"""Network topology: route resolution, failures versus degradation, and per-route throughput.

Route selection (documented strategy, ``NetworkTopology.route_policy``):
    candidates are simple paths through the node/link graph, ordered by the policy -- "preference"
    (sum of link preference, the default), "lowest_latency" (sum of latency) or "widest" (largest
    bottleneck capacity). The first candidate that passes every check is used; the first candidate
    ignoring failures is the primary route, and switching away from it costs the failover delay of the
    alternate links.

Outage (a path can't carry data) and degradation (it carries less, or slower) are different:
    outage       link_down, node_down (router / gateway / VPN / firewall / switch), routing_misconfig,
                 mtu_mismatch (black hole), connection_timeout, tls_failure, firewall_deny,
                 region_partition, DNS outage for cross-site transfers
    degradation  bandwidth_reduction, saturation (background utilisation), cross_region_congestion,
                 latency_spike, jitter, packet_loss, intermittent (availability), link_outage windows

Per-link capacity = bandwidth x (1 - protocol overhead) x (1 - utilisation) x availability.
Per-transfer cap under loss (Mathis): streams x MSS x 8 / RTT x 1.22 / sqrt(loss), MSS = MTU - 40 bytes,
RTT = 2 x (latency + jitter). Links in one ``shared_group`` are one physical path and share capacity.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import networkx as nx

from src.models import NetworkLink, NetworkTopology


@dataclass
class NetworkConditions:
    down_nodes: Set[str] = field(default_factory=set)
    down_links: Set[str] = field(default_factory=set)  # link_down, routing_misconfig
    blackholed: Dict[str, str] = field(default_factory=dict)  # link -> why (mtu_mismatch, timeout)
    tls_failed: Set[str] = field(default_factory=set)
    firewall_deny: Set[str] = field(default_factory=set)
    partitions: Set[Tuple[str, str]] = field(default_factory=set)
    dns_down: bool = False
    bandwidth_pct: Dict[str, float] = field(default_factory=dict)  # link -> % of bandwidth removed
    utilization_pct: Dict[str, float] = field(default_factory=dict)  # link -> extra background %
    latency_ms: Dict[str, float] = field(default_factory=dict)
    jitter_ms: Dict[str, float] = field(default_factory=dict)
    loss_pct: Dict[str, float] = field(default_factory=dict)
    availability: Dict[str, float] = field(default_factory=dict)
    cross_region_congestion_pct: float = 0.0
    outages: List[Tuple[str, float, float]] = field(default_factory=list)  # (link, from, to) minutes

    @property
    def active(self) -> bool:
        return any(bool(getattr(self, f)) for f in self.__dataclass_fields__)


@dataclass
class Route:
    kind: str  # "network" | "local" (same attachment point) | "direct" (no topology for these targets)
    nodes: List[str] = field(default_factory=list)
    links: List[str] = field(default_factory=list)
    link_caps: Dict[str, float] = field(default_factory=dict)  # scheduler link key -> Mbps
    flow_cap_mbps: float = float("inf")
    latency_ms: float = 0.0
    loss: float = 0.0
    failover_minutes: float = 0.0
    primary: bool = True
    notes: List[str] = field(default_factory=list)

    @property
    def bottleneck_mbps(self) -> float:
        return min([*self.link_caps.values(), self.flow_cap_mbps], default=float("inf"))


class Network:
    def __init__(self, topology: Optional[NetworkTopology], cond: Optional[NetworkConditions] = None,
                 failed_domains: Set[str] = frozenset()):
        self.t = topology
        self.c = cond or NetworkConditions()
        self.failed = set(failed_domains)  # network devices inside a failed rack / data centre
        self.links: Dict[str, NetworkLink] = {l.link_id: l for l in topology.links} if topology else {}
        self._cache: Dict[Tuple[str, str], Tuple[Optional[Route], List[str]]] = {}

    # ---------------------------------------------------------------- per-link state
    def _region(self, node: str) -> Optional[str]:
        return self.t.nodes[node].region if node in self.t.nodes else None

    def link_down_reason(self, l: NetworkLink) -> Optional[str]:
        c = self.c
        if l.link_id in c.down_links:
            return f"link {l.link_id} is down or mis-routed"
        if l.link_id in c.blackholed:
            return f"link {l.link_id}: {c.blackholed[l.link_id]}"
        for end in (l.a, l.b):
            if end in c.down_nodes or end in self.failed:
                return f"{end} on link {l.link_id} is down"
        ra, rb = self._region(l.a), self._region(l.b)
        if ra and rb and ra != rb and ((ra, rb) in c.partitions or (rb, ra) in c.partitions):
            return f"link {l.link_id} crosses the {ra}/{rb} partition"
        return None

    def link_capacity(self, l: NetworkLink) -> float:
        c = self.c
        bw = l.bandwidth_mbps * (1 - c.bandwidth_pct.get(l.link_id, 0.0) / 100.0)
        util = min(100.0, l.utilization_pct + c.utilization_pct.get(l.link_id, 0.0)
                   + (c.cross_region_congestion_pct if self._crosses_region(l) else 0.0))
        avail = c.availability.get(l.link_id, l.availability)
        return max(0.0, bw * (1 - l.protocol_overhead_pct / 100.0) * (1 - util / 100.0) * avail)

    def _crosses_region(self, l: NetworkLink) -> bool:
        ra, rb = self._region(l.a), self._region(l.b)
        return bool(ra and rb and ra != rb)

    # ---------------------------------------------------------------- routing
    def _graph(self) -> nx.DiGraph:
        g = nx.DiGraph()
        for l in self.t.links:
            key = f"link:{l.link_id}"
            g.add_edge(l.a, key, link=l.link_id)
            g.add_edge(key, l.b, link=l.link_id)
            if l.bidirectional:
                g.add_edge(l.b, key, link=l.link_id)
                g.add_edge(key, l.a, link=l.link_id)
        return g

    def _candidates(self, a: str, b: str) -> List[List[str]]:
        g = self._graph()
        if a not in g or b not in g:
            return []
        policy = self.t.route_policy
        weight = (lambda u, v, d: self.links[d["link"]].latency_ms + 0.001) if policy == "lowest_latency" \
            else (lambda u, v, d: self.links[d["link"]].preference / 2.0)
        paths = []
        for p in nx.shortest_simple_paths(g, a, b, weight=weight):
            paths.append([n[5:] for n in p if n.startswith("link:")])
            if len(paths) >= 4 * self.t.max_routes:
                break
        if policy == "widest":
            paths.sort(key=lambda ls: -min(self.links[x].bandwidth_mbps for x in ls))
        return paths[: max(self.t.max_routes, 1) * 4]

    def route(self, src_target: str, dst_target: str, src_region: str, dst_region: str) -> Tuple[Optional[Route], List[str]]:
        """Best eligible route between two repositories/targets, or None with every rejection reason."""
        key = (src_target, dst_target)
        if key not in self._cache:
            self._cache[key] = self._route(src_target, dst_target, src_region, dst_region)
        return self._cache[key]

    def _route(self, src: str, dst: str, src_region: str, dst_region: str) -> Tuple[Optional[Route], List[str]]:
        t = self.t
        if t is None or src not in t.attachments or dst not in t.attachments:
            return Route("direct", notes=["no network topology for these targets: direct link assumed"]), []
        a, b = t.attachments[src], t.attachments[dst]
        for end in (a, b):
            if end in self.c.down_nodes or end in self.failed:
                return None, [f"attachment point {end} is down"]
            if end in self.c.tls_failed:
                return None, [f"TLS handshake fails at {end}"]
        if a == b:
            return Route("local", nodes=[a], notes=[f"same network attachment {a}"]), []
        if t.dns_node and src_region != dst_region and (self.c.dns_down or t.dns_node in self.c.down_nodes
                                                         or t.dns_node in self.failed):
            return None, [f"DNS ({t.dns_node}) is down: cross-site endpoints can't be resolved"]
        rejected: List[str] = []
        candidates = self._candidates(a, b)
        if not candidates:
            return None, [f"no network path between {a} and {b}"]
        primary = candidates[0]
        for links in candidates:
            why = self._path_problem(links, src_region, dst_region)
            if why:
                rejected.append(f"route {' > '.join(links)}: {why}")
                continue
            return self._build(links, primary), rejected
        return None, rejected

    def _path_problem(self, links: List[str], src_region: str, dst_region: str) -> Optional[str]:
        for lid in links:
            l = self.links[lid]
            why = self.link_down_reason(l)
            if why:
                return why
            for end in (l.a, l.b):
                node = self.t.nodes.get(end)
                if node is None:
                    continue
                if node.kind == "firewall" and (end in self.c.firewall_deny or [src_region, dst_region] in node.deny):
                    return f"firewall {end} denies {src_region} -> {dst_region}"
                if end in self.c.tls_failed:
                    return f"TLS handshake fails at {end}"
            if self.link_capacity(l) <= 0:
                return f"link {lid} has no usable capacity"
        return None

    def _build(self, links: List[str], primary: List[str]) -> Route:
        c = self.c
        caps: Dict[str, float] = {}
        latency = jitter = 0.0
        keep = 1.0
        mtu = min(self.links[x].mtu for x in links)
        notes = []
        for lid in links:
            l = self.links[lid]
            key = f"net:{l.shared_group}" if l.shared_group else f"net:{lid}"
            cap = self.link_capacity(l)
            caps[key] = min(caps.get(key, cap), cap)
            latency += l.latency_ms + c.latency_ms.get(lid, 0.0)
            jitter += l.jitter_ms + c.jitter_ms.get(lid, 0.0)
            keep *= 1 - (l.packet_loss_pct + c.loss_pct.get(lid, 0.0)) / 100.0
        loss = 1 - keep
        rtt_s = 2 * (latency + jitter) / 1000.0
        flow = float("inf")
        if loss > 0 and rtt_s > 0:
            flow = self.t.parallel_streams * (mtu - 40) * 8 / 1e6 / rtt_s * 1.22 / math.sqrt(loss)
            notes.append(f"loss {loss:.2%} at RTT {rtt_s * 1000:.0f} ms caps a transfer at {flow:,.0f} Mbps "
                         f"({self.t.parallel_streams} TCP streams, MSS {mtu - 40} B)")
        is_primary = links == primary
        failover = 0.0 if is_primary else max((self.links[x].failover_minutes for x in links if x not in primary), default=0.0)
        if not is_primary:
            notes.append(f"primary route {' > '.join(primary)} unavailable: failed over in {failover:g} min")
        return Route("network", links=list(links), link_caps=caps, flow_cap_mbps=flow, latency_ms=latency,
                     loss=loss, failover_minutes=failover, primary=is_primary, notes=notes)

    def outage_windows(self) -> List[Tuple[str, float, float]]:
        """Timed link outages as scheduler link keys: transfers on them stall, then resume."""
        out = []
        for lid, t0, t1 in self.c.outages:
            l = self.links.get(lid)
            if l is not None:
                out.append((f"net:{l.shared_group}" if l.shared_group else f"net:{lid}", t0, t1))
        return out
