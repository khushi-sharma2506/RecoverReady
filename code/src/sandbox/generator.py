"""Deterministic synthetic file and relational-data generator for recovery exercises."""

from __future__ import annotations

import csv
import hashlib
import json
import random
import shutil
import time
from pathlib import Path


MIB = 1024 * 1024
CHUNK = 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_bytes(path: Path, size: int, chunk_factory) -> None:
    with path.open("wb") as stream:
        remaining = size
        while remaining:
            block = chunk_factory()[: min(CHUNK, remaining)]
            stream.write(block)
            remaining -= len(block)


def generate_synthetic_dataset(directory: str | Path, *, total_mb: int, seed: int = 42) -> dict:
    """Create a new synthetic dataset; tests use small MB values, demos may request GB profiles."""
    if total_mb < 1:
        raise ValueError("total_mb must be at least 1")
    root = Path(directory)
    if root.exists() and any(root.iterdir()):
        raise FileExistsError("Destination must be empty to protect existing data")
    root.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    rng = random.Random(seed)

    (root / "README.txt").write_text("RR-SYNTHETIC\nSynthetic recovery exercise data only.\n", encoding="utf-8")
    with (root / "accounts.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["account_id", "label"])
        writer.writerows((i, f"Synthetic Account {i:04d}") for i in range(1, 101))
    with (root / "transactions.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["transaction_id", "account_id", "amount"])
        writer.writerows((i, (i % 100) + 1, i * 0.25) for i in range(1, 501))
    (root / "change_activity.json").write_text(json.dumps({
        "watermark": "RR-SYNTHETIC", "seed": seed,
        "events": [
            {"revision": 1, "action": "initial load", "rows": 100},
            {"revision": 2, "action": "synthetic transactions", "rows": 500},
        ],
    }, indent=2), encoding="utf-8")

    fixed = sum(p.stat().st_size for p in root.iterdir())
    target = total_mb * MIB
    if target <= fixed + 4:
        raise ValueError("Requested dataset is too small for its structured records")
    remaining = target - fixed
    duplicate_size = remaining // 4
    random_size = remaining // 4
    compressible_size = remaining - 2 * duplicate_size - random_size
    repeated = (b"RR-SYNTHETIC|compressible-recovery-block\n" * (CHUNK // 39 + 1))[:CHUNK]
    _write_bytes(root / "compressible.bin", compressible_size, lambda: repeated)
    _write_bytes(root / "random.bin", random_size, lambda: rng.randbytes(CHUNK))
    _write_bytes(root / "duplicate-a.bin", duplicate_size, lambda: rng.randbytes(CHUNK))
    shutil.copyfile(root / "duplicate-a.bin", root / "duplicate-b.bin")

    files = {
        p.name: {"bytes": p.stat().st_size, "sha256": _sha256(p)}
        for p in sorted(root.iterdir()) if p.is_file()
    }
    manifest = {
        "watermark": "RR-SYNTHETIC", "seed": seed, "requested_mb": total_mb,
        "payload_bytes": sum(entry["bytes"] for entry in files.values()),
        "account_rows": 100, "transaction_rows": 500,
        "relation": "transactions.account_id references accounts.account_id",
        "files": files,
        "generation_seconds": round(time.perf_counter() - started, 3),
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify_synthetic_dataset(directory: str | Path) -> dict:
    root = Path(directory)
    started = time.perf_counter()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("watermark") != "RR-SYNTHETIC":
        raise ValueError("Synthetic watermark missing")
    expected_names = set(manifest["files"])
    actual_names = {path.name for path in root.iterdir() if path.is_file()} - {"manifest.json"}
    if expected_names != actual_names or any(Path(name).name != name for name in expected_names):
        raise ValueError("Manifest file inventory mismatch")
    if sum(entry["bytes"] for entry in manifest["files"].values()) != manifest["payload_bytes"]:
        raise ValueError("Manifest payload size mismatch")
    for name, expected in manifest["files"].items():
        path = root / name
        if path.stat().st_size != expected["bytes"] or _sha256(path) != expected["sha256"]:
            raise ValueError(f"Manifest mismatch: {name}")
    with (root / "accounts.csv").open(newline="", encoding="utf-8") as stream:
        accounts = list(csv.DictReader(stream))
    with (root / "transactions.csv").open(newline="", encoding="utf-8") as stream:
        transactions = list(csv.DictReader(stream))
    account_ids = {row["account_id"] for row in accounts}
    if len(accounts) != manifest["account_rows"] or len(transactions) != manifest["transaction_rows"]:
        raise ValueError("Structured row count mismatch")
    if any(row["account_id"] not in account_ids for row in transactions):
        raise ValueError("Synthetic referential-integrity rule failed")
    if manifest["files"]["duplicate-a.bin"]["sha256"] != manifest["files"]["duplicate-b.bin"]["sha256"]:
        raise ValueError("Duplicate-content marker failed")
    return {"verified": True, "file_count": len(manifest["files"]),
            "account_rows": len(accounts), "transaction_rows": len(transactions),
            "verification_seconds": round(time.perf_counter() - started, 3)}
