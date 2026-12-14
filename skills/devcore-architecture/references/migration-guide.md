# Migration and redesign

Follow the affected user workflow and its data. Use only the parts of this guide that matter for the handoff.

1. **Choose the smallest transition.** Compare a rehearsed maintenance window with a gradual handoff (such as a strangler migration, replacing one workflow or cohort at a time). Use a live migration only when the downtime or continuity requirement justifies it. Preserve contracts that old clients still depend on.
2. **Name the source of truth.** For each phase, say which system may accept writes and which serves reads. Prefer one authoritative writer per record or cohort. If both stores must be updated, define durable change delivery, ordering, retry and deduplication, and how to detect and repair divergence. Independent dual writes are not atomic.
3. **Prove readiness before cutover.** Define backfill progress and a cutoff, catch up changes made during the copy, and reconcile data and business invariants before switching ownership. Set explicit go/no-go checks for the workflow, including accepted writes, unresolved mismatches, and lag. Rehearse recovery with representative data.
4. **Define the rollback boundary.** A traffic reversal is only safe while the old system can honor all accepted changes. Once the new system has accepted writes, do not send affected writes to the old system blindly or restore an older backup over newer state. Fence or pause affected writes as needed, preserve and reconcile accepted changes, and prevent replayed side effects. Roll back only after a verified reverse sync or replay into a compatible, caught-up legacy system. If that cannot be proved, keep the new system authoritative and repair forward, or pause the affected workflow if it cannot run safely.

Report the immediate containment step, the evidence needed to resume writes, and the point after which rollback requires data recovery. A tested recovery path is stronger evidence than a routing toggle or a documented backup.
