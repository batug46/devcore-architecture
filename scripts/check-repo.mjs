import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { basename, dirname, extname, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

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
  const externalUrls = [...html.matchAll(/https?:\/\/[^\s"'<>)]+/gi)]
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
    for (const key of ['mode', 'meta', 'lanes', 'nodes', 'edges', 'workflows']) {
      if (!(key in parsed)) fail(templatePath, `sample #arch-data missing required key: ${key}`);
    }
  } catch (error) {
    fail(templatePath, `invalid JSON inside #arch-data: ${error.message}`);
  }
}

const fixtureLinks = new Map();
const files = [resolve(root, 'README.md'), ...markdownFiles(skillDir), ...markdownFiles(resolve(root, 'evals'))];
checkMetadata();
checkHtmlTemplate();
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
