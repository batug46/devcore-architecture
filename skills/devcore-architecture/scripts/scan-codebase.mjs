import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { basename, dirname, extname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ALWAYS_SKIP_DIRS = new Set([
  '.git',
  '.hg',
  '.svn',
  'node_modules',
  '.venv',
  'venv',
  '__pycache__',
  '.mypy_cache',
  '.pytest_cache',
  'vendor',
  '.turbo',
  '.vercel',
  '.cache',
  '.idea',
  '.vscode',
  '.gradle',
  'Pods',
  '.dart_tool',
]);

const BUILD_SKIP_DIRS = new Set([
  'dist',
  'build',
  '.next',
  '.nuxt',
  '.svelte-kit',
  'out',
  'coverage',
  'bin',
  'obj',
  'target',
]);

const ARCHIVE_DIRS = new Set([
  'legacy_migrations',
  'old_migrations',
  'archive',
  'archived',
  'bak',
]);

const LOCK_AND_SKIP_FILES = new Set([
  'package-lock.json',
  'pnpm-lock.yaml',
  'yarn.lock',
  'bun.lockb',
  'bun.lock',
  'cargo.lock',
  'go.sum',
  'composer.lock',
  'poetry.lock',
  'gemfile.lock',
]);

const SECRET_FILE_RE = /^(?:\.env(?:\..+)?|id_rsa.*|id_ed25519.*|.*credentials.*\.json)$/i;
const SECRET_EXTS = new Set(['.pem', '.key', '.pfx', '.p12', '.crt', '.p8', '.jks', '.keystore']);
const MAX_FILE_BYTES = 1_500_000;

const LANG_BY_EXT = {
  '.ts': 'TypeScript',
  '.tsx': 'TypeScript',
  '.mts': 'TypeScript',
  '.cts': 'TypeScript',
  '.js': 'JavaScript',
  '.jsx': 'JavaScript',
  '.mjs': 'JavaScript',
  '.cjs': 'JavaScript',
  '.cs': 'C#',
  '.go': 'Go',
  '.py': 'Python',
  '.java': 'Java',
  '.kt': 'Kotlin',
  '.kts': 'Kotlin',
  '.rs': 'Rust',
  '.sql': 'SQL',
  '.prisma': 'Prisma',
  '.yml': 'YAML',
  '.yaml': 'YAML',
  '.json': 'JSON',
  '.jsonc': 'JSON',
  '.toml': 'TOML',
  '.xml': 'XML',
  '.csproj': 'C# Project',
  '.sln': 'Solution',
  '.md': 'Markdown',
  '.graphql': 'GraphQL',
  '.gql': 'GraphQL',
  '.proto': 'Protobuf',
};

const CODE_EXTS = new Set([
  '.ts', '.tsx', '.mts', '.cts', '.js', '.jsx', '.mjs', '.cjs',
  '.cs', '.go', '.py', '.java', '.kt', '.rs',
]);

const JS_TS_EXTS = new Set(['.ts', '.tsx', '.mts', '.cts', '.js', '.jsx', '.mjs', '.cjs']);

function toPosix(p) {
  return p.split(sep).join('/');
}

function lineNumberAt(text, index) {
  let line = 1;
  for (let i = 0; i < index && i < text.length; i += 1) {
    if (text.charCodeAt(i) === 10) line += 1;
  }
  return line;
}

function isSecretFile(name, ext) {
  if (SECRET_FILE_RE.test(name)) return true;
  if (SECRET_EXTS.has(ext)) return true;
  return false;
}

function isSkippedFile(name, ext) {
  const lower = name.toLowerCase();
  if (LOCK_AND_SKIP_FILES.has(lower)) return true;
  if (lower.endsWith('.min.js') || lower.endsWith('.min.css') || lower.endsWith('.map')) return true;
  if (isSecretFile(name, ext)) return true;
  if (!LANG_BY_EXT[ext] && lower !== 'dockerfile' && !lower.startsWith('dockerfile.')) return true;
  return false;
}

export function stripCommentsPreservingLines(text, ext) {
  const len = text.length;
  const out = new Array(len);

  if (ext === '.sql') {
    let i = 0;
    let inSingle = false;
    while (i < len) {
      const ch = text[i];
      const next = text[i + 1];
      if (inSingle) {
        out[i] = ch;
        if (ch === "'" && next === "'") {
          out[i + 1] = next;
          i += 2;
          continue;
        }
        if (ch === "'") inSingle = false;
        i += 1;
        continue;
      }
      if (ch === "'") {
        inSingle = true;
        out[i] = ch;
        i += 1;
      } else if (ch === '-' && next === '-') {
        while (i < len && text[i] !== '\n') {
          out[i] = ' ';
          i += 1;
        }
      } else if (ch === '/' && next === '*') {
        out[i] = ' ';
        out[i + 1] = ' ';
        i += 2;
        while (i < len && !(text[i] === '*' && text[i + 1] === '/')) {
          out[i] = text[i] === '\n' ? '\n' : ' ';
          i += 1;
        }
        if (i < len) {
          out[i] = ' ';
          out[i + 1] = ' ';
          i += 2;
        }
      } else {
        out[i] = ch;
        i += 1;
      }
    }
    return out.join('');
  }

  if (ext === '.py' || ext === '.yml' || ext === '.yaml' || ext === '.toml') {
    let i = 0;
    let quote = '';
    while (i < len) {
      const ch = text[i];
      if (quote) {
        out[i] = ch;
        if (ch === '\\' && i + 1 < len) {
          out[i + 1] = text[i + 1];
          i += 2;
          continue;
        }
        if (ch === quote) quote = '';
        i += 1;
        continue;
      }
      if (ch === "'" || ch === '"') {
        quote = ch;
        out[i] = ch;
        i += 1;
      } else if (ch === '#') {
        while (i < len && text[i] !== '\n') {
          out[i] = ' ';
          i += 1;
        }
      } else {
        out[i] = ch;
        i += 1;
      }
    }
    return out.join('');
  }

  // C-like languages: TS, JS, C#, Go, Java, Kotlin, Rust
  let i = 0;
  let quote = '';
  while (i < len) {
    const ch = text[i];
    const next = text[i + 1];
    if (quote) {
      out[i] = ch;
      if (ch === '\\' && quote !== '`' && i + 1 < len) {
        out[i + 1] = text[i + 1];
        i += 2;
        continue;
      }
      if (ch === '\\' && quote === '`' && i + 1 < len) {
        out[i + 1] = text[i + 1];
        i += 2;
        continue;
      }
      if (ch === quote) quote = '';
      i += 1;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === '`') {
      quote = ch;
      out[i] = ch;
      i += 1;
    } else if (ch === '/' && next === '/') {
      while (i < len && text[i] !== '\n') {
        out[i] = ' ';
        i += 1;
      }
    } else if (ch === '/' && next === '*') {
      out[i] = ' ';
      out[i + 1] = ' ';
      i += 2;
      while (i < len && !(text[i] === '*' && text[i + 1] === '/')) {
        out[i] = text[i] === '\n' ? '\n' : ' ';
        i += 1;
      }
      if (i < len) {
        out[i] = ' ';
        out[i + 1] = ' ';
        i += 2;
      }
    } else {
      out[i] = ch;
      i += 1;
    }
  }
  return out.join('');
}

function safeJsonParse(raw) {
  try {
    return JSON.parse(raw);
  } catch {
    try {
      const stripped = raw
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/(^|[^:\\])\/\/[^\r\n]*/g, '$1')
        .replace(/,\s*([}\]])/g, '$1');
      return JSON.parse(stripped);
    } catch {
      return null;
    }
  }
}

function isTestFile(rel) {
  const lower = rel.toLowerCase();
  return (
    /(?:^|\/)(?:test|tests|__tests__|spec|specs|test-support)\//.test(lower) ||
    /\.(?:test|spec)\.[a-z0-9]+$/.test(lower) ||
    /_test\.go$/.test(lower) ||
    /tests?\.cs$/.test(lower) ||
    /test\.java$/.test(lower) ||
    /(?:^|\/)test_[^/]+\.py$/.test(lower) ||
    /(?:^|\/)scripts\/(?:verify|test|bench|seed|generate)[-_]/.test(lower)
  );
}

function isLegacyPath(rel) {
  const lower = rel.toLowerCase();
  return /(?:^|\/)(?:legacy|legacy-v\d+|deprecated|orphan[^/]*)(?:\/|$)/.test(lower);
}

function isUiComponentPath(rel) {
  const lower = rel.toLowerCase();
  return (
    /(?:^|\/)(?:components|ui|charts|tables|panels|views|icons|styles)\//.test(lower) &&
    !/(?:^|\/)api\//.test(lower) &&
    !/(?:action|route|server|guard|auth)/.test(lower)
  );
}

function walkRepo(rootDir) {
  const files = [];
  const skippedBuildDirs = [];
  const archivedDirs = [];
  let secretFilesSkipped = 0;

  function visit(currentDir) {
    let entries;
    try {
      entries = readdirSync(currentDir, { withFileTypes: true });
    } catch {
      return;
    }
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      const fullPath = join(currentDir, entry.name);
      const rel = toPosix(relative(rootDir, fullPath));
      if (entry.isDirectory()) {
        const lower = entry.name.toLowerCase();
        if (ALWAYS_SKIP_DIRS.has(entry.name) || ALWAYS_SKIP_DIRS.has(lower)) continue;
        if (lower === 'graft' && currentDir === rootDir) {
          skippedBuildDirs.push(`${rel} (repo index)`);
          continue;
        }
        if (BUILD_SKIP_DIRS.has(entry.name) || BUILD_SKIP_DIRS.has(lower)) {
          skippedBuildDirs.push(rel);
          continue;
        }
        if (ARCHIVE_DIRS.has(lower)) {
          archivedDirs.push(rel);
          continue;
        }
        visit(fullPath);
      } else if (entry.isFile()) {
        const ext = extname(entry.name).toLowerCase();
        if (isSecretFile(entry.name, ext)) {
          secretFilesSkipped += 1;
          continue;
        }
        if (isSkippedFile(entry.name, ext)) continue;
        let stat;
        try {
          stat = statSync(fullPath);
        } catch {
          continue;
        }
        if (stat.size > MAX_FILE_BYTES) continue;
        files.push({ fullPath, rel, name: entry.name, ext, size: stat.size });
      }
    }
  }

  visit(rootDir);
  return { files, skippedBuildDirs, archivedDirs, secretFilesSkipped };
}

function classifySubsystem(rel, csprojDirs, hasMonorepoPackages) {
  const parts = rel.split('/');
  if (hasMonorepoPackages && (parts[0] === 'packages' || parts[0] === 'apps' || parts[0] === 'services') && parts.length >= 2) {
    return `${parts[0]}/${parts[1]}`;
  }
  for (const csDir of csprojDirs) {
    if (csDir && (rel === csDir || rel.startsWith(`${csDir}/`))) {
      return csDir;
    }
  }
  if (parts[0] === 'supabase' || parts[0] === 'db' || parts[0] === 'migrations' || parts[0] === 'prisma' || parts[0] === 'drizzle') {
    return parts.length >= 2 && (parts[1] === 'migrations' || parts[1] === 'functions')
      ? `${parts[0]}/${parts[1]}`
      : parts[0];
  }
  const srcOffset = parts[0] === 'src' ? 1 : 0;
  const sub = parts[srcOffset] || '';
  const next = parts[srcOffset + 1] || '';

  if (sub === 'app') {
    if (next === 'api' && parts[srcOffset + 2]) {
      const seg = parts[srcOffset + 2];
      if (!seg.includes('.')) return `domain:${seg}`;
      return 'app/api';
    }
    let idx = srcOffset + 1;
    while (idx < parts.length - 1 && /^\(.+\)$/.test(parts[idx])) idx += 1;
    const candidate = parts[idx];
    if (candidate && !candidate.includes('.') && !candidate.startsWith('[')) {
      if (candidate === 'api' && parts[idx + 1] && !parts[idx + 1].includes('.')) {
        return `domain:${parts[idx + 1]}`;
      }
      return `domain:${candidate}`;
    }
    return 'app/root';
  }
  if (['features', 'modules', 'domains', 'actions'].includes(sub) && next && !next.includes('.')) {
    return `domain:${next}`;
  }
  if (['routes', 'controllers', 'handlers', 'workers', 'jobs', 'messaging', 'auth', 'middleware', 'infra', 'cmd', 'internal', 'pkg'].includes(sub)) {
    return next && !next.includes('.') && ['internal', 'pkg', 'cmd'].includes(sub) ? `${sub}/${next}` : `${parts[0] === 'src' ? 'src/' : ''}${sub}`;
  }
  if (sub === 'components' || sub === 'ui') {
    return 'shared/ui';
  }
  if (sub === 'lib' || sub === 'utils' || sub === 'services' || sub === 'server') {
    return next && !next.includes('.') ? `${sub}/${next}` : `shared/${sub}`;
  }
  if (parts.length === 1) return 'root';
  return parts[0] === 'src' && sub ? `src/${sub}` : parts[0];
}

function extractEntrypoints(rel, ext, cleanText) {
  const entries = [];
  const lowerRel = rel.toLowerCase();
  const base = basename(rel).toLowerCase();

  if (JS_TS_EXTS.has(ext)) {
    // Next.js App Router route handler
    if (/(?:^|\/)app\/.*\/route\.[mc]?[jt]sx?$/.test(lowerRel) || /^route\.[mc]?[jt]sx?$/.test(base)) {
      for (const m of cleanText.matchAll(/export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b|export\s+const\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*=/g)) {
        const method = m[1] || m[2];
        entries.push({ kind: `HTTP ${method}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS' });
      }
    }
    // Next.js middleware / proxy
    if (/^(?:src\/)?(?:middleware|proxy)\.[mc]?[jt]sx?$/.test(lowerRel)) {
      const m = cleanText.match(/export\s+(?:default\s+)?(?:async\s+)?function\s+\w+|export\s+const\s+(?:middleware|proxy)\b/);
      entries.push({ kind: 'Edge/Request Proxy', line: m ? lineNumberAt(cleanText, m.index) : 1, isMutation: false });
    }
    // Next.js Server Actions
    if (/['"]use server['"]/.test(cleanText)) {
      let foundFn = false;
      for (const m of cleanText.matchAll(/export\s+async\s+function\s+(\w+)/g)) {
        foundFn = true;
        entries.push({ kind: `Server Action (${m[1]})`, line: lineNumberAt(cleanText, m.index), isMutation: true });
      }
      if (!foundFn) {
        entries.push({ kind: 'Server Action module', line: 1, isMutation: true });
      }
    }
    // Express / Fastify / Hono / Koa routes
    for (const m of cleanText.matchAll(/\b(?:app|router|server|fastify|api)\.(get|post|put|patch|delete|all)\s*\(\s*['"`]([^'"`]+)['"`]/gi)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `HTTP ${method} ${m[2]}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    // NestJS controller
    for (const m of cleanText.matchAll(/@(Get|Post|Put|Patch|Delete)\s*\(/g)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `NestJS ${method}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    // Route registry tables (e.g. export const httpRoutes = { 'GET /invoices': ... })
    for (const m of cleanText.matchAll(/['"`](GET|POST|PUT|PATCH|DELETE)\s+\/[^'"`]+['"`]\s*:/g)) {
      const method = m[1];
      entries.push({ kind: `Route Registry (${method})`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    // Queue & Kafka stream consumers
    for (const m of cleanText.matchAll(/\.(?:consume|process)\s*\(\s*['"`]([^'"`]+)['"`]/g)) {
      entries.push({ kind: `Queue Consumer (${m[1]})`, line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
    for (const m of cleanText.matchAll(/\bconsumer\.(?:run|subscribe)\s*\(/g)) {
      entries.push({ kind: 'Kafka Consumer', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
    // Pages API
    if (/(?:^|\/)pages\/api\//.test(lowerRel) && entries.length === 0) {
      entries.push({ kind: 'Pages API Route', line: 1, isMutation: true });
    }
  } else if (ext === '.cs') {
    for (const m of cleanText.matchAll(/\[Http(Get|Post|Put|Patch|Delete)(?:\s*\(([^)]*)\))?\]/g)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `ASP.NET ${method}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    if (entries.length === 0 && /\[ApiController\]|:\s*ControllerBase\b/.test(cleanText)) {
      const m = cleanText.match(/class\s+(\w+)/);
      entries.push({ kind: `ASP.NET Controller (${m ? m[1] : base})`, line: m ? lineNumberAt(cleanText, m.index) : 1, isMutation: true });
    }
    for (const m of cleanText.matchAll(/\.(MapGet|MapPost|MapPut|MapPatch|MapDelete)\s*\(\s*"([^"]+)"/g)) {
      const method = m[1].slice(3).toUpperCase();
      entries.push({ kind: `Minimal API ${method} ${m[2]}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    for (const m of cleanText.matchAll(/class\s+(\w+)\s*:[^{]*\b(?:BackgroundService|IHostedService|IConsumer<[^>]+>)/g)) {
      entries.push({ kind: `.NET Worker/Consumer (${m[1]})`, line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
    for (const m of cleanText.matchAll(/\bConsumerBuilder</g)) {
      entries.push({ kind: '.NET Kafka Consumer', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
  } else if (ext === '.go') {
    for (const m of cleanText.matchAll(/\.(HandleFunc|Handle|Get|Post|Put|Patch|Delete|GET|POST|PUT|PATCH|DELETE)\s*\(\s*["'`]([^"'`]+)["'`]/g)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `Go Route ${method} ${m[2]}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    for (const m of cleanText.matchAll(/\bRegister\w+Server\s*\(/g)) {
      entries.push({ kind: 'Go gRPC Server', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
    for (const m of cleanText.matchAll(/\b(?:ConsumePartition|ReadMessage|PollFetches)\s*\(/g)) {
      entries.push({ kind: 'Go Kafka Consumer', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
  } else if (ext === '.py') {
    for (const m of cleanText.matchAll(/@\w+\.(get|post|put|patch|delete|route|websocket)\s*\(\s*['"]([^'"]+)['"]/gi)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `Python ${method} ${m[2]}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
    if (base === 'urls.py') {
      for (const m of cleanText.matchAll(/\b(?:re_)?path\s*\(\s*['"]([^'"]*)['"]/g)) {
        entries.push({ kind: `Django URL ${m[1] || '/'}`, line: lineNumberAt(cleanText, m.index), isMutation: false });
      }
    }
    for (const m of cleanText.matchAll(/@(?:shared_task|\w+\.task)\b/g)) {
      entries.push({ kind: 'Celery Task', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
    for (const m of cleanText.matchAll(/\b(?:AIOKafkaConsumer|KafkaConsumer)\s*\(/g)) {
      entries.push({ kind: 'Python Kafka Consumer', line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
  } else if (ext === '.java' || ext === '.kt') {
    for (const m of cleanText.matchAll(/@(GetMapping|PostMapping|PutMapping|PatchMapping|DeleteMapping|RequestMapping)\b/g)) {
      entries.push({ kind: `JVM ${m[1]}`, line: lineNumberAt(cleanText, m.index), isMutation: m[1] !== 'GetMapping' });
    }
    for (const m of cleanText.matchAll(/@(RabbitListener|KafkaListener|Scheduled)\b/g)) {
      entries.push({ kind: `JVM ${m[1]}`, line: lineNumberAt(cleanText, m.index), isMutation: true });
    }
  } else if (ext === '.rs') {
    for (const m of cleanText.matchAll(/\.route\s*\(\s*"([^"]+)"/g)) {
      entries.push({ kind: `Rust Route ${m[1]}`, line: lineNumberAt(cleanText, m.index), isMutation: false });
    }
    for (const m of cleanText.matchAll(/#\[(get|post|put|patch|delete)\s*\(\s*"([^"]+)"/gi)) {
      const method = m[1].toUpperCase();
      entries.push({ kind: `Rust ${method} ${m[2]}`, line: lineNumberAt(cleanText, m.index), isMutation: method !== 'GET' });
    }
  }

  return entries;
}

function detectAuthGuards(cleanText, ext) {
  const tenantGuards = [];
  const loginGuards = [];
  let hasAllowAnonymous = false;

  if (JS_TS_EXTS.has(ext)) {
    const tenantMatches = cleanText.match(/\b(?:requireTenant\w*|requireCompany\w*|requireOrg\w*|requireWorkspace\w*|requireRole\w*|requireAdmin\w*|requirePermission\w*|requireMember\w*|checkPermission\w*|assertTenant\w*|assertCompany\w*|withTenant\w*|ensureTenant\w*|requireAuthContext\w*|getActiveCompany\w*|requireActiveCompany\w*)\b/g);
    if (tenantMatches) tenantGuards.push(...new Set(tenantMatches));
    const loginMatches = cleanText.match(/\b(?:requireLogin|requireAuth|requireSession|requireUser|getUser|getSession|auth\(\)|createServerClient|verifyToken)\b/g);
    if (loginMatches) loginGuards.push(...new Set(loginMatches));
  } else if (ext === '.cs') {
    if (/\[AllowAnonymous\]/.test(cleanText)) hasAllowAnonymous = true;
    const roleAuth = cleanText.match(/\[Authorize\s*\([^)]*(?:Roles|Policy)[^)]*\)\]/g);
    if (roleAuth) tenantGuards.push(...new Set(roleAuth));
    if (/\[Authorize\b/.test(cleanText) || /\.RequireAuthorization\s*\(/.test(cleanText)) {
      loginGuards.push('[Authorize]');
    }
  } else if (ext === '.java' || ext === '.kt') {
    if (/@(?:PreAuthorize|Secured|RolesAllowed)\b/.test(cleanText)) {
      tenantGuards.push('@PreAuthorize');
    }
  } else if (ext === '.py') {
    const depMatches = cleanText.match(/Depends\s*\(\s*(?:get_current_\w+|require_\w+)\s*\)|@login_required\b|@permission_required\b/g);
    if (depMatches) loginGuards.push(...new Set(depMatches));
  } else if (ext === '.go') {
    const goAuth = cleanText.match(/\b(?:RequireTenant\w*|RequireRole\w*|RequireAuth\w*|AuthMiddleware\w*)\b/g);
    if (goAuth) loginGuards.push(...new Set(goAuth));
  }

  return { tenantGuards, loginGuards, hasAllowAnonymous };
}

function resolveJsImport(spec, fromRel, fileSet, tsPaths, workspacePkgMap) {
  if (!spec) return null;
  if (workspacePkgMap.has(spec)) {
    return workspacePkgMap.get(spec);
  }
  for (const [pkgName, pkgEntry] of workspacePkgMap.entries()) {
    if (spec.startsWith(`${pkgName}/`)) return pkgEntry;
  }

  const candidates = [];
  if (spec.startsWith('.')) {
    const base = toPosix(join(dirname(fromRel), spec));
    candidates.push(base);
  } else {
    for (const { prefix, target } of tsPaths) {
      if (spec.startsWith(prefix)) {
        const rest = spec.slice(prefix.length);
        candidates.push(toPosix(join(target, rest)));
      }
    }
  }

  const exts = ['', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '/index.ts', '/index.tsx', '/index.js', '/index.mjs'];
  for (const cand of candidates) {
    const normalized = cand.replace(/^\.\//, '');
    const strippedJs = normalized.replace(/\.(?:js|mjs|cjs)$/, '');
    for (const e of exts) {
      if (fileSet.has(normalized + e)) return normalized + e;
      if (strippedJs !== normalized && fileSet.has(strippedJs + e)) return strippedJs + e;
    }
  }
  return null;
}

export function scanCodebase(targetDir, options = {}) {
  const startedAt = Date.now();
  const rootDir = resolve(targetDir || '.');
  if (!existsSync(rootDir)) {
    throw new Error(`Target directory not found: ${rootDir}`);
  }
  const maxHotspots = Number.isInteger(options.maxHotspots) && options.maxHotspots > 0 ? options.maxHotspots : 80;

  const { files, skippedBuildDirs, archivedDirs, secretFilesSkipped } = walkRepo(rootDir);
  const fileSet = new Set(files.map((f) => f.rel));

  const languageStats = new Map();
  const manifests = [];
  const orientationDocs = [];
  const csprojDirs = [];
  const workspacePkgMap = new Map();
  const tsPaths = [];
  const goModules = [];
  let hasMonorepoPackages = false;
  let totalLines = 0;

  // Read all files once in memory (UTF-8)
  const fileData = new Map();
  for (const f of files) {
    let raw = '';
    try {
      raw = readFileSync(f.fullPath, 'utf8');
    } catch {
      continue;
    }
    const lines = raw.length === 0 ? 0 : raw.split(/\r?\n/).length;
    totalLines += lines;
    const lang = LANG_BY_EXT[f.ext] || (f.name.toLowerCase().startsWith('dockerfile') ? 'Docker' : 'Other');
    const prev = languageStats.get(lang) || { files: 0, lines: 0 };
    prev.files += 1;
    prev.lines += lines;
    languageStats.set(lang, prev);

    const clean = CODE_EXTS.has(f.ext) || f.ext === '.sql' || f.ext === '.yml' || f.ext === '.yaml' || f.ext === '.toml'
      ? stripCommentsPreservingLines(raw, f.ext)
      : raw;

    fileData.set(f.rel, { ...f, raw, clean, lines, lang });

    const lowerName = f.name.toLowerCase();
    const parts = f.rel.split('/');
    if ((parts[0] === 'packages' || parts[0] === 'apps' || parts[0] === 'services') && parts.length >= 2) {
      hasMonorepoPackages = true;
    }

    // Detect manifests & orientation docs
    if (lowerName === 'package.json') {
      const pkg = safeJsonParse(raw);
      manifests.push({ rel: f.rel, kind: 'package.json', name: pkg?.name || dirname(f.rel) });
      if (pkg?.workspaces) hasMonorepoPackages = true;
      if (pkg?.name && f.rel !== 'package.json') {
        const pkgDir = dirname(f.rel);
        const mainCandidates = [
          pkg.main ? toPosix(join(pkgDir, pkg.main)) : '',
          toPosix(join(pkgDir, 'src/index.ts')),
          toPosix(join(pkgDir, 'src/index.js')),
          toPosix(join(pkgDir, 'src/server.ts')),
          toPosix(join(pkgDir, 'src/server.js')),
          toPosix(join(pkgDir, 'index.ts')),
        ].filter(Boolean);
        const entry = mainCandidates.find((c) => fileSet.has(c)) || f.rel;
        workspacePkgMap.set(pkg.name, entry);
      }
    } else if (lowerName === 'tsconfig.json' || lowerName === 'jsconfig.json') {
      manifests.push({ rel: f.rel, kind: lowerName });
      const cfg = safeJsonParse(raw);
      const baseUrl = cfg?.compilerOptions?.baseUrl || '.';
      const pathsObj = cfg?.compilerOptions?.paths || {};
      const cfgDir = dirname(f.rel) === '.' ? '' : dirname(f.rel);
      for (const [alias, targets] of Object.entries(pathsObj)) {
        if (!Array.isArray(targets) || !targets[0]) continue;
        const prefix = alias.replace(/\*$/, '');
        const target = toPosix(join(cfgDir, baseUrl, String(targets[0]).replace(/\*$/, '')));
        tsPaths.push({ prefix, target });
      }
    } else if (f.ext === '.csproj') {
      const csDir = dirname(f.rel) === '.' ? '' : dirname(f.rel);
      if (csDir) csprojDirs.push(csDir);
      manifests.push({ rel: f.rel, kind: 'csproj', name: basename(f.rel, '.csproj') });
    } else if (f.ext === '.sln') {
      manifests.push({ rel: f.rel, kind: 'sln', name: f.name });
    } else if (lowerName === 'go.mod') {
      const modMatch = raw.match(/^\s*module\s+(\S+)/m);
      if (modMatch) goModules.push({ dir: dirname(f.rel), modulePath: modMatch[1] });
      manifests.push({ rel: f.rel, kind: 'go.mod', name: modMatch?.[1] || f.rel });
    } else if (['pyproject.toml', 'requirements.txt', 'cargo.toml', 'pom.xml', 'build.gradle', 'build.gradle.kts', 'vercel.json', 'wrangler.toml', 'wrangler.jsonc', 'docker-compose.yml', 'docker-compose.yaml', 'compose.yaml', 'compose.yml'].includes(lowerName) || f.rel.endsWith('supabase/config.toml')) {
      manifests.push({ rel: f.rel, kind: lowerName });
    }

    if (['agents.md', 'claude.md', 'readme.md'].includes(lowerName) && parts.length <= 2) {
      orientationDocs.push(f.rel);
    } else if (parts[0] === 'graft' || (parts[0] === 'docs' && f.ext === '.md' && /arch|system|overview/i.test(lowerName))) {
      orientationDocs.push(f.rel);
    }
  }

  csprojDirs.sort((a, b) => b.length - a.length);

  // Pass 2: Extract entrypoints, imports, SQL schema, and per-file signals
  const subsystems = new Map();
  const entrypoints = [];
  const incomingImports = new Map();
  const outgoingImports = new Map();
  const hotspots = [];
  const seenHotspots = new Set();

  function addHotspot(category, rel, line, reason, priority = 'high') {
    const key = `${category}|${rel}|${line}`;
    if (seenHotspots.has(key)) return;
    seenHotspots.add(key);
    hotspots.push({ category, rel, line, reason, priority });
  }

  // SQL ledger accumulators
  const sqlDirs = new Set();
  const sqlTables = new Map(); // tableName -> { rel, line, rlsEnabled: boolean, policies: number }
  const sqlFunctions = []; // { name, rel, line, securityDefiner, hasSearchPath, isMutating }
  let sqlConcurrencyPrimitives = 0;

  // For sibling guard outlier comparison (grouped by directory)
  const routeDirGroups = new Map(); // dir -> [{ rel, line, tenantGuards, loginGuards, hasAllowAnonymous, isMutation, isWebhook, isAuthOrHealth }]

  // Track C# namespaces for reachability
  const csharpNamespaceFiles = new Map();
  for (const [rel, info] of fileData.entries()) {
    if (info.ext === '.cs') {
      const nsMatch = info.clean.match(/\bnamespace\s+([A-Za-z0-9_.]+)/);
      if (nsMatch) {
        if (!csharpNamespaceFiles.has(nsMatch[1])) csharpNamespaceFiles.set(nsMatch[1], []);
        csharpNamespaceFiles.get(nsMatch[1]).push(rel);
      }
    }
  }

  for (const [rel, info] of fileData.entries()) {
    const subsystemName = classifySubsystem(rel, csprojDirs, hasMonorepoPackages);
    if (!subsystems.has(subsystemName)) {
      subsystems.set(subsystemName, {
        name: subsystemName,
        files: 0,
        lines: 0,
        entrypoints: 0,
        mutationsOrRpcs: 0,
        hotspots: 0,
        anchors: [],
      });
    }
    const sub = subsystems.get(subsystemName);
    sub.files += 1;
    sub.lines += info.lines;

    const testFile = isTestFile(rel);

    // 2a. Entrypoints
    if (CODE_EXTS.has(info.ext) && !testFile) {
      const fileEntries = extractEntrypoints(rel, info.ext, info.clean);
      for (const e of fileEntries) {
        entrypoints.push({ rel, ...e, subsystem: subsystemName });
        sub.entrypoints += 1;
        if (e.isMutation) sub.mutationsOrRpcs += 1;
        if (sub.anchors.length < 3 && !sub.anchors.some((a) => a.startsWith(`${rel}:`))) {
          sub.anchors.push(`${rel}:${e.line}`);
        }
      }

      // Sibling auth guard tracking for routes/controllers/actions
      const lowerRel = rel.toLowerCase();
      const isRouteOrController =
        fileEntries.length > 0 ||
        /(?:^|\/)(?:routes|controllers|handlers|api|actions)\//.test(lowerRel) ||
        /controller\.cs$/i.test(rel);
      if (isRouteOrController && !isLegacyPath(rel) && !isUiComponentPath(rel)) {
        const guards = detectAuthGuards(info.clean, info.ext);
        const isWebhook = /webhook|hook|callback/i.test(rel);
        const isAuthOrHealth = /(?:^|\/)(?:health|ready|live|ping|login|logout|signin|signout|signup|register|callback|auth\/|public\/)/i.test(lowerRel);
        // Group Next.js app/api/<x>/route.ts by 'app/api' root so sibling API routes compare cleanly
        let groupDir = dirname(rel);
        if (/(?:^|\/)app\/api\/.+\/route\.[mc]?[jt]sx?$/.test(lowerRel)) {
          groupDir = lowerRel.includes('src/app/api/') ? 'src/app/api' : 'app/api';
        }
        if (!routeDirGroups.has(groupDir)) routeDirGroups.set(groupDir, []);
        routeDirGroups.get(groupDir).push({
          rel,
          line: fileEntries[0]?.line || 1,
          ...guards,
          isMutation: fileEntries.some((e) => e.isMutation) || /\b(?:INSERT|UPDATE|DELETE|\.insert\(|\.update\(|\.delete\(|\.upsert\(|\.rpc\()/i.test(info.clean),
          isWebhook,
          isAuthOrHealth,
        });
      }

      // 2b. Import extraction
      const targets = new Set();
      if (JS_TS_EXTS.has(info.ext)) {
        for (const m of info.clean.matchAll(/(?:import|export)\s+(?:[^'"`]*?\s+from\s+)?['"]([^'"]+)['"]|\brequire\s*\(\s*['"]([^'"]+)['"]\s*\)|\bimport\s*\(\s*['"]([^'"]+)['"]\s*\)/g)) {
          const spec = m[1] || m[2] || m[3];
          const resolved = resolveJsImport(spec, rel, fileSet, tsPaths, workspacePkgMap);
          if (resolved && resolved !== rel) targets.add(resolved);
        }
      } else if (info.ext === '.py') {
        for (const m of info.clean.matchAll(/^\s*(?:from\s+(\.{1,3}[A-Za-z0-9_.]*|[A-Za-z0-9_.]+)\s+import|import\s+([A-Za-z0-9_.]+))/gm)) {
          const mod = m[1] || m[2];
          if (!mod) continue;
          const relPath = mod.startsWith('.')
            ? toPosix(join(dirname(rel), mod.replace(/^\.+/, '').replace(/\./g, '/')))
            : mod.replace(/\./g, '/');
          for (const cand of [`${relPath}.py`, `${relPath}/__init__.py`]) {
            if (fileSet.has(cand)) targets.add(cand);
          }
        }
      } else if (info.ext === '.go') {
        for (const m of info.clean.matchAll(/"([^"]+)"/g)) {
          const imp = m[1];
          for (const gm of goModules) {
            if (imp.startsWith(`${gm.modulePath}/`)) {
              const subDir = toPosix(join(gm.dir === '.' ? '' : gm.dir, imp.slice(gm.modulePath.length + 1)));
              for (const f of fileSet) {
                if (f.endsWith('.go') && dirname(f) === subDir && f !== rel) targets.add(f);
              }
            }
          }
        }
      } else if (info.ext === '.rs') {
        for (const m of info.clean.matchAll(/\bmod\s+([a-zA-Z0-9_]+)\s*;/g)) {
          for (const cand of [toPosix(join(dirname(rel), `${m[1]}.rs`)), toPosix(join(dirname(rel), m[1], 'mod.rs'))]) {
            if (fileSet.has(cand)) targets.add(cand);
          }
        }
      } else if (info.ext === '.cs') {
        for (const m of info.clean.matchAll(/\busing\s+([A-Za-z0-9_.]+)\s*;/g)) {
          const nsFiles = csharpNamespaceFiles.get(m[1]);
          if (nsFiles) {
            for (const nf of nsFiles) {
              if (nf !== rel) targets.add(nf);
            }
          }
        }
      }

      outgoingImports.set(rel, targets);
      if (!testFile) {
        for (const t of targets) {
          if (!incomingImports.has(t)) incomingImports.set(t, new Set());
          incomingImports.get(t).add(rel);
        }
      }
    }

    // 2c. SQL analysis
    if (info.ext === '.sql') {
      const dir = dirname(rel);
      if (/migrat|schema|sql/i.test(dir) || dir === 'db' || dir === 'supabase') {
        sqlDirs.add(dir);
      }
      const SQL_RESERVED = new Set(['as', 'select', 'if', 'not', 'exists', 'temp', 'temporary', 'unlogged', 'public', 'storage', 'auth', 'extensions', 'only']);
      for (const m of info.clean.matchAll(/CREATE\s+(?:TEMP(?:ORARY)?\s+|UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:["`]?([a-zA-Z_][\w$]*)["`]?\.)?["`]?([a-zA-Z_][\w$]*)["`]?\s*(?:\(|AS\b)/gi)) {
        const tbl = m[2].toLowerCase();
        if (SQL_RESERVED.has(tbl)) continue;
        if (!sqlTables.has(tbl)) {
          sqlTables.set(tbl, { rel, line: lineNumberAt(info.clean, m.index), rlsEnabled: false, policies: 0 });
        }
      }
      for (const m of info.clean.matchAll(/ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:["`]?[\w]+["`]?\.)?["`]?([a-zA-Z_][\w$]*)["`]?\s+ENABLE\s+ROW\s+LEVEL\s+SECURITY/gi)) {
        const tbl = m[1].toLowerCase();
        const existing = sqlTables.get(tbl) || { rel, line: lineNumberAt(info.clean, m.index), rlsEnabled: false, policies: 0 };
        existing.rlsEnabled = true;
        sqlTables.set(tbl, existing);
      }
      for (const m of info.clean.matchAll(/CREATE\s+POLICY\s+(?:["`]?[^"`\s]+["`]?)\s+ON\s+(?:["`]?[\w]+["`]?\.)?["`]?([a-zA-Z_][\w$]*)["`]?/gi)) {
        const tbl = m[1].toLowerCase();
        const existing = sqlTables.get(tbl) || { rel, line: lineNumberAt(info.clean, m.index), rlsEnabled: false, policies: 0 };
        existing.policies += 1;
        sqlTables.set(tbl, existing);
      }
      for (const m of info.clean.matchAll(/CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:["`]?[\w]+["`]?\.)?["`]?([a-zA-Z_][\w$]*)["`]?/gi)) {
        const fnName = m[1];
        const startIdx = m.index;
        const line = lineNumberAt(info.clean, startIdx);
        const snippet = info.clean.slice(startIdx, Math.min(info.clean.length, startIdx + 3500));
        const securityDefiner = /\bSECURITY\s+DEFINER\b/i.test(snippet);
        const hasSearchPath = /\bSET\s+search_path\b/i.test(snippet);
        const isMutating = /\b(?:INSERT\s+INTO|UPDATE\s+\w+|DELETE\s+FROM)\b/i.test(snippet);
        sqlFunctions.push({ name: fnName, rel, line, securityDefiner, hasSearchPath, isMutating });
        if (isMutating) sub.mutationsOrRpcs += 1;
        if (securityDefiner && !hasSearchPath) {
          addHotspot('SQL-DEFINER-RPC-CHECK', rel, line, `SECURITY DEFINER function \`${fnName}\` without explicit \`SET search_path\``);
        }
      }
      const concMatches = info.clean.match(/\b(?:EXCLUDE\s+USING|FOR\s+UPDATE|SKIP\s+LOCKED|ON\s+CONFLICT|UNIQUE\s*\()/gi);
      if (concMatches) sqlConcurrencyPrimitives += concMatches.length;
    }

    // 2d. Infra YAML / JSON checks (Quorum replicas, Vercel crons)
    if ((info.ext === '.yml' || info.ext === '.yaml') && !testFile) {
      if (/\b(?:RabbitmqCluster|quorum|rabbitmq|etcd|zookeeper|kafka|postgres|patroni)\b/i.test(info.clean)) {
        const repMatch = info.clean.match(/\breplicas\s*:\s*2\b/);
        if (repMatch) {
          addHotspot('QUORUM-REPLICA-RISK', rel, lineNumberAt(info.clean, repMatch.index), 'Cluster specifies `replicas: 2` (2-node quorum loses majority on single-node restart/failure)');
        }
      }
    }
    if (info.name.toLowerCase() === 'vercel.json') {
      const vcfg = safeJsonParse(info.raw);
      if (Array.isArray(vcfg?.crons) && vcfg.crons.length > 0) {
        entrypoints.push({ rel, kind: `Vercel Crons (${vcfg.crons.length})`, line: 1, isMutation: true, subsystem: subsystemName });
        sub.entrypoints += vcfg.crons.length;
      }
    }
  }

  // Pass 3: Reachability from live roots
  const liveRoots = new Set();
  for (const [rel, info] of fileData.entries()) {
    if (isTestFile(rel) || isLegacyPath(rel)) continue;
    const lower = rel.toLowerCase();
    const base = basename(rel).toLowerCase();
    if (
      /(?:^|\/)app\/.*\/(?:route|page|layout|loading|error|not-found|default)\.[mc]?[jt]sx?$/.test(lower) ||
      /(?:^|\/)pages\//.test(lower) ||
      /^(?:src\/)?(?:middleware|proxy)\.[mc]?[jt]sx?$/.test(lower) ||
      /^(?:.*\/)?(?:server|main|index|app|bootstrap|program|startup)\.(?:ts|js|mjs|cjs|cs|go|py|rs)$/.test(lower) ||
      /(?:^|\/)cmd\/[^/]+\/main\.go$/.test(lower) ||
      /application\.(?:java|kt)$/.test(lower) ||
      /^(?:manage|wsgi|asgi)\.py$/.test(base) ||
      info.ext === '.sql' ||
      info.ext === '.yml' ||
      info.ext === '.yaml'
    ) {
      liveRoots.add(rel);
    }
  }
  for (const e of entrypoints) {
    if (!isLegacyPath(e.rel)) liveRoots.add(e.rel);
  }

  const reachable = new Set(liveRoots);
  const queue = [...liveRoots];
  while (queue.length > 0) {
    const curr = queue.shift();
    const outs = outgoingImports.get(curr);
    if (!outs) continue;
    for (const next of outs) {
      if (!reachable.has(next)) {
        reachable.add(next);
        queue.push(next);
      }
    }
  }

  // Pass 4: Pattern hotspots on LIVE (reachable or non-legacy) code files
  for (const [rel, info] of fileData.entries()) {
    if (!CODE_EXTS.has(info.ext) || isTestFile(rel)) continue;
    const isDeadLegacy = isLegacyPath(rel) && !reachable.has(rel);
    if (isDeadLegacy) continue;

    const text = info.clean;

    // Privileged / service-role client writes
    const privMatch = text.match(/\b(?:createAdminClient|supabaseAdmin|service_role|SUPABASE_SERVICE_ROLE_KEY|ServiceRole)\b/);
    if (privMatch && /\b(?:\.insert\(|\.update\(|\.delete\(|\.upsert\(|\.rpc\(|INSERT\s+INTO|UPDATE\s+|DELETE\s+FROM)/i.test(text)) {
      addHotspot('PRIVILEGED-CLIENT-WRITE', rel, lineNumberAt(text, privMatch.index), 'Privileged/service-role DB client used alongside writes/RPC; verify caller auth & tenant scoping');
    }

    // Queue poison requeue loop
    const nackMatch = text.match(/\b(?:nack|basic_nack|BasicNack|basicNack)\s*\([^)]*,\s*(?:true|True)\s*\)/);
    if (nackMatch) {
      addHotspot('QUEUE-POISON-REQUEUE', rel, lineNumberAt(text, nackMatch.index), 'Consumer requeues rejected message (`requeue=true`), risking poison-message infinite loop & DLQ bypass');
    }

    // Topic wildcard masking & max-length without overflow
    if (/\b(?:bindQueue|QueueBind)\b/.test(text) && /['"]#['"]/.test(text) && /['"][^'"]*\*[^'"]*['"]/.test(text)) {
      const m = text.match(/['"]#['"]/);
      addHotspot('TOPIC-ROUTING-MASK', rel, lineNumberAt(text, m.index), 'Topic exchange mixes catch-all `#` binding with single-segment `*` binding (can suppress mandatory unroutable returns)');
    }
    const maxLenMatch = text.match(/['"]x-max-length['"]\s*:/);
    if (maxLenMatch && !/['"]x-overflow['"]/.test(text)) {
      addHotspot('TOPIC-ROUTING-MASK', rel, lineNumberAt(text, maxLenMatch.index), 'Queue sets `x-max-length` without explicit `x-overflow` policy');
    }

    // Kafka stream risks (auto-commit data loss, weak producer acks)
    const kafkaAutoCommit = text.match(/(?:enable\.auto\.commit['"\s:=]+true|\bautoCommit\s*:\s*true|\bEnableAutoCommit\s*=\s*true)\b/i);
    if (kafkaAutoCommit) {
      addHotspot('KAFKA-STREAM-RISK', rel, lineNumberAt(text, kafkaAutoCommit.index), 'Kafka consumer enables auto-commit, risking offset advancement before durable processing finishes');
    }
    if (/\b(?:kafka|producer|sarama|confluent|rdkafka|KafkaTemplate)\b/i.test(text)) {
      const weakAcks = text.match(/(?:\backs\s*[:=]\s*(?:0|1|['"]0['"]|['"]1['"])|\bRequiredAcks\s*[:=]\s*(?:0|1|\w*\.(?:WaitForLocal|NoResponse))|\bAcks\.(?:Leader|None))\b/);
      if (weakAcks) {
        addHotspot('KAFKA-STREAM-RISK', rel, lineNumberAt(text, weakAcks.index), 'Kafka producer uses weak acks (0/1 instead of all/-1 + min.insync.replicas), risking acknowledged record loss on leader failover');
      }
    }

    // Redis blocking KEYS scan risk
    const redisKeys = text.match(/\b(?:redis|cacheClient|valkey)\w*\.(?:keys|Keys|KeysAsync)\s*\(/);
    if (redisKeys) {
      addHotspot('REDIS-CACHE-RISK', rel, lineNumberAt(text, redisKeys.index), 'Blocking O(N) Redis KEYS scan on live path; stalls single-threaded Redis event loop');
    }

    // Queue consumer without idempotency or error handling
    const consumeMatch = text.match(/\.(?:consume|basic_consume|BasicConsume)\s*\(|@(?:RabbitListener|KafkaListener)\b/);
    if (consumeMatch) {
      const hasIdemp = /\b(?:idempoten|dedup|event_id|eventId|messageId|ON\s+CONFLICT)\b/i.test(text);
      const hasAck = /\b(?:ack|BasicAck|basicAck)\s*\(/.test(text);
      const hasTry = /\b(?:try\s*\{|try:|catch\b|except\b)/.test(text);
      if (hasAck && (!hasIdemp || !hasTry)) {
        addHotspot('QUEUE-DELIVERY-CHECK', rel, lineNumberAt(text, consumeMatch.index), `Queue consumer with manual ack lacks visible ${!hasIdemp ? 'idempotency/dedup guard' : ''}${!hasIdemp && !hasTry ? ' and ' : ''}${!hasTry ? 'error/DLQ handling' : ''}`);
      }
    }

    // Webhook verification risks
    if (/webhook|hook|callback/i.test(rel) || /\b(?:hmac|signature|x-signature|stripe-signature)\b/i.test(text)) {
      const reserMatch = text.match(/\b(?:JSON\.stringify|json\.Marshal|json\.dumps)\s*\(/);
      const hmacMatch = text.match(/\b(?:hmac|createHmac|HMACSHA256|ComputeHash)\b/i);
      if (hmacMatch && reserMatch) {
        addHotspot('WEBHOOK-VERIFY-RISK', rel, lineNumberAt(text, reserMatch.index), 'Webhook signature check appears alongside JSON re-serialization; verify raw request bytes & constant-time compare');
      } else if (hmacMatch && !/\b(?:timingSafeEqual|hmac\.Equal|FixedTimeEquals|compare_digest|constant_time_compare)\b/.test(text)) {
        addHotspot('WEBHOOK-VERIFY-RISK', rel, lineNumberAt(text, hmacMatch.index), 'HMAC verification without visible constant-time comparison (`timingSafeEqual` / `hmac.Equal` / `FixedTimeEquals`)');
      }
    }

    // Outbound HTTP without timeout
    const outboundMatch = text.match(/\b(?:http\.DefaultClient|http\.Post\s*\(|http\.Get\s*\(|new\s+HttpClient\s*\(\s*\)|reqwest::(?:get|post)\s*\()/);
    if (outboundMatch && !/\b(?:Timeout|timeout|WithTimeout|AbortSignal|AbortController)\b/.test(text)) {
      addHotspot('OUTBOUND-NO-TIMEOUT', rel, lineNumberAt(text, outboundMatch.index), 'Outbound HTTP client call without explicit timeout/deadline');
    } else if (/\bfetch\s*\(\s*(?:['"`]https?:|[^)]*api|[^)]*url)/i.test(text) && !isUiComponentPath(rel) && !/\b(?:AbortSignal|AbortController|signal\s*:|timeout)\b/i.test(text)) {
      const fm = text.match(/\bfetch\s*\(/);
      if (fm && /(?:webhook|fulfill|partner|external|stripe|carrier|payment|mailer|client)/i.test(rel)) {
        addHotspot('OUTBOUND-NO-TIMEOUT', rel, lineNumberAt(text, fm.index), 'Server-side `fetch()` to external endpoint without visible `AbortSignal`/timeout');
      }
    }

    // Unbounded export (Measurement needed) — only on route/handler/export endpoints, not count(*) queries or pure CSV helper utilities
    if (/(?:export|download|report)/i.test(rel) && !/(?:^|\/)lib\/csv\.[mc]?[jt]s$/i.test(rel) && /\b(?:text\/csv|toCsv|xlsx|pdf|SELECT\s+(?!count\s*\())/i.test(text)) {
      if (!/\b(?:LIMIT\s+\$|LIMIT\s+\d|\.range\s*\(|\.limit\s*\(|createWriteStream|ReadableStream|TransformStream)\b/i.test(text)) {
        const em = text.match(/\b(?:toCsv|text\/csv|SELECT\s+)/i);
        addHotspot('UNBOUNDED-EXPORT-MEASURE', rel, em ? lineNumberAt(text, em.index) : 1, 'Export/report handler reads full result set without visible `LIMIT`/pagination/streaming (measurement needed)', 'medium');
      }
    }

    // Raw SQL string concatenation / interpolation on live files
    const rawSqlMatch = text.match(/(?:["'`]\s*(?:SELECT|INSERT|UPDATE|DELETE)\b[^"'`\n]*["']\s*\+|\$\{[^}]+\}[^`\n]*\b(?:WHERE|VALUES|SET)\b|(?:SELECT|INSERT|UPDATE|DELETE)\b[^`\n]*\$\{|fmt\.Sprintf\s*\(\s*"(?:SELECT|INSERT|UPDATE|DELETE)\b|\$"(?:SELECT|INSERT|UPDATE|DELETE)\b)/i);
    if (rawSqlMatch) {
      addHotspot('RAW-SQL-INTERPOLATION', rel, lineNumberAt(text, rawSqlMatch.index), 'Dynamic SQL string concatenation/interpolation on live path; verify parameterization');
    }

    // Credentialed CORS with wildcard or reflected origin
    const hasCredCors = /\b(?:credentials\s*:\s*true|AllowCredentials\s*\(\s*\))\b|['"]Access-Control-Allow-Credentials['"][^;\n]*['"]?true['"]?/i.test(text);
    if (hasCredCors) {
      const badOriginMatch = text.match(/\b(?:origin\s*:\s*(?:true|['"]\*['"])|AllowAnyOrigin\s*\(\s*\)|SetIsOriginAllowed\s*\(\s*[^)]*=>\s*true\s*\))|['"]Access-Control-Allow-Origin['"][^;\n]*(?:['"]\*['"]|req\.headers\.origin|request\.headers\.get\s*\(\s*['"]origin['"]\s*\))/i);
      if (badOriginMatch) {
        addHotspot('CORS-CREDENTIAL-RISK', rel, lineNumberAt(text, badOriginMatch.index), 'Credentialed CORS paired with wildcard or unvalidated reflected Origin');
      }
    }

    // Server-side outbound HTTP call to user/record-controlled URL without visible SSRF guard
    if (!isUiComponentPath(rel)) {
      const ssrfMatch = text.match(/\b(?:fetch|axios\.(?:get|post|put|patch|delete|request)|http\.(?:Get|Post)|httpClient\.(?:GetAsync|PostAsync|SendAsync))\s*\(\s*(?:[a-zA-Z_$][\w$]*\.)?(?:req\.body|body|payload|input|params|query|sub|subscription|webhook|endpoint|target)\.(?:url|targetUrl|webhookUrl|callbackUrl|endpointUrl|href)\b/);
      if (ssrfMatch && !/\b(?:isPrivateIp|isAllowedUrl|validateWebhookUrl|assertSafeUrl|ssrf|allowedHosts|blockPrivate)\b/i.test(text)) {
        addHotspot('SSRF-DYNAMIC-URL', rel, lineNumberAt(text, ssrfMatch.index), 'Outbound HTTP request targets a dynamic user/record URL without visible SSRF/private-IP validation');
      }
    }

    // Sensitive log risk
    const logMatch = text.match(/\b(?:console\.(?:log|info|warn|error)|log\.(?:Print\w*|Info\w*|Error\w*)|logger\.(?:info|warn|error|debug)|_logger\.Log\w+)\s*\([^)\n]*(?:Authorization|Bearer|cardToken|apiKey|password|clientSecret|accessToken|refreshToken)/i);
    if (logMatch) {
      addHotspot('SENSITIVE-LOG-RISK', rel, lineNumberAt(text, logMatch.index), 'Log statement references sensitive credential/token field');
    }
  }

  // Pass 4b: Sibling Auth / Tenant Guard Outlier Detection
  for (const [dir, items] of routeDirGroups.entries()) {
    const checkable = items.filter((it) => !it.isAuthOrHealth);
    if (checkable.length < 3) continue;

    const withTenant = checkable.filter((it) => it.tenantGuards.length > 0);
    const withAnyAuth = checkable.filter((it) => it.tenantGuards.length > 0 || it.loginGuards.length > 0);

    if (withTenant.length >= 2 && withTenant.length / checkable.length >= 0.6) {
      for (const it of checkable) {
        if (it.tenantGuards.length === 0) {
          const detail = it.loginGuards.length > 0
            ? `uses login-only guard (${it.loginGuards[0]}) while ${withTenant.length}/${checkable.length} siblings in \`${dir}\` enforce tenant/role guard (${withTenant[0].tenantGuards[0]})`
            : `omits tenant/role guard enforced by ${withTenant.length}/${checkable.length} siblings in \`${dir}\` (${withTenant[0].tenantGuards[0]})`;
          addHotspot('GUARD-OUTLIER', it.rel, it.line, detail);
        }
      }
    } else if (withAnyAuth.length >= 2 && withAnyAuth.length / checkable.length >= 0.6) {
      for (const it of checkable) {
        if (it.tenantGuards.length === 0 && it.loginGuards.length === 0) {
          const detail = it.hasAllowAnonymous
            ? `marks [AllowAnonymous] while ${withAnyAuth.length}/${checkable.length} siblings in \`${dir}\` enforce auth`
            : `has no visible auth guard while ${withAnyAuth.length}/${checkable.length} siblings in \`${dir}\` enforce auth (${withAnyAuth[0].loginGuards[0] || withAnyAuth[0].tenantGuards[0]})`;
          addHotspot('GUARD-OUTLIER', it.rel, it.line, detail);
        }
      }
    }
  }

  // Multiple migration roots warning
  const allMigrationRoots = [...sqlDirs, ...archivedDirs.filter((d) => /migrat/i.test(d))];
  if (allMigrationRoots.length >= 2) {
    addHotspot('MULTIPLE-MIGRATION-ROOTS', allMigrationRoots[0], 1, `Multiple migration/SQL roots found (${allMigrationRoots.join(', ')}); verify which path is authoritative vs. drift/archived`);
  }

  // Attach hotspot counts to subsystems
  for (const h of hotspots) {
    const sName = classifySubsystem(h.rel, csprojDirs, hasMonorepoPackages);
    const sub = subsystems.get(sName);
    if (sub) sub.hotspots += 1;
  }

  // Unreferenced / Dead-Path Candidates (grouped concisely by directory)
  const unreferencedByDir = new Map();
  for (const [rel, info] of fileData.entries()) {
    if (!CODE_EXTS.has(info.ext) || isTestFile(rel)) continue;
    if (reachable.has(rel)) continue;
    const incoming = incomingImports.get(rel);
    if (incoming && incoming.size > 0) continue;
    // Skip pure framework/UI leaf dirs unless legacy/worker/route
    const dir = dirname(rel);
    const groupKey = isLegacyPath(rel)
      ? (rel.startsWith('packages/') ? rel.split('/').slice(0, 2).join('/') : dir)
      : dir;
    if (!unreferencedByDir.has(groupKey)) {
      unreferencedByDir.set(groupKey, { dir: groupKey, files: [], isLegacy: isLegacyPath(rel), isUi: isUiComponentPath(rel) });
    }
    unreferencedByDir.get(groupKey).files.push(rel);
  }

  const deadPathCandidates = [...unreferencedByDir.values()]
    .filter((g) => g.isLegacy || !g.isUi || g.files.length >= 5)
    .sort((a, b) => Number(b.isLegacy) - Number(a.isLegacy) || b.files.length - a.files.length)
    .slice(0, 25);

  // SQL summary
  const tablesList = [...sqlTables.entries()];
  const tablesWithRls = tablesList.filter(([, t]) => t.rlsEnabled);
  const tablesWithoutRls = tablesList.filter(([, t]) => !t.rlsEnabled);
  const rlsWithoutPolicy = tablesWithRls.filter(([, t]) => t.policies === 0);
  // Deduplicate SQL functions by name (keep latest migration definition alphabetically)
  const latestSqlFunctions = new Map();
  for (const fn of sqlFunctions) {
    latestSqlFunctions.set(fn.name.toLowerCase(), fn);
  }
  const uniqueSqlFunctions = [...latestSqlFunctions.values()];
  const mutatingRpcs = uniqueSqlFunctions.filter((fn) => fn.isMutating || fn.securityDefiner);

  // Sort subsystems by entrypoints + hotspots + files
  const sortedSubsystems = [...subsystems.values()].sort(
    (a, b) => (b.hotspots * 10 + b.entrypoints * 3 + b.mutationsOrRpcs * 2 + b.files * 0.1) -
              (a.hotspots * 10 + a.entrypoints * 3 + a.mutationsOrRpcs * 2 + a.files * 0.1)
  );

  // Sort hotspots by severity/category priority
  const CATEGORY_RANK = {
    'GUARD-OUTLIER': 1,
    'PRIVILEGED-CLIENT-WRITE': 2,
    'QUEUE-POISON-REQUEUE': 3,
    'KAFKA-STREAM-RISK': 3,
    'QUORUM-REPLICA-RISK': 4,
    'TOPIC-ROUTING-MASK': 5,
    'CORS-CREDENTIAL-RISK': 5,
    'SSRF-DYNAMIC-URL': 6,
    'REDIS-CACHE-RISK': 6,
    'WEBHOOK-VERIFY-RISK': 6,
    'RAW-SQL-INTERPOLATION': 7,
    'SQL-DEFINER-RPC-CHECK': 8,
    'QUEUE-DELIVERY-CHECK': 9,
    'OUTBOUND-NO-TIMEOUT': 10,
    'SENSITIVE-LOG-RISK': 11,
    'MULTIPLE-MIGRATION-ROOTS': 12,
    'UNBOUNDED-EXPORT-MEASURE': 13,
  };
  hotspots.sort((a, b) => (CATEGORY_RANK[a.category] || 99) - (CATEGORY_RANK[b.category] || 99) || a.rel.localeCompare(b.rel));

  const durationMs = Date.now() - startedAt;

  return {
    rootDir: toPosix(rootDir),
    durationMs,
    totals: {
      activeFiles: files.length,
      totalLines,
      entrypoints: entrypoints.length,
      subsystems: sortedSubsystems.length,
      hotspots: hotspots.length,
      secretFilesSkipped,
    },
    languages: [...languageStats.entries()]
      .map(([name, st]) => ({ name, ...st }))
      .sort((a, b) => b.files - a.files),
    manifests,
    orientationDocs,
    skippedBuildDirs,
    archivedDirs,
    subsystems: sortedSubsystems,
    sql: {
      migrationDirs: [...sqlDirs].sort(),
      totalTables: tablesList.length,
      rlsEnabledTables: tablesWithRls.length,
      tablesWithoutRls: tablesWithoutRls.map(([name, t]) => ({ name, loc: `${t.rel}:${t.line}` })),
      rlsWithoutPolicy: rlsWithoutPolicy.map(([name, t]) => ({ name, loc: `${t.rel}:${t.line}` })),
      totalFunctions: sqlFunctions.length,
      securityDefinerCount: sqlFunctions.filter((f) => f.securityDefiner).length,
      concurrencyPrimitives: sqlConcurrencyPrimitives,
      keyRpcs: mutatingRpcs.slice(0, 35),
    },
    deadPathCandidates,
    hotspots: hotspots.slice(0, maxHotspots),
    truncatedHotspots: Math.max(0, hotspots.length - maxHotspots),
  };
}

export function formatScanMarkdown(report) {
  const lines = [];
  const t = report.totals;
  lines.push(`# Architectural Pre-Scan Map`);
  lines.push(`- **Scale:** ${t.activeFiles} active files, ${t.totalLines.toLocaleString('en-US')} lines, ${t.subsystems} subsystems, ${t.entrypoints} detected entrypoints, ${t.hotspots} hotspot candidates (scanned in ${report.durationMs} ms; ${t.secretFilesSkipped} secret/key files skipped).`);
  lines.push(`- **Languages:** ${report.languages.slice(0, 8).map((l) => `${l.name} (${l.files} files, ${l.lines} LOC)`).join(', ') || 'none'}`);
  if (report.manifests.length > 0) {
    lines.push(`- **Manifests & Runtime Config:** ${report.manifests.slice(0, 18).map((m) => `\`${m.rel}\``).join(', ')}${report.manifests.length > 18 ? ` (+${report.manifests.length - 18} more)` : ''}`);
  }
  if (report.orientationDocs.length > 0) {
    lines.push(`- **Orientation Docs (verify claims in code):** ${report.orientationDocs.slice(0, 10).map((d) => `\`${d}\``).join(', ')}`);
  }
  if (report.skippedBuildDirs.length > 0 || report.archivedDirs.length > 0) {
    const parts = [];
    if (report.skippedBuildDirs.length > 0) parts.push(`build/generated skipped: ${report.skippedBuildDirs.slice(0, 8).map((d) => `\`${d}\``).join(', ')}`);
    if (report.archivedDirs.length > 0) parts.push(`archived dirs excluded from active schema: ${report.archivedDirs.slice(0, 8).map((d) => `\`${d}\``).join(', ')}`);
    lines.push(`- **Skipped / Archived:** ${parts.join(' | ')}`);
  }

  lines.push('');
  lines.push(`## Complete Subsystem Inventory (${report.subsystems.length})`);
  lines.push('| Subsystem | Files | LOC | Entrypoints | Mutations/RPCs | Hotspots | Representative Anchors |');
  lines.push('|---|---:|---:|---:|---:|---:|---|');
  for (const s of report.subsystems) {
    const anchors = s.anchors.length > 0 ? s.anchors.map((a) => `\`${a}\``).join(', ') : '-';
    lines.push(`| \`${s.name}\` | ${s.files} | ${s.lines} | ${s.entrypoints} | ${s.mutationsOrRpcs} | ${s.hotspots} | ${anchors} |`);
  }

  if (report.sql.totalTables > 0 || report.sql.totalFunctions > 0 || report.sql.migrationDirs.length > 0) {
    lines.push('');
    lines.push('## Database, Migrations, RLS & RPC Ledger');
    lines.push(`- **SQL / Migration Directories:** ${report.sql.migrationDirs.map((d) => `\`${d}\``).join(', ') || 'none'}`);
    lines.push(`- **Tables:** ${report.sql.totalTables} total | **RLS enabled:** ${report.sql.rlsEnabledTables} | **Tables without RLS in SQL:** ${report.sql.tablesWithoutRls.length} | **Concurrency/Uniqueness primitives:** ${report.sql.concurrencyPrimitives}`);
    if (report.sql.tablesWithoutRls.length > 0 && report.sql.rlsEnabledTables > 0) {
      lines.push(`- **Tables missing \`ENABLE ROW LEVEL SECURITY\`:** ${report.sql.tablesWithoutRls.slice(0, 20).map((x) => `\`${x.name}\` (${x.loc})`).join(', ')}${report.sql.tablesWithoutRls.length > 20 ? ` (+${report.sql.tablesWithoutRls.length - 20} more)` : ''}`);
    }
    if (report.sql.rlsWithoutPolicy.length > 0) {
      lines.push(`- **RLS enabled with 0 \`CREATE POLICY\` statements:** ${report.sql.rlsWithoutPolicy.slice(0, 15).map((x) => `\`${x.name}\` (${x.loc})`).join(', ')}`);
    }
    if (report.sql.keyRpcs.length > 0) {
      lines.push(`- **Mutating / \`SECURITY DEFINER\` SQL Functions (${report.sql.totalFunctions} total, ${report.sql.securityDefinerCount} SECURITY DEFINER) — inspect bodies for domain invariants:**`);
      for (const fn of report.sql.keyRpcs) {
        const flags = [fn.securityDefiner ? 'SECURITY DEFINER' : '', fn.securityDefiner && !fn.hasSearchPath ? 'NO search_path' : '', fn.isMutating ? 'MUTATING' : ''].filter(Boolean).join(', ');
        lines.push(`  - \`${fn.rel}:${fn.line}\` — \`${fn.name}\` (${flags})`);
      }
    }
  }

  if (report.deadPathCandidates.length > 0) {
    lines.push('');
    lines.push('## Unreferenced / Dead-Path Candidates (0 live incoming imports)');
    for (const d of report.deadPathCandidates) {
      if (d.files.length <= 3) {
        lines.push(`- ${d.files.map((f) => `\`${f}\``).join(', ')}${d.isLegacy ? ' (legacy path)' : ''}`);
      } else {
        lines.push(`- \`${d.dir}/\` (${d.files.length} files, e.g. \`${d.files[0]}\`)${d.isLegacy ? ' (legacy path)' : ''}`);
      }
    }
  }

  lines.push('');
  lines.push(`## Prioritized Hotspot Candidates (${report.hotspots.length}${report.truncatedHotspots > 0 ? ` shown, +${report.truncatedHotspots} more` : ''})`);
  if (report.hotspots.length === 0) {
    lines.push('- No automated structural anomalies flagged; still inspect shared backbone, auth guards, and critical workflows directly.');
  } else {
    for (const h of report.hotspots) {
      lines.push(`- **[${h.category}]** \`${h.rel}:${h.line}\` — ${h.reason}`);
    }
  }

  lines.push('');
  lines.push('## Proportional Deep-Reading Guidance');
  lines.push('- This scan is a **high-recall structural map, not proof of business logic**.');
  lines.push('- Open **every** live hotspot above to verify or refute it in source code, read the shared backbone (auth/proxy/middleware, manifests, authoritative migrations/RLS/RPCs), and inspect live entrypoints and mutating handlers across **all** active subsystems in scope.');
  lines.push('- **Do not stop at a fixed small file quota:** if the repository has more active modules, mutating workflows, or SQL RPCs, open proportionally more targeted files and line ranges (40–80+ spans on large multi-module repos when warranted).');

  return `${lines.join('\n')}\n`;
}

function runCli() {
  const argv = process.argv.slice(2);
  let targetDir = '.';
  let asJson = false;
  let maxHotspots = 80;

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--json') {
      asJson = true;
    } else if (arg === '--max-hotspots' && i + 1 < argv.length) {
      const n = Number(argv[i + 1]);
      if (!Number.isInteger(n) || n <= 0) {
        throw new Error(`Invalid --max-hotspots value: ${argv[i + 1]}`);
      }
      maxHotspots = n;
      i += 1;
    } else if (arg === '-h' || arg === '--help') {
      console.log('Usage: node scan-codebase.mjs [target-dir] [--json] [--max-hotspots <N>]');
      return;
    } else if (!arg.startsWith('-')) {
      targetDir = arg;
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }

  const report = scanCodebase(targetDir, { maxHotspots });
  if (asJson) {
    console.log(JSON.stringify(report, null, 2));
  } else {
    process.stdout.write(formatScanMarkdown(report));
  }
}

const isDirectRun = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isDirectRun) {
  try {
    runCli();
  } catch (err) {
    console.error(`ERROR: ${err.message}`);
    process.exitCode = 1;
  }
}
