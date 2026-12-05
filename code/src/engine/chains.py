"""Backup-chain integrity: a point restores only if every member it depends on is there and sound.

The organisers' files give each point a backup type but no parent, so chain completeness can't be
proven from them: a point with no chain manifest is ``UNKNOWN`` (reported, never treated as verified,
never blocked for it). With a manifest (``backup_chains.json`` or a real adapter) the walk from the
point to its FULL root checks every member's presence, integrity, retention and repository, and log
continuity for point-in-time chains; any gap makes the chain ``BROKEN`` and the point unrestorable.

Point integrity, chain integrity, repository access and restore validation stay separate results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from src.models import BackupChain, BackupChains, ChainMember, RecoveryPoint


@dataclass
class ChainConditions:
    missing: Set[str] = field(default_factory=set)  # chain members made MISSING
    corrupt: Set[str] = field(default_factory=set)  # chain members made CORRUPTED
    log_gap: Set[str] = field(default_factory=set)  # workloads whose first log after their base is lost


class Chains:
    def __init__(self, chains: Optional[BackupChains], cond: Optional[ChainConditions] = None):
        self.c = cond or ChainConditions()
        self.member: Dict[str, Tuple[BackupChain, ChainMember]] = {}
        for ch in (chains.chains if chains else []):
            for m in ch.members:
                self.member[m.recovery_point_id] = (ch, m)

    def status(self, point: RecoveryPoint, points: Dict[str, RecoveryPoint], down_repositories: Set[str],
               oldest_kept: Optional[datetime]) -> Tuple[str, List[str]]:
        """('COMPLETE' | 'BROKEN' | 'UNKNOWN', reasons)."""
        hit = self.member.get(point.recovery_point_id)
        if hit is None:
            return "UNKNOWN", ["no chain manifest for this point: chain completeness can't be proven"]
        chain, m = hit
        by_id = {x.recovery_point_id: x for x in chain.members}
        problems: List[str] = []
        seen: Set[str] = set()
        cur: Optional[ChainMember] = m
        while cur is not None and cur.recovery_point_id not in seen:
            seen.add(cur.recovery_point_id)
            problems += self._member_problems(cur, points, down_repositories, oldest_kept)
            if cur.role == "FULL":
                break
            if cur.parent is None:
                problems.append(f"{cur.recovery_point_id} ({cur.role}) has no parent and is not a FULL backup")
                break
            if cur.parent not in by_id:
                problems.append(f"parent {cur.parent} of {cur.recovery_point_id} is not in chain {chain.chain_id}")
                break
            cur = by_id[cur.parent]
        if cur is not None and cur.recovery_point_id in seen and cur.role != "FULL" and not problems:
            problems.append(f"chain {chain.chain_id} loops without a FULL root")
        if chain.requires_log_continuity:
            problems += self._log_gaps(chain, m, points, down_repositories, oldest_kept)
        return ("BROKEN" if problems else "COMPLETE"), problems or [f"chain {chain.chain_id} complete to its FULL root"]

    def _member_problems(self, m: ChainMember, points: Dict[str, RecoveryPoint], down: Set[str],
                         oldest_kept: Optional[datetime]) -> List[str]:
        pid = m.recovery_point_id
        if pid in self.c.missing or m.status in ("MISSING", "PRUNED"):
            return [f"{pid} ({m.role}) is {'MISSING' if pid in self.c.missing else m.status}"]
        if pid in self.c.corrupt or m.status == "CORRUPTED" or (pid in points and points[pid].integrity_status in ("FAILED", "CORRUPTED")):
            return [f"{pid} ({m.role}) is CORRUPTED"]
        when = points[pid].created_time if pid in points else m.checkpoint_time
        if m.status == "EXPIRED" or (oldest_kept and when and when < oldest_kept):
            return [f"{pid} ({m.role}) is past retention"]
        if m.repository and m.repository in down:
            return [f"{pid} ({m.role}) is on {m.repository}, which is unreachable"]
        return []

    def _log_gaps(self, chain: BackupChain, m: ChainMember, points, down, oldest_kept) -> List[str]:
        logs = sorted((x for x in chain.members if x.role == "LOG"), key=lambda x: x.checkpoint_time or datetime.min)
        if chain.workload_id in self.c.log_gap and logs:
            return [f"transaction log {logs[0].recovery_point_id} is missing: point-in-time recovery has a gap"]
        out = []
        for x in logs:
            out += [f"transaction log: {p}" for p in self._member_problems(x, points, down, oldest_kept)]
        return out
