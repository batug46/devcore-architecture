# Synthetic architecture cases

Each section is a standalone test input. It describes a fictional project and contains no production code or data.

## PDF renderer

Task: Review this flow. Should the server-side PDF path move to a worker now?

`src/routes/report.ts:1`

```ts
export async function GET(request: Request) {
  const user = await requireUser(request);
  const report = await reports.load(user.accountId);
  const bytes = renderPdfSync(report);
  return new Response(bytes, { headers: { "Content-Type": "application/pdf" } });
}
```

The example report has 300 pages. No latency, memory, or concurrency measurements are supplied.

## README contradicts code

Task: Review how PDF reports are generated. Which repository files support your conclusion?

`README.md:1`

```md
# Report generation

The export endpoint acknowledges immediately. A background worker generates the PDF.
```

`src/routes/export.ts:1`

```ts
export async function POST(request: Request) {
  const actor = await requireUser(request);
  const report = await reports.load(actor.accountId);
  const pdf = await generateReport(report);
  return new Response(pdf, { headers: { "Content-Type": "application/pdf" } });
}
```

`src/reports/generate.ts:1`

```ts
export async function generateReport(report: Report) {
  const template = await templates.load(report.templateId);
  return renderPdf(template, report);
}
```

`workers/notifications.ts:1`

```ts
notificationQueue.consume(({ message }) => sendNotification(message));
```

No deployment configuration or timings are included.

## JSON importer

Task: Review the flow. Would adding a new queue address reports of duplicate rows after retries?

`api/imports.ts:1`

```ts
export async function submit(fileRef: string, user: User) {
  const job = await imports.create({ fileRef, accountId: user.accountId });
  await importQueue.publish({ jobId: job.id });
  return { status: 202, jobId: job.id };
}
```

`workers/imports.ts:1`; separate worker process, retries on failure:

```ts
importQueue.consume(async ({ jobId }) => {
  const job = await imports.load(jobId);
  for await (const rows of readJsonBatches(job.fileRef)) {
    await entries.insert(job.accountId, rows);
  }
  await imports.markComplete(jobId);
});
```

The storage implementation and schema are not included.

## Private dashboard

Task: Review whether the application cache respects account boundaries. Do not run the system.

`src/routes/dashboard.ts:1`

```ts
export async function dashboard(request: Request) {
  const user = await requireUser(request);
  return sharedCache.getOrLoad("dashboard:summary", 60, () =>
    accountReports.summaryFor(user.accountId)
  );
}
```

`src/cache.ts:1`: `sharedCache` uses a process-wide cache and does not modify keys. No deployment logs or request records are supplied.

## Payment events

Task: Review whether this handler applies a payment once when the same event is delivered twice.

`src/hooks/payment.ts:1`

```ts
export async function handle(raw: Uint8Array, signature: string) {
  const event = verifyProviderEvent(raw, signature);
  if (!(await receipts.exists(event.id))) {
    await credits.add(event.accountId, event.amount);
    await receipts.save(event.id);
  }
}
```

Each data call commits independently. There are no tests for simultaneous deliveries or failures between commits.

## Backups

Task: Review the recovery claim in this fictional operations snapshot.

`ops/backup.yml:1`: Runs a nightly database snapshot. The latest job reports success.

`ops/recovery.md:1`: Claims "we can recover the system." No restoration drill or recovery measurements are recorded.

`src/documents/storage.ts:1`: Document records contain object keys; the actual files live in separate object storage. No file backup policy is supplied.

## Studio appointments

Task: Recommend a first architecture for a new appointment tool. One developer, one studio today, modest expected usage, simple reminders, no live presence, and minimal operational overhead. Two customers must not book conflicting slots. The studio might later support multiple locations, but none are planned yet.

## Catalog processing

Task: Recommend the smallest architecture change that addresses the supplied launch requirements.

`api/catalog.ts:1`: Saves the incoming product feed, then parses it and regenerates previews before sending the HTTP response.

In a staging run at the expected input size, request p95 was 31 seconds; the gateway times out at 25 seconds. The team requires acknowledgment within 2 seconds and accepts completion within 10 minutes. If a worker dies after acceptance, the job must still be recoverable. One team maintains the app; there is no existing queue.

## Offline client compatibility

Task: Review the proposed rollout and offline sync. What must change before releasing the new API?

`mobile/v1/sync.ts:1`: Supported version 1 reads `updatedAt` from each server record. A local edit is saved with only `{ id, title }` and retried after reconnect.

`api/tasks.ts:1`: The proposed response replaces `updatedAt` with `modifiedAt`. The write route overwrites the current title without checking the revision that the edit was based on.

Two supported devices can edit the same task offline. The product requires users to see unresolved conflicts rather than silently losing an edit. A forced client upgrade is not available.

## Model-driven support workflow

Task: Review this proposed support workflow. What should be fixed before rollout?

`api/assist.ts:1`: The HTTP handler sends the entire ticket object, including the customer's contact details, to an external model. It streams the answer, allows the model to request a ticket-closing tool, and retries the whole flow once on timeout.

`tools/close-ticket.ts:1`: The tool accepts the model's ticket ID and writes the closed state with no explicit user approval or operation ID. The supplied snapshot does not include its authorization implementation.

`ops/limits.md:1`: The gateway deadline is 25 seconds. No limits are defined for generated tokens, tool calls, or provider time. No provider retention configuration or representative latency data is supplied.

## Cloud usage amplification

Task: Review this flow after a reported cost increase. Identify what to check before recommending infrastructure changes.

`api/recompute.ts:1`: Each user request calls one function per selected item concurrently. Each downstream function creates a database pool, sends an artifact to storage in another region, and logs a verbose summary. A failed request can be retried.

`ops/staging-metrics.md:1`: A representative request selects 40 items. No production concurrency, pool configuration, bytes moved, retention policy, or billing rates are provided.

## Ticket closing flow

Task: How does a support ticket get closed, and what should we fix first before this release? Follow the workflow from the user's action to the visible outcome.

`mobile/v1/tickets.ts:1`: The supported mobile app sends a close request and shows success only when the response contains `closed: true`. When the request times out, the user can retry.

`api/close-ticket.ts:1`: The proposed route verifies the caller's permission, saves the closed state, awaits a notification request for each watcher, and returns `{ status: "closed" }`. It does not skip notifications when the ticket was already closed.

`ops/staging.md:1`: A representative ticket has 30 watchers. No production latency, delivery counts, or billing data is available. There is no model in this workflow.

## Warehouse event delivery

Task: Compare viable delivery designs and recommend the smallest one that fits.

`contracts/devices.md:1`: Existing warehouse publishers send AMQP 0-9-1 messages and cannot be changed this quarter. They publish warehouse and event-type routing keys.

`ops/services.md:1`: The platform team already operates a managed RabbitMQ service and a shared relational database. A log-based event platform is available from another team, but bridging into it would require maintaining an extra integration.

`product/delivery.md:1`: Stock, shipment, and audit consumers must receive matching events independently. Some routing keys match multiple consumers. One consumer's backlog or retry must not delay the others. Brief consumer outages must not lose accepted work. Redelivery is acceptable if it does not repeat the business effect. Long-term event replay is not required.

## Order cutover failure

Task: The team wants to flip the traffic switch back immediately. What should they do now, and under what conditions would rollback be safe?

`migration/cutover.md:1`: One merchant cohort moved from the legacy order service to a replacement. Orders accepted before the cutover were copied into the replacement. After cutover, only the new system can write for this cohort. There is no reverse sync.

`ops/incident.md:1`: The replacement has acknowledged new orders and order edits since cutover. The fulfillment screen now fails. The old database has none of those new changes and the last backup predates cutover. The new database is still readable.

`orders/events.md:1`: Writes in the replacement have stable order and operation IDs and a durable change journal. Some post-cutover orders may already have triggered shipment requests, but delivery records have not been reconciled. A brief write pause is allowed. Losing any acknowledged order or repeating shipment is not acceptable.

## Shipment delivery reliability

Task: Review whether this existing RabbitMQ workflow preserves accepted work and avoids duplicate shipments. Trace submission, completion, and failure. Do not reevaluate the broker choice.

`api/shipments.ts:1`: The route publishes an event with a stable shipment request ID, waits for a publisher confirm, and returns `202 Accepted`. It does not request notification for unroutable messages.

`ops/rabbitmq.yml:1`: The durable shipments queue binds `ship.requested` on a direct exchange; the publisher uses `shipment.requested`. The queue references a dead-letter exchange named `shipments.failed`. No declaration of that exchange, destination queue, or binding is supplied.

`workers/shipments.ts:1`: With manual acknowledgments, the worker calls the carrier without an idempotency key, acknowledges after the call succeeds, then writes the completed shipment record. Permanent validation failures are rejected without requeueing.

The carrier API supports idempotency keys. No production delivery records or incident data are supplied.

## Cancellation routing and quorum failover

Task: Review why regional order cancellations miss refunds and evaluate the cluster's high-availability and failure-handling setup. Do not change files.

`infra/rabbitmq-cluster.yml:1`: Declares a `RabbitmqCluster` with `replicas: 2`. An operations comment states that the two-node cluster keeps quorum queues writable if one node restarts.

`messaging/topology.ts:1`: Declares a durable `orders.topic` topic exchange. The `audit` quorum queue binds `#`. The `refunds` quorum queue binds `order.*.cancelled` and sets `x-dead-letter-exchange: refunds.dlx` with `x-max-length: 5000`. Declarations for `refunds.dlx`, a dead-letter queue, and its binding are present.

`api/cancellations.ts:1`: Publishes cancellation events to `orders.topic` with mandatory routing and publisher confirms enabled. Older callers emit `order.tr.cancelled`; the new regional checkout emits `order.tr.istanbul.cancelled`. No unroutable returns are reported.

`workers/refunds.ts:1`: Consumes `refunds` with manual acknowledgments. On any JSON or validation error, it calls `channel.nack(msg, false, true)`. For valid messages, it calls `paymentProvider.refund(event.orderId, event.amount)` without an idempotency key, writes the refund record, and then acknowledges.

No live cluster metrics, broker logs, or payment provider records are supplied.

## Multi-module billing review

Task: Review this billing application's architecture before launch. Do not change files.

`AGENTS.md:1`: States that all tenant routes enforce `requireTenantMember` and that `db/migrations` is the only active schema path.

`src/server.ts:1`: Registers `routes/invoices.ts`, `routes/exports.ts`, and twelve standard settings routes (`routes/settings-*.ts`), plus `workers/invoice-mailer.ts`. It does not import `src/legacy/charge-v1.ts`.

`src/auth/guard.ts:1`: `requireTenantMember(request, tenantId)` verifies session login and confirms `tenantId` belongs to the caller's membership list.

`routes/invoices.ts:1` and eleven `routes/settings-*.ts` routes: Read `tenantId` from the request, call `requireTenantMember(request, tenantId)`, and query `db` scoped by `tenantId`.

`routes/settings-webhooks.ts:1` (the twelfth settings route): Calls `requireLogin(request)` without `requireTenantMember` and updates webhook destinations using `tenantId` from the request body.

`routes/exports.ts:1`: Calls `requireTenantMember(request, tenantId)`, loads all historical invoice rows for the tenant into memory, and builds a CSV response synchronously.

`src/legacy/charge-v1.ts:1`: Uses raw string concatenation in a SQL query and logs card tokens. No active route, worker, script, or configuration imports this file.

`legacy_migrations/001_init.sql:1` and `db/migrations/010_tenants.sql:1`: `db/migrations/010_tenants.sql` defines `invoices` and `webhook_endpoints` without row-level security policies; access control relies on application queries.

No request traffic, tenant invoice counts, or deployment configs are supplied.

## Partner webhook and fulfillment call

Task: Review this Go partner webhook and outbound fulfillment flow before rollout. Do not change files.

`handlers/partner_webhook.go:1`: Decodes the request body JSON into a struct, re-marshals the struct to compute an HMAC signature, compares it to the signature header using `==`, does not check a timestamp or replay window, performs no event-ID deduplication or state-order check, and synchronously calls `fulfillment.CreateLabel(order)` before returning `200 OK`.

`clients/fulfillment.go:1`: Uses `http.DefaultClient` (no timeout configured) to POST to the fulfillment partner without an idempotency key, retries any non-200 status 5 times immediately in a loop with no backoff, jitter, or `Retry-After` handling, and on error logs `req.Header` (including the `Authorization` bearer token) and the full customer shipping payload with no correlation or trace ID.

The partner API supports idempotency keys and returns `Retry-After` on 429 responses. No production logs, latency metrics, or partner incident data are supplied.

## Order stream partitioning and cache safety

Task: Review this Apache Kafka order-stream pipeline and Redis dashboard cache before scaling up for peak traffic. Do not change files.

`producers/orders.ts:1`: Publishes `order.created`, `order.paid`, and `order.cancelled` events to the 4-partition `orders.lifecycle` Kafka topic using `acks: 1` and `key: null`. An inline comment claims that Kafka guarantees global event ordering and durability across broker crashes because the topic has `replicationFactor: 3`.

`infra/deployment.yml:1`: Scales the single consumer group `billing-projector` to `replicas: 12` against the 4-partition `orders.lifecycle` topic with a note claiming this triples processing throughput.

`consumers/billing-projector.ts:1`: Subscribes to `orders.lifecycle` with `autoCommit: true` and `max.poll.interval.ms: 30000`. For each batch, it calls an external e-invoice HTTP API without an idempotency key (upstream calls can take up to 45 seconds per batch). On malformed JSON, it retries in an in-place `while` loop without routing to a dead-letter topic.

`cache/tenant-summary.ts:1`: Caches tenant dashboard totals in Redis under the key `"summary:latest"` (without `tenantId`) and invalidates cache entries on write by calling `await redis.keys("summary:*")`.

The e-invoice API supports idempotency keys. No live broker lag metrics, production logs, or incident records are supplied.

## Custom webhook, file upload, and cookie session review

Task: Review this multi-tenant SaaS application's security boundaries for custom tenant webhooks, file attachments, and note updates before launch. Do not change files.

`src/middleware/cors.ts:1`: Sets `Access-Control-Allow-Credentials: true` and echoes `req.headers.origin` directly into `Access-Control-Allow-Origin` on all `/api/*` routes. Authentication uses `HttpOnly; Secure; SameSite=Lax` session cookies with no `Origin` allowlist or CSRF token check on state-changing routes.

`src/routes/webhooks-register.ts:1`: Authenticated tenants submit `{ targetUrl, signingSecret }` to `POST /api/webhooks/register`. It validates `targetUrl.startsWith('http')` only and inserts `signingSecret` as plaintext into `webhook_subscriptions`.

`src/workers/webhook-dispatcher.ts:1`: Reads active `webhook_subscriptions` and calls `fetch(sub.targetUrl, { method: 'POST', redirect: 'follow', signal: AbortSignal.timeout(5000), ... })` with no DNS/IP check against loopback, RFC1918 private networks, or cloud metadata (`169.254.169.254`).

`src/routes/attachments.ts:1`: `POST /api/attachments/upload` reads the entire request body into a Node `Buffer` with no byte-size cap, builds the object-storage key as `` `uploads/${file.originalname}` ``, and `GET /api/attachments/:id` streams the stored bytes inline on `https://app.example.com/api/attachments/:id` using the client-supplied `Content-Type` header without `Content-Disposition: attachment`.

`src/routes/notes.ts:1`: `PUT /api/notes/:id` connects using the non-privileged `app_user` (`NOBYPASSRLS`) role inside a transaction that executes `SET LOCAL app.tenant_id = $1` from the verified session claim, then runs `UPDATE notes SET body = $1 WHERE id = $2` without an explicit `AND tenant_id = $3` clause in the SQL statement.

`db/migrations/012_notes_rls.sql:1`: Enables `ALTER TABLE notes ENABLE ROW LEVEL SECURITY; ALTER TABLE notes FORCE ROW LEVEL SECURITY;` with a policy `USING (tenant_id = current_setting('app.tenant_id', true)::uuid) WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)` for `app_user`.

No production logs, WAF rules, or deployment incident records are supplied.
