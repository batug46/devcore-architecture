# DevCore Architecture

An instruction-only Agent Skill for evidence-based architecture reviews and design decisions, inspired by the DevCore curriculum. It does not bundle the curriculum app, source PDFs or slides, or private project files.

## Install and use

Copy only the [skill folder](skills/devcore-architecture/), not the repository root, into your project's `.agents/skills/` directory. The entrypoint should be `.agents/skills/devcore-architecture/SKILL.md`. Keep `SKILL.md`, `references/`, `assets/`, and `scripts/` together.

**Codex:** Start Codex from the project directory and invoke:

- `$devcore-architecture Review this repo's architecture without changing files. Verify whether large imports need a worker.`
- `$devcore-architecture Compare architectures for a small real-time game. We have two developers and want minimal operational overhead.`

For user-wide Codex discovery, install the same folder under `~/.agents/skills/` instead.

**Antigravity CLI:** Follow the [official setup guide](https://antigravity.google/docs/install/?tab=cli) if needed. From the project directory, start `agy --mode plan` and invoke:

- `/devcore-architecture Review this repo's architecture without changing files.`

**Claude Code:** Copy the [skill folder](skills/devcore-architecture/) into `.claude/skills/devcore-architecture/` (project) or `~/.claude/skills/devcore-architecture/` (user-wide), keeping `SKILL.md`, `references/`, `assets/`, and `scripts/` together, and invoke `/devcore-architecture`.

**Cursor and other Agent Skills-compatible tools:** Copy the same folder into `.cursor/skills/devcore-architecture/` or `.agents/skills/devcore-architecture/` (or user-wide `~/.cursor/skills/` / `~/.agents/skills/`), keeping `SKILL.md`, `references/`, `assets/`, and `scripts/` together.

The skill requires no separate app, API key, or MCP server. It uses the host agent's permitted repository access and ships with **two local, read-only, 100% offline analyzers**:

1. **Pure AST, Call-Graph & SQL X-Ray (`scripts/ast_analyzer.py` — Recommended):** Powered by `tree-sitter` (`tree-sitter-language-pack`), `networkx`, and `sqlglot`. Parses real syntax trees across TypeScript/JavaScript, Vue/Svelte, Dart/Flutter, Python, C#, Go, Java, Kotlin, Swift, PHP, Ruby, Rust, and C/C++; indexes exact `file:start-end` function spans, verbatim decorators, and external/SDK calls; builds module-import reachability and multi-hop function call graphs (`Entrypoint -> Service -> Leaf`); and chronologically replays SQL migrations into a complete, unfiltered live table/RLS/policy/`SECURITY DEFINER` schema ledger—with **zero heuristic assumptions or silent suppressions**, so the AI inspects exact code spans and makes all security and business-logic judgments directly in code.
2. **Zero-Dependency Fallback Pre-Scanner (`scripts/scan-codebase.mjs`):** Runs automatically on Node.js whenever Python or the AST packages are not installed.

### Deep AST Analyzer Setup (Recommended, one-time)

With Python 3.10+ installed, install dependencies from your installed skill folder (or from this repository root):

```sh
# From an installed skill folder (e.g. .agents/skills/devcore-architecture or ~/.claude/skills/devcore-architecture)
pip install -r .agents/skills/devcore-architecture/scripts/requirements.txt

# Or from this repository root (macOS / Linux)
pip install -r skills/devcore-architecture/scripts/requirements.txt

# Windows
py -3 -m pip install -r .agents/skills/devcore-architecture/scripts/requirements.txt
```

Verify locally on any repository (strictly read-only):

```sh
python .agents/skills/devcore-architecture/scripts/ast_analyzer.py /path/to/your-repo
```

It does not deploy, benchmark, or modify projects by default.

Documentation lookup is local-first. For a material claim that needs an online source, the skill asks for permission unless already given for the task. Context7 is optional; permitted web access to official sources is the fallback. See the [documentation lookup guide](skills/devcore-architecture/references/documentation-lookup.md).

## Example prompts

Use the examples below with `$devcore-architecture` in Codex or `/devcore-architecture` in Antigravity, Claude Code, and compatible tools. You can ask in your own language.

- **Review an existing project:** "Trace how an order is created. Show where payment and inventory updates happen, cite the relevant files and lines, and don't change any code."
- **Visual X-Ray of an existing project:** "Review this repo's architecture without changing source files, show the critical flow as a Mermaid diagram, and generate an offline HTML presentation (`architecture-xray.html`)."
- **Design a new project (pre-coding discovery + language flow):** "I'm building a multi-tenant field courier tracking and invoicing app from scratch (mobile + web panel). Ask me the key architectural questions first, then show the Project Language & Runtime Flow and system blueprint before we write any code."

DevCore answers in chat and distinguishes what the code verifies, what needs measurement, and where evidence is missing.

## Optional output formats

DevCore answers directly by default. To make a result easier to share, ask in plain language:

- "Put the findings in a table."
- "Write this architecture decision as a short decision note."
- "Show this architecture flow as a Mermaid diagram in chat."
- "Generate a standalone interactive HTML architecture presentation (`architecture-report.html`) without changing project source files."

Text templates and Mermaid diagrams stay in chat by default. Standalone HTML presentations are 100% offline (zero external CDNs) and are written only when you explicitly ask or confirm. See the [output templates](skills/devcore-architecture/references/output-templates.md) and [visual architecture guide](skills/devcore-architecture/references/visual-architecture.md).

![Interactive HTML architecture X-Ray preview](docs/visual-preview.png)

## Repository checks

With Node.js installed, run this from the repository root before submitting changes:

```sh
node scripts/check-repo.mjs
```

It checks required skill metadata, relative Markdown links and heading anchors, and evaluation fixture coverage. It uses no npm dependencies or network access and is not needed to install or use the skill. For multi-file behavioral evaluations outside the repo, generate deterministic synthetic targets with `node scripts/build-eval-repo.mjs --scale small|medium|large --out <dir>`, and optionally validate saved agent outputs and read-only target hashes with `node scripts/check-eval-output.mjs`. See the [manual evaluation scenarios](evals/scenarios.md) and [smoke test results](evals/results.md) for agent behavior checks.

## License

[MIT](LICENSE). The installable skill folder includes its own copy of the license.
