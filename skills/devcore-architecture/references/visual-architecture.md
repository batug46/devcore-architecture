# Visual architecture presentations and discovery

Use this guide when the user wants a visual architecture blueprint for a new project, a visual X-Ray of an existing codebase, or focused diagrams in chat.

## 1. Hybrid delivery and read-only contract

- **In-chat Mermaid (default visual aid):** Safe in read-only mode (modifies no files). Include 1–2 concise Mermaid diagrams in chat whenever topology or step-by-step failure flow clarifies a review or design, or when the user asks for a diagram.
- **Standalone interactive HTML presentation:** Never modify project source files. Write a single standalone `.html` file (such as `architecture-blueprint.html` or `architecture-xray.html`) only when the user explicitly requests a visual presentation / HTML report or accepts a brief offer at the end of a review or design. If the output path sits inside a git repository, remind the user not to commit private review reports unintentionally.
- **Template-first rule:** Always build the HTML presentation by copying [architecture-report-template.html](../assets/architecture-report-template.html) verbatim and replacing only `<title>` and the JSON object inside `<script id="arch-data" type="application/json">...</script>`. Never hand-code replacement HTML/CSS/JS from scratch, never add external `http://` or `https://` CDNs, fonts, or scripts, and escape any literal `</script>` sequence inside JSON strings as `<\/script>`.

## 2. Greenfield discovery interview (Design mode)

When a user is starting a new project and asks for a system architecture or visual blueprint without supplying the constraints that determine the architecture, ask **one concise round of 3–5 high-leverage, stack-neutral questions** before drawing the blueprint. Skip any question the user already answered, and never ask trivial style questions.

Cover only the missing decision-reversing areas:
1. **Core workflow and non-negotiable invariant:** What are the 1–2 critical actions and which failure must never happen (for example, duplicate charges, overlapping bookings, cross-tenant data leaks, or lost orders)?
2. **Data ownership and trust boundaries:** Is data single-user, team/multi-tenant, or public? Are there role tiers, sensitive/regulated records, or external webhooks/APIs? (Phrase isolation universally—application guards, ORM/query filters, or database row-level security—rather than assuming one vendor unless the user named it.)
3. **Latency, async work, and client sync:** Which actions require an immediate response versus durable background execution (imports, PDFs, notifications, AI, billing), and is live push or offline editing required?
4. **Team capacity, budget, and downtime tolerance:** How many engineers will build and operate the system, what is the rough infrastructure budget, and how much maintenance/outage downtime is tolerable?
5. **Workload shape and 6–12 month growth vector:** Read-heavy, write-heavy, spiky bursts, or large payloads—and where is the first realistic scaling pressure expected?

If the user asks to skip questions and assume sensible defaults, state those assumptions explicitly and generate the blueprint immediately.

## 3. In-chat Mermaid quality rules

- **Keep diagrams readable (8–12 nodes max per diagram):** Never dump an entire codebase into one spaghetti chart. Use at most **2 focused diagrams**:
  1. **System & trust boundaries (`flowchart LR` or `flowchart TD`):** Group nodes with `subgraph` by runtime or trust boundary (Client/Edge, Ingress/Auth, Application, Durable State, External).
  2. **Critical workflow & failure/retry path (`sequenceDiagram` or `flowchart TD`):** Show the happy path alongside the key timeout, crash, retry, or dead-letter hop.
- **Universal syntax safety:** Use only `flowchart LR`, `flowchart TD`, or `sequenceDiagram`. Quote every node label containing parentheses, slashes, colons, or punctuation (for example, `api["HTTP API (Auth + Tenant Check)"]`). Never use HTML tags (`<br/>`, `<b>`) in labels.
- **Evidence honesty:** Use solid arrows (`-->`) for verified or chosen design paths and dashed arrows (`-.->`) for unverified (`Insufficient evidence`), asynchronous, or failure/dead-letter paths. Never invent load figures or maturity scores.

## 4. Standalone HTML JSON contract (`#arch-data`) and depth scaling

- **Depth scaling (do not flatten large systems into 5–7 vague boxes):**
  - Keep **in-chat Mermaid** concise (`8–12` nodes max per diagram) so chat remains scannable, while letting the **standalone Pan & Zoom HTML canvas** represent the real breadth of medium and large systems.
  - For a **small or single-flow scope**, one overview map (`6–12` nodes) plus `1–2` workflows (`4–8` steps) is sufficient.
  - For **medium/large codebases or full greenfield application designs**, populate **`maps[]` with multi-level drill-down** using the wide Pan & Zoom canvas:
    1. `maps[0]` (`System Overview`): **`10–24` top-level components across `4–7` runtime/trust lanes**—in Review mode, account for the complete live subsystem inventory (from [scan-codebase.mjs](../scripts/scan-codebase.mjs) when available) covering ingress/auth, every active domain/subsystem, data stores/schemas, workers/queues/cron, and external integrations. Dense lanes (`6+` nodes, or set optional `"columns": 2` / `3` on a lane) automatically expand into multi-column grids so large maps stay spacious and never become narrow vertical towers. Set `"drilldownMapId": "<subsystem-map-id>"` (and optional `"workflowId"`) on complex subsystems.
    2. `maps[1..N]` (**`3–8+` Subsystem Detail Maps**, scaling proportionally with the inspected critical domains): each detail map unpacks that subsystem's internal architecture end to end (`8–18` granular nodes per map: concrete routes/actions/controllers, auth/RBAC guards, services, specific DB tables/RLS policies/`SECURITY DEFINER` RPCs, exchanges/queues/DLQs, external API clients), allowing large multi-module reports to present **`40–100+` concrete, `file:line`-backed components** cleanly across drill-down layers.
    3. `workflows[]` (`3–6+` multi-stage workflows, `6–14` concrete stages each): trace every material hop from trigger through validation, state writes, async handoffs, and failure/retry/recovery behavior.
  - Keep edge labels short (`<= 20` chars) so SVG connectors stay crisp. Single-map top-level `lanes`/`nodes`/`edges` also remains supported for small single-flow reports.

Populate `<script id="arch-data" type="application/json">` in the user's language (override `ui` labels—including optional `searchPlaceholder`, `fitView`, `fullscreen`, `exitFullscreen`, `toggleInspector`—to match the user's language; omit `ui` for English defaults). Keep `stats` strictly factual (counts of maps, components, workflows, or findings—never invented scores).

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
          "status": "review: verified|defect|measure|unverified ; design: core|boundary|assumed",
          "statusLabel": "Localized badge text (e.g. Verified in code / Kodda doğrulandı)",
          "summary": "One concise responsibility line",
          "boundary": "Auth, data, or durability boundary enforced here",
          "locations": ["path/file.ext:12 (review) or concise invariant/contract (design)"],
          "drilldownMapId": "billing-detail (optional; must match an id in maps[])",
          "workflowId": "wf-1 (optional; jumps to workflow tab)",
          "notes": ["Linked risk, measurement needed, or design trade-off"]
        }
      ],
      "edges": [
        { "from": "billing_sub", "to": "db", "label": "SQL TX", "status": "normal | risk | async | unverified" }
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
          "from": "api",
          "to": "db",
          "operation": "Protocol or action",
          "status": "verified | defect | measure | unverified | core | assumed",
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
        "status": "defect | measure | unverified",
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

Include `review` when `"mode": "review"` and `design` when `"mode": "design"`. Keep curriculum identifiers out of all labels, nodes, and notes.
