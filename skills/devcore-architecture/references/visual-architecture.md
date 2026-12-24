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

## 4. Standalone HTML JSON contract (`#arch-data`)

Populate `<script id="arch-data" type="application/json">` in the user's language (override `ui` labels to match the user's language; omit `ui` for English defaults). Keep `stats` strictly factual (counts of inspected workflows, components, or findings—never invented scores).

```json
{
  "mode": "review | design",
  "ui": {
    "modeReview": "Localized header tag (optional)",
    "tabTopology": "Localized tab 1 label (optional)"
  },
  "meta": {
    "title": "Short system title",
    "thesis": "One- or two-sentence architectural conclusion",
    "scope": "Inspected snapshot or target greenfield scope",
    "revision": "git sha or greenfield stage",
    "date": "YYYY-MM-DD"
  },
  "stats": [{ "value": "4", "label": "Factual count label" }],
  "lanes": [{ "id": "ingress", "title": "Trust / Runtime Zone", "boundaryNote": "Short boundary rule" }],
  "nodes": [
    {
      "id": "api",
      "lane": "ingress",
      "kind": "HTTP API | WORKER | DB | BROKER | CACHE | EXTERNAL",
      "title": "Component name",
      "status": "review: verified|defect|measure|unverified ; design: core|boundary|assumed",
      "statusLabel": "Localized badge text (e.g. Verified in code / Kodda doğrulandı)",
      "summary": "One concise responsibility line",
      "boundary": "Auth, data, or durability boundary enforced here",
      "locations": ["path/file.ext:12 (review) or concise invariant/contract (design)"],
      "notes": ["Linked risk, measurement needed, or design trade-off"]
    }
  ],
  "edges": [
    { "from": "api", "to": "db", "label": "SQL TX", "status": "normal | risk | async | unverified" }
  ],
  "workflows": [
    {
      "id": "wf-1",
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
