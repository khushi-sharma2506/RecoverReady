"""Business impact and partial recovery: what the business gets back, when, and at what cost.

A business service is a set of capabilities, each tagged with the service level it belongs to
(MINIMUM_VIABLE, DEGRADED, FULLY_OPERATIONAL) and the workloads it needs. A level is reached when every
capability at or below it is usable: its workloads are operational (validated, prerequisites ready, no
external blocker), or unaffected by the incident, or covered by a manual workaround. A workload that is
merely running is not enough.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from src.models import BusinessImpact

LEVELS = ("MINIMUM_VIABLE", "DEGRADED", "FULLY_OPERATIONAL")


def workload_business(biz: Optional[BusinessImpact], wid: str, operational: Optional[float], blocked: bool) -> Dict[str, object]:
    """Downtime cost and tolerable-downtime check for one recovered workload."""
    if biz is None or wid not in biz.workloads:
        return {}
    b = biz.workloads[wid]
    out: Dict[str, object] = {"business_priority": b.business_priority, "revenue_impact_per_hour": b.revenue_impact_per_hour,
                              "customer_impact": b.customer_impact, "regulatory_importance": b.regulatory_importance,
                              "manual_workaround": b.manual_workaround, "max_tolerable_downtime_minutes": b.max_tolerable_downtime_minutes}
    if blocked or operational is None:
        out.update(downtime_cost=None, downtime_note="not operational in this plan: cost grows until it is",
                   mtd_breached=b.max_tolerable_downtime_minutes is not None)
    else:
        out.update(downtime_cost=round(b.revenue_impact_per_hour * operational / 60.0, 2),
                   mtd_breached=bool(b.max_tolerable_downtime_minutes and operational > b.max_tolerable_downtime_minutes))
    return out


def service_levels(biz: Optional[BusinessImpact], ready_at: Dict[str, Optional[float]], affected: set) -> List[Dict[str, object]]:
    """Per business service: when each level is reached (minutes) or None if it never is in this plan.
    ``ready_at`` holds operational times for affected workloads (None = not operational)."""
    if biz is None:
        return []
    out = []
    for svc in biz.services:
        cap_time: Dict[str, Optional[float]] = {}
        notes = []
        for cap in svc.capabilities:
            times = []
            for w in cap.workloads:
                if w not in affected:
                    times.append(0.0)  # unaffected by this incident
                elif ready_at.get(w) is not None:
                    times.append(ready_at[w])
                elif biz.workloads.get(w) and biz.workloads[w].manual_workaround:
                    times.append(0.0)
                    notes.append(f"{cap.capability}: {w} covered by its manual workaround")
                else:
                    times.append(None)
            cap_time[cap.capability] = None if any(t is None for t in times) else max(times, default=0.0)
        reached: Dict[str, Optional[float]] = {}
        for i, level in enumerate(LEVELS):
            need = [cap_time[c.capability] for c in svc.capabilities if LEVELS.index(c.level) <= i]
            reached[level] = None if any(t is None for t in need) else round(max(need, default=0.0), 1)
        if not svc.degraded_operation_allowed:
            reached["DEGRADED"] = reached["MINIMUM_VIABLE"] = reached["FULLY_OPERATIONAL"]
        final = next((lv for lv in reversed(LEVELS) if reached[lv] is not None), None)
        out.append({"service_id": svc.service_id, "name": svc.name, "levels": reached,
                    "final_state": final or "DOWN",
                    "state": {"MINIMUM_VIABLE": "MINIMUM_VIABLE", "DEGRADED": "PARTIAL",
                              "FULLY_OPERATIONAL": "FULLY_OPERATIONAL"}.get(final, "DOWN"),
                    "capabilities": {k: (round(v, 1) if v is not None else None) for k, v in cap_time.items()},
                    "notes": notes})
    return out
