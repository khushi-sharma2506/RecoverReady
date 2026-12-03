**Recover Ready Hackathon – FAQ**





**Theme**

Data Backup, Recovery and Operational Resilience

**Frequently Asked Questions**

**1. What are we expected to build?**

Build a working **Data Backup & Recovery Simulator** that demonstrates how a workload can be backed up, recovered, and validated after a failure.

The solution should ultimately answer:

**“If our critical system fails today, can we recover it safely, from where, and how quickly?”**

**2. What is a backup?**

A backup is a **safe copy of data** that can be used when the original data is lost, deleted, corrupted, or compromised.

**3. What is recovery?**

Recovery means **bringing back data or an application from a backup** after a failure.

**4. What is RPO?**

**RPO (Recovery Point Objective)** tells us **how much data we can afford to lose.**

**Example:** RPO = 1 hour means we should not lose more than 1 hour of data.

**5. What is RTO?**

**RTO (Recovery Time Objective)** tells us **how quickly the application must be recovered.**

**Example:** RTO = 2 hours means the application should be restored within 2 hours.

**6. What workloads should we support?**

Support at least **three workload categories:**

- Windows or Linux server

- Database, such as PostgreSQL

- VM or Kubernetes/OpenShift workload

**7. What failure scenarios should we support?**

Support at least **five failure scenarios**, such as:

- Accidental file deletion

- Database corruption

- Server/VM failure

- Ransomware

- Kubernetes/OpenShift failure

- Complete site failure

- Network or capacity issues

- Missing credentials

- Dependency failure

**8. What is a recovery point?**

A recovery point is a **backup from a particular point in time.**

For example:

- 10:00 AM backup

- 11:00 AM backup

- 12:00 PM backup

If the 12:00 PM backup is corrupted, the solution may need to select the 11:00 AM backup.

**9. Should the latest backup always be selected?**

No. The latest backup might be **corrupted, infected, failed, or untrusted.**

The solution should select the **latest safe and usable recovery point.**

**10. What is a clean recovery?**

A clean recovery means recovering the application or data into a **safe and trusted environment,** especially after ransomware or another cyberattack.

**11. How many recoveries should we demonstrate?**

Demonstrate at least **two controlled recoveries:**

- One file or VM recovery

- One database or Kubernetes/OpenShift recovery

**12. Does every recovery need to succeed?**

No. A **blocked or failed recovery is acceptable** if the solution clearly explains why it failed and what corrective action is needed.

For example:

**Recovery Blocked**  
Reason: No clean backup available.

or:

**Recovery Delayed**  
Reason: Insufficient target capacity.

**13. Can we hard-code the recovery results?**

**No.** Recovery recommendations should change when inputs change, such as:

- Recovery points

- RPO/RTO

- Available capacity

- Bandwidth

- Backup health

- Dependencies

**14. How do we prove that recovery was successful?**

Use validation evidence such as:

- Checksums or hashes

- File validation

- Database row counts

- Database queries

- Service status

- Application/API checks

- Known test transactions

- Recovery logs and timings

The goal is to prove that the recovered workload is **actually usable,** not simply that a restore job completed.

**15. Can we use real production data?**

**No.** Use only synthetic or approved sanitized data.

Do not use:

- Production systems or credentials

- Customer data

- Employee data

- Confidential information

The prototype should not perform destructive actions or restore anything into production.

**16. Do we need to use a specific programming language?**

No. You can use any suitable technology or framework allowed for the hackathon.

**17. Do we need a user interface?**

A simple web UI is recommended, but the priority is demonstrating a **working end-to-end recovery flow.**

An API or CLI can also be included.

**18. Can we use AI?**

Yes. AI can be used to make the solution smarter and explain recovery decisions.

For example:

“Recovery may fail because the latest clean backup is 6 hours old, while the required RPO is 2 hours.”

However, the underlying recovery calculations and decisions should still be **explainable.**

**19. What should the dashboard show?**

Keep it simple and decision-focused.

**Recovery Status: ☑ READY**

- Latest safe backup: 10:00 AM

- RPO: ☑ Met

- RTO: ☑ Met

- Estimated recovery time: 45 minutes

- Recovery location: Clean environment

- Data validation: Passed

The dashboard should also clearly show **AT RISK** or **BLOCKED** when recovery requirements cannot be met.

**20. What should we demonstrate?**

A simple two-scenario demo works well:

**Scenario 1: Normal Failure**

Server fails → Good backup found → Recovery completed → Validation passed → **RPO/RTO Met ☑**

**Scenario 2: Ransomware**

Latest backup is untrusted → Older clean backup selected → Clean recovery performed → Validation completed → **RTO At Risk ⚠**

**21. What is a backup policy?**

A backup policy defines:

- What workload to protect

- What data to back up

- How often backups run

- What type of backup is used

- How long backups are retained

**22. What are the common backup types?**

- **Full:** Backs up all selected data.

- **Incremental:** Backs up changes since the previous backup.

- **Log:** Captures database transactions and can support **point-in-time recovery.**

**23. What should we submit?**

At minimum:

- Working prototype

- Source code

- README/setup instructions

- Architecture or data-flow diagram

- Synthetic-data scripts

- Test/recovery evidence

- Sample output

- Cleanup instructions

**24. What should we prioritize if we are running out of time?**

Prioritize the **working end-to-end recovery flow:**

**Backup → Failure → Recovery Point Selection → Recovery → Validation → RPO/RTO Result**

Add AI, dashboards, analytics, anomaly detection, and other enhancements only after the core recovery flow works.

**25. What is the most important thing to remember?**

The objective is **not simply to prove that a backup succeeded.**

The solution should demonstrate that:

**The workload can actually be recovered, validated, and made usable within the required RPO and RTO, while clearly identifying any risks or blockers.**
