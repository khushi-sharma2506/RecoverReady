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

1. **Overview & Inventory:** Start the app (from `code/`: `uvicorn src.main:app --host 0.0.0.0 --port 8080`, or Docker) and open `http://localhost:8080`. The **Overview** tab shows the 20 synthetic workloads and 4 recovery targets; the **Recovery targets** tab lower on the page shows each target's capacity.
2. **Primary Data Center Failure (`SCN002`):** Open **Simulate**, pick **Primary Data Center Failure** and click **Run simulation**. The 10-step walkthrough (auto-play, or use the arrow keys) shows the India region down, 8 affected workloads, dependency waves (wave 1: `WL003`, `WL005`, `WL008`, `WL009` → wave 2: `WL001`, `WL002`, `WL004` → wave 3: `WL020`), the critical path `WL003` → `WL001` → `WL020`, and contention on `TGT003` (Disaster Recovery Site), where 8 recoveries share 4 slots and 800 Mbps.
3. **Backup Trust & Dependencies:** In **Backup trust**, select `WL001` / `WL003` and open a recovery point to see its rule trace (why skipped points were rejected). In **Dependencies**, hover a workload in the graph to trace its links and select it for details.
4. **What-if Lab:** Set the role (top right) to **Backup engineer** or **Application owner**; recovery approvers can only view this page. Open **What-if lab**, choose `SCN002`, turn on **Bandwidth** and **Parallel recoveries**, apply them to `TGT003`, and compare the before/after RTO per workload and the bottleneck before and after.
5. **Four-Eyes Controlled Restore:** In **Controlled restore**, as a **Backup engineer** or **Application owner**, pick `SCN002`, a workload and a point that passes the trust rules, then click **Request approval**. Change **Acting as** to a different name and the role to **Recovery approver**, click **Review** on the request, then **Approve and run in sandbox**. The evidence shows the SHA-256 hash match and the SQLite integrity check.
6. **15-Section Reports & Audit Chain:** Open **Reports & audit**, select the run, and export the report (PDF via print, HTML, Markdown, JSON, workload CSV, or copy the summary). On the **Audit trail** tab, click **Verify chain now** (backup engineer or recovery approver) to prove tamper-evident auditability.
