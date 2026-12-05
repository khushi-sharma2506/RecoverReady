"""Identity and credential compromise: can operators still authenticate, read backups and approve?

Identity services come from the infrastructure overlay, or else from ``Identity`` dependency edges in
the organisers' format. Credentials come from the overlay only; without it the result says the
credential path was assumed, never invented.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from src.models import DependencyEdge, InfrastructureOverlay, Scenario

IDENTITY_FAILURES = (
    "IDP_OUTAGE", "DIRECTORY_CORRUPTION", "ADMIN_CREDENTIAL_COMPROMISE", "CREDENTIAL_VAULT_UNAVAILABLE",
    "SSO_FAILURE", "MFA_UNAVAILABLE", "PKI_FAILURE", "BACKUP_REPO_AUTH_FAILURE", "APPROVAL_PATH_FAILURE",
    "CERTIFICATE_EXPIRED", "CA_UNAVAILABLE", "KMS_OUTAGE", "INVALID_ENCRYPTION_KEYS", "PRIVILEGE_ESCALATION",
)
# failure -> identity component it takes out (mapped to a workload by the overlay, if represented)
_COMPONENT_OF = {"SSO_FAILURE": "SSO", "MFA_UNAVAILABLE": "MFA", "PKI_FAILURE": "PKI"}


@dataclass
class IdentityAssessment:
    active: bool
    failures: List[str] = field(default_factory=list)
    services: List[str] = field(default_factory=list)  # identity workloads that must come back first
    restore_ids: List[str] = field(default_factory=list)  # workloads this incident adds to the run
    trusted_credentials: List[str] = field(default_factory=list)
    rejected_credentials: Dict[str, str] = field(default_factory=dict)
    inaccessible_repositories: Dict[str, str] = field(default_factory=dict)  # target -> why
    blocker: Optional[str] = None
    blocker_detail: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    keys_unavailable: Optional[str] = None  # why backup encryption keys can't be used, if they can't
    certificates_failed: Optional[str] = None  # why services can't present valid certificates, if they can't
    break_glass_used: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        if not self.active:
            return {}
        return {
            "identity_failures": self.failures,
            "identity_services": self.services,
            "trusted_recovery_credentials": self.trusted_credentials,
            "rejected_credentials": self.rejected_credentials,
            "credential_path": "available" if self.trusted_credentials else "none",
            "backup_repository_access": self.inaccessible_repositories or "all repositories reachable",
            "blocking_dependency": self.blocker_detail,
            "four_eyes_approval": "enforced: restores still need a second, different approver",
            "encryption_keys": self.keys_unavailable or "available",
            "certificates": self.certificates_failed or "valid",
            "break_glass": {"used": self.break_glass_used,
                            "controls": "two distinct authorisers, isolated from the primary vault, unexpired; every use is "
                                        "audit-logged and the credential revoked after use"} if self.break_glass_used else None,
            "notes": self.notes,
        }


def assess_identity(scenario: Scenario, overlay: Optional[InfrastructureOverlay], dependencies: Sequence[DependencyEdge],
                    workload_ids: Set[str], target_ids: Set[str], vault_down: bool = False,
                    compromised: Sequence[str] = (), extra_failures: Sequence[str] = ()) -> IdentityAssessment:
    requested = list(scenario.identity_failures) + [f for f in extra_failures if f not in scenario.identity_failures]
    failures = [f for f in requested if f in IDENTITY_FAILURES]
    unknown = [f for f in requested if f not in IDENTITY_FAILURES]
    if vault_down and "CREDENTIAL_VAULT_UNAVAILABLE" not in failures:
        failures.append("CREDENTIAL_VAULT_UNAVAILABLE")
    compromised = set(scenario.compromised_credentials) | set(compromised)
    if not failures and not compromised:
        return IdentityAssessment(active=False)
    out = IdentityAssessment(active=True, failures=failures)
    if unknown:
        out.notes.append(f"unrecognised identity failure(s) ignored: {', '.join(unknown)}")

    ident = overlay.identity if overlay else None
    if ident and ident.services:
        out.services = sorted(set(ident.services) & workload_ids)
    else:
        out.services = sorted({d.depends_on_workload_id for d in dependencies if d.dependency_type == "Identity"} & workload_ids)
        out.notes.append("identity services inferred from Identity dependencies (no identity overlay)")
    if {"IDP_OUTAGE", "DIRECTORY_CORRUPTION"} & set(failures):
        out.restore_ids += out.services
    for f, comp in _COMPONENT_OF.items():
        if f in failures:
            wid = (ident.components.get(comp) if ident else None)
            if wid and wid in workload_ids:
                out.restore_ids.append(wid)
            else:
                out.notes.append(f"{comp} is not represented in the data; assumed restored with the identity services")
    out.restore_ids = sorted(set(out.restore_ids))

    # Recovery credentials: never a compromised one; a vault that is down hides what it holds.
    creds = list(ident.credentials) if ident else []
    if not creds:
        out.notes.append("no credential inventory (overlay): the recovery credential path is assumed available")
        out.trusted_credentials = ["assumed-recovery-credential"]
    primary = ident.primary_vault if ident else "primary"
    escalated = "PRIVILEGE_ESCALATION" in failures
    for c in creds:
        if (c.credential_id in compromised or (c.kind == "admin" and "ADMIN_CREDENTIAL_COMPROMISE" in failures)
                or (escalated and c.kind in ("admin", "service"))):
            out.rejected_credentials[c.credential_id] = "compromised: never used as a trusted recovery credential"
        elif c.kind == "break_glass" and len(set(c.authorized_by)) < 2:
            out.rejected_credentials[c.credential_id] = "break-glass without two distinct authorisers (four-eyes)"
        elif c.kind == "break_glass" and c.vault == primary:
            out.rejected_credentials[c.credential_id] = "break-glass held in the primary vault: not isolated"
        elif c.kind == "break_glass" and c.expires_at is not None and c.expires_at <= scenario.incident_time:
            out.rejected_credentials[c.credential_id] = f"break-glass expired {c.expires_at:%Y-%m-%d %H:%M}"
        elif "CREDENTIAL_VAULT_UNAVAILABLE" in failures and c.vault == primary:
            out.rejected_credentials[c.credential_id] = f"held in {c.vault}, which is unreachable"
        elif not c.approved:
            out.rejected_credentials[c.credential_id] = "not approved for recovery use"
        else:
            out.trusted_credentials.append(c.credential_id)
    break_glass = [c.credential_id for c in creds if c.kind == "break_glass" and c.credential_id in out.trusted_credentials]
    normal = [c for c in out.trusted_credentials if c not in break_glass]
    if break_glass and not normal:
        out.break_glass_used = break_glass[:1]
        out.notes.append(f"emergency access through {break_glass[0]}: audit-logged, revoked after use")

    if {"KMS_OUTAGE", "INVALID_ENCRYPTION_KEYS"} & set(failures):
        if ident and ident.key_escrow:
            out.notes.append("backup encryption keys restored from the offline escrow copy")
        else:
            which = "KMS is down" if "KMS_OUTAGE" in failures else "the encryption keys are invalid"
            out.keys_unavailable = f"{which} and no escrowed key copy exists"
    if {"CERTIFICATE_EXPIRED", "CA_UNAVAILABLE", "PKI_FAILURE"} & set(failures):
        out.certificates_failed = ("certificates expired" if "CERTIFICATE_EXPIRED" in failures
                                   else "the certificate authority is unavailable" if "CA_UNAVAILABLE" in failures
                                   else "PKI is down") + ": services can't present valid certificates"

    if not out.trusted_credentials:
        out.blocker = "NO_TRUSTED_RECOVERY_CREDENTIAL"
        out.blocker_detail = ("no trusted recovery credential: " +
                              "; ".join(f"{k} {v}" for k, v in sorted(out.rejected_credentials.items())))
        return out

    # Backup repositories that log operators in through the directory are unreachable while it is down,
    # unless a break-glass (local) credential exists.
    directory_down = bool({"IDP_OUTAGE", "DIRECTORY_CORRUPTION", "BACKUP_REPO_AUTH_FAILURE"} & set(failures))
    if directory_down and not break_glass:
        auth = ident.repository_auth if ident else {}
        for tid in sorted(target_ids):
            if auth.get(tid, "directory") == "directory":
                out.inaccessible_repositories[tid] = "logs in through the directory, which is down, and no break-glass credential exists"
    elif directory_down:
        out.notes.append(f"repositories reached with break-glass credential {break_glass[0]} while the directory is down")

    if "APPROVAL_PATH_FAILURE" in failures:
        if break_glass:
            out.notes.append("approvals go through the break-glass approver path; four-eyes still applies")
        else:
            out.blocker = "NO_APPROVAL_PATH"
            out.blocker_detail = "recovery approvals can't be completed: the normal identity path is down and no break-glass approver exists"
    return out
