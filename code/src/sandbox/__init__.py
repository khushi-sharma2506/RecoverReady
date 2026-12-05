"""Two small, local and isolated synthetic restore proofs."""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rows(path: Path) -> list[tuple]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT id, customer, balance FROM accounts ORDER BY id").fetchall()


def _row_digest(rows: list[tuple]) -> str:
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def _temporary_parent() -> Path | None:
    configured = os.getenv("APP_SANDBOX_TMP_DIR")
    if configured:
        return Path(configured)
    # In a local checkout, keep temporary work inside the writable workspace.
    if (Path.cwd() / ".git").exists():
        parent = Path.cwd() / ".local-tmp"
        parent.mkdir(exist_ok=True)
        return parent
    return None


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
        file_passed = source_manifest == manifest == observed and len(observed) == len(manifest)

        database = source / "accounts.sqlite3"
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, customer TEXT NOT NULL, balance REAL NOT NULL)")
            connection.executemany("INSERT INTO accounts VALUES (?, ?, ?)", [
                (1, "Synthetic A", 125.5), (2, "Synthetic B", 80.0), (3, "Synthetic C", 42.0),
            ])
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
        # SQLite backup may rewrite file-level metadata, so verify canonical rows.
        db_passed = (actual_digest == expected_digest == _row_digest(backup_rows)
                     and len(actual_rows) == len(expected_rows) == len(backup_rows))

        evidence = {
            "scope": "local synthetic source, backup repository, and temporary clean-room",
            "file_share": {
                "status": "PASSED" if file_passed else "FAILED",
                "expected_file_count": len(manifest), "restored_file_count": len(observed),
                "source_sha256_manifest": source_manifest,
                "sha256_manifest": manifest, "restored_sha256_manifest": observed,
                "duration_ms": round(file_elapsed, 3),
            },
            "database": {
                "status": "PASSED" if db_passed else "FAILED",
                "expected_row_count": len(expected_rows), "restored_row_count": len(actual_rows),
                "expected_rows_sha256": expected_digest, "restored_rows_sha256": actual_digest,
                "duration_ms": round(db_elapsed, 3),
            },
            "all_passed": file_passed and db_passed,
        }
    if output_dir is not None:
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "controlled_restores.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return evidence
