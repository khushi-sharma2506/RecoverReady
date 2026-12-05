"""Model factories for engine unit tests (kept apart from conftest.py so imports stay unambiguous)."""
from datetime import datetime, timedelta, timezone

from src.models import BackupJob, BackupPolicy, RecoveryPoint, RecoveryTarget, Scenario

INCIDENT = datetime(2026, 11, 25, 18, 3, 40, tzinfo=timezone.utc)


def make_point(pid="RPX1", created=INCIDENT - timedelta(hours=1), integrity="VERIFIED", malware="CLEAN",
               immutable=True, replicated=False, isolated=False, job_id="JOBX1", size=10.0, workload="WLX1"):
    return RecoveryPoint(
        recovery_point_id=pid, workload_id=workload, job_id=job_id, created_time=created, backup_type="Incremental",
        backup_size_gb=size, integrity_status=integrity, malware_scan_status=malware, immutable=immutable,
        replicated=replicated, isolated_copy=isolated,
    )


def make_job(job_id="JOBX1", start=INCIDENT - timedelta(hours=2), end=INCIDENT - timedelta(hours=1),
             status="SUCCESS", target="TGTX1", workload="WLX1"):
    return BackupJob(
        job_id=job_id, workload_id=workload, policy_id="POLX1", start_time=start, end_time=end, status=status,
        backup_type="Incremental", backup_size_gb=10.0, duration_minutes=(end - start).total_seconds() / 60,
        target_id=target,
    )


def make_policy(retention_days=30, interval_hours=24):
    return BackupPolicy(
        policy_id="POLX1", workload_id="WLX1", policy_name="Test", backup_frequency="Daily",
        interval_hours=interval_hours, retention_days=retention_days, backup_type="Incremental",
        full_backup_day="Sunday", encryption_enabled=True, immutability_enabled=True, verification_enabled=True,
        enabled=True,
    )


def make_target(tid="TGTX1", ttype="Disk", region="R1", available_tb=10.0, bandwidth=1000, slots=2,
                isolated=False, enabled=True):
    return RecoveryTarget(
        target_id=tid, target_name=f"{ttype} {tid}", target_type=ttype, region=region, capacity_tb=100.0,
        used_tb=100.0 - available_tb, available_tb=available_tb, bandwidth_mbps=bandwidth,
        concurrent_recoveries=slots, isolated=isolated, immutable=True, enabled=enabled,
    )


def make_scenario(**kw):
    base = dict(scenario_id="SCNX", scenario_name="Test", description="test", scenario_type="ACCIDENTAL_DELETION",
                incident_time=INCIDENT)
    base.update(kw)
    return Scenario(**base)
