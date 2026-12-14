# Architecture decision handbook

Start with a concrete outcome and follow the workflow from trigger through decisions and writes to acknowledgment and recovery. Ask who can act, where state changes, what happens on failure or repeat delivery, and which uncertainty could change the recommendation. Choose questions by the risks encountered on that path. Curriculum tags are internal routing labels, not citations or user-facing terminology.

**Example: How does a support ticket get closed?** Follow the agent or user action through the authorization decision, closing write, confirmation, and retry. If older mobile clients use that path, check their contract. If a model can act, check the approval and data boundaries. If one closure fans out into many follow-up calls, trace their cost and failure behavior. Apply only the questions the workflow warrants; this is an example, not a required review topic.

## Runtime and capacity (M0)
Identify where code actually runs: browser, request process, database, or worker. Distinguish CPU time from I/O wait and identify what contends for a resource. Check limits, batching, and retries. A large fixture is not a load test: measure representative payloads, memory, tail latency, and errors. If work must outlive the request or client, design for durable execution even if throughput is low.

## Network and delivery (M1)
Trace client, edge, application, and upstream hops. Separate routing, TLS, caching, and authorization. For cache claims, identify key, scope, freshness, and invalidation; consider login and tenant changes. For retries, distinguish intended server effect from the response sent on each attempt.

## Identity and trust (M2)
Map identity verification separately from access enforcement. Check tenant membership and resource ownership on reads and writes, regardless of UI visibility. Distinguish token decoding, signature validation, expiry, and revocation. Separate device-bound from synced credentials and public client configuration from privileged credentials.

## Data and invariants (M3)
Name the business invariant and identify its enforcement boundary. Trace transactions, access policies, concurrent writes, and shared-state protection. A transaction alone does not prove a concurrency invariant: name the mechanism that prevents competing writes, such as an atomic revision check, a locking strategy, a database constraint, or serializable isolation with retries. Consistent lock ordering reduces deadlocks; it is not a general guarantee. For indexing decisions, seek query plans or measurements. For migrations, verify compatibility and recovery.

## Web rendering and caching (M4)
Map browser and server execution. Treat route guards as one layer, not proof of downstream authorization. Separate request-local deduplication from persistent and client caching; do not assume arbitrary SDK calls are automatically deduplicated. Check the framework version and configuration before making caching claims.

## Operations and distributed systems (M5)
Compare operational cost against the failure being solved. For jobs, define ownership, retry safety, visibility, and recovery. For real-time systems, identify the authoritative state owner, ordering and reconnect rules, and what becomes durable. Observability configuration is not proof of coverage; documented recovery is not proof of a successful restore.

If the workflow uses a queue, trace three boundaries:

- **Acceptance and routing:** Distinguish broker confirmation from routing to the intended queue and from processing. Check how the producer detects unroutable messages.
- **Completion and redelivery:** Check when acknowledgment occurs relative to the durable result. An early acknowledgment can lose work; a retry after a side effect can repeat it. Protect the actual effect with a stable operation ID, including external calls where applicable.
- **Failure handling:** Trace rejection, expiry, and exhausted retries to their actual destination. Verify the exchange, binding, and queue where applicable, plus monitoring and safe replay. A dead-letter setting alone does not prove failed work is preserved.

## Change and delivery (M6)
Keep what already meets requirements. Separate reversible decisions from data, ownership, and contract changes. Prefer bounded changes with validation over speculative rewrites. State who owns the new operational burden and what evidence would justify taking it on.

## Follow the risk along the workflow

Use the questions below only when the named condition occurs in the workflow. Carry the evidence back to the outcome and show which risk should be addressed first.

### If the workflow crosses client versions or runs offline
- Identify supported client builds and the API contracts they actually use. Check removed fields, stricter validation, enum changes, and rollout order against older clients. Use contract tests or a supported-client matrix; do not infer backward compatibility from the latest client.
- If clients write offline, trace queued writes from local storage to server acknowledgment. Identify stable operation IDs, replay ordering, and what happens after reconnect or partial success. Check that the server revalidates permissions and preserves business invariants.
- Define conflict behavior per operation. Prefer revision checks or an explicit merge/conflict rule; do not assume last write wins is acceptable for consequential updates. Validate stale edits, deletes, duplicate delivery, and recovery from interrupted sync.
- Choose the smallest compatibility strategy that fits the supported clients: additive responses first, a compatibility window or versioned endpoint if a breaking change cannot be avoided.

### If the workflow calls a model or delegates an action
- Trace the end-to-end time budget across the gateway, model, streaming, and tool calls. Define what happens on cancellation, timeout, partial output, and retry. Move execution to a durable job only if it must outlive the request or the measured workload warrants it.
- Treat model output as untrusted input. Validate structure and business rules; enforce authorization outside the model and require approval for consequential actions. Make retries safe against repeating side effects.
- Follow sensitive data into provider requests, tools, and logs. Send only approved, necessary fields and verify retention, logging, and provider configuration before claiming privacy controls are effective.
- Bound tokens, tool calls, attempts, and concurrency. Measure cost per business task, completion quality, and failure or fallback behavior on representative inputs before recommending a larger model or more complex workflow.

### If one action fans out or consumes shared resources
- Trace one business action through request fan-out, retries, scheduled work, and external calls. Compare idle and peak usage; do not estimate spend from request counts alone.
- Check database connection pressure across concurrent instances and workers. Compare the existing pool and deployment behavior to the database connection budget before recommending more concurrency or a pooler.
- Account for logs, retention, storage operations, and data egress by source and destination. Use measured volumes and applicable rates; report missing rates separately from verified usage and avoid invented savings.
- Prefer reversible controls such as bounded fan-out, retries, log volume, or data movement. Validate cost per completed task together with latency, reliability, and connection headroom before changing architecture.
