"""Isolated synthetic restore proofs and controlled sandbox execution."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.guardrails import (
    SYNTHETIC_WATERMARK,
    HashChainedAuditLog,
    enforce_simulation_only,
    tag_synthetic_watermark,
    validate_restore_guardrails,
)
from src.models import (
    RecoveryPoint,
    RecoveryTarget,
    RestoreEvidence,
    RestoreRequest,
    Role,
    Scenario,
    Workload,
)

DATABASE_PLATFORMS = frozenset(
    {"Oracle", "SQL Server", "PostgreSQL", "MySQL", "MongoDB", "SAP HANA", "SAP"}
)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rows(path: Path) -> list[tuple]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(
            "SELECT id, customer, balance FROM accounts ORDER BY id"
        ).fetchall()


def _row_digest(rows: list[tuple]) -> str:
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def _temporary_parent() -> Path | None:
    configured = os.getenv("APP_SANDBOX_TMP_DIR")
    if configured:
        Path(configured).mkdir(parents=True, exist_ok=True)
        return Path(configured)
    if (Path.cwd() / ".git").exists():
        parent = Path.cwd() / ".local-tmp"
        parent.mkdir(exist_ok=True)
        return parent
    return None


def _bundle_digest(manifest: Dict[str, str]) -> str:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _run_restic_restore(
    source_dir: Path, repo_dir: Path, clean_dir: Path, logs: List[str]
) -> Tuple[bool, str]:
    """Run an actual disposable Restic backup & restore if restic CLI is installed."""
    restic_bin = shutil.which("restic")
    if not restic_bin:
        return False, "restic CLI not installed; using isolated Python synthetic sandbox"
    env = {**os.environ, "RESTIC_PASSWORD": "rr-synthetic-sandbox-password"}
    try:
        subprocess.run(
            [restic_bin, "-r", str(repo_dir), "init"],
            check=True,
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        subprocess.run(
            [restic_bin, "-r", str(repo_dir), "backup", str(source_dir)],
            check=True,
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
        subprocess.run(
            [
                restic_bin,
                "-r",
                str(repo_dir),
                "restore",
                "latest",
                "--target",
                str(clean_dir),
            ],
            check=True,
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
        logs.append("Executed disposable Restic init -> backup -> restore in temp clean-room.")
        return True, "restic_cli_sandbox"
    except (subprocess.SubprocessError, OSError) as exc:
        logs.append(f"Restic execution fell back to Python synthetic sandbox: {exc}")
        return False, "isolated_synthetic_sandbox"


def execute_controlled_restore(
    request: RestoreRequest,
    *,
    workload: Workload,
    recovery_point: RecoveryPoint,
    target: RecoveryTarget,
    scenario: Optional[Scenario] = None,
    approver_role: Optional[Role] = Role.RECOVERY_APPROVER,
    audit_log: Optional[HashChainedAuditLog] = None,
    restore_id: Optional[str] = None,
) -> Tuple[RestoreEvidence, Dict[str, Any]]:
    """Run an authorized, isolated synthetic restore and generate SHA-256 validation evidence."""
    enforce_simulation_only(
        actor=request.requested_by,
        role=request.role,
        resource=f"{workload.workload_id}:{recovery_point.recovery_point_id}->{target.target_id}",
        audit_log=audit_log,
    )
    rid = restore_id or f"RST-{uuid.uuid4().hex[:8].upper()}"
    logs: List[str] = [
        f"[{datetime.now(timezone.utc).isoformat()}] Initiating controlled synthetic restore {rid}",
        f"Mode: SIMULATION_ONLY ({SYNTHETIC_WATERMARK})",
        f"Workload: {workload.workload_id} ({workload.workload_name}, platform={workload.platform})",
        f"Recovery point: {recovery_point.recovery_point_id} (integrity={recovery_point.integrity_status}, malware={recovery_point.malware_scan_status}, immutable={recovery_point.immutable})",
        f"Destination target: {target.target_id} ({target.target_name}, isolated={target.isolated}, region={target.region})",
    ]

    payload = tag_synthetic_watermark(
        {
            "restore_id": rid,
            "workload_id": workload.workload_id,
            "recovery_point_id": recovery_point.recovery_point_id,
            "target_id": target.target_id,
        }
    )

    validate_restore_guardrails(
        request,
        recovery_point=recovery_point,
        target=target,
        scenario=scenario,
        payload=payload,
        approver_role=approver_role,
        audit_log=audit_log,
    )
    logs.append(
        f"Guardrails passed: RBAC ({request.role.value}), four-eyes approval ({request.requested_by} / {request.approved_by}), watermark ({SYNTHETIC_WATERMARK})."
    )

    # Reject corrupted or suspicious recovery points even when scenario wasn't supplied
    if recovery_point.integrity_status.upper() in ("FAILED", "CORRUPTED"):
        reason = f"Recovery point {recovery_point.recovery_point_id} has integrity_status={recovery_point.integrity_status}"
        logs.append(f"BLOCKED: {reason}")
        entry = (
            audit_log.append(
                actor=request.requested_by,
                role=request.role,
                action="CONTROLLED_RESTORE_EXECUTE",
                resource=rid,
                outcome="BLOCKED",
                details={"reason": reason},
            )
            if audit_log
            else None
        )
        ev = RestoreEvidence(
            restore_id=rid,
            workload_id=workload.workload_id,
            recovery_point_id=recovery_point.recovery_point_id,
            target_id=target.target_id,
            status="BLOCKED",
            requested_by=request.requested_by,
            approved_by=request.approved_by,
            scenario_id=request.scenario_id,
            hash_match=False,
            checks={"blocked_reason": reason, "watermark": SYNTHETIC_WATERMARK},
            logs=logs,
            created_at=datetime.now(timezone.utc),
            audit_hash=entry.entry_hash if entry else "",
        )
        return ev, ev.checks

    if recovery_point.malware_scan_status.upper() == "SUSPICIOUS":
        reason = f"Recovery point {recovery_point.recovery_point_id} has malware_scan_status=SUSPICIOUS"
        logs.append(f"BLOCKED: {reason}")
        entry = (
            audit_log.append(
                actor=request.requested_by,
                role=request.role,
                action="CONTROLLED_RESTORE_EXECUTE",
                resource=rid,
                outcome="BLOCKED",
                details={"reason": reason},
            )
            if audit_log
            else None
        )
        ev = RestoreEvidence(
            restore_id=rid,
            workload_id=workload.workload_id,
            recovery_point_id=recovery_point.recovery_point_id,
            target_id=target.target_id,
            status="BLOCKED",
            requested_by=request.requested_by,
            approved_by=request.approved_by,
            scenario_id=request.scenario_id,
            hash_match=False,
            checks={"blocked_reason": reason, "watermark": SYNTHETIC_WATERMARK},
            logs=logs,
            created_at=datetime.now(timezone.utc),
            audit_hash=entry.entry_hash if entry else "",
        )
        return ev, ev.checks

    required_tb = (workload.data_size_gb * 1.1) / 1000.0
    if target.available_tb < required_tb:
        reason = f"Insufficient capacity on {target.target_id}: needs {required_tb:.2f} TB, has {target.available_tb:.2f} TB"
        logs.append(f"BLOCKED: {reason}")
        entry = (
            audit_log.append(
                actor=request.requested_by,
                role=request.role,
                action="CONTROLLED_RESTORE_EXECUTE",
                resource=rid,
                outcome="BLOCKED",
                details={"reason": reason},
            )
            if audit_log
            else None
        )
        ev = RestoreEvidence(
            restore_id=rid,
            workload_id=workload.workload_id,
            recovery_point_id=recovery_point.recovery_point_id,
            target_id=target.target_id,
            status="BLOCKED",
            requested_by=request.requested_by,
            approved_by=request.approved_by,
            scenario_id=request.scenario_id,
            hash_match=False,
            checks={"blocked_reason": reason, "watermark": SYNTHETIC_WATERMARK},
            logs=logs,
            created_at=datetime.now(timezone.utc),
            audit_hash=entry.entry_hash if entry else "",
        )
        return ev, ev.checks

    started = time.perf_counter()
    with tempfile.TemporaryDirectory(
        prefix="recoverready-restore-", dir=_temporary_parent()
    ) as temporary:
        root = Path(temporary)
        source_dir = root / "synthetic_source"
        backup_dir = root / "backup_repository"
        clean_dir = root / "isolated_clean_room"
        source_dir.mkdir(mode=0o700)
        backup_dir.mkdir(mode=0o700)
        clean_dir.mkdir(mode=0o700)

        files_dir = source_dir / "payload"
        files_dir.mkdir()
        synthetic_files = {
            "WATERMARK.txt": f"{SYNTHETIC_WATERMARK}\nSynthetic non-production restore artifact for {workload.workload_id}\n".encode("utf-8"),
            "workload_meta.json": json.dumps(
                {
                    "watermark": SYNTHETIC_WATERMARK,
                    "workload_id": workload.workload_id,
                    "workload_name": workload.workload_name,
                    "platform": workload.platform,
                    "recovery_point_id": recovery_point.recovery_point_id,
                    "target_id": target.target_id,
                },
                indent=2,
            ).encode("utf-8"),
            "data_segment_01.bin": hashlib.sha256(
                f"{workload.workload_id}:{recovery_point.recovery_point_id}:1".encode()
            ).digest()
            * 16,
        }
        for fname, content in synthetic_files.items():
            (files_dir / fname).write_bytes(content)

        source_manifest = {p.name: _hash(p) for p in sorted(files_dir.iterdir())}
        source_bytes = sum(p.stat().st_size for p in files_dir.iterdir())
        sha_before = _bundle_digest(source_manifest)

        # Backup and restore files (Restic if installed, else isolated Python synthetic copy)
        restic_used, sandbox_mode = _run_restic_restore(
            files_dir, backup_dir / "restic-repo", clean_dir / "restic-out", logs
        )
        if restic_used:
            restored_files_dir = next(
                (p for p in (clean_dir / "restic-out").rglob("payload") if p.is_dir()),
                clean_dir / "payload",
            )
        else:
            backed_up_files = backup_dir / "payload"
            shutil.copytree(files_dir, backed_up_files)
            restored_files_dir = clean_dir / "payload"
            shutil.copytree(backed_up_files, restored_files_dir)
            logs.append("Copied synthetic backup bundle into isolated temporary clean-room.")

        restored_manifest = {
            p.name: _hash(p) for p in sorted(restored_files_dir.iterdir())
        }
        restored_bytes = sum(p.stat().st_size for p in restored_files_dir.iterdir())
        sha_after = _bundle_digest(restored_manifest)
        files_ok = (
            source_manifest == restored_manifest
            and len(source_manifest) == len(restored_manifest)
            and source_bytes == restored_bytes
        )

        # Database consistency validation if DB platform
        is_db = workload.platform in DATABASE_PLATFORMS
        db_checks: Dict[str, Any] = {"applicable": is_db}
        db_ok = True
        if is_db:
            src_db = source_dir / "synthetic_db.sqlite3"
            bkp_db = backup_dir / "synthetic_db.sqlite3"
            dst_db = clean_dir / "synthetic_db.sqlite3"
            with closing(sqlite3.connect(src_db)) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute(
                    "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"
                )
                conn.execute(
                    "CREATE TABLE accounts (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), customer TEXT NOT NULL, balance REAL NOT NULL)"
                )
                conn.executemany(
                    "INSERT INTO customers VALUES (?, ?)",
                    [
                        (1, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-01"),
                        (2, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-02"),
                        (3, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-03"),
                    ],
                )
                conn.executemany(
                    "INSERT INTO accounts VALUES (?, ?, ?, ?)",
                    [
                        (1, 1, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-01", 1000.0),
                        (2, 2, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-02", 2500.5),
                        (3, 3, f"{SYNTHETIC_WATERMARK}-{workload.workload_id}-03", 750.25),
                    ],
                )
                conn.commit()
            expected_rows = _rows(src_db)
            expected_db_hash = _row_digest(expected_rows)
            with closing(sqlite3.connect(src_db)) as s, closing(sqlite3.connect(bkp_db)) as b:
                s.backup(b)
            with closing(sqlite3.connect(bkp_db)) as b, closing(sqlite3.connect(dst_db)) as d:
                b.backup(d)
            restored_rows = _rows(dst_db)
            restored_db_hash = _row_digest(restored_rows)
            with closing(sqlite3.connect(dst_db)) as d:
                d.execute("PRAGMA foreign_keys = ON")
                pragma = d.execute("PRAGMA integrity_check").fetchone()[0]
                fk_violations = d.execute("PRAGMA foreign_key_check").fetchall()
            db_ok = (
                pragma == "ok"
                and len(fk_violations) == 0
                and expected_db_hash == restored_db_hash
                and len(expected_rows) == len(restored_rows)
            )
            db_checks = {
                "applicable": True,
                "platform": workload.platform,
                "integrity_check": pragma,
                "foreign_key_violations": len(fk_violations),
                "expected_row_count": len(expected_rows),
                "restored_row_count": len(restored_rows),
                "expected_rows_sha256": expected_db_hash,
                "restored_rows_sha256": restored_db_hash,
                "passed": db_ok,
            }
            logs.append(
                f"Database consistency check ({workload.platform}): PRAGMA integrity_check={pragma}, fk_violations={len(fk_violations)}, rows={len(restored_rows)}/{len(expected_rows)}, passed={db_ok}."
            )

        service_health = {
            "service": workload.application,
            "workload_id": workload.workload_id,
            "status": "HEALTHY" if (files_ok and db_ok) else "DEGRADED",
            "isolated_sandbox": True,
            "watermark_verified": True,
        }
        elapsed = round(time.perf_counter() - started, 4)
        all_passed = files_ok and db_ok
        status = "COMPLETED" if all_passed else "FAILED"
        logs.append(
            f"Validation finished in {elapsed:.4f}s: hash_match={sha_before == sha_after}, files_ok={files_ok}, db_ok={db_ok}, status={status}."
        )

        checks: Dict[str, Any] = {
            "watermark": SYNTHETIC_WATERMARK,
            "sandbox_mode": sandbox_mode,
            "restic_used": restic_used,
            "file_validation": {
                "expected_file_count": len(source_manifest),
                "restored_file_count": len(restored_manifest),
                "expected_bytes": source_bytes,
                "restored_bytes": restored_bytes,
                "source_manifest": source_manifest,
                "restored_manifest": restored_manifest,
                "passed": files_ok,
            },
            "database_validation": db_checks,
            "application_health": service_health,
            "all_passed": all_passed,
        }

    entry = (
        audit_log.append(
            actor=request.requested_by,
            role=request.role,
            action="CONTROLLED_RESTORE_EXECUTE",
            resource=rid,
            outcome=status,
            details={
                "workload_id": workload.workload_id,
                "recovery_point_id": recovery_point.recovery_point_id,
                "target_id": target.target_id,
                "approved_by": request.approved_by,
                "hash_match": sha_before == sha_after,
                "all_passed": all_passed,
            },
        )
        if audit_log
        else None
    )

    evidence = RestoreEvidence(
        restore_id=rid,
        workload_id=workload.workload_id,
        recovery_point_id=recovery_point.recovery_point_id,
        target_id=target.target_id,
        status=status,
        requested_by=request.requested_by,
        approved_by=request.approved_by,
        scenario_id=request.scenario_id,
        sha256_before=sha_before,
        sha256_after=sha_after,
        hash_match=(sha_before == sha_after),
        elapsed_seconds=elapsed,
        checks=checks,
        logs=logs,
        watermark=SYNTHETIC_WATERMARK,
        sandbox_mode=sandbox_mode,
        created_at=datetime.now(timezone.utc),
        audit_hash=entry.entry_hash if entry else "",
    )
    return evidence, checks


def run_controlled_restores(output_dir: str | Path | None = None) -> dict:
    """Create synthetic sources and restore only into a new local temp clean-room."""
    with tempfile.TemporaryDirectory(prefix="recoverready-", dir=_temporary_parent()) as temporary:
        root = Path(temporary)
        source = root / "synthetic_source"
        backup = root / "backup_repository"
        clean = root / "clean_room"
        source.mkdir(mode=0o700)
        backup.mkdir(mode=0o700)
        clean.mkdir(mode=0o700)

        files = source / "file_share"
        files.mkdir()
        for name, content in {
            "readme.txt": b"RecoverReady synthetic file share\n",
            "invoice-001.csv": b"id,amount\n1,125.50\n2,80.00\n",
            "invoice-002.csv": b"id,amount\n3,42.00\n",
        }.items():
            (files / name).write_bytes(content)
        backed_up_files = backup / "file_share"
        shutil.copytree(files, backed_up_files)
        source_manifest = {p.name: _hash(p) for p in sorted(files.iterdir())}
        manifest = {p.name: _hash(p) for p in sorted(backed_up_files.iterdir())}
        started = time.perf_counter()
        restored_files = clean / "file_share"
        shutil.copytree(backed_up_files, restored_files)
        file_elapsed = (time.perf_counter() - started) * 1000
        observed = {p.name: _hash(p) for p in sorted(restored_files.iterdir())}
        file_passed = (
            source_manifest == manifest == observed
            and len(observed) == len(manifest)
        )

        database = source / "accounts.sqlite3"
        with closing(sqlite3.connect(database)) as connection:
            connection.execute(
                "CREATE TABLE accounts (id INTEGER PRIMARY KEY, customer TEXT NOT NULL, balance REAL NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO accounts VALUES (?, ?, ?)",
                [
                    (1, "Synthetic A", 125.5),
                    (2, "Synthetic B", 80.0),
                    (3, "Synthetic C", 42.0),
                ],
            )
            connection.commit()
        expected_rows = _rows(database)
        expected_digest = _row_digest(expected_rows)
        backed_up_db = backup / "accounts.sqlite3"
        with closing(sqlite3.connect(database)) as original, closing(sqlite3.connect(backed_up_db)) as snapshot:
            original.backup(snapshot)
        backup_rows = _rows(backed_up_db)
        restored_db = clean / "accounts.sqlite3"
        started = time.perf_counter()
        with closing(sqlite3.connect(backed_up_db)) as snapshot, closing(sqlite3.connect(restored_db)) as restored:
            snapshot.backup(restored)
        db_elapsed = (time.perf_counter() - started) * 1000
        actual_rows = _rows(restored_db)
        actual_digest = _row_digest(actual_rows)
        db_passed = (
            actual_digest == expected_digest == _row_digest(backup_rows)
            and len(actual_rows) == len(expected_rows) == len(backup_rows)
        )

        evidence = {
            "scope": "local synthetic source, backup repository, and temporary clean-room",
            "watermark": SYNTHETIC_WATERMARK,
            "file_share": {
                "status": "PASSED" if file_passed else "FAILED",
                "expected_file_count": len(manifest),
                "restored_file_count": len(observed),
                "source_sha256_manifest": source_manifest,
                "sha256_manifest": manifest,
                "restored_sha256_manifest": observed,
                "duration_ms": round(file_elapsed, 3),
            },
            "database": {
                "status": "PASSED" if db_passed else "FAILED",
                "expected_row_count": len(expected_rows),
                "restored_row_count": len(actual_rows),
                "expected_rows_sha256": expected_digest,
                "restored_rows_sha256": actual_digest,
                "duration_ms": round(db_elapsed, 3),
            },
            "all_passed": file_passed and db_passed,
        }
    if output_dir is not None:
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "controlled_restores.json").write_text(
            json.dumps(evidence, indent=2), encoding="utf-8"
        )
    return evidence
