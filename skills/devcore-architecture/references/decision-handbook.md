# Architecture decision handbook

Start with a concrete outcome and follow the workflow from trigger through decisions and writes to acknowledgment and recovery. Ask who can act, where state changes, what happens on failure or repeat delivery, and which uncertainty could change the recommendation. Choose questions by the risks encountered on that path. Curriculum tags are internal routing labels, not citations or user-facing terminology.

**Example: How does a support ticket get closed?** Follow the agent or user action through the authorization decision, closing write, confirmation, and retry. If older mobile clients use that path, check their contract. If a model can act, check the approval and data boundaries. If one closure fans out into many follow-up calls, trace their cost and failure behavior. Apply only the questions the workflow warrants; this is an example, not a required review topic.

## Runtime and capacity (M0)
Identify where code actually runs: browser, request process, database, or worker. Distinguish CPU time from I/O wait and identify what contends for a resource. Check limits, batching, and retries. A large fixture is not a load test: measure representative payloads, memory, tail latency, and errors. If work must outlive the request or client, design for durable execution even if throughput is low.

## Network and delivery (M1)
Trace client, edge, application, and upstream hops. Separate routing, TLS, caching, and authorization. For cache claims, identify key, scope, freshness, and invalidation; consider login and tenant changes. Never treat an unbacked cache as a durable source of truth: check eviction policy, cold-start or stampede load on the backing store during cache flushes or failover, and blocking full-keyspace scans (such as Redis `KEYS *`). For retries, distinguish intended server effect from the response sent on each attempt.

## Identity and trust (M2)
Map identity verification separately from access enforcement. Check tenant membership and resource ownership on reads and writes, regardless of UI visibility. Distinguish an active authorization or cross-tenant bypass (reachable through a privileged or policy-bypassing client or missing downstream policy) from a defense-in-depth gap where an authoritative database or service policy still blocks unauthorized access—do not overstate a blocked defense-in-depth gap as a confirmed exposure. Distinguish token decoding, signature validation, expiry, and revocation. When credentials attach automatically (such as browser cookies), verify state-changing `Origin`/CSRF protections and reject wildcard or unvalidated reflected origins on credentialed CORS; separate device-bound from synced credentials, public client configuration from privileged credentials, and one-way credential hashing from reversible encryption (KMS or envelope encryption) when customer API keys, OAuth tokens, or webhook secrets must be stored for outbound use.

## Data and invariants (M3)
Name the business invariant and identify its enforcement boundary. Trace transactions, access policies, concurrent writes, and shared-state protection. A transaction alone does not prove a concurrency invariant: name the mechanism that prevents competing writes, such as an atomic revision check, a locking strategy, a database constraint, or serializable isolation with retries. Consistent lock ordering reduces deadlocks; it is not a general guarantee. For indexing decisions, seek query plans or measurements. For migrations, verify compatibility and recovery.

## Web rendering and caching (M4)
Map browser and server execution. Treat route guards as one layer, not proof of downstream authorization. Separate request-local deduplication from persistent and client caching; do not assume arbitrary SDK calls are automatically deduplicated. Check the framework version and configuration before making caching claims.

## Operations and distributed systems (M5)
Compare operational cost against the failure being solved. For jobs and queues, define ownership, routing, retry safety, visibility, and recovery. For real-time systems, identify the authoritative state owner, ordering and reconnect rules, and what becomes durable. Observability configuration is not proof of coverage: verify that correlation or trace IDs cross request, queue, and external-call boundaries, that decisions use tail latency, error rates, queue age, and resource saturation rather than averages, and that logs or traces do not emit credentials, tokens, or unnecessary personal data. Documented recovery is not proof of a successful restore.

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

### If the workflow uses a message broker, queue, or event stream
- Match the delivery model to the requirement before adding infrastructure: acknowledge-and-delete queues fit task distribution and selective routing, while retained append-only logs or streams fit replay and independent offset readers. Separate competing workers sharing one queue from independent consumers that each need their own durable queue so one backlog or retry loop does not stall unrelated work.
- Distinguish broker confirmation from routing to every intended consumer and from processing. Check how the producer detects unroutable messages, and trace exchange types and binding patterns (such as single-segment `*` versus multi-segment `#` topic wildcards): a message matched by a broad audit or catch-all binding will not trigger an unroutable error even when a narrower consumer binding silently misses a new routing key shape.
- Do not infer queue availability from cluster replica counts alone. Verify whether a queue lives on a single node or replicates across a quorum, and check majority math: a two-node quorum loses majority on a single node failure, while a leader failover briefly pauses delivery, drops in-flight connections, and redelivers unacknowledged work.
- Check when acknowledgment occurs relative to the durable result and bound queue growth and retries. Early acknowledgment can lose work; retry or failover redelivery after a side effect can repeat it unless protected by a stable operation ID across database writes and external calls. Verify prefetch or concurrency limits, message TTL and max-length overflow behavior, bounded or delayed retries instead of immediate `requeue` loops on poison messages, and a declared dead-letter exchange, binding, durable destination queue, and safe replay path.
- For partitioned event streams (such as Apache Kafka, Redpanda, or JetStream), verify partition keys and consumer-group parallelism: ordering holds only within a single partition, and active concurrency within one consumer group cannot exceed the topic's partition count (extra workers sit idle). A missing or random partition key breaks per-entity lifecycle ordering, whereas keying on a single dominant tenant creates a hot-partition bottleneck.
- Do not infer stream durability from replication factor alone: verify `acks=all` (or `-1`) alongside `min.insync.replicas` so leader failover cannot drop acknowledged records, and remember that broker-internal "exactly-once" transactions do not prevent duplicate side effects in external APIs or separate databases without idempotency. Check offset commit order (`enable.auto.commit` advances offsets before processing finishes and loses work on crash), keep per-poll execution below `max.poll.interval.ms` so slow downstream calls do not trigger rebalance storms and duplicate batch replay, route malformed or exhausted records to a dead-letter topic before committing offsets so one poison event cannot block an entire partition (head-of-line blocking), and store large binaries in object storage via claim-check references.

### If the workflow calls external services or receives webhooks
- Verify inbound webhook signatures over the exact raw request bytes (before parsing or re-serializing) using constant-time comparison, and enforce a timestamp or replay window.
- Separate fast webhook acknowledgment from slow downstream work by persisting accepted events durably before returning `2xx` so provider timeouts do not trigger retry storms. Guard against duplicate and out-of-order deliveries with a stable event ID and state or revision checks rather than assuming events arrive once or in sequence.
- Set explicit connect, read, and end-to-end deadlines on every outbound HTTP, RPC, or SDK call so a stalled upstream cannot exhaust worker pools or connections. Retry only idempotent operations (or pass a stable idempotency key), bound attempts with jittered exponential backoff, and honor upstream rate limits and `Retry-After` headers.
- Isolate slow or failing dependencies with concurrency caps, bulkheads, or circuit-breaking and graceful degradation so one external outage does not stall unrelated workflows. Propagate correlation IDs across retries and external hops while stripping secrets, authorization headers, and raw sensitive payloads from error logs and traces.
- If an outbound request's target URL or host can be influenced by a user, tenant configuration (such as custom webhook endpoints or URL imports), or model tool, restrict schemes and ports and block private, loopback, link-local, and cloud-metadata IP ranges (`127.0.0.0/8`, RFC1918/ULA, `169.254.169.254`) after DNS resolution and across redirects (`SSRF` boundary).

### If the workflow accepts untrusted files
- Enforce byte-size, item-count, and server-side content-type limits before buffering uploads in application memory; generate storage keys server-side rather than from raw client filenames, and verify tenant and resource authorization before issuing short-lived download URLs.
- Prevent user-uploaded files from executing as active content in the application's origin (serve downloads with safe `Content-Disposition: attachment` or from an isolated, non-credentialed media domain so HTML/SVG uploads cannot execute scripts under session cookies).
