"""Mock REST adapter interfaces with synthetic-only allowlist enforcement."""

from __future__ import annotations

import os
import re
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from fnmatch import fnmatch
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from src.adapters.loader import DatasetBundle, load_all_datasets
from src.models import (
    BackupJob,
    BackupPolicy,
    DependencyEdge,
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    Workload,
)

DEFAULT_SYNTHETIC_HOST_ALLOWLIST: Tuple[str, ...] = (
    "localhost",
    "127.0.0.1",
    "::1",
    "synthetic.recoverready.local",
    "*.synthetic.local",
    "*.sandbox.local",
)

ALLOWED_SYNTHETIC_SCHEMES: Tuple[str, ...] = ("mock", "http", "https")

FORBIDDEN_PRODUCTION_PATTERN = re.compile(
    r"(?<![a-z0-9])prod(?![a-z0-9])|production|live[-_]?backup|(?<![a-z0-9])corp(?![a-z0-9])",
    re.IGNORECASE,
)


class SyntheticAllowlistError(PermissionError):
    """Raised when an adapter targets a non-allowlisted or production endpoint."""


class MockRestResponse(BaseModel):
    """Envelope returned by mock REST adapters."""

    status_code: int = 200
    endpoint: str
    adapter: str
    watermark: str = "RR-SYNTHETIC"
    simulation_only: bool = True
    payload: Any
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def validate_synthetic_endpoint(
    endpoint_url: str,
    allowlist: Iterable[str] = DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
) -> str:
    """Ensure endpoint URL uses an approved synthetic scheme and allowlisted host."""
    if os.getenv("SIMULATION_ONLY", "true").strip().lower() != "true":
        raise SyntheticAllowlistError(
            "SIMULATION_ONLY must be 'true'; external or production adapter calls are blocked."
        )

    parsed = urlparse(endpoint_url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()

    if scheme not in ALLOWED_SYNTHETIC_SCHEMES:
        raise SyntheticAllowlistError(
            f"Disallowed scheme '{scheme}' in endpoint '{endpoint_url}'."
        )

    if not host:
        raise SyntheticAllowlistError(
            f"Missing host in adapter endpoint '{endpoint_url}'."
        )

    if FORBIDDEN_PRODUCTION_PATTERN.search(endpoint_url):
        raise SyntheticAllowlistError(
            f"Production marker detected in endpoint '{endpoint_url}'; blocked by synthetic guardrail."
        )

    if not any(fnmatch(host, pattern.lower()) for pattern in allowlist):
        raise SyntheticAllowlistError(
            f"Host '{host}' is not in the synthetic-only allowlist."
        )

    return endpoint_url


class _BaseSyntheticRestAdapter:
    """Shared allowlist guard and response envelope helper for mock REST adapters."""

    adapter_name: str = "BaseAdapter"

    def __init__(
        self,
        endpoint_url: str,
        allowlist: Iterable[str] = DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
    ) -> None:
        self._allowlist = tuple(allowlist)
        self.endpoint_url = validate_synthetic_endpoint(endpoint_url, self._allowlist)

    def _call(self, path: str, payload: Any, status_code: int = 200) -> MockRestResponse:
        full_url = f"{self.endpoint_url.rstrip('/')}/{path.lstrip('/')}"
        validate_synthetic_endpoint(full_url, self._allowlist)
        return MockRestResponse(
            status_code=status_code,
            endpoint=full_url,
            adapter=self.adapter_name,
            payload=payload,
        )


class BackupPlatformAdapter(ABC):
    """Interface representing an enterprise API-enabled backup platform."""

    @abstractmethod
    def list_workloads(self) -> List[Workload]:
        """Return protected workloads known to the backup platform."""

    @abstractmethod
    def list_policies(self) -> List[BackupPolicy]:
        """Return configured backup policies."""

    @abstractmethod
    def get_policy_for_workload(self, workload_id: str) -> Optional[BackupPolicy]:
        """Return the active backup policy for a workload."""

    @abstractmethod
    def list_recovery_points(
        self, workload_id: Optional[str] = None
    ) -> List[RecoveryPoint]:
        """Return available recovery points, optionally filtered by workload."""

    @abstractmethod
    def list_backup_jobs(self, workload_id: Optional[str] = None) -> List[BackupJob]:
        """Return backup job history, optionally filtered by workload."""

    @abstractmethod
    def list_recovery_targets(self) -> List[RecoveryTarget]:
        """Return configured backup/recovery storage targets."""

    @abstractmethod
    def get_recovery_target(self, target_id: str) -> Optional[RecoveryTarget]:
        """Return a single storage target by ID."""

    @abstractmethod
    def list_scenarios(self) -> List[Scenario]:
        """Return available failure/recovery scenarios."""

    @abstractmethod
    def get_scenario(self, scenario_id: str) -> Optional[Scenario]:
        """Return a single scenario by ID."""

    @abstractmethod
    def simulate_restore_job(
        self, workload_id: str, recovery_point_id: str, target_id: str
    ) -> MockRestResponse:
        """Simulate a non-destructive restore API call on the mock backup platform."""


class MockBackupPlatformAdapter(_BaseSyntheticRestAdapter, BackupPlatformAdapter):
    """Mock backup platform REST adapter backed by synthetic DatasetBundle."""

    adapter_name = "MockBackupPlatformAdapter"

    def __init__(
        self,
        bundle: Optional[DatasetBundle] = None,
        endpoint_url: str = "mock://synthetic.recoverready.local/backup-api/v1",
        allowlist: Iterable[str] = DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
    ) -> None:
        super().__init__(endpoint_url=endpoint_url, allowlist=allowlist)
        self.bundle = bundle if bundle is not None else load_all_datasets()

    def list_workloads(self) -> List[Workload]:
        self._call("workloads", {"count": len(self.bundle.workloads)})
        return list(self.bundle.workloads)

    def list_policies(self) -> List[BackupPolicy]:
        self._call("policies", {"count": len(self.bundle.backup_policies)})
        return list(self.bundle.backup_policies)

    def get_policy_for_workload(self, workload_id: str) -> Optional[BackupPolicy]:
        policy = self.bundle.get_policy_for_workload(workload_id)
        self._call(f"policies/workload/{workload_id}", {"found": policy is not None})
        return policy

    def list_recovery_points(
        self, workload_id: Optional[str] = None
    ) -> List[RecoveryPoint]:
        items = (
            self.bundle.get_recovery_points_for_workload(workload_id)
            if workload_id is not None
            else list(self.bundle.recovery_points)
        )
        self._call("recovery-points", {"workload_id": workload_id, "count": len(items)})
        return items

    def list_backup_jobs(self, workload_id: Optional[str] = None) -> List[BackupJob]:
        items = (
            [j for j in self.bundle.backup_history if j.workload_id == workload_id]
            if workload_id is not None
            else list(self.bundle.backup_history)
        )
        self._call("jobs", {"workload_id": workload_id, "count": len(items)})
        return items

    def list_recovery_targets(self) -> List[RecoveryTarget]:
        self._call("targets", {"count": len(self.bundle.recovery_targets)})
        return list(self.bundle.recovery_targets)

    def get_recovery_target(self, target_id: str) -> Optional[RecoveryTarget]:
        target = self.bundle.get_target(target_id)
        self._call(f"targets/{target_id}", {"found": target is not None})
        return target

    def list_scenarios(self) -> List[Scenario]:
        self._call("scenarios", {"count": len(self.bundle.scenarios)})
        return list(self.bundle.scenarios)

    def get_scenario(self, scenario_id: str) -> Optional[Scenario]:
        scenario = self.bundle.get_scenario(scenario_id)
        self._call(f"scenarios/{scenario_id}", {"found": scenario is not None})
        return scenario

    def simulate_restore_job(
        self, workload_id: str, recovery_point_id: str, target_id: str
    ) -> MockRestResponse:
        workload = self.bundle.get_workload(workload_id)
        rp = self.bundle.get_recovery_point(recovery_point_id)
        target = self.bundle.get_target(target_id)
        if workload is None or rp is None or target is None:
            return self._call(
                "restores/simulate",
                {
                    "accepted": False,
                    "reason": "Unknown workload_id, recovery_point_id, or target_id",
                },
                status_code=404,
            )
        return self._call(
            "restores/simulate",
            {
                "accepted": True,
                "mock_job_id": f"SIM-RST-{uuid.uuid4().hex[:8].upper()}",
                "workload_id": workload_id,
                "recovery_point_id": recovery_point_id,
                "target_id": target_id,
                "mode": "SIMULATION_ONLY",
            },
            status_code=202,
        )


class CmdbAdapter(ABC):
    """Interface representing an enterprise CMDB / application dependency API."""

    @abstractmethod
    def list_configuration_items(self) -> List[Workload]:
        """Return workload CIs from the CMDB."""

    @abstractmethod
    def get_configuration_item(self, workload_id: str) -> Optional[Workload]:
        """Return a single workload CI."""

    @abstractmethod
    def list_dependencies(
        self, workload_id: Optional[str] = None
    ) -> List[DependencyEdge]:
        """Return upstream/downstream dependency edges."""


class MockCmdbAdapter(_BaseSyntheticRestAdapter, CmdbAdapter):
    """Mock CMDB REST adapter backed by synthetic workloads and dependencies."""

    adapter_name = "MockCmdbAdapter"

    def __init__(
        self,
        bundle: Optional[DatasetBundle] = None,
        endpoint_url: str = "mock://synthetic.recoverready.local/cmdb/v1",
        allowlist: Iterable[str] = DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
    ) -> None:
        super().__init__(endpoint_url=endpoint_url, allowlist=allowlist)
        self.bundle = bundle if bundle is not None else load_all_datasets()

    def list_configuration_items(self) -> List[Workload]:
        self._call("cis", {"count": len(self.bundle.workloads)})
        return list(self.bundle.workloads)

    def get_configuration_item(self, workload_id: str) -> Optional[Workload]:
        ci = self.bundle.get_workload(workload_id)
        self._call(f"cis/{workload_id}", {"found": ci is not None})
        return ci

    def list_dependencies(
        self, workload_id: Optional[str] = None
    ) -> List[DependencyEdge]:
        if workload_id is None:
            edges = list(self.bundle.dependencies)
        else:
            edges = [
                edge
                for edge in self.bundle.dependencies
                if edge.workload_id == workload_id
                or edge.depends_on_workload_id == workload_id
            ]
        self._call("dependencies", {"workload_id": workload_id, "count": len(edges)})
        return edges


class MockTicket(BaseModel):
    """Synthetic change/incident ticket record."""

    ticket_id: str
    title: str
    workload_id: str
    scenario_id: Optional[str] = None
    requested_by: str
    approved_by: Optional[str] = None
    status: str = "OPEN"
    watermark: str = "RR-SYNTHETIC"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    notes: List[str] = Field(default_factory=list)


class TicketingAdapter(ABC):
    """Interface representing ITSM/ticketing integration for recovery workflows."""

    @abstractmethod
    def create_ticket(
        self,
        title: str,
        workload_id: str,
        requested_by: str,
        scenario_id: Optional[str] = None,
        approved_by: Optional[str] = None,
    ) -> MockTicket:
        """Create a synthetic recovery change or incident ticket."""

    @abstractmethod
    def get_ticket(self, ticket_id: str) -> Optional[MockTicket]:
        """Retrieve a ticket by ID."""

    @abstractmethod
    def list_tickets(self) -> List[MockTicket]:
        """List all tickets."""

    @abstractmethod
    def update_ticket_status(
        self, ticket_id: str, status: str, note: Optional[str] = None
    ) -> Optional[MockTicket]:
        """Update ticket status and optionally append a note."""


class MockTicketingAdapter(_BaseSyntheticRestAdapter, TicketingAdapter):
    """In-memory mock ITSM ticketing REST adapter with synthetic-only allowlist checks."""

    adapter_name = "MockTicketingAdapter"

    def __init__(
        self,
        endpoint_url: str = "mock://synthetic.recoverready.local/itsm/v1",
        allowlist: Iterable[str] = DEFAULT_SYNTHETIC_HOST_ALLOWLIST,
    ) -> None:
        super().__init__(endpoint_url=endpoint_url, allowlist=allowlist)
        self._tickets: Dict[str, MockTicket] = {}

    def create_ticket(
        self,
        title: str,
        workload_id: str,
        requested_by: str,
        scenario_id: Optional[str] = None,
        approved_by: Optional[str] = None,
    ) -> MockTicket:
        ticket_id = f"INC-SYN-{len(self._tickets) + 1:04d}"
        ticket = MockTicket(
            ticket_id=ticket_id,
            title=title,
            workload_id=workload_id,
            scenario_id=scenario_id,
            requested_by=requested_by,
            approved_by=approved_by,
        )
        self._tickets[ticket_id] = ticket
        self._call("tickets", ticket.model_dump(mode="json"), status_code=201)
        return ticket

    def get_ticket(self, ticket_id: str) -> Optional[MockTicket]:
        ticket = self._tickets.get(ticket_id)
        self._call(f"tickets/{ticket_id}", {"found": ticket is not None})
        return ticket

    def list_tickets(self) -> List[MockTicket]:
        self._call("tickets", {"count": len(self._tickets)})
        return list(self._tickets.values())

    def update_ticket_status(
        self, ticket_id: str, status: str, note: Optional[str] = None
    ) -> Optional[MockTicket]:
        ticket = self._tickets.get(ticket_id)
        if ticket is None:
            self._call(f"tickets/{ticket_id}", {"found": False}, status_code=404)
            return None
        updated_notes = list(ticket.notes)
        if note:
            updated_notes.append(note)
        updated = ticket.model_copy(update={"status": status, "notes": updated_notes})
        self._tickets[ticket_id] = updated
        self._call(f"tickets/{ticket_id}", updated.model_dump(mode="json"))
        return updated
