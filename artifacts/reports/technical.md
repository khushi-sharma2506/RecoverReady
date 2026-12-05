# RecoverReady Technical Report

Status: **AT_RISK** | Workload: WL001 | Scenario: SCN001

Recovery point: RP00002; target: TGT004

RPO met: False; RTO met: False

## Recovery sequence

WL012 → WL009 → WL003 → WL001

## Risks

- RPO exceeded: 1440.0 > 15.0 minutes
- RTO exceeded: 68.7 > 60.0 minutes

## Corrective actions

- Increase backup frequency or reduce the required data-loss window.
- Increase effective bandwidth, restore throughput, or recovery concurrency.

## Timing model

```json
{
  "queue_minutes": 2.5,
  "retrieval_minutes": 2.0,
  "transfer_minutes": 20.2,
  "restore_processing_minutes": 24.0,
  "dependency_wait_minutes": 15.0,
  "validation_minutes": 5.0,
  "estimated_rto_minutes": 68.7,
  "effective_bandwidth_mbps": 300.0,
  "transfer_volume_gb": 44.39,
  "required_capacity_gb": 1200.0
}
```

## Assumptions

- Synthetic simulation only; no production restore is performed.
- Each recovery point is treated as restorable; incremental chain metadata is not supplied.
- Queue delay = 5 minutes / concurrent slots; retrieval = 2 minutes; processing = 50 GB/minute.
- Dependency wait = 5 minutes per prerequisite; validation = 5 minutes.
- Transfer volume is the selected point size; destination capacity uses full workload size.

## Controlled restore evidence

```json
{
  "scope": "local synthetic source, backup repository, and temporary clean-room",
  "file_share": {
    "status": "PASSED",
    "expected_file_count": 3,
    "restored_file_count": 3,
    "source_sha256_manifest": {
      "invoice-001.csv": "7970d9017e7ace775ba8c3e7e4cb5f8f89d36ac69432204397490da461384ee1",
      "invoice-002.csv": "350d1e3bd53ede26e707fec87dcd4962ab2f8b89a9216cd8f4a7e31b1722bc85",
      "readme.txt": "ad30900ca2a9411b4b51ff81255a325a4219aa05f58bdc8264a3136ea3b422b0"
    },
    "sha256_manifest": {
      "invoice-001.csv": "7970d9017e7ace775ba8c3e7e4cb5f8f89d36ac69432204397490da461384ee1",
      "invoice-002.csv": "350d1e3bd53ede26e707fec87dcd4962ab2f8b89a9216cd8f4a7e31b1722bc85",
      "readme.txt": "ad30900ca2a9411b4b51ff81255a325a4219aa05f58bdc8264a3136ea3b422b0"
    },
    "restored_sha256_manifest": {
      "invoice-001.csv": "7970d9017e7ace775ba8c3e7e4cb5f8f89d36ac69432204397490da461384ee1",
      "invoice-002.csv": "350d1e3bd53ede26e707fec87dcd4962ab2f8b89a9216cd8f4a7e31b1722bc85",
      "readme.txt": "ad30900ca2a9411b4b51ff81255a325a4219aa05f58bdc8264a3136ea3b422b0"
    },
    "duration_ms": 64.032
  },
  "database": {
    "status": "PASSED",
    "expected_row_count": 3,
    "restored_row_count": 3,
    "expected_rows_sha256": "263b5e26bd2b99a436de71e940071b018eeea44c2031fe9b3626f9a81257388c",
    "restored_rows_sha256": "263b5e26bd2b99a436de71e940071b018eeea44c2031fe9b3626f9a81257388c",
    "duration_ms": 49.297
  },
  "all_passed": true
}
```
