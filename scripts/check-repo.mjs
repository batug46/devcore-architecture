import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { basename, dirname, extname, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const skillDir = resolve(root, 'skills/devcore-architecture');
const entrypoint = resolve(skillDir, 'SKILL.md');
const scenarios = resolve(root, 'evals/scenarios.md');
const fixtures = resolve(root, 'evals/fixtures');
const errors = [];
const contents = new Map();

const display = (file) => relative(root, file).split(sep).join('/');
const fail = (file, message) => errors.push(`${display(file)}: ${message}`);

function markdownFiles(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(dir, entry.name);
    if (entry.isDirectory()) return markdownFiles(path);
    return entry.isFile() && extname(path) === '.md' ? [path] : [];
  }).sort();
}

function read(file) {
  if (!contents.has(file)) {
    if (!existsSync(file)) {
      fail(file, 'missing file');
      contents.set(file, '');
    } else {
      contents.set(file, readFileSync(file, 'utf8'));
    }
  }
  return contents.get(file);
}

function prose(file) {
  return read(file).replace(/^---\r?\n[\s\S]*?^---[ \t]*$/m, '')
    .replace(/^[ \t]*(`{3,}|~{3,})[^\r\n]*\r?\n[\s\S]*?^[ \t]*\1[ \t]*$/gm, '');
}

function headings(file) {
  const used = new Set();
  return [...prose(file).matchAll(/^[ \t]{0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$/gm)]
    .map(([, marks, title]) => {
      const base = title.toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s+/g, '-');
      let slug = base;
      for (let suffix = 1; used.has(slug); suffix += 1) slug = `${base}-${suffix}`;
      used.add(slug);
      return { level: marks.length, slug };
    });
}

function checkMetadata() {
  const frontmatter = read(entrypoint).match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  if (!frontmatter) {
    fail(entrypoint, 'missing YAML frontmatter');
    return;
  }
  // This repo uses plain single-line values for the two required fields.
  for (const field of ['name', 'description']) {
    const matches = [...frontmatter[1].matchAll(new RegExp(`^${field}:[ \\t]*([^\\r\\n]*)$`, 'gm'))];
    if (matches.length !== 1 || !matches[0][1].trim()) {
      fail(entrypoint, `expected one nonempty ${field} field`);
      continue;
    }
    const value = matches[0][1].trim();
    if (field === 'name' && (value !== basename(skillDir) || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(value) || value.length > 64)) {
      fail(entrypoint, 'name must be a valid skill name matching its directory');
    }
    if (field === 'description' && value.length > 1024) {
      fail(entrypoint, 'description exceeds 1024 characters');
    }
  }
}

function checkHtmlTemplate() {
  const templatePath = resolve(skillDir, 'assets/architecture-report-template.html');
  const html = read(templatePath);
  if (!html) return;
  const htmlWithoutData = html.replace(/<script\s+id=["']arch-data["']\s+type=["']application\/json["'][^>]*>[\s\S]*?<\/script>/i, '');
  const externalUrls = [...htmlWithoutData.matchAll(/https?:\/\/[^\s"'<>)]+/gi)]
    .map((m) => m[0])
    .filter((u) => u !== 'http://www.w3.org/2000/svg');
  if (externalUrls.length) {
    fail(templatePath, `external URLs are forbidden in offline template: ${externalUrls.join(', ')}`);
  }
  const dataMatch = html.match(/<script\s+id=["']arch-data["']\s+type=["']application\/json["'][^>]*>([\s\S]*?)<\/script>/i);
  if (!dataMatch) {
    fail(templatePath, 'missing <script id="arch-data" type="application/json"> payload');
    return;
  }
  try {
    const parsed = JSON.parse(dataMatch[1]);
    for (const key of ['mode', 'meta', 'workflows']) {
      if (!(key in parsed)) fail(templatePath, `sample #arch-data missing required key: ${key}`);
    }
    if (Array.isArray(parsed.maps) && parsed.maps.length > 0) {
      const mapIds = new Set(parsed.maps.map((m) => m.id));
      for (const m of parsed.maps) {
        for (const k of ['id', 'title', 'lanes', 'nodes', 'edges']) {
          if (!m[k] || (Array.isArray(m[k]) && m[k].length === 0)) {
            fail(templatePath, `sample #arch-data map "${m.id || '?'}" missing non-empty ${k}`);
          }
        }
        for (const n of m.nodes || []) {
          if (n.drilldownMapId && !mapIds.has(n.drilldownMapId)) {
            fail(templatePath, `sample #arch-data broken drilldownMapId: ${n.drilldownMapId}`);
          }
        }
      }
    } else {
      for (const key of ['lanes', 'nodes', 'edges']) {
        if (!Array.isArray(parsed[key]) || parsed[key].length === 0) {
          fail(templatePath, `sample #arch-data missing required non-empty array: ${key}`);
        }
      }
    }
  } catch (error) {
    fail(templatePath, `invalid JSON inside #arch-data: ${error.message}`);
  }
}

async function checkPreScanner() {
  const scannerPath = resolve(skillDir, 'scripts/scan-codebase.mjs');
  const source = read(scannerPath);
  if (!source) return;
  const forbiddenImport = /\b(?:from|import)\s+['"](?:node:)?(?:child_process|http|https|net|dns|dgram)['"]|\brequire\s*\(\s*['"](?:node:)?(?:child_process|http|https|net|dns|dgram)['"]\s*\)|\b(?:await\s+fetch|globalThis\.fetch)\s*\(/;
  const match = source.match(forbiddenImport);
  if (match) {
    fail(scannerPath, `pre-scanner must remain offline and read-only (disallowed API: ${match[0]})`);
    return;
  }
  try {
    const mod = await import(pathToFileURL(scannerPath).href);
    if (typeof mod.scanCodebase !== 'function' || typeof mod.formatScanMarkdown !== 'function') {
      fail(scannerPath, 'expected exported scanCodebase and formatScanMarkdown functions');
      return;
    }
    const sample = mod.scanCodebase(skillDir);
    const md = mod.formatScanMarkdown(sample);
    if (!sample?.totals?.activeFiles || !md.includes('# Architectural Pre-Scan Map')) {
      fail(scannerPath, 'pre-scanner self-check returned empty or malformed output');
    }
  } catch (error) {
    fail(scannerPath, `pre-scanner self-check failed: ${error.message}`);
  }
}

function checkAstAnalyzer() {
  const pyPath = resolve(skillDir, 'scripts/ast_analyzer.py');
  const reqPath = resolve(skillDir, 'scripts/requirements.txt');
  const pySource = read(pyPath);
  const reqSource = read(reqPath);
  if (pySource) {
    const forbiddenPyImport = /^\s*(?:import|from)\s+(?:urllib(?:\.request)?|http\.client|requests|httpx|aiohttp|socket|subprocess)\b/m;
    const match = pySource.match(forbiddenPyImport);
    if (match) {
      fail(pyPath, `Python AST analyzer must remain offline and subprocess-free (disallowed import: ${match[0].trim()})`);
    }
    if (!pySource.includes('def analyze_repository(')) {
      fail(pyPath, 'expected analyze_repository() entrypoint');
    }
  }
  if (reqSource) {
    for (const pkg of ['tree-sitter', 'tree-sitter-language-pack', 'sqlglot', 'networkx']) {
      if (!new RegExp(`^${pkg}\\b`, 'm').test(reqSource)) {
        fail(reqPath, `missing required dependency: ${pkg}`);
      }
    }
  }
}

const fixtureLinks = new Map();
const files = [resolve(root, 'README.md'), ...markdownFiles(skillDir), ...markdownFiles(resolve(root, 'evals'))];
checkMetadata();
checkHtmlTemplate();
await checkPreScanner();
checkAstAnalyzer();
read(scenarios);

for (const file of files) {
  const text = prose(file).replace(/`[^`\r\n]*`/g, '');
  for (const [, destination] of text.matchAll(/\[[^\]\r\n]*\]\(<?([^\s)>]+)>?\)/g)) {
    if (/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(destination)) continue;
    try {
      const [path, fragment = ''] = destination.split('#', 2).map(decodeURIComponent);
      const target = path ? resolve(path.startsWith('/') ? root : dirname(file), path.replace(/^\//, '')) : file;
      if (!existsSync(target)) {
        fail(file, `broken relative link: ${destination}`);
        continue;
      }
      if (fragment && statSync(target).isFile() && extname(target) === '.md' && !headings(target).some(({ slug }) => slug === fragment)) {
        fail(file, `missing heading anchor: ${destination}`);
      }
      if (file === scenarios && relative(fixtures, target).split(sep)[0] !== '..' && extname(target) === '.md') {
        if (!fixtureLinks.has(target)) fixtureLinks.set(target, new Set());
        fixtureLinks.get(target).add(fragment);
      }
    } catch (error) {
      fail(file, `could not check link ${destination}: ${error.message}`);
    }
  }
}

for (const file of markdownFiles(fixtures)) {
  const links = fixtureLinks.get(file);
  if (!links) {
    fail(file, 'fixture is not linked from evals/scenarios.md');
  } else if ([...links].some(Boolean)) {
    for (const { level, slug } of headings(file)) {
      if (level === 2 && !links.has(slug)) {
        fail(file, `fixture section #${slug} is not linked from evals/scenarios.md`);
      }
    }
  }
}

if (errors.length) {
  for (const error of errors) console.error(error);
  process.exitCode = 1;
} else {
  console.log(`Repository checks passed: skill metadata, ${files.length} Markdown files, and ${fixtureLinks.size} fixture files.`);
}
