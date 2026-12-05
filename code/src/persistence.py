"""SQLite persistence for RecoverReady simulations, reports, restores, and audit trail."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.guardrails.audit import AuditEntry, HashChainedAuditLog
from src.models import RestoreEvidence, RestoreRequest, SimulationResult


def default_db_path() -> Path:
    configured = os.getenv("RECOVERREADY_DB_PATH")
    if configured:
        return Path(configured)
    tmp_dir = os.getenv("APP_SANDBOX_TMP_DIR")
    if tmp_dir:
        return Path(tmp_dir) / "recoverready.db"
    if (Path.cwd() / ".git").exists():
        local_dir = Path.cwd() / ".local-tmp"
        local_dir.mkdir(exist_ok=True)
        return local_dir / "recoverready.db"
    return Path(tempfile.gettempdir()) / "recoverready.db"


class RecoverReadyStore:
    """Thread-safe SQLite store for simulations, reports, controlled restores, and audit logs."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS simulations (
                    simulation_id TEXT PRIMARY KEY,
                    scenario_id TEXT NOT NULL,
                    inputs_hash TEXT NOT NULL,
                    overall_verdict TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    report_plans_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reports (
                    simulation_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    reports_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS restores (
                    restore_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    workload_id TEXT NOT NULL,
                    recovery_point_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    validation_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    watermark TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def save_simulation(
        self,
        request_data: Dict[str, Any],
        result: SimulationResult,
        report_plans: List[Dict[str, Any]],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO simulations (
                    simulation_id, scenario_id, inputs_hash, overall_verdict,
                    created_at, request_json, result_json, report_plans_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(simulation_id) DO UPDATE SET
                    overall_verdict = excluded.overall_verdict,
                    request_json = excluded.request_json,
                    result_json = excluded.result_json,
                    report_plans_json = excluded.report_plans_json
                """,
                (
                    result.simulation_id,
                    result.scenario_id,
                    result.inputs_hash,
                    result.overall_verdict.value,
                    now,
                    json.dumps(request_data, default=str),
                    result.model_dump_json(),
                    json.dumps(report_plans, default=str),
                ),
            )
            conn.commit()

    def get_simulation(self, simulation_id: str) -> Optional[SimulationResult]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT result_json FROM simulations WHERE simulation_id = ?",
                (simulation_id,),
            ).fetchone()
        if row is None:
            return None
        return SimulationResult.model_validate_json(row["result_json"])

    def get_simulation_record(self, simulation_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM simulations WHERE simulation_id = ?",
                (simulation_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "simulation_id": row["simulation_id"],
            "scenario_id": row["scenario_id"],
            "inputs_hash": row["inputs_hash"],
            "overall_verdict": row["overall_verdict"],
            "created_at": row["created_at"],
            "request": json.loads(row["request_json"]),
            "result": SimulationResult.model_validate_json(row["result_json"]),
            "report_plans": json.loads(row["report_plans_json"]),
        }

    def list_simulations(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT simulation_id, scenario_id, inputs_hash, overall_verdict, created_at, result_json
                FROM simulations ORDER BY rowid DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items: List[Dict[str, Any]] = []
        for row in rows:
            res = json.loads(row["result_json"])
            items.append(
                {
                    "simulation_id": row["simulation_id"],
                    "scenario_id": row["scenario_id"],
                    "scenario_name": res.get("scenario_name"),
                    "inputs_hash": row["inputs_hash"],
                    "overall_verdict": row["overall_verdict"],
                    "reliability_score": res.get("reliability_score"),
                    "created_at": row["created_at"],
                    "workload_count": len(res.get("workload_plans", [])),
                    "critical_path": res.get("critical_path", []),
                    "critical_path_minutes": res.get("critical_path_minutes"),
                    "bottleneck_summary": res.get("bottleneck_summary", ""),
                }
            )
        return items

    def save_reports(self, simulation_id: str, reports: Dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO reports (simulation_id, created_at, reports_json)
                VALUES (?, ?, ?)
                ON CONFLICT(simulation_id) DO UPDATE SET
                    created_at = excluded.created_at,
                    reports_json = excluded.reports_json
                """,
                (simulation_id, now, json.dumps(reports, default=str)),
            )
            conn.commit()

    def get_reports(self, simulation_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT reports_json FROM reports WHERE simulation_id = ?",
                (simulation_id,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["reports_json"])

    def save_restore(
        self,
        *,
        request: RestoreRequest,
        evidence: RestoreEvidence,
        validation: Dict[str, Any],
        idempotency_key: Optional[str] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO restores (
                    restore_id, idempotency_key, workload_id, recovery_point_id, target_id,
                    status, created_at, updated_at, request_json, evidence_json, validation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(restore_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    request_json = excluded.request_json,
                    evidence_json = excluded.evidence_json,
                    validation_json = excluded.validation_json
                """,
                (
                    evidence.restore_id,
                    idempotency_key,
                    evidence.workload_id,
                    evidence.recovery_point_id,
                    evidence.target_id,
                    evidence.status,
                    (evidence.created_at.isoformat() if evidence.created_at else now),
                    now,
                    request.model_dump_json(),
                    evidence.model_dump_json(),
                    json.dumps(validation, default=str),
                ),
            )
            conn.commit()

    def get_restore(self, restore_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM restores WHERE restore_id = ?", (restore_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "restore_id": row["restore_id"],
            "idempotency_key": row["idempotency_key"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "request": RestoreRequest.model_validate_json(row["request_json"]),
            "evidence": RestoreEvidence.model_validate_json(row["evidence_json"]),
            "validation": json.loads(row["validation_json"]),
        }

    def get_restore_by_idempotency(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT restore_id FROM restores WHERE idempotency_key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        return self.get_restore(row["restore_id"])

    def list_restores(self, limit: int = 50) -> List[RestoreEvidence]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT evidence_json FROM restores ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [RestoreEvidence.model_validate_json(r["evidence_json"]) for r in rows]

    def sync_audit_entries(self, entries: List[AuditEntry]) -> None:
        with self._lock, closing(self._connect()) as conn:
            for entry in entries:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO audit_events (
                        seq, timestamp, actor, role, action, resource,
                        outcome, details_json, watermark, prev_hash, entry_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.seq,
                        entry.timestamp.isoformat(),
                        entry.actor,
                        entry.role.value,
                        entry.action,
                        entry.resource,
                        entry.outcome,
                        json.dumps(entry.details, default=str),
                        entry.watermark,
                        entry.prev_hash,
                        entry.entry_hash,
                    ),
                )
            conn.commit()

    def load_audit_log(self) -> HashChainedAuditLog:
        log = HashChainedAuditLog()
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events ORDER BY seq ASC"
            ).fetchall()
        for r in rows:
            entry = AuditEntry(
                seq=r["seq"],
                timestamp=datetime.fromisoformat(r["timestamp"]),
                actor=r["actor"],
                role=r["role"],
                action=r["action"],
                resource=r["resource"],
                outcome=r["outcome"],
                details=json.loads(r["details_json"]),
                watermark=r["watermark"],
                prev_hash=r["prev_hash"],
                entry_hash=r["entry_hash"],
            )
            log._entries.append(entry)
        return log
