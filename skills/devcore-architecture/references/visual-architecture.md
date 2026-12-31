# Visual architecture presentations and discovery

Use this guide when the user wants a visual architecture blueprint for a new project, a visual X-Ray of an existing codebase, or focused diagrams in chat.

## 1. Hybrid delivery and read-only contract

- **In-chat Mermaid (default visual aid):** Safe in read-only mode (modifies no files). Include 1–2 concise Mermaid diagrams in chat whenever topology or step-by-step failure flow clarifies a review or design, or when the user asks for a diagram.
- **Standalone interactive HTML presentation:** Never modify project source files while generating a review or an unapproved blueprint. Write a single standalone `.html` file (such as `architecture-blueprint.html` or `architecture-xray.html`) only when the user explicitly requests a visual presentation / HTML report or accepts a brief offer at the end of a review or design. If the output path sits inside a git repository, remind the user not to commit private review reports unintentionally.
- **Template-first rule:** Always build the HTML presentation by copying [architecture-report-template.html](../assets/architecture-report-template.html) verbatim and replacing only `<title>` and the JSON object inside `<script id="arch-data" type="application/json">...</script>`. Never hand-code replacement HTML/CSS/JS from scratch, never add external `http://` or `https://` CDNs, fonts, or scripts, and escape any literal `</script>` sequence inside JSON strings as `<\/script>`.

## 2. Greenfield and pre-coding discovery interview (Design mode)

When a user is starting a new project or asking to build/code an application from scratch without supplying the constraints that determine the system and language stack, ask **one sharp round of 3–5 high-leverage, decision-reversing questions** before drawing blueprints or generating application code. Tailor concrete examples to the user's domain (never paste robotic generic boilerplate), skip any question already answered, and never ask trivial style questions.

Cover only the missing decision-reversing areas:
1. **Core business flow and unbreakable invariant:** What are the 1–2 value-creating actions, and which failure must remain impossible even under crashes, retries, or simultaneous requests (for example, double charges, negative inventory, overlapping bookings, duplicate invoices, or cross-tenant leaks)?
2. **Data ownership, trust boundaries, and external world:** Is data single-user, multi-tenant/role-tiered, or public? Are there sensitive/regulated records, inbound webhooks, or slow/unreliable third-party APIs (payments, e-invoicing, carriers, AI providers)? (Phrase isolation universally—application guards, ORM/query filters, or database row-level security—rather than assuming one vendor unless named.)
3. **Target platforms and compute/workload shape (decides language fit):** Which client surfaces are needed (web, native/cross-platform mobile with offline queue or GPS/push, desktop, API-only), and is the backend workload predominantly network/DB I/O, heavy CPU/data/AI processing, or stateful real-time bidirectional sync?
4. **Immediate latency vs. durable background execution:** Which actions must return immediately (`<200–300 ms`) versus finish reliably even if the user closes the tab or an external API times out (bulk imports, PDFs, payouts, e-invoices, notifications, AI jobs)?
5. **Team language mastery, operational budget, and 6–12 month growth threshold:** How many engineers will build and maintain this at 03:00 AM, what languages does the team already know well (or want to avoid), what is the hosting budget and downtime tolerance, and where is the first realistic volume bottleneck?

If the user asks to skip questions and assume sensible defaults, state those assumptions explicitly and generate the blueprint immediately.

## 3. Project language and stack flow (Design & pre-coding mode)

Whenever designing a new system or preparing a pre-coding blueprint before building an app from scratch, present a clear, **non-superficial Project Language & Stack Flow** in both chat (Mermaid + concise architectural breakdown) and the standalone HTML blueprint (`maps[0]` + `languageFlow` tab) when HTML is requested or accepted.

- **Minimum-language and zero-sprawl default:** Default to the **fewest programming languages and engines** that satisfy today's constraints—often **1 end-to-end programming language + 1 relational database** (for example, full-stack TypeScript + PostgreSQL/SQL) or 1 backend language + 1 thin client language + SQL. Never introduce a second backend language (such as adding Go, Python, or C# alongside another backend runtime without a hard CPU/ML/SDK requirement) and never add Redis, RabbitMQ, or Apache Kafka just to fill diagram boxes when a modular monolith and ACID database (`FOR UPDATE SKIP LOCKED` outbox/queue, in-process TTL cache) satisfy the stated team size, latency, and budget.
- **Include active infrastructure engines alongside programming languages:** Do not omit stateful, caching, messaging, or storage engines just because they are not general-purpose programming languages. Whenever the chosen architecture uses **Redis**, **RabbitMQ**, **Apache Kafka** (or another broker/event stream), distributed cache, search index, or object store (`S3/R2`), include each one as a first-class node in the in-chat Mermaid Language & Stack Flow diagram **and** as a full dossier card in `languageFlow.layers[]` and `languageFlow.contracts[]`. Conversely, if today's budget and workload do not justify Redis, RabbitMQ, or Kafka yet, do not add them artificially—state in `polyglotRationale` and evolution triggers why a simpler primitive suffices today and the exact threshold that introduces them.
- **Anti-superficiality rule:** Never write generic textbook blurbs ("TypeScript is popular", "Redis is fast", "RabbitMQ handles queues", "Kafka scales"). Tie every language and engine choice directly to the user's workload, invariants, and team constraints, and explicitly justify why *fewer* runtimes were chosen when one covers multiple tiers cleanly.
- **In-chat Mermaid language & stack flow (`2–8` nodes, matching the real stack without artificial padding):** Use `flowchart LR` or `flowchart TD`. When one language spans distinct trust boundaries (for example, Browser UI and Server API/Worker in full-stack TypeScript), show those trust boundaries cleanly while stating in `polyglotRationale` that a single shared language covers both. Every node must name **`Tier: Language/Engine (Runtime/Protocol — Core Role)`** (quoted cleanly, for example `cache["Cache & Rate Limit: Redis 7 (RESP / Lua — Tenant TTL & Burst Cap)"]`, `mq["Message Broker: RabbitMQ 4 (AMQP — 3-Node Quorum & DLX)"]`, `stream["Event Stream: Apache Kafka (Partitioned Log — Replay & Offsets)"]`), and every edge must name **`Transport + Contract`** (for example, `-->|"HTTPS JSON (OpenAPI Client)"|`, `-->|"Parameterized SQL (ACID TX)"|`, `-.->|"AMQP Topic + Confirms + Idempotency Key"|`, `-.->|"Kafka Partition Key + acks=all + DLT"|`, `-->|"RESP Key Prefix + TTL"|`).
- **Substantive per-tier breakdown (4 tight points per language or infrastructure engine):**
  1. **Ownership & forbidden usage:** What state, rules, or execution strictly belong here—and what is forbidden (for example, client UI never computes authoritative totals; **Redis** never acts as sole durable source of truth, uses unprefixed cross-tenant keys, or runs `KEYS *` on live paths; **RabbitMQ** never runs 2-node quorum clusters, `requeue=true` poison loops, or non-idempotent consumers; **Apache Kafka** never uses `enable.auto.commit=true` on critical mutations, null/random partition keys for ordered entity lifecycles, `acks=1` durability claims, or more active group workers than partitions).
  2. **Workload fit & trade-off vs. alternative:** Concrete reason this language or engine fits this tier (concurrency/memory model, selective routing, replayable log, burst rate-limiting, mobile/offline SDK, ecosystem) and the honest trade-off compared to the main alternative (for example, Kafka vs. RabbitMQ or PostgreSQL Outbox; Redis vs. in-process memory).
  3. **Wire, routing & type contract:** How schemas, DTOs, auth claims, Redis key namespaces/TTLs, RabbitMQ exchange/routing-key/confirm/ack semantics, or Kafka partition-key/schema/offset-commit semantics cross boundaries safely without drift.
  4. **Critical guardrail:** The non-negotiable safety, concurrency, failover, or degraded-mode rule enforced here (for example, Redis restart/eviction fallback; RabbitMQ 3-node quorum + `x-overflow` + DLX/DLQ + post-commit `ack`; Kafka `acks=all` + `min.insync.replicas` + bounded `max.poll.interval.ms` + Dead-Letter Topic before offset commit).
- **Pre-coding confirmation gate:** When the user asked to build/code a new application from scratch, conclude the blueprint with a clear one-line confirmation step (*"If you approve this language and stack flow and system architecture, we can begin coding along these boundaries—or I can first generate the interactive offline HTML blueprint."*). Once the user confirms and asks to start coding, proceed to implementation strictly adhering to the approved language and infrastructure tiers, forbidden-logic boundaries, cross-language contracts, and database/concurrency invariants.

## 4. In-chat Mermaid quality rules

- **Keep diagrams readable (8–12 nodes max per diagram):** Never dump an entire codebase into one spaghetti chart. Use at most **2 focused diagrams**:
  1. **System & trust boundaries (`flowchart LR` or `flowchart TD`):** Group nodes with `subgraph` by runtime or trust boundary (Client/Edge, Ingress/Auth, Application, Durable State, External).
  2. **Critical workflow & failure/retry path (`sequenceDiagram` or `flowchart TD`):** Show the happy path alongside the key timeout, crash, retry, or dead-letter hop.
- **Universal syntax safety:** Use only `flowchart LR`, `flowchart TD`, or `sequenceDiagram`. Quote every node label containing parentheses, slashes, colons, or punctuation (for example, `api["HTTP API (Auth + Tenant Check)"]`). Never use HTML tags (`<br/>`, `<b>`) in labels.
- **Evidence honesty:** Use solid arrows (`-->`) for verified or chosen design paths and dashed arrows (`-.->`) for unverified (`Insufficient evidence`), asynchronous, or failure/dead-letter paths. Never invent load figures or maturity scores.

## 5. Standalone HTML JSON contract (`#arch-data`) and depth scaling

- **Depth scaling (do not flatten large systems into 5–7 vague boxes):**
  - Keep **in-chat Mermaid** concise (`8–12` nodes max per diagram) so chat remains scannable, while letting the **standalone Pan & Zoom HTML canvas** represent the real breadth of medium and large systems.
  - For a **small or single-flow scope**, one overview map (`6–12` nodes) plus `1–2` workflows (`4–8` steps) is sufficient.
  - For **medium/large codebases or full greenfield application designs**, populate **`maps[]` with multi-level drill-down** using the wide Pan & Zoom canvas:
    1. `maps[0]` (`System Overview` in Review mode, or **`Language & Runtime Flow`** in Design / pre-coding blueprints): **`10–24` top-level components across `4–7` runtime/trust lanes** (or `2–10` crisp language/runtime boundary nodes in a Design `00 Language & Runtime Flow` map that drill down into `01 Full System Architecture` and subsystem detail maps)—in Review mode, account for the complete live subsystem inventory (from [ast_analyzer.py](../scripts/ast_analyzer.py) or [scan-codebase.mjs](../scripts/scan-codebase.mjs) when available). Dense lanes (`6+` nodes, or set optional `"columns": 2` / `3` on a lane) automatically expand into multi-column grids so large maps stay spacious and never become narrow vertical towers. Set `"drilldownMapId": "<subsystem-map-id>"` (and optional `"workflowId"`) on complex subsystems.
    2. `maps[1..N]` (**`3–8+` Subsystem Detail Maps**, scaling proportionally with the inspected critical domains): each detail map unpacks that subsystem's internal architecture end to end (`8–18` granular nodes per map: concrete routes/actions/controllers, auth/RBAC guards, services, specific DB tables/RLS policies/`SECURITY DEFINER` RPCs, exchanges/queues/DLQs, external API clients), allowing large multi-module reports to present **`40–100+` concrete, `file:line`-backed components** cleanly across drill-down layers.
    3. `workflows[]` (`3–6+` multi-stage workflows, `6–14` concrete stages each): trace every material hop from trigger through validation, state writes, async handoffs, and failure/retry/recovery behavior.
    4. `languageFlow` (Design / pre-coding blueprints): populate top-level `"languageFlow"` (`title`, `summary`, `polyglotRationale`, `layers[]`, `contracts[]`) to activate the dedicated **`Language & Stack Flow`** interactive dossier tab alongside the Pan & Zoom canvas.
  - Keep edge labels short (`<= 20` chars) so SVG connectors stay crisp. Single-map top-level `lanes`/`nodes`/`edges` also remains supported for small single-flow reports.

Populate `<script id="arch-data" type="application/json">` in the user's language (override `ui` labels—including optional `tabLanguages`, `searchPlaceholder`, `fitView`, `fullscreen`, `exitFullscreen`, `toggleInspector`—to match the user's language; omit `ui` for English defaults). Use natural, idiomatic software-engineering terminology when localizing—keep established English technical terms (`poison message`, `DLQ`, `idempotency`, `quorum`, `failover`, `outbox`, `circuit breaker`, `backpressure`, `rate limit`, `redelivery`, `prefetch`, `webhook`, `timeout`, `retry`, `TTL`, `trade-off`) intact or pair them with clear developer phrasing rather than literal dictionary calques or stiff academic words (for example, in Turkish use `"Detay Paneli"` instead of `"Denetçi"`, `"Görev ve Güvenlik Sınırı"`, `"Teknik Kontrat ve Kurallar"` / `"Kod Konumu (dosya:satır)"`, `"Veri Akışı ve Bağlantılar"`, `"Kritik Kısıtlar ve Notlar"`, `"Ana Bileşen"` instead of vague `"Çekirdek"` on UI nodes, `"Trade-off"` instead of `"Ödünleşim"`, `"hatalı/işlenemeyen mesaj (poison message)"` instead of `"zehirli mesaj"`, and `"yeniden teslimat (redelivery)"` instead of literal mistranslations). Keep `stats` strictly factual (counts of maps, components, workflows, or findings—never invented scores).

```json
{
  "mode": "review | design",
  "ui": {
    "modeReview": "Localized header tag (optional)",
    "overviewMap": "Localized overview map title (optional)",
    "drillDown": "Localized drill-down badge (optional)",
    "searchPlaceholder": "Localized component search placeholder (optional)",
    "fitView": "Fit (optional)",
    "fullscreen": "Fullscreen (optional)",
    "toggleInspector": "Inspector (optional)"
  },
  "meta": {
    "title": "Short system title",
    "thesis": "One- or two-sentence architectural conclusion",
    "scope": "Inspected snapshot or target greenfield scope",
    "revision": "git sha or greenfield stage",
    "date": "YYYY-MM-DD"
  },
  "stats": [{ "value": "3", "label": "Factual count label" }],
  "maps": [
    {
      "id": "overview",
      "title": "System Overview",
      "summary": "Bird's-eye trust boundaries; pan/zoom or click a subsystem to drill down.",
      "workflowId": "optional-default-workflow-id",
      "lanes": [{ "id": "ingress", "title": "Trust / Runtime Zone", "boundaryNote": "Short boundary rule", "columns": 1 }],
      "nodes": [
        {
          "id": "billing_sub",
          "lane": "ingress",
          "kind": "SUBSYSTEM | HTTP API | WORKER | DB | BROKER | CACHE | EXTERNAL",
          "title": "Component or subsystem name",
          "status": "review: verified|defect|low-risk|measure|unverified ; design: core|boundary|assumed",
          "statusLabel": "Localized badge text (reserve defect/red strictly for P0-P1; use low-risk/copper-orange for P2; measure/gold for benchmarks)",
          "summary": "One concise responsibility line",
          "boundary": "Auth, data, or durability boundary enforced here",
          "locations": ["path/file.ext:12 (review) or concise invariant/contract (design)"],
          "drilldownMapId": "billing-detail (optional; must match an id in maps[])",
          "workflowId": "wf-1 (optional; jumps to workflow tab)",
          "notes": ["Linked risk, measurement needed, or design trade-off"]
        }
      ],
      "edges": [
        { "from": "billing_sub", "to": "db", "label": "SQL TX", "status": "normal | risk | low-risk | async | unverified" }
      ]
    }
  ],
  "workflows": [
    {
      "id": "wf-1",
      "mapId": "billing-detail (optional)",
      "title": "Critical workflow title",
      "summary": "One-sentence workflow goal",
      "steps": [
        {
          "from": "billing_sub (must match a node id in maps[])",
          "to": "db (must match a node id in maps[])",
          "operation": "Protocol or action",
          "status": "verified | defect | low-risk | measure | unverified | core | assumed",
          "statusLabel": "Localized status label",
          "location": "file:line or boundary name",
          "normal": "State change and acknowledgment behavior",
          "failure": "Exact timeout, crash, retry, duplicate, or DLQ behavior"
        }
      ]
    }
  ],
  "review": {
    "findings": [
      {
        "priority": "P0 | P1 | P2",
        "title": "Finding title",
        "status": "defect (P0-P1) | low-risk (P2) | measure | unverified",
        "evidenceStatus": "Localized evidence label",
        "location": "file:line",
        "impact": "Concrete workflow impact",
        "recommendation": "Single concise fix"
      }
    ],
    "keep": ["Decision worth keeping with file:line"],
    "nextSteps": ["Ordered remediation step"],
    "outOfScope": ["Uninspected subsystem or missing runtime evidence"]
  },
  "languageFlow": {
    "title": "Project Language & Runtime Architecture (Design mode)",
    "summary": "How data, types, and responsibilities flow across languages from user interaction to durable storage.",
    "polyglotRationale": "Why this exact language combination fits the workload and team—and which extra runtimes were intentionally avoided.",
    "layers": [
      {
        "id": "lang-api",
        "tier": "CORE API & DOMAIN",
        "language": "C# 12",
        "runtime": "ASP.NET Core 9",
        "nodeId": "optional-node-id-on-map",
        "responsibility": "Owns authorization, domain state transitions, and outbox writes.",
        "forbidden": "Never trusts client-computed totals or runs multi-minute exports on request threads.",
        "whyChosen": "Concrete workload, concurrency, type-safety, and team-mastery justification.",
        "tradeoff": "Honest trade-off vs. the main alternative language.",
        "contract": "OpenAPI 3.1 JSON to clients; parameterized ACID SQL transactions to PostgreSQL.",
        "guardrails": ["Global tenant filter on every query", "Explicit outbound HTTP timeouts + idempotency keys"]
      },
      {
        "id": "infra-broker",
        "tier": "MESSAGE BROKER (WHEN WARRANTED)",
        "language": "RabbitMQ 4",
        "runtime": "AMQP 0-9-1 · 3-Node Quorum & DLX",
        "nodeId": "optional-broker-node-id",
        "responsibility": "Routes domain events selectively to independent durable consumer queues with isolated backpressure.",
        "forbidden": "Never runs 2-node quorum clusters, requeue=true poison loops, or consumers that ack before durable commit.",
        "whyChosen": "Independent fan-out consumers need selective topic routing without stalling each other.",
        "tradeoff": "Adds broker cluster ops compared to PostgreSQL Outbox, justified once multiple independent consumers diverge.",
        "contract": "Topic exchange with publisher confirms, JSON schema + stable event_id, manual ack after consumer commit, DLX/DLQ on poison payloads.",
        "guardrails": ["Minimum 3-node quorum majority", "Explicit x-overflow policy and dead-letter queue replay path"]
      }
    ],
    "contracts": [
      {
        "from": "Dart (Flutter Mobile)",
        "to": "C# 12 (.NET 9 API)",
        "protocol": "HTTPS REST / JSON + Bearer JWT",
        "typeSafety": "Generated typed client from OpenAPI 3.1 spec in CI",
        "failureRule": "Client attaches UUID operationId for offline replay; server deduplicates idempotently"
      }
    ]
  },
  "design": {
    "invariants": ["Non-negotiable rule and exact enforcement boundary"],
    "assumptions": ["Stated assumption and what would reverse the choice"],
    "options": [
      {
        "name": "Option name",
        "recommended": true,
        "effort": "Delivery effort",
        "cost": "Operational cost",
        "securityConsistency": "Security and consistency boundary",
        "failureModes": "Key failure and recovery behavior",
        "adaptability": "How it evolves"
      }
    ],
    "validationSteps": ["Ordered build or verification check"],
    "triggers": [{ "signal": "Measurable or business threshold", "action": "Next architecture step" }]
  }
}
```

Include `review` when `"mode": "review"` and `design` when `"mode": "design"`. In `review` mode, reserve `"status": "defect"` (red) and `"status": "risk"` edges strictly for **P0/P1** critical or high-severity flaws; use `"status": "low-risk"` (copper-orange) for code-verified **P2** defense-in-depth, logging, or minor resilience improvements, and `"status": "measure"` (gold-yellow) strictly for `Measurement needed` items. Overview subsystem cards with `drilldownMapId` and zero `defect` children automatically roll up in the template to `X/Y SAĞLAM · DÜŞÜK RİSK` (`X/Y VERIFIED · LOW RISK`). Keep curriculum identifiers out of all labels, nodes, and notes.
