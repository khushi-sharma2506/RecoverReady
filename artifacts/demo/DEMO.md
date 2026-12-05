<!--
Put your demo video link here. Recommended: an UNLISTED YouTube link or a
Loom link (Google Drive links have caused access problems for reviewers in
past years; avoid them if possible). Keep the video short: 3-5 minutes.

HARD FREEZE: the repo becomes read-only at 06:00 sharp, with no grace period.
Commit this link well before 06:00. Anything not pushed by then, including
this link, is not evaluated.
-->

Demo video: <PASTE-YOUR-LINK-HERE>

## Repeatable 3–5 Minute Demo Walkthrough (SCN002 + Controlled Restore)

1. **Overview & Inventory:** Start the app (`uvicorn src.main:app --host 0.0.0.0 --port 8080` or Docker) and open `http://localhost:8080`. Review the 20 synthetic workloads, 4 targets, and target capacity chart.
2. **Primary Data Center Failure (`SCN002`):** Click **Run SCN002 (Primary DC Failure)** to show India-region targets disabled, dependency waves (`WL009` → `WL003` → `WL001` → `WL020`), and contention on `TGT003` (DR Storage, US).
3. **Backup Intelligence & Dependency Explorer:** Inspect `WL001` / `WL003` trust traces (why skipped points were rejected) and explore the interactive React Flow dependency graph.
4. **What-If Comparison:** Open **What-If Comparison**, raise bandwidth and concurrency slots on `TGT003`, and compare before-vs-after RTO deltas and bottleneck shifts.
5. **Four-Eyes Controlled Restore:** In **Controlled Restore**, submit a restore request as `BackupEngineer`/`AppOwner`, approve as `RecoveryApprover`, and show SHA-256 hash match + SQLite DB integrity validation.
6. **15-Section Reports & Audit Chain:** Open **Reports & Audit**, download the HTML/JSON report, and click **Verify Hash Chain** to prove tamper-evident auditability.
