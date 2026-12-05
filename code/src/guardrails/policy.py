"""Security, RBAC, four-eyes approval, simulation-only, and watermark guardrails."""

from __future__ import annotations

import os
import re
from enum import Enum
from typing import Any, Dict, FrozenSet, Optional, Tuple

from src.guardrails.audit import HashChainedAuditLog, SYNTHETIC_WATERMARK
from src.models import RecoveryPoint, RecoveryTarget, RestoreRequest, Role, Scenario

FORBIDDEN_SECRET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:prod|production)[-_](?:db|credential|secret|token)\b", re.I),
)


class GuardrailViolationError(PermissionError):
    """Base error raised when a RecoverReady security guardrail blocks an action."""


class SimulationOnlyViolationError(GuardrailViolationError):
    """Raised when SIMULATION_ONLY is disabled or a production target is referenced."""


class RBACAuthorizationError(GuardrailViolationError):
    """Raised when a role attempts an action outside its permissions."""


class FourEyesApprovalError(GuardrailViolationError):
    """Raised when a controlled restore violates dual-control approval."""


class WatermarkValidationError(GuardrailViolationError):
    """Raised when synthetic data lacks RR-SYNTHETIC or contains forbidden patterns."""


class Permission(str, Enum):
    VIEW_INVENTORY = "view_inventory"
    VIEW_REPORTS = "view_reports"
    RUN_SIMULATION = "run_simulation"
    RUN_WHAT_IF = "run_what_if"
    REQUEST_RESTORE = "request_restore"
    APPROVE_RESTORE = "approve_restore"
    EXECUTE_RESTORE = "execute_restore"
    VIEW_AUDIT_LOG = "view_audit_log"
    VERIFY_AUDIT_LOG = "verify_audit_log"


ROLE_PERMISSIONS: Dict[Role, FrozenSet[Permission]] = {
    Role.VIEWER: frozenset(
        {
            Permission.VIEW_INVENTORY,
            Permission.VIEW_REPORTS,
            Permission.VIEW_AUDIT_LOG,
        }
    ),
    Role.APP_OWNER: frozenset(
        {
            Permission.VIEW_INVENTORY,
            Permission.VIEW_REPORTS,
            Permission.VIEW_AUDIT_LOG,
            Permission.RUN_SIMULATION,
            Permission.RUN_WHAT_IF,
            Permission.REQUEST_RESTORE,
        }
    ),
    Role.BACKUP_ENGINEER: frozenset(
        {
            Permission.VIEW_INVENTORY,
            Permission.VIEW_REPORTS,
            Permission.VIEW_AUDIT_LOG,
            Permission.RUN_SIMULATION,
            Permission.RUN_WHAT_IF,
            Permission.REQUEST_RESTORE,
            Permission.EXECUTE_RESTORE,
            Permission.VERIFY_AUDIT_LOG,
        }
    ),
    Role.RECOVERY_APPROVER: frozenset(
        {
            Permission.VIEW_INVENTORY,
            Permission.VIEW_REPORTS,
            Permission.VIEW_AUDIT_LOG,
            Permission.RUN_SIMULATION,
            Permission.APPROVE_RESTORE,
            Permission.VERIFY_AUDIT_LOG,
        }
    ),
}


def is_simulation_only() -> bool:
    """Return True only when SIMULATION_ONLY is enabled (defaults to 'true')."""
    return os.getenv("SIMULATION_ONLY", "true").strip().lower() == "true"


def enforce_simulation_only(
    *,
    actor: str = "system",
    role: Role = Role.BACKUP_ENGINEER,
    resource: str = "simulator",
    audit_log: Optional[HashChainedAuditLog] = None,
) -> None:
    """Fail closed unless SIMULATION_ONLY=true."""
    if not is_simulation_only():
        if audit_log is not None:
            audit_log.append(
                actor=actor,
                role=role,
                action="SIMULATION_ONLY_CHECK",
                resource=resource,
                outcome="BLOCKED",
                details={"simulation_only": os.getenv("SIMULATION_ONLY")},
            )
        raise SimulationOnlyViolationError(
            "Action blocked: SIMULATION_ONLY must be 'true'. Production execution is prohibited."
        )


def has_permission(role: Role, permission: Permission) -> bool:
    """Check whether the given role holds the requested permission."""
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def get_role_permissions(role: Role) -> FrozenSet[Permission]:
    """Return the immutable permission set assigned to a role."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def assert_non_production_target(target_identifier: str) -> None:
    """Reject identifiers or hostnames that look like live production systems."""
    enforce_simulation_only(resource=target_identifier)
    if re.search(
        r"(?<![a-z0-9])prod(?![a-z0-9])|production|live[-_]?system",
        target_identifier,
        re.IGNORECASE,
    ):
        raise SimulationOnlyViolationError(
            f"Target '{target_identifier}' appears to reference production; blocked by guardrail."
        )


def authorize(
    role: Role,
    permission: Permission,
    *,
    actor: str = "anonymous",
    resource: str = "api",
    audit_log: Optional[HashChainedAuditLog] = None,
) -> None:
    """Enforce RBAC for an action and optionally record an audit entry."""
    enforce_simulation_only(actor=actor, role=role, resource=resource, audit_log=audit_log)
    if not has_permission(role, permission):
        if audit_log is not None:
            audit_log.append(
                actor=actor,
                role=role,
                action=f"RBAC:{permission.value}",
                resource=resource,
                outcome="DENIED",
                details={"required_permission": permission.value},
            )
        raise RBACAuthorizationError(
            f"Role '{role.value}' is not authorized for '{permission.value}'."
        )
    if audit_log is not None:
        audit_log.append(
            actor=actor,
            role=role,
            action=f"RBAC:{permission.value}",
            resource=resource,
            outcome="ALLOWED",
        )


def validate_four_eyes_approval(
    request: RestoreRequest,
    *,
    approver_role: Optional[Role] = None,
    audit_log: Optional[HashChainedAuditLog] = None,
) -> None:
    """Enforce SIMULATION_ONLY, requester RBAC, and distinct four-eyes approval."""
    resource = f"{request.workload_id}:{request.recovery_point_id}->{request.target_id}"
    enforce_simulation_only(
        actor=request.requested_by,
        role=request.role,
        resource=resource,
        audit_log=audit_log,
    )

    if not (
        has_permission(request.role, Permission.REQUEST_RESTORE)
        or has_permission(request.role, Permission.EXECUTE_RESTORE)
    ):
        if audit_log is not None:
            audit_log.append(
                actor=request.requested_by,
                role=request.role,
                action="RESTORE_REQUEST",
                resource=resource,
                outcome="DENIED",
                details={"reason": "insufficient_role"},
            )
        raise RBACAuthorizationError(
            f"Role '{request.role.value}' cannot initiate a controlled restore."
        )

    requester = request.requested_by.strip()
    approver = (request.approved_by or "").strip()

    if not requester:
        raise FourEyesApprovalError("requested_by must be provided for controlled restore.")

    if not approver:
        if audit_log is not None:
            audit_log.append(
                actor=requester,
                role=request.role,
                action="FOUR_EYES_CHECK",
                resource=resource,
                outcome="BLOCKED",
                details={"reason": "missing_approver"},
            )
        raise FourEyesApprovalError(
            "Four-eyes approval required: approved_by cannot be empty."
        )

    if approver.lower() == requester.lower():
        if audit_log is not None:
            audit_log.append(
                actor=requester,
                role=request.role,
                action="FOUR_EYES_CHECK",
                resource=resource,
                outcome="BLOCKED",
                details={"reason": "self_approval_forbidden", "approved_by": approver},
            )
        raise FourEyesApprovalError(
            "Four-eyes approval required: approved_by must differ from requested_by."
        )

    if approver_role is not None and not has_permission(
        approver_role, Permission.APPROVE_RESTORE
    ):
        if audit_log is not None:
            audit_log.append(
                actor=approver,
                role=approver_role,
                action="FOUR_EYES_APPROVER_ROLE_CHECK",
                resource=resource,
                outcome="DENIED",
                details={"required_permission": Permission.APPROVE_RESTORE.value},
            )
        raise RBACAuthorizationError(
            f"Approver role '{approver_role.value}' cannot approve controlled restores."
        )

    if audit_log is not None:
        audit_log.append(
            actor=requester,
            role=request.role,
            action="FOUR_EYES_CHECK",
            resource=resource,
            outcome="ALLOWED",
            details={
                "approved_by": approver,
                "approver_role": approver_role.value if approver_role else None,
            },
        )


def tag_synthetic_watermark(data: Any) -> Any:
    """Attach the RR-SYNTHETIC watermark to a dict, text, or bytes payload."""
    if isinstance(data, dict):
        tagged = dict(data)
        tagged.setdefault("watermark", SYNTHETIC_WATERMARK)
        return tagged
    if isinstance(data, str):
        return data if SYNTHETIC_WATERMARK in data else f"{SYNTHETIC_WATERMARK}\n{data}"
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        marker = SYNTHETIC_WATERMARK.encode("utf-8")
        return raw if marker in raw else marker + b"\n" + raw
    raise TypeError(f"Unsupported payload type for synthetic watermarking: {type(data)!r}")


def _scan_forbidden_patterns(text: str) -> None:
    for pattern in FORBIDDEN_SECRET_PATTERNS:
        if pattern.search(text):
            raise WatermarkValidationError(
                "Forbidden production or credential pattern detected in payload."
            )


def verify_synthetic_watermark(data: Any) -> str:
    """Verify RR-SYNTHETIC watermark presence and reject secret/production patterns."""
    if isinstance(data, dict):
        watermark_value = (
            data.get("watermark")
            or data.get("_watermark")
            or data.get("data_watermark")
        )
        if watermark_value != SYNTHETIC_WATERMARK:
            raise WatermarkValidationError(
                f"Missing or invalid synthetic watermark (expected '{SYNTHETIC_WATERMARK}')."
            )
        _scan_forbidden_patterns(repr(data))
        return SYNTHETIC_WATERMARK

    if isinstance(data, (bytes, bytearray)):
        text = bytes(data).decode("utf-8", errors="replace")
    elif isinstance(data, str):
        text = data
    else:
        watermark_attr = getattr(data, "watermark", None)
        if watermark_attr == SYNTHETIC_WATERMARK:
            _scan_forbidden_patterns(repr(data))
            return SYNTHETIC_WATERMARK
        raise WatermarkValidationError(
            f"Unsupported object without '{SYNTHETIC_WATERMARK}' watermark attribute."
        )

    if SYNTHETIC_WATERMARK not in text:
        raise WatermarkValidationError(
            f"Payload is missing required '{SYNTHETIC_WATERMARK}' watermark."
        )
    _scan_forbidden_patterns(text)
    return SYNTHETIC_WATERMARK


def validate_restore_guardrails(
    request: RestoreRequest,
    *,
    recovery_point: Optional[RecoveryPoint] = None,
    target: Optional[RecoveryTarget] = None,
    scenario: Optional[Scenario] = None,
    payload: Any = None,
    approver_role: Optional[Role] = None,
    audit_log: Optional[HashChainedAuditLog] = None,
) -> None:
    """Run all restore guardrails: simulation-only, RBAC, 4-eyes, watermark, and target safety."""
    validate_four_eyes_approval(
        request, approver_role=approver_role, audit_log=audit_log
    )

    if payload is not None:
        verify_synthetic_watermark(payload)

    resource = f"{request.workload_id}:{request.recovery_point_id}->{request.target_id}"

    if target is not None and not target.enabled:
        if audit_log is not None:
            audit_log.append(
                actor=request.requested_by,
                role=request.role,
                action="TARGET_GUARDRAIL_CHECK",
                resource=resource,
                outcome="BLOCKED",
                details={"reason": "target_disabled"},
            )
        raise GuardrailViolationError(
            f"Recovery target '{target.target_id}' is disabled."
        )

    if scenario is not None:
        if scenario.require_immutable and recovery_point is not None and not recovery_point.immutable:
            raise GuardrailViolationError(
                f"Scenario '{scenario.scenario_id}' requires an immutable recovery point."
            )
        if (
            scenario.require_clean_malware_scan
            and recovery_point is not None
            and recovery_point.malware_scan_status.upper() != "CLEAN"
        ):
            raise GuardrailViolationError(
                f"Scenario '{scenario.scenario_id}' requires a CLEAN malware scan."
            )
        if (
            scenario.require_verified_integrity
            and recovery_point is not None
            and recovery_point.integrity_status.upper() != "VERIFIED"
        ):
            raise GuardrailViolationError(
                f"Scenario '{scenario.scenario_id}' requires VERIFIED integrity."
            )
        if (
            scenario.required_target_type
            and target is not None
            and target.target_type != scenario.required_target_type
        ):
            raise GuardrailViolationError(
                f"Scenario '{scenario.scenario_id}' requires target_type "
                f"'{scenario.required_target_type}', got '{target.target_type}'."
            )
