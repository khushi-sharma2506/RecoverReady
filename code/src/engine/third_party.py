"""Third-party and SaaS dependencies: their outages degrade or block a recovered service; we never
restore them. A provider's own restoration estimate is when an external blocker lifts.

Per dependency the effect is: AVAILABLE; DEGRADED (rate limited, slow, inconsistent data, or running on a
fallback provider / cached data / queued operations / degraded mode); or BLOCKED_EXTERNAL (mandatory,
provider down, no fallback) until the provider is back.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from src.models import ThirdPartyServices

_DOWN = {"provider_outage": "provider outage", "api_timeout": "API calls time out",
         "provider_auth_failure": "authentication to the provider fails", "provider_dns_failure": "provider DNS fails",
         "provider_tls_error": "TLS error talking to the provider"}
_DEGRADED = {"rate_limit": "API rate-limited", "provider_degraded": "provider service degraded",
             "data_inconsistency": "provider returns inconsistent data"}


@dataclass
class ExternalConditions:
    down: Dict[str, str] = field(default_factory=dict)  # provider -> why
    degraded: Dict[str, str] = field(default_factory=dict)
    maintenance: Dict[str, float] = field(default_factory=dict)  # provider -> minutes until it ends
    regions_down: Set[str] = field(default_factory=set)
    dns_down: bool = False

    def take(self, key: str, value: str) -> bool:
        """Parse one condition flag; False if it isn't a third-party flag."""
        if key in _DOWN:
            self.down[value] = _DOWN[key]
        elif key in _DEGRADED:
            self.degraded[value] = _DEGRADED[key]
        elif key == "regional_provider_outage":
            self.regions_down.add(value)
        elif key == "vendor_maintenance":
            pid, _, minutes = value.partition("=")
            try:
                self.maintenance[pid.strip()] = float(minutes)
            except ValueError:
                raise ValueError("vendor_maintenance needs '<provider>=<minutes>'") from None
        else:
            return False
        return True


def provider_status(svc, c: ExternalConditions):
    """(AVAILABLE | DEGRADED | UNAVAILABLE, why, minutes until back or None)."""
    if svc.provider_id in c.down:
        return "UNAVAILABLE", c.down[svc.provider_id], svc.estimated_recovery_minutes
    if svc.region and svc.region in c.regions_down:
        return "UNAVAILABLE", f"provider region {svc.region} is down", svc.estimated_recovery_minutes
    if c.dns_down and svc.category == "dns":
        return "UNAVAILABLE", "DNS outage", svc.estimated_recovery_minutes
    if svc.provider_id in c.maintenance:
        return "UNAVAILABLE", "vendor maintenance", c.maintenance[svc.provider_id]
    if svc.provider_id in c.degraded:
        return "DEGRADED", c.degraded[svc.provider_id], None
    return "AVAILABLE", "available", None


def assess_external(tp: Optional[ThirdPartyServices], c: ExternalConditions, workload_ids: Set[str]) -> Dict[str, List[Dict[str, object]]]:
    """Workload -> its external dependencies with status, effect and when full function returns."""
    out: Dict[str, List[Dict[str, object]]] = {}
    if tp is None:
        return out
    svc = {s.provider_id: s for s in tp.services}
    for d in tp.dependencies:
        if d.workload_id not in workload_ids or d.provider_id not in svc:
            continue
        status, why, back = provider_status(svc[d.provider_id], c)
        effect, until = "none", None
        if status == "DEGRADED":
            effect = "DEGRADED"
        elif status == "UNAVAILABLE":
            fb = svc.get(d.fallback_provider) if d.fallback_provider else None
            if d.fallback == "fallback_provider" and fb is not None and provider_status(fb, c)[0] != "UNAVAILABLE":
                effect, why = "DEGRADED", f"{why}; switched to fallback provider {fb.provider_id}"
            elif d.fallback in ("cached_data", "queue_operations", "degraded_mode"):
                effect, why = "DEGRADED", f"{why}; {d.fallback.replace('_', ' ')} until the provider returns"
                until = back if d.fallback == "queue_operations" else None
            elif d.criticality == "mandatory":
                effect, until = "BLOCKED_EXTERNAL", back
            else:
                effect = "DEGRADED"
        out.setdefault(d.workload_id, []).append({
            "provider_id": d.provider_id, "service": svc[d.provider_id].service_name, "category": svc[d.provider_id].category,
            "criticality": d.criticality, "fallback": d.fallback, "status": status, "effect": effect, "why": why,
            "provider_back_minutes": back, "full_function_after_minutes": until,
            "responsibility": svc[d.provider_id].responsibility,
        })
    return out
