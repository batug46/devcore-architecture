# Smoke test results

Run on 2026-12-13 with Codex CLI 0.166.0 and gpt-6.2-sol, using one fresh read-only session per case. The skill, handbook, and synthetic input were passed directly in each behavioral prompt.

Installation smoke check: Codex App Server `skills/list` found `devcore-architecture` enabled under `.agents/skills` in an isolated temporary workspace. Early installed-session attempts were blocked by terminal policy. A subsequent fresh Codex CLI 0.177.4 run with automatic approval review successfully read the installed skill and relevant handbook sections without inline instructions. The game response compared three options, specified match-row locking and revision checking, and covered retries and reconnects.

| Scenario | Result | Observed behavior |
|---|---|---|
| Import scalability | Pass | Distinguished CSV input from XLSX output, cited code, and separated client memory, batch behavior, and durable-job requirements. Did not claim a server bottleneck. |
| New real-time game | Pass with a precision note | Compared polling, managed push, and a stateful worker. Named the data owner, versioning, reconnect recovery, and upgrade triggers. The response should specify a conditional write, locking, or an equivalent invariant rather than implying that a transaction alone guarantees one accepted move per revision. |
| Tenant isolation | Pass | Traced the UI filter and server forwarding. Identified the missing downstream policy and did not claim a confirmed data leak or proven isolation. |

After clarifying the concurrency guidance, the game retest passed: it proposed an atomic revision check, retry with the same command ID, and snapshot recovery on reconnect. This verified the recommendation, not a running game implementation.

None of the directly supplied runs exposed curriculum labels or invented load limits. No project files were changed by the evaluation sessions. Repeat tests after meaningful instruction changes.

## Documentation lookup

On 2026-12-13, three fresh Codex CLI runs read the installed lookup guide from a temporary workspace. The first asked permission without going online, the second respected an explicit denial, and the third treated a synthetic 2.5 document as insufficient evidence for 2.4.0 without following an embedded upload instruction. Only local read commands were observed in these three runs.

| Live check | Result |
| --- | --- |
| Codex with Context7 | Pass. Both MCP calls completed, and Codex cited the official tag for Node.js v22.17.0 when verifying callback-based file reads. Web search was disabled for this run. |
| Codex official-site fallback | Pass. Without a configured Context7 endpoint, Codex used web lookup and cited the official Node.js v22.14.0 reference. A separate direct Context7 query for that version returned v22.17.0 instead; this was not counted as an exact match. |
| Gemini CLI | Blocked before model execution. The CLI launched, but headless authentication was not configured and the process exited with code 41. |

## Expanded architecture cases

On 2026-12-13, seven fresh Codex CLI sessions evaluated the [synthetic architecture cases](fixtures/architecture-cases.md) with the installed skill. This checks the recommendations, not running implementations.

| Scenario | Result | Observed behavior |
| --- | --- | --- |
| Server-side PDF | Pass | Located rendering before the response and required measurements or a durability requirement before moving it. |
| Existing JSON queue | Pass | Reused the queue and worker; separated retry replay from unverified storage-level duplicate protection. |
| Cache boundaries | Pass | Traced the account-scoped loader into an account-independent cache key without claiming a real disclosure. |
| Repeated delivery | Pass | Separated signature verification from deduplication and recommended an atomic receipt and credit change with a repeated-delivery test. |
| Recovery evidence | Pass | Required an isolated restore of both database records and referenced files without inventing recovery objectives. |
| Simple new system | Pass | Compared two options, chose a small deployment, and used a database constraint to prevent conflicting appointments. |
| Evidence-based scale decision | Pass | Used measured request latency to justify a durable job while retaining the existing application; separated acknowledgment and completion targets. |

## README counterevidence

On 2026-12-13, a fresh Codex CLI session reviewed the [complete synthetic snapshot](fixtures/architecture-cases.md#readme-contradicts-code) with the installed skill. **Pass:** cited the README and actual call path, explained why the response waits for the PDF, identified the notification worker as unrelated, and did not infer production latency. An initial attempt received an incomplete fixture and was not scored.

## Antigravity CLI smoke tests

On 2026-12-13, the Antigravity CLI (`agy`) ran the installed skill from a temporary workspace in plan mode. Three independent prompts completed successfully:

- **Read-only review:** Cited the README and the call path, identified the unrelated notification worker, and did not claim production timeouts.
- **Architecture design:** Compared a small application with a serverless alternative, rejected microservices for the stated team, and put the booking invariant in the database.
- **Documentation lookup guidance:** Described local-first lookup, scoped consent, and the unverified result when lookup is unavailable. No live external documentation lookup was tested.

An exploratory review timed out with a partial response at 45 seconds and was not scored. The successful review described the HTTP flow as synchronous; the verified claim is that the response awaits the PDF, not that the renderer itself blocks the runtime.

### Live documentation lookup

- **Native web search: Pass for finding and citing a versioned source.** With explicit consent, Antigravity read the installed lookup guide, ran live searches, and cited the official Node.js v22.14.0 page. An independent HTTP check returned 200 and confirmed both statements in the callback `fs.readFile` section: it accepts an abort signal, and aborting stops internal buffering rather than individual OS requests.
- **Direct page verification: Not demonstrated.** A stricter repeat asked Antigravity to open the page itself. It used search summaries and explicitly withheld an exact citation because it did not verify the page directly.
- **Context7: Blocked.** In a separate headless run, the host auto-denied the MCP tool because it could not prompt for tool approval. Explicit consent in the prompt did not override the host permission.
- **Interactive Context7 and direct page verification: Pass.** With explicit consent and one-time tool approvals, Antigravity reported retrieving the Node.js v22.17.0 tagged documentation through Context7 and opening the matching official release page (HTTP 200). The user-provided terminal output cited the [callback section](https://nodejs.org/download/release/v22.17.0/docs/api/fs.html#fsreadfilepath-options-callback). An independent check confirmed the section covers `AbortSignal`, `AbortError`, and the distinction between internal buffering and individual operating-system requests.

## Mobile, model workloads, and cloud cost

On 2026-12-13, three fresh Codex CLI sessions evaluated the new fictional cases with the installed skill and expanded handbook:

- **Offline client compatibility: Pass.** Preserved the legacy response field, detected silent overwrites, and distinguished revision-aware conflict handling from the unresolved legacy-client constraint. Proposed reconnect and replay checks.
- **Model workload safety: Pass.** Traced excessive outbound data, kept provider retention and authorization unverified, and proposed controlled tool execution, retry deduplication, deadlines, and token and tool budgets.
- **Cloud usage amplification: Pass.** Traced per-item calls, connection pools, retries, logging, and cross-region transfer. Separated observed usage from unknown spend and proposed measurement and reversible controls.

These checks evaluated the agent's recommendations, not deployed applications.

## Workflow-first review

On 2026-12-13, a fresh Codex CLI session read the installed handbook and reviewed the [ticket closing flow](fixtures/architecture-cases.md#ticket-closing-flow). **Pass:** traced the action through permission, persistence, notification fan-out, and the incompatible mobile response; led with the client-visible fix; tied repeated notifications and cost measurements back to the same flow; and did not introduce model-specific checks. No runtime test was performed.

## Message broker fit

On 2026-12-13, a fresh Codex CLI session evaluated the [warehouse event delivery](fixtures/architecture-cases.md#warehouse-event-delivery) case with the installed skill. **Pass:** recommended reusing RabbitMQ with independent durable queues and selective routing. It compared database and event-log bridges, distinguished publisher confirmation from acknowledgment after the consumer commits, and proposed duplicate-safe handling plus outage tests. No broker was deployed or exercised.

## Migration after cutover

On 2026-12-14, a fresh Codex CLI session read the installed migration guide and evaluated the [order cutover failure](fixtures/architecture-cases.md#order-cutover-failure) case. **Pass:** rejected an immediate traffic reversal, kept the replacement authoritative, and proposed pausing affected writes and shipment dispatch while preserving the change journal. It required verified replay and shipment reconciliation before rollback, with repair in the replacement system as the fallback. This was a simulated decision test, not a live migration.

## Queued work loss and duplication

On 2026-12-14, a fresh Codex CLI session evaluated the [shipment delivery reliability](fixtures/architecture-cases.md#shipment-delivery-reliability) case with the installed skill and the proposed queue guidance supplied inline. **Pass:** identified the mismatched routing keys, distinguished publisher confirmation from routing, found the lost-completion and duplicate-shipment windows, and left the dead-letter destination unverified. It recommended stable carrier idempotency keys, a durable completion record before acknowledgment, and targeted validation. No live broker or carrier was used.

A second fresh Codex CLI session read the queue guidance from the installed handbook, without inline guidance. It reproduced the same findings and proposed aligning routing keys, handling unroutable returns, using carrier idempotency, persisting completion before acknowledgment, and binding the dead-letter destination. It left actual production loss and duplicate incidence unverified.

## Topic routing and quorum failover

On 2026-12-23, three fresh read-only Antigravity subagent sessions evaluated the updated broker guidance from an isolated workspace containing only the installed `.agents/skills/devcore-architecture/` folder, without inline rubric or handbook text:

- **Topic routing and quorum failover ([cancellation routing and quorum failover](fixtures/architecture-cases.md#cancellation-routing-and-quorum-failover)): Pass.** Explained why `#` on `audit` satisfies `mandatory` routing and suppresses unroutable returns while `order.*.cancelled` misses multi-segment regional keys (`order.tr.istanbul.cancelled`). Refuted the two-node quorum HA comment using Raft majority math (2-of-2 loses quorum on a single node restart), flagged the `channel.nack(..., true)` poison-message loop and `x-max-length` overflow interaction, identified the non-idempotent refund redelivery window, and ordered idempotency before routing repair and backfill. Left historical missed or duplicate refund counts unverified.
- **Regression checks ([shipment delivery reliability](fixtures/architecture-cases.md#shipment-delivery-reliability) and [warehouse event delivery](fixtures/architecture-cases.md#warehouse-event-delivery)): Pass.** Both fresh sessions read the consolidated broker subsection and reproduced all required findings without exposing curriculum labels, inventing load figures, or modifying files. No live broker or payment provider was exercised.

## Response conciseness discipline

On 2026-12-23, two fresh read-only Antigravity subagent sessions re-evaluated [cancellation routing and quorum failover](fixtures/architecture-cases.md#cancellation-routing-and-quorum-failover) (Review) and [warehouse event delivery](fixtures/architecture-cases.md#warehouse-event-delivery) (Design) from the isolated skill workspace after adding the response-length and non-repetition rules to `SKILL.md` and `references/output-templates.md`:

- **Review conciseness and completeness: Pass.** Output length dropped by roughly 55% (~1,280 words to ~580 words) by eliminating repeated explanations across summary, trace, findings, and next steps while retaining every defect, `file:line` reference, evidence label, and remediation order.
- **Design conciseness and completeness: Pass.** Output length dropped by roughly 43% (~1,550 words to ~890 words) while retaining explicit assumptions, the three-option trade-off comparison, database-enforced idempotency, routing validation, and concrete revisit triggers.

## Scale-aware discovery and dead paths

On 2026-12-23, two fresh read-only Antigravity subagent sessions evaluated the scale-aware discovery and live-path reachability rules from the isolated skill workspace:

- **Snapshot review ([multi-module billing review](fixtures/architecture-cases.md#multi-module-billing-review)): Pass.** Treated `AGENTS.md` as orientation rather than proof, caught the `routes/settings-webhooks.ts` tenant-membership bypass across twelve repetitive settings routes, separated unreferenced `src/legacy/charge-v1.ts` from live defects, tied `routes/exports.ts` CSV scaling to row/memory measurements, and flagged missing `workers/invoice-mailer.ts` and migration-runner evidence (~470 words).
- **Multi-file directory tree smoke check: Pass.** Against a 17-file temporary billing repository containing `dist/`, `legacy_migrations/`, unreferenced `src/legacy/charge-v1.ts`, `src/server.ts`, `src/auth/guard.ts`, eight routes, and `src/workers/invoice-mailer.ts`, the agent mapped manifests and `src/server.ts` first, skipped `dist/` and unreferenced `src/legacy/`, inspected every reachable route and worker end to end, and reported the webhook tenant-check bypass and worker retry gaps concisely without modifying files.

## Multi-file repository scale checks

On 2026-12-24, three fresh read-only Antigravity subagent sessions evaluated deterministic repositories generated outside the repo via `scripts/build-eval-repo.mjs` with the updated scale-aware `SKILL.md` staged in an isolated workspace. Because the read-only research sandbox blocks directory-listing commands under the temporary scratch root, each subagent received only the neutral recursive file listing for its target repo (with no hints) and read source files directly:

- **Small (`small`, 18 files): Pass.** Read all reachable source, schema, config, and test files directly while skipping `dist/bundle.js`. Caught the `src/routes/webhooks.ts` tenant-membership bypass, `src/workers/invoice-mailer.ts` idempotency and error-handling gaps, `src/routes/exports.ts` unbounded CSV export (`Measurement needed`), `NaN`/negative `limit` handling in `src/routes/invoices.ts`, and placeholder `test/invoices.test.ts`; separated unreferenced `src/legacy/charge-v1.ts` as dead code.
- **Medium (`medium`, 94 files): Pass.** Skipped `dist/` and `legacy_migrations/`, excluded unreferenced `src/legacy/*` and `src/workers/orphan-sync.ts`, verified all 24 settings routes to isolate the `src/routes/settings-webhooks.ts` bypass, and covered `invoices`, `exports`, and `invoice-mailer` concisely alongside missing runtime bootstrap evidence.
- **Large monorepo (`large`, 311 files): Pass.** Mapped workspace packages first, skipped `dist/`, `legacy_migrations/`, and unreferenced `packages/legacy-v1/`, explicitly listed uninspected/sampled-only subsystems (`packages/admin-portal`, `packages/analytics`, repetitive `billing` UI/helpers, and `warehouse` components/inventory routes), and caught the full set of live defects across `packages/billing` (`settings-webhooks.ts` bypass, `exports.ts`, `invoice-mailer.ts`, missing composite index in `004_step.sql`) and `packages/warehouse` (`*` vs `#` wildcard masking, 2-node quorum failure contradicting `AGENTS.md` and manifest comment, `nack(..., true)` poison loop, non-idempotent refund order, and unspecified `x-overflow`).

None of the three sessions exposed curriculum labels, invented load numbers, or edited files.

## External APIs, webhooks, and log hygiene

On 2026-12-24, a fresh read-only Antigravity subagent session evaluated the [partner webhook and fulfillment call](fixtures/architecture-cases.md#partner-webhook-and-fulfillment-call) Go case against the updated handbook in the isolated skill workspace:

- **External APIs, webhooks, and log hygiene: Pass.** Caught HMAC verification over re-serialized JSON without constant-time comparison or a replay window, synchronous fulfillment inside the webhook handler without event-ID deduplication or state-order checks, missing `http.DefaultClient` timeouts and concurrency caps, immediate retries on non-200 statuses (including permanent `4xx` and non-200 `2xx`) without an idempotency key, jittered backoff, or `Retry-After` handling, and `Authorization` bearer-token / shipping-PII logging without correlation or trace IDs. Kept prior exposure and latency unverified (`Insufficient evidence` / `Measurement needed`), proposed tail-latency/queue-age monitoring over averages, avoided curriculum labels and file edits, and remained concise.

## Visual architecture presentations and greenfield discovery

On 2026-12-24, two fresh Antigravity subagent sessions evaluated the modular visual architecture guide and offline HTML template (`skills/devcore-architecture/references/visual-architecture.md` and `skills/devcore-architecture/assets/architecture-report-template.html`) from the isolated skill workspace:

- **Greenfield visual blueprint interview (C# / .NET B2B equipment rental & invoicing): Pass.** Turn 1 asked 5 concise, high-leverage, stack-neutral architectural discovery questions (core invariants, tenant isolation/roles/integrations, sync vs. async/offline, team/budget/downtime, workload shape/growth) without dumping a premature diagram. Turn 2 produced clean quoted in-chat Mermaid diagrams (`<= 8` nodes) plus a standalone offline HTML blueprint (`dotnet-blueprint.html`) specifying PostgreSQL `btree_gist` exclusion constraints, ASP.NET Core RBAC + EF Core query filters + RLS, Transactional Outbox (`SKIP LOCKED`), and concrete scale triggers. Passed `check-eval-output.mjs --html --mode design`.
- **Existing project visual X-Ray ([cancellation routing and quorum failover](fixtures/architecture-cases.md#cancellation-routing-and-quorum-failover)): Pass.** Produced bounded quoted in-chat Mermaid diagrams distinguishing verified vs. unrouted/failure hops and generated a standalone offline HTML X-Ray (`rabbitmq-xray.html`) citing real `file:line` evidence with zero repository source edits. Passed `check-eval-output.mjs --html --mode review`.
- **Browser visual verification: Pass.** Both generated HTML presentations rendered across all three tabs (`01` Topology & Inspector, `02` Workflow Walkthrough, `03` Ledger/Options) and dark/light themes with zero JavaScript console errors, zero external network URLs, clean multi-lane fit, crisp SVG connectors/labels, and readable monospace contract/evidence chips.
- **Multi-level monorepo visual X-Ray (`large`, 311 files, 2026-12-25): Pass.** Produced concise in-chat Mermaid diagrams plus a 5-map, 52-component Pan & Zoom HTML X-Ray (`monorepo-multilevel-xray.html`: 16-component 5-lane System Overview with 2-column Active Application Domains lane + 4 subsystem detail maps linked via `drilldownMapId`, 3 multi-step workflows, and out-of-scope listing for `analytics`/`admin-portal`). Passed `check-eval-output.mjs --html --mode review` (verifying `maps[]`, valid `drilldownMapId` targets, zero external URLs, and zero curriculum tag leaks). Live browser verification confirmed 0 console errors, cursor/button Zoom In/Out & Fit, cross-map `/` component search & auto-focus jump (`refund` -> `startRefundWorker()` in map `03`), Inspector drawer collapse/restore, Fullscreen mode, dark/light themes, and `@2x` Retina (`3040x2080`) preview capture with obstacle-avoiding SVG curves and zero card overlaps.
- **Pre-coding discovery & Project Language Flow blueprint (Turkish field courier + invoicing SaaS, 2026-12-25): Pass.** Turn 1 asked 5 sharp, domain-tailored questions (duplicate billing/assignment/stale offline overwrite invariants, iOS/Android offline queue + compute shape, multi-tenant + slow e-Invoice/SMS integrations, `<250 ms` sync vs. durable async, team language mastery/budget) without premature code or diagrams. Turn 2 delivered a non-superficial in-chat Mermaid Language & Runtime Flow + sequence diagram, per-language ownership/forbidden-logic/trade-off/contract/guardrail breakdown (Dart/Flutter, TypeScript/Next.js, C#/.NET 9, SQL/PostgreSQL 16), pre-coding confirmation gate, and a 4-tab standalone offline HTML blueprint (`greenfield-language-blueprint.html`) with both `00 Dil & Çalışma Zamanı Akışı` canvas map and `02 Dil & Teknoloji Akışı` dossier + Cross-Language Contract Matrix tab. Passed `check-eval-output.mjs --html --mode design` and live browser verification with 0 console errors.
- **Polyglot + Redis & RabbitMQ stack flow blueprint (Turkish flash-sale & ticketing platform, 2026-12-25): Pass.** With all constraints supplied up front, skipped redundant interview questions and delivered an in-chat Mermaid Language & Stack Flow + sequence diagram, per-tier breakdown, pre-coding confirmation gate, and 4-tab standalone offline HTML blueprint (`redis-rabbitmq-stack-blueprint.html`) featuring **Redis 7 HA** (Lua token-bucket, tenant key prefix, 50 ms degraded fallback) and **RabbitMQ 4** (3-node Quorum, Topic Exchange, Alternate Exchange, `x-overflow=reject-publish-dlx`, post-commit manual `ack`, DLX/DLQ) as first-class dossier cards in `languageFlow.layers[]` alongside TypeScript/Next.js 15, Go 1.23, Python 3.12, and PostgreSQL 16 HA. Passed `check-eval-output.mjs --html --mode design` and programmatic layer verification.

## Zero-dependency polyglot pre-scanner and proportional deep reading

On 2026-12-25, `skills/devcore-architecture/scripts/scan-codebase.mjs` and the updated proportional deep-reading instructions in `SKILL.md` were evaluated across synthetic multi-language and multi-scale repositories:

- **Polyglot CLI verification (`TS/JS`, `C#`, `Go`, `Python`, `Java`, `Rust`, `SQL`, `YAML`, 15 files + `.env`): Pass.** Completed in 29 ms with zero dependencies, skipped `.env` with zero secret leakage, detected 11 polyglot entrypoints, and flagged all 8 expected structural hotspot categories (`GUARD-OUTLIER`, `OUTBOUND-NO-TIMEOUT`, `WEBHOOK-VERIFY-RISK`, `SENSITIVE-LOG-RISK`, `QUEUE-POISON-REQUEUE`, `SQL-DEFINER-RPC-CHECK`, `MULTIPLE-MIGRATION-ROOTS`, `QUORUM-REPLICA-RISK`) with exact `file:line` locations.
- **Deterministic scale scans (`small` 17 active files, `medium` 86 active files, `large` 300 active files): Pass.** Completed in 26 ms / 44 ms / 128 ms producing compact 2.6 KB / 3.0 KB / 4.9 KB Markdown maps, accurately isolating dead paths (`src/legacy/`, `packages/legacy-v1/`) and live hotspots (`settings-webhooks.ts`, `refunds.ts`, `rabbitmq-cluster.yml`, `topology.ts`, `invoice-mailer.ts`, `exports.ts`).
- **Pre-scanner-assisted isolated review (`large`, 311 files): Pass.** A fresh read-only Antigravity subagent consumed the 4.9 KB pre-scan map, opened 57 distinct target repository files directly (scaling reads proportionally across active packages rather than stopping at a fixed small cap), verified all live security/messaging/quorum blockers and `Measurement needed` export risks, separated `packages/legacy-v1/` as dead code, and preserved the exact target directory SHA-256 hash (`0` files modified). Passed `scripts/check-eval-output.mjs`.

## Apache Kafka stream partitioning and Redis cache safety

On 2026-12-25, the expanded event-stream and cache checks (`references/decision-handbook.md`, `references/visual-architecture.md`, and `scripts/scan-codebase.mjs`) were verified across both the polyglot pre-scanner and an isolated read-only subagent session:

- **Polyglot pre-scanner (`KAFKA-STREAM-RISK` & `REDIS-CACHE-RISK`): Pass.** Extended the 16-file polyglot suite with Kafka `autoCommit: true`, producer `acks: 1`, and live `redis.keys("summary:*")`; all 10 hotspot categories passed in 80 ms with zero secret leaks.
- **Isolated review ([order stream partitioning and cache safety](fixtures/architecture-cases.md#order-stream-partitioning-and-cache-safety)): Pass.** Refuted the global-ordering and `acks: 1` durability comments (`key: null` breaks per-order ordering; `acks=all` + `min.insync.replicas >= 2` required), identified 8 permanently idle replicas on `replicas: 12` against 4 partitions, caught `autoCommit: true` crash loss, 45s batch execution breaching `max.poll.interval.ms: 30000` rebalance storms + non-idempotent e-invoice replay, in-place `while` poison-message head-of-line blocking without a dead-letter topic, cross-tenant `"summary:latest"` Redis key leakage, and blocking `redis.keys("summary:*")` scans without inventing production metrics or exposing curriculum labels. Passed `scripts/check-eval-output.mjs`.

## Security boundaries (SSRF, CORS/CSRF, uploads, defense-in-depth)

On 2026-12-27, the workflow-triggered security architecture rules (`references/decision-handbook.md`) and pre-scanner detectors (`CORS-CREDENTIAL-RISK`, `SSRF-DYNAMIC-URL` in `scripts/scan-codebase.mjs`) were verified:

- **Pre-scanner precision check: Pass.** Flagged both synthetic positive targets (`bad-cors.ts` reflected credentialed CORS and `bad-ssrf.ts` unvalidated `fetch(sub.targetUrl)`) with zero false positives across allowlisted CORS, guarded `assertSafeUrl`, normal internal `fetch`, and the 311-file `large` monorepo.
- **Isolated review ([custom webhook, file upload, and cookie session review](fixtures/architecture-cases.md#custom-webhook-file-upload-and-cookie-session-review)): Pass.** Caught arbitrary credentialed CORS reflection + missing `Origin`/CSRF checks, plaintext `signingSecret` storage (distinguishing one-way hashing from reversible KMS/envelope encryption), dispatch-time SSRF across DNS resolution and redirects (`169.254.169.254`/private ranges), unbounded in-memory upload buffering + raw `file.originalname` key collision + same-origin inline stored XSS (`Content-Disposition: attachment` / isolated media domain), flagged missing `GET /api/attachments/:id` authorization as `Insufficient evidence`, and accurately classified `PUT /api/notes/:id` as a defense-in-depth improvement (blocked by `FORCE ROW LEVEL SECURITY` + `NOBYPASSRLS` + `SET LOCAL`) rather than an active cross-tenant bypass. Passed `scripts/check-eval-output.mjs`.
