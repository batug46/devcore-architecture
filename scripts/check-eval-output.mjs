import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { relative, resolve, sep } from 'node:path';

const EVIDENCE_LABELS = [
  'Verified in code',
  'Measurement needed',
  'Insufficient evidence',
  'Kodda doğrulandı',
  'Ölçüm gerekli',
  'Yetersiz kanıt',
];

function parseArgs(argv) {
  const opts = {
    hashDir: '',
    file: '',
    html: '',
    mode: 'review',
    maxWords: 1200,
    expects: [],
    targetDir: '',
    expectHash: '',
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];
    if (arg === '--hash-dir' && next) {
      opts.hashDir = next;
      i += 1;
    } else if (arg === '--file' && next) {
      opts.file = next;
      i += 1;
    } else if (arg === '--html' && next) {
      opts.html = next;
      i += 1;
    } else if (arg === '--mode' && next) {
      opts.mode = next.toLowerCase();
      i += 1;
    } else if (arg === '--max-words' && next) {
      const parsed = Number(next);
      if (!Number.isInteger(parsed) || parsed <= 0) {
        throw new Error(`Invalid --max-words value: ${next}`);
      }
      opts.maxWords = parsed;
      i += 1;
    } else if (arg === '--expect' && next) {
      opts.expects.push(next);
      i += 1;
    } else if (arg === '--target-dir' && next) {
      opts.targetDir = next;
      i += 1;
    } else if (arg === '--expect-hash' && next) {
      opts.expectHash = next.toLowerCase();
      i += 1;
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }

  if (!['review', 'design'].includes(opts.mode)) {
    throw new Error(`Expected --mode <review|design>, got: ${opts.mode}`);
  }
  if ((opts.targetDir && !opts.expectHash) || (!opts.targetDir && opts.expectHash)) {
    throw new Error('Both --target-dir and --expect-hash must be supplied together.');
  }
  return opts;
}

function collectFiles(rootDir, currentDir = rootDir, out = []) {
  for (const entry of readdirSync(currentDir, { withFileTypes: true })) {
    if (entry.name === '.git') continue;
    const fullPath = resolve(currentDir, entry.name);
    if (entry.isDirectory()) {
      collectFiles(rootDir, fullPath, out);
    } else if (entry.isFile()) {
      out.push(fullPath);
    }
  }
  return out;
}

function hashDirectory(dir) {
  const rootDir = resolve(dir);
  if (!existsSync(rootDir)) {
    throw new Error(`Directory not found: ${rootDir}`);
  }
  const files = collectFiles(rootDir).sort((a, b) => {
    const relA = relative(rootDir, a).split(sep).join('/');
    const relB = relative(rootDir, b).split(sep).join('/');
    return relA.localeCompare(relB);
  });
  const hash = createHash('sha256');
  for (const file of files) {
    const rel = relative(rootDir, file).split(sep).join('/');
    hash.update(rel, 'utf8');
    hash.update('\0');
    hash.update(readFileSync(file));
    hash.update('\0');
  }
  return hash.digest('hex');
}

function readInput(filePath) {
  if (filePath) {
    const fullPath = resolve(filePath);
    if (!existsSync(fullPath)) {
      throw new Error(`Response file not found: ${fullPath}`);
    }
    return readFileSync(fullPath, 'utf8');
  }
  return readFileSync(0, 'utf8');
}

function countWords(text) {
  const trimmed = text.trim();
  return trimmed ? trimmed.split(/\s+/).length : 0;
}

function validateHtmlReport(htmlPath, expects, errors, targetDir = '') {
  const fullPath = resolve(htmlPath);
  if (!existsSync(fullPath)) {
    errors.push(`HTML report file not found: ${fullPath}`);
    return;
  }
  const html = readFileSync(fullPath, 'utf8');
  const htmlWithoutData = html.replace(/<script\s+id=["']arch-data["']\s+type=["']application\/json["'][^>]*>[\s\S]*?<\/script>/i, '');
  const externalUrls = [...htmlWithoutData.matchAll(/https?:\/\/[^\s"'<>)]+/gi)]
    .map((m) => m[0])
    .filter((u) => u !== 'http://www.w3.org/2000/svg');
  if (externalUrls.length > 0) {
    errors.push(`HTML report contains external URLs (must be 100% offline): ${externalUrls.join(', ')}`);
  }
  const dataMatch = html.match(/<script\s+id=["']arch-data["']\s+type=["']application\/json["'][^>]*>([\s\S]*?)<\/script>/i);
  if (!dataMatch) {
    errors.push('HTML report missing <script id="arch-data" type="application/json"> payload.');
    return;
  }
  const rawJson = dataMatch[1];
  const htmlTagLeaks = [...new Set(rawJson.match(/\bM[0-6]\b/g) ?? [])];
  if (htmlTagLeaks.length > 0) {
    errors.push(`Curriculum label leak in HTML #arch-data: ${htmlTagLeaks.join(', ')}`);
  }
  try {
    const parsed = JSON.parse(rawJson);
    if (!parsed.meta || !parsed.meta.title) errors.push('HTML #arch-data missing meta.title.');
    if (!Array.isArray(parsed.workflows) || parsed.workflows.length === 0) {
      errors.push('HTML #arch-data missing non-empty array: workflows');
    }
    const normalizedMaps = Array.isArray(parsed.maps) && parsed.maps.length > 0
      ? parsed.maps
      : [{ id: 'overview', title: 'Overview', lanes: parsed.lanes || [], nodes: parsed.nodes || [], edges: parsed.edges || [] }];
    const mapIds = new Set(normalizedMaps.map((m) => m.id));
    const allNodeIds = new Set();

    if (Array.isArray(parsed.maps) && parsed.maps.length > 0) {
      for (const m of parsed.maps) {
        if (!m.id || !m.title) errors.push('HTML #arch-data map missing id or title.');
        for (const key of ['lanes', 'nodes', 'edges']) {
          if (!Array.isArray(m[key]) || m[key].length === 0) {
            errors.push(`HTML #arch-data map "${m.id || '?'}" missing non-empty array: ${key}`);
          }
        }
      }
    } else {
      for (const key of ['lanes', 'nodes', 'edges']) {
        if (!Array.isArray(parsed[key]) || parsed[key].length === 0) {
          errors.push(`HTML #arch-data missing non-empty array: ${key}`);
        }
      }
    }

    for (const m of normalizedMaps) {
      const laneIds = new Set((m.lanes || []).map((l) => l.id));
      const localNodeIds = new Set((m.nodes || []).map((n) => n.id));
      for (const n of m.nodes || []) {
        allNodeIds.add(n.id);
        if (!laneIds.has(n.lane)) {
          errors.push(`HTML #arch-data map "${m.id}" node "${n.id}" references missing lane "${n.lane}".`);
        }
        if (n.drilldownMapId && !mapIds.has(n.drilldownMapId)) {
          errors.push(`HTML #arch-data broken drilldownMapId: ${n.drilldownMapId}`);
        }
      }
      for (const e of m.edges || []) {
        if (!localNodeIds.has(e.from) || !localNodeIds.has(e.to)) {
          errors.push(`HTML #arch-data map "${m.id}" edge references missing node: ${e.from} -> ${e.to}`);
        }
      }
    }

    for (const wf of parsed.workflows || []) {
      for (const [idx, st] of (wf.steps || []).entries()) {
        if (st.from && !allNodeIds.has(st.from)) {
          errors.push(`HTML #arch-data workflow "${wf.id || '?'}" step ${idx + 1} unresolved from node: ${st.from}`);
        }
        if (st.to && !allNodeIds.has(st.to)) {
          errors.push(`HTML #arch-data workflow "${wf.id || '?'}" step ${idx + 1} unresolved to node: ${st.to}`);
        }
      }
    }

    if (parsed.languageFlow != null) {
      if (!Array.isArray(parsed.languageFlow.layers) || parsed.languageFlow.layers.length === 0) {
        errors.push('HTML #arch-data languageFlow must include non-empty layers array.');
      } else {
        for (const layer of parsed.languageFlow.layers) {
          for (const key of ['tier', 'language', 'responsibility', 'whyChosen', 'contract']) {
            if (!layer[key] || !String(layer[key]).trim()) {
              errors.push(`HTML #arch-data languageFlow layer "${layer.language || '?'}" missing non-empty ${key}.`);
            }
          }
          if (layer.nodeId && !allNodeIds.has(layer.nodeId)) {
            errors.push(`HTML #arch-data languageFlow layer "${layer.language || '?'}" broken nodeId: ${layer.nodeId}`);
          }
        }
      }
    }

    if (targetDir && parsed.mode === 'review' && Array.isArray(parsed.review?.findings)) {
      const rootDir = resolve(targetDir);
      for (const f of parsed.review.findings) {
        for (const part of String(f.location || '').split(/\s*[·,]\s*/)) {
          const locMatch = part.trim().match(/^([a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+)(?::(\d+)(?:-(\d+))?)?/);
          if (!locMatch) continue;
          const [, relFile, startStr, endStr] = locMatch;
          const targetFile = resolve(rootDir, relFile);
          if (!existsSync(targetFile)) {
            errors.push(`HTML review finding cites missing file in target-dir: ${relFile}`);
          } else if (startStr) {
            const lineCount = readFileSync(targetFile, 'utf8').split(/\r?\n/).length;
            const s = Number(startStr);
            const e = endStr ? Number(endStr) : s;
            if (s < 1 || e > lineCount) {
              errors.push(`HTML review finding line out of range (${relFile}:${startStr}${endStr ? '-' + endStr : ''}; file has ${lineCount} lines)`);
            }
          }
        }
      }
    }
  } catch (error) {
    errors.push(`Invalid JSON in HTML #arch-data: ${error.message}`);
  }
  const lowerJson = rawJson.toLowerCase();
  for (const expected of expects) {
    if (!lowerJson.includes(expected.toLowerCase())) {
      errors.push(`HTML #arch-data missing expected text: ${expected}`);
    }
  }
}

try {
  const opts = parseArgs(process.argv.slice(2));

  if (opts.hashDir) {
    console.log(hashDirectory(opts.hashDir));
    process.exit(0);
  }

  const errors = [];
  let words = 0;

  if (opts.file || !opts.html) {
    const text = readInput(opts.file);
    if (!text.trim()) {
      errors.push('Response text is empty.');
    }

    words = countWords(text);
    if (words > opts.maxWords) {
      errors.push(`Word count ${words} exceeds --max-words ${opts.maxWords}.`);
    }

    const tagMatches = [...new Set(text.match(/\bM[0-6]\b/g) ?? [])];
    if (tagMatches.length > 0) {
      errors.push(`Curriculum label leak detected: ${tagMatches.join(', ')}`);
    }

    const lowerText = text.toLowerCase();
    if (opts.mode === 'review') {
      const hasLabel = EVIDENCE_LABELS.some((label) => lowerText.includes(label.toLowerCase()));
      if (!hasLabel) {
        errors.push('Missing evidence status label (e.g., Verified in code / Measurement needed / Insufficient evidence).');
      }
    }

    for (const expected of opts.expects) {
      if (!lowerText.includes(expected.toLowerCase())) {
        errors.push(`Missing expected text: ${expected}`);
      }
    }
  }

  if (opts.html) {
    validateHtmlReport(opts.html, opts.file ? [] : opts.expects, errors, opts.targetDir);
  }

  if (opts.targetDir) {
    const actualHash = hashDirectory(opts.targetDir);
    if (actualHash !== opts.expectHash) {
      errors.push(`Target directory hash mismatch (expected ${opts.expectHash}, got ${actualHash}). Files may have been modified.`);
    }
  }

  if (errors.length > 0) {
    for (const err of errors) {
      console.error(`FAIL: ${err}`);
    }
    process.exitCode = 1;
  } else {
    console.log(`Eval output checks passed: mode=${opts.mode}, words=${words}/${opts.maxWords}, html=${opts.html ? 'verified' : 'skipped'}, expects=${opts.expects.length}, hash=${opts.targetDir ? 'verified' : 'skipped'}.`);
  }
} catch (error) {
  console.error(`ERROR: ${error.message}`);
  process.exitCode = 1;
}
