"""Hash-chained append-only audit log for RecoverReady guardrails."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from src.models import Role

GENESIS_HASH = "0" * 64
SYNTHETIC_WATERMARK = "RR-SYNTHETIC"


class AuditEntry(BaseModel):
    """Immutable audit record linked to the previous entry via SHA-256."""

    model_config = ConfigDict(frozen=True)

    seq: int
    timestamp: datetime
    actor: str
    role: Role
    action: str
    resource: str
    outcome: str
    details: Dict[str, Any] = Field(default_factory=dict)
    watermark: str = SYNTHETIC_WATERMARK
    prev_hash: str
    entry_hash: str


class AuditVerificationResult(BaseModel):
    """Outcome of verifying the integrity of the hash-chained audit log."""

    valid: bool
    checked_entries: int
    broken_at_seq: Optional[int] = None
    reason: str = "OK"
    head_hash: str = GENESIS_HASH

    def __bool__(self) -> bool:
        return self.valid


def _compute_entry_hash(
    *,
    seq: int,
    timestamp: datetime,
    actor: str,
    role: Role,
    action: str,
    resource: str,
    outcome: str,
    details: Dict[str, Any],
    watermark: str,
    prev_hash: str,
) -> str:
    payload = {
        "seq": seq,
        "timestamp": timestamp.isoformat(),
        "actor": actor,
        "role": role.value,
        "action": action,
        "resource": resource,
        "outcome": outcome,
        "details": details,
        "watermark": watermark,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class HashChainedAuditLog:
    """Thread-safe, append-only audit log protected by a SHA-256 hash chain."""

    def __init__(self, append_only_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._entries: List[AuditEntry] = []
        self._append_only_path = Path(append_only_path) if append_only_path else None
        if self._append_only_path is not None and self._append_only_path.exists():
            self._load_existing()

    def _load_existing(self) -> None:
        assert self._append_only_path is not None
        with self._append_only_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped:
                    self._entries.append(AuditEntry.model_validate_json(stripped))

    @property
    def entries(self) -> Tuple[AuditEntry, ...]:
        with self._lock:
            return tuple(entry.model_copy(deep=True) for entry in self._entries)

    @property
    def head_hash(self) -> str:
        with self._lock:
            return self._entries[-1].entry_hash if self._entries else GENESIS_HASH

    def append(
        self,
        *,
        actor: str,
        role: Role,
        action: str,
        resource: str,
        outcome: str = "ALLOWED",
        details: Optional[Dict[str, Any]] = None,
    ) -> AuditEntry:
        """Append a new immutable entry to the hash chain."""
        with self._lock:
            seq = len(self._entries)
            prev_hash = self._entries[-1].entry_hash if self._entries else GENESIS_HASH
            ts = datetime.now(timezone.utc)
            clean_details = copy.deepcopy(dict(details or {}))
            entry_hash = _compute_entry_hash(
                seq=seq,
                timestamp=ts,
                actor=actor,
                role=role,
                action=action,
                resource=resource,
                outcome=outcome,
                details=clean_details,
                watermark=SYNTHETIC_WATERMARK,
                prev_hash=prev_hash,
            )
            entry = AuditEntry(
                seq=seq,
                timestamp=ts,
                actor=actor,
                role=role,
                action=action,
                resource=resource,
                outcome=outcome,
                details=clean_details,
                watermark=SYNTHETIC_WATERMARK,
                prev_hash=prev_hash,
                entry_hash=entry_hash,
            )
            self._entries.append(entry)
            if self._append_only_path is not None:
                self._append_only_path.parent.mkdir(parents=True, exist_ok=True)
                with self._append_only_path.open("a", encoding="utf-8") as handle:
                    handle.write(entry.model_dump_json() + "\n")
            return entry

    def verify(self) -> AuditVerificationResult:
        """Verify sequence continuity, prev_hash links, and SHA-256 digests."""
        with self._lock:
            expected_prev = GENESIS_HASH
            for idx, entry in enumerate(self._entries):
                if entry.seq != idx:
                    return AuditVerificationResult(
                        valid=False,
                        checked_entries=idx,
                        broken_at_seq=idx,
                        reason=f"Sequence gap or reorder at index {idx}: found seq={entry.seq}",
                        head_hash=self.head_hash,
                    )
                if entry.prev_hash != expected_prev:
                    return AuditVerificationResult(
                        valid=False,
                        checked_entries=idx,
                        broken_at_seq=idx,
                        reason=f"Broken prev_hash link at seq={idx}",
                        head_hash=self.head_hash,
                    )
                if entry.watermark != SYNTHETIC_WATERMARK:
                    return AuditVerificationResult(
                        valid=False,
                        checked_entries=idx,
                        broken_at_seq=idx,
                        reason=f"Missing or invalid synthetic watermark at seq={idx}",
                        head_hash=self.head_hash,
                    )
                recomputed = _compute_entry_hash(
                    seq=entry.seq,
                    timestamp=entry.timestamp,
                    actor=entry.actor,
                    role=entry.role,
                    action=entry.action,
                    resource=entry.resource,
                    outcome=entry.outcome,
                    details=entry.details,
                    watermark=entry.watermark,
                    prev_hash=entry.prev_hash,
                )
                if entry.entry_hash != recomputed:
                    return AuditVerificationResult(
                        valid=False,
                        checked_entries=idx,
                        broken_at_seq=idx,
                        reason=f"Hash mismatch (tampered entry) at seq={idx}",
                        head_hash=self.head_hash,
                    )
                expected_prev = entry.entry_hash

            return AuditVerificationResult(
                valid=True,
                checked_entries=len(self._entries),
                broken_at_seq=None,
                reason="OK",
                head_hash=expected_prev,
            )
