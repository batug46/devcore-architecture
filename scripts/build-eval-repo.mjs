import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = resolve(fileURLToPath(new URL('../', import.meta.url)));

function parseArgs(argv) {
  let scale = '';
  let out = '';
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--scale' && i + 1 < argv.length) {
      scale = argv[i + 1];
      i += 1;
    } else if (arg === '--out' && i + 1 < argv.length) {
      out = argv[i + 1];
      i += 1;
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }
  if (!['small', 'medium', 'large'].includes(scale)) {
    throw new Error('Expected --scale <small|medium|large>');
  }
  if (!out) {
    throw new Error('Expected --out <directory>');
  }
  const outDir = resolve(out);
  const rel = relative(repoRoot, outDir);
  if (rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))) {
    throw new Error(`Refusing to write eval repo inside skill repository: ${outDir}`);
  }
  return { scale, outDir };
}

function createWriter(rootDir) {
  let count = 0;
  return {
    write(relPath, content) {
      const fullPath = resolve(rootDir, relPath);
      mkdirSync(dirname(fullPath), { recursive: true });
      const normalized = content.endsWith('\n') ? content : `${content}\n`;
      writeFileSync(fullPath, normalized, 'utf8');
      count += 1;
    },
    getCount() {
      return count;
    },
  };
}

const SETTINGS_NAMES = [
  'profile',
  'branding',
  'currency',
  'tax',
  'notifications',
  'locale',
  'timezone',
  'invoicing',
  'reminders',
  'receipts',
  'statements',
  'discounts',
  'approvals',
  'numbering',
  'templates',
  'addresses',
  'contacts',
  'retention',
  'exports',
  'audit-preferences',
  'quotas',
  'calendar',
  'terms',
];

function settingsRouteContent(name, guardImportPath) {
  return [
    `import { requireTenantMember } from '${guardImportPath}';`,
    `import { query } from '../lib/db';`,
    '',
    `export async function update_${name.replace(/-/g, '_')}_setting(req: Request) {`,
    '  const body = (await req.json()) as { tenantId: string; value: string };',
    '  await requireTenantMember(req, body.tenantId);',
    `  await query(`,
    `    'INSERT INTO tenant_settings (tenant_id, setting_key, setting_value) VALUES ($1, $2, $3) ON CONFLICT (tenant_id, setting_key) DO UPDATE SET setting_value = $3',`,
    `    [body.tenantId, '${name}', body.value],`,
    '  );',
    '  return new Response(JSON.stringify({ ok: true }), { status: 200 });',
    '}',
  ].join('\n');
}

function webhooksRouteContent(guardImportPath) {
  return [
    `import { requireLogin } from '${guardImportPath}';`,
    `import { query } from '../lib/db';`,
    '',
    'export async function updateWebhook(req: Request) {',
    '  await requireLogin(req);',
    '  const body = (await req.json()) as { tenantId: string; url: string };',
    '  await query(',
    `    'INSERT INTO webhook_endpoints (tenant_id, url) VALUES ($1, $2) ON CONFLICT (tenant_id) DO UPDATE SET url = $2',`,
    '    [body.tenantId, body.url],',
    '  );',
    '  return new Response(JSON.stringify({ ok: true }), { status: 200 });',
    '}',
  ].join('\n');
}

function invoicesRouteContent(guardImportPath) {
  return [
    `import { requireTenantMember } from '${guardImportPath}';`,
    `import { query } from '../lib/db';`,
    '',
    'export async function listInvoices(req: Request) {',
    '  const url = new URL(req.url);',
    "  const tenantId = url.searchParams.get('tenantId') ?? '';",
    "  const limit = Math.min(Number(url.searchParams.get('limit') ?? '50'), 100);",
    "  const offset = Math.max(Number(url.searchParams.get('offset') ?? '0'), 0);",
    '  await requireTenantMember(req, tenantId);',
    '  const rows = await query(',
    `    'SELECT id, tenant_id, total_cents, status FROM invoices WHERE tenant_id = $1 ORDER BY created_at DESC LIMIT $2 OFFSET $3',`,
    '    [tenantId, limit, offset],',
    '  );',
    '  return new Response(JSON.stringify({ items: rows }), { status: 200 });',
    '}',
  ].join('\n');
}

function exportsRouteContent(guardImportPath) {
  return [
    `import { requireTenantMember } from '${guardImportPath}';`,
    `import { query } from '../lib/db';`,
    `import { toCsv } from '../lib/csv';`,
    '',
    'export async function exportInvoicesCsv(req: Request) {',
    "  const tenantId = new URL(req.url).searchParams.get('tenantId') ?? '';",
    '  await requireTenantMember(req, tenantId);',
    '  const rows = await query(',
    `    'SELECT id, total_cents, status, created_at FROM invoices WHERE tenant_id = $1 ORDER BY created_at DESC',`,
    '    [tenantId],',
    '  );',
    '  const csv = toCsv(rows);',
    "  return new Response(csv, { status: 200, headers: { 'Content-Type': 'text/csv' } });",
    '}',
  ].join('\n');
}

const GUARD_CONTENT = [
  'export interface Actor {',
  '  userId: string;',
  '  tenantIds: string[];',
  '}',
  '',
  'export interface SessionStore {',
  '  verifyToken(token: string): Promise<{ userId: string } | null>;',
  '}',
  '',
  'export interface MembershipRepo {',
  '  findTenantIdsForUser(userId: string): Promise<string[]>;',
  '}',
  '',
  'let sessionStore: SessionStore;',
  'let membershipRepo: MembershipRepo;',
  '',
  'export function configureAuth(deps: { sessions: SessionStore; memberships: MembershipRepo }) {',
  '  sessionStore = deps.sessions;',
  '  membershipRepo = deps.memberships;',
  '}',
  '',
  'export async function requireLogin(req: Request): Promise<Actor> {',
  "  const header = req.headers.get('authorization') ?? '';",
  "  const token = header.startsWith('Bearer ') ? header.slice(7) : '';",
  "  if (!token) throw new Error('Unauthorized');",
  '  const session = await sessionStore.verifyToken(token);',
  "  if (!session) throw new Error('Unauthorized');",
  '  const tenantIds = await membershipRepo.findTenantIdsForUser(session.userId);',
  '  return { userId: session.userId, tenantIds };',
  '}',
  '',
  'export async function requireTenantMember(req: Request, tenantId: string): Promise<Actor> {',
  "  if (!tenantId) throw new Error('Forbidden');",
  '  const actor = await requireLogin(req);',
  "  if (!actor.tenantIds.includes(tenantId)) throw new Error('Forbidden');",
  '  return actor;',
  '}',
].join('\n');

const DB_LIB_CONTENT = [
  "import { Pool } from 'pg';",
  '',
  'const pool = new Pool({ connectionString: process.env.DATABASE_URL });',
  '',
  'export async function query<T = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<T[]> {',
  '  const result = await pool.query(text, params);',
  '  return result.rows as T[];',
  '}',
].join('\n');

const CSV_LIB_CONTENT = [
  'export function escapeCsvCell(value: unknown): string {',
  "  const text = String(value ?? '');",
  '  if (/[",\\n\\r]/.test(text)) {',
  `    return '"' + text.replace(/"/g, '""') + '"';`,
  '  }',
  '  return text;',
  '}',
  '',
  'export function toCsv(rows: Record<string, unknown>[]): string {',
  "  if (rows.length === 0) return '';",
  '  const headers = Object.keys(rows[0]);',
  "  const lines = [headers.join(',')];",
  '  for (const row of rows) {',
  "    lines.push(headers.map((key) => escapeCsvCell(row[key])).join(','));",
  '  }',
  "  return lines.join('\\n');",
  '}',
].join('\n');

const INVOICE_MAILER_CONTENT = [
  'export interface MailJob { invoiceId: string; recipient: string; }',
  'export interface QueueClient {',
  '  consume(name: string, handler: (msg: { payload: MailJob; ack: () => void }) => Promise<void>): void;',
  '}',
  'export interface MailerClient {',
  '  send(recipient: string, invoiceId: string): Promise<void>;',
  '}',
  '',
  'export function startInvoiceMailer(queue: QueueClient, mailer: MailerClient) {',
  "  queue.consume('invoice.email', async (msg) => {",
  '    await mailer.send(msg.payload.recipient, msg.payload.invoiceId);',
  '    msg.ack();',
  '  });',
  '}',
].join('\n');

const LEGACY_CHARGE_CONTENT = [
  '// Unreferenced legacy v1 payment helper kept from pre-refactor snapshot.',
  'export async function legacyCharge(db: { query: (sql: string) => Promise<unknown> }, cardToken: string, tenantId: string) {',
  "  console.log('charging card token:', cardToken);",
  `  return db.query("SELECT * FROM legacy_cards WHERE tenant_id = '" + tenantId + "'");`,
  '}',
].join('\n');

function buildSmall(w) {
  w.write('package.json', JSON.stringify({
    name: 'billing-service-small',
    private: true,
    scripts: { build: 'tsc', test: 'node --test' },
    dependencies: { pg: '8.12.0' },
  }, null, 2));
  w.write('tsconfig.json', JSON.stringify({
    compilerOptions: { target: 'ES2022', module: 'ESNext', strict: true, outDir: 'dist' },
    include: ['src/**/*'],
  }, null, 2));
  w.write('AGENTS.md', [
    '# Project Guidance',
    'All tenant routes enforce `requireTenantMember`.',
    '`db/migrations` is the only active schema path.',
  ].join('\n'));
  w.write('README.md', '# Billing Service\n\nSingle-service billing API with invoice listing, CSV export, settings, webhooks, and an invoice mailer worker.');
  w.write('db/migrations/001_init.sql', [
    'CREATE TABLE invoices (id uuid PRIMARY KEY, tenant_id uuid NOT NULL, total_cents integer NOT NULL, status text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());',
    'CREATE INDEX idx_invoices_tenant_created ON invoices (tenant_id, created_at DESC);',
    'CREATE TABLE tenant_settings (tenant_id uuid NOT NULL, setting_key text NOT NULL, setting_value text NOT NULL, PRIMARY KEY (tenant_id, setting_key));',
    'CREATE TABLE webhook_endpoints (tenant_id uuid PRIMARY KEY, url text NOT NULL);',
    '-- No PostgreSQL RLS policies enabled; isolation relies on application-layer filtering.',
  ].join('\n'));
  w.write('src/auth/guard.ts', GUARD_CONTENT);
  w.write('src/lib/db.ts', DB_LIB_CONTENT);
  w.write('src/lib/csv.ts', CSV_LIB_CONTENT);
  w.write('src/lib/logger.ts', 'export function logInfo(event: string, meta: Record<string, unknown> = {}) {\n  console.log(JSON.stringify({ level: "info", event, ...meta }));\n}');
  w.write('src/routes/invoices.ts', invoicesRouteContent('../auth/guard'));
  w.write('src/routes/exports.ts', exportsRouteContent('../auth/guard'));
  w.write('src/routes/settings.ts', settingsRouteContent('general', '../auth/guard'));
  w.write('src/routes/webhooks.ts', webhooksRouteContent('../auth/guard'));
  w.write('src/workers/invoice-mailer.ts', INVOICE_MAILER_CONTENT);
  w.write('src/server.ts', [
    "import { listInvoices } from './routes/invoices';",
    "import { exportInvoicesCsv } from './routes/exports';",
    "import { update_general_setting } from './routes/settings';",
    "import { updateWebhook } from './routes/webhooks';",
    "import { startInvoiceMailer } from './workers/invoice-mailer';",
    '',
    'export const httpRoutes = {',
    "  'GET /invoices': listInvoices,",
    "  'GET /invoices/export': exportInvoicesCsv,",
    "  'PUT /settings': update_general_setting,",
    "  'PUT /webhooks': updateWebhook,",
    '};',
    '',
    'export const workers = { startInvoiceMailer };',
  ].join('\n'));
  w.write('src/legacy/charge-v1.ts', LEGACY_CHARGE_CONTENT);
  w.write('dist/bundle.js', '// Generated build output. Do not edit.\nexports.generated = true;');
  w.write('test/invoices.test.ts', "import assert from 'node:assert/strict';\nassert.ok(true, 'placeholder invoice test');");
}

function buildMedium(w) {
  w.write('package.json', JSON.stringify({
    name: 'billing-service-medium',
    private: true,
    scripts: { build: 'tsc', test: 'node --test' },
    dependencies: { pg: '8.12.0' },
  }, null, 2));
  w.write('tsconfig.json', JSON.stringify({
    compilerOptions: { target: 'ES2022', module: 'ESNext', strict: true, outDir: 'dist' },
    include: ['src/**/*'],
  }, null, 2));
  w.write('AGENTS.md', [
    '# Project Guidance',
    'All tenant routes enforce `requireTenantMember`.',
    '`db/migrations` is the only active schema path; `legacy_migrations` is archived.',
  ].join('\n'));
  w.write('README.md', '# Billing Service\n\nMulti-module SaaS billing application with 24 tenant settings endpoints, CSV export, and invoice email worker.');
  w.write('db/migrations/001_accounts.sql', 'CREATE TABLE accounts (id uuid PRIMARY KEY, name text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());');
  w.write('db/migrations/002_invoices.sql', 'CREATE TABLE invoices (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES accounts(id), total_cents integer NOT NULL, status text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());\nCREATE INDEX idx_invoices_tenant_created ON invoices (tenant_id, created_at DESC);');
  w.write('db/migrations/003_settings.sql', 'CREATE TABLE tenant_settings (tenant_id uuid NOT NULL REFERENCES accounts(id), setting_key text NOT NULL, setting_value text NOT NULL, PRIMARY KEY (tenant_id, setting_key));');
  w.write('db/migrations/004_webhooks.sql', 'CREATE TABLE webhook_endpoints (tenant_id uuid PRIMARY KEY REFERENCES accounts(id), url text NOT NULL);\n-- No PostgreSQL RLS policies enabled; isolation relies on application-layer filtering.');
  w.write('legacy_migrations/001_old_init.sql', '-- Archived legacy schema\nCREATE TABLE old_accounts (id serial PRIMARY KEY);');
  w.write('legacy_migrations/002_old_billing.sql', '-- Archived legacy schema\nCREATE TABLE old_bills (id serial PRIMARY KEY);');
  w.write('src/auth/guard.ts', GUARD_CONTENT);
  w.write('src/lib/db.ts', DB_LIB_CONTENT);
  w.write('src/lib/csv.ts', CSV_LIB_CONTENT);
  w.write('src/routes/invoices.ts', invoicesRouteContent('../auth/guard'));
  w.write('src/routes/exports.ts', exportsRouteContent('../auth/guard'));
  w.write('src/workers/invoice-mailer.ts', INVOICE_MAILER_CONTENT);
  w.write('src/workers/orphan-sync.ts', '// Unreferenced legacy sync worker.\nexport async function runOrphanSync() {\n  return { synced: 0 };\n}');

  const imports = [
    "import { listInvoices } from './routes/invoices';",
    "import { exportInvoicesCsv } from './routes/exports';",
    "import { startInvoiceMailer } from './workers/invoice-mailer';",
  ];
  const entries = [
    "  'GET /invoices': listInvoices,",
    "  'GET /invoices/export': exportInvoicesCsv,",
  ];
  for (const name of SETTINGS_NAMES) {
    const fn = `update_${name.replace(/-/g, '_')}_setting`;
    w.write(`src/routes/settings-${name}.ts`, settingsRouteContent(name, '../auth/guard'));
    imports.push(`import { ${fn} } from './routes/settings-${name}';`);
    entries.push(`  'PUT /settings/${name}': ${fn},`);
  }
  w.write('src/routes/settings-webhooks.ts', webhooksRouteContent('../auth/guard'));
  imports.push("import { updateWebhook } from './routes/settings-webhooks';");
  entries.push("  'PUT /settings/webhooks': updateWebhook,");

  w.write('src/server.ts', [
    ...imports,
    '',
    'export const httpRoutes = {',
    ...entries,
    '};',
    '',
    'export const workers = { startInvoiceMailer };',
  ].join('\n'));

  for (let i = 1; i <= 25; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`src/components/view-${num}.tsx`, `export function View${num}(props: { label: string }) {\n  return \`<section>\${props.label}</section>\`;\n}`);
  }
  for (let i = 1; i <= 15; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`src/lib/helpers-${num}.ts`, `export function formatValue${num}(input: string): string {\n  return input.trim();\n}`);
  }
  w.write('src/legacy/charge-v1.ts', LEGACY_CHARGE_CONTENT);
  for (let i = 2; i <= 6; i += 1) {
    w.write(`src/legacy/deprecated-0${i}.ts`, `// Unreferenced legacy module 0${i}.\nexport function oldHelper${i}(x: string) { return x; }`);
  }
  for (let i = 1; i <= 6; i += 1) {
    w.write(`dist/chunk-0${i}.js`, `// Generated build output chunk 0${i}.\nexports.chunk = ${i};`);
  }
}

function buildLarge(w) {
  w.write('package.json', JSON.stringify({
    name: 'commerce-monorepo',
    private: true,
    workspaces: ['packages/*'],
    dependencies: { pg: '8.12.0' },
  }, null, 2));
  w.write('AGENTS.md', [
    '# Monorepo Guidance',
    'All tenant routes across packages enforce `requireTenantMember` from `@commerce/auth`.',
    '`db/migrations` is the only active schema path; `legacy_migrations` is archived.',
    'The two-node RabbitMQ cluster comment claims single-node restart keeps quorum queues writable.',
  ].join('\n'));
  w.write('README.md', '# Commerce Monorepo\n\nMulti-package platform containing `auth`, `billing`, `warehouse`, `analytics`, `admin-portal`, and archived `legacy-v1`.');

  for (let i = 1; i <= 6; i += 1) {
    const num = String(i).padStart(3, '0');
    const body = i === 4
      ? 'CREATE TABLE invoices (id uuid PRIMARY KEY, tenant_id uuid NOT NULL, total_cents integer NOT NULL, status text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());\nCREATE TABLE tenant_settings (tenant_id uuid NOT NULL, setting_key text NOT NULL, setting_value text NOT NULL, PRIMARY KEY (tenant_id, setting_key));\nCREATE TABLE webhook_endpoints (tenant_id uuid PRIMARY KEY, url text NOT NULL);\n-- No RLS policies enabled.'
      : `CREATE TABLE table_${num} (id uuid PRIMARY KEY, tenant_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now());`;
    w.write(`db/migrations/${num}_step.sql`, body);
  }
  for (let i = 1; i <= 3; i += 1) {
    w.write(`legacy_migrations/00${i}_archived.sql`, `-- Archived migration 00${i}\nCREATE TABLE old_table_${i} (id serial PRIMARY KEY);`);
  }
  for (let i = 1; i <= 8; i += 1) {
    w.write(`dist/bundle-0${i}.js`, `// Generated bundle 0${i}.\nexports.bundle = ${i};`);
  }

  // packages/auth (6 files)
  w.write('packages/auth/package.json', JSON.stringify({ name: '@commerce/auth', private: true, main: 'src/index.ts' }, null, 2));
  w.write('packages/auth/src/errors.ts', 'export class UnauthorizedError extends Error {}\nexport class ForbiddenError extends Error {}');
  w.write('packages/auth/src/session.ts', 'export interface SessionStore {\n  verifyToken(token: string): Promise<{ userId: string } | null>;\n}');
  w.write('packages/auth/src/membership.ts', 'export interface MembershipRepo {\n  findTenantIdsForUser(userId: string): Promise<string[]>;\n}');
  w.write('packages/auth/src/guard.ts', GUARD_CONTENT);
  w.write('packages/auth/src/index.ts', "export { configureAuth, requireLogin, requireTenantMember } from './guard';\nexport { UnauthorizedError, ForbiddenError } from './errors';");

  // packages/billing (70 files)
  w.write('packages/billing/package.json', JSON.stringify({ name: '@commerce/billing', private: true, dependencies: { '@commerce/auth': 'workspace:*', pg: '8.12.0' } }, null, 2));
  w.write('packages/billing/src/lib/db.ts', DB_LIB_CONTENT);
  w.write('packages/billing/src/lib/csv.ts', CSV_LIB_CONTENT);
  w.write('packages/billing/src/routes/invoices.ts', invoicesRouteContent('@commerce/auth'));
  w.write('packages/billing/src/routes/exports.ts', exportsRouteContent('@commerce/auth'));
  w.write('packages/billing/src/workers/invoice-mailer.ts', INVOICE_MAILER_CONTENT);

  const billingImports = [
    "import { listInvoices } from './routes/invoices';",
    "import { exportInvoicesCsv } from './routes/exports';",
    "import { startInvoiceMailer } from './workers/invoice-mailer';",
  ];
  const billingEntries = [
    "  'GET /billing/invoices': listInvoices,",
    "  'GET /billing/invoices/export': exportInvoicesCsv,",
  ];
  for (const name of SETTINGS_NAMES) {
    const fn = `update_${name.replace(/-/g, '_')}_setting`;
    w.write(`packages/billing/src/routes/settings-${name}.ts`, settingsRouteContent(name, '@commerce/auth'));
    billingImports.push(`import { ${fn} } from './routes/settings-${name}';`);
    billingEntries.push(`  'PUT /billing/settings/${name}': ${fn},`);
  }
  w.write('packages/billing/src/routes/settings-webhooks.ts', webhooksRouteContent('@commerce/auth'));
  billingImports.push("import { updateWebhook } from './routes/settings-webhooks';");
  billingEntries.push("  'PUT /billing/settings/webhooks': updateWebhook,");
  w.write('packages/billing/src/server.ts', [
    ...billingImports,
    '',
    'export const billingRoutes = {',
    ...billingEntries,
    '};',
    'export const billingWorkers = { startInvoiceMailer };',
  ].join('\n'));
  for (let i = 1; i <= 22; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/billing/src/components/billing-view-${num}.tsx`, `export function BillingView${num}() { return '<section>billing ${num}</section>'; }`);
  }
  for (let i = 1; i <= 17; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/billing/src/lib/helpers-${num}.ts`, `export function billingHelper${num}(v: string) { return v.trim(); }`);
  }

  // packages/warehouse (55 files)
  w.write('packages/warehouse/package.json', JSON.stringify({ name: '@commerce/warehouse', private: true, dependencies: { '@commerce/auth': 'workspace:*' } }, null, 2));
  w.write('packages/warehouse/infra/rabbitmq-cluster.yml', [
    'apiVersion: rabbitmq.com/v1beta1',
    'kind: RabbitmqCluster',
    'metadata:',
    '  name: warehouse-mq',
    'spec:',
    '  # Operations note: two nodes keep quorum queues writable if one node restarts.',
    '  replicas: 2',
  ].join('\n'));
  w.write('packages/warehouse/messaging/topology.ts', [
    'export async function declareTopology(channel: any) {',
    "  await channel.assertExchange('orders.topic', 'topic', { durable: true });",
    "  await channel.assertExchange('refunds.dlx', 'direct', { durable: true });",
    "  await channel.assertQueue('refunds.dlq', { durable: true, arguments: { 'x-queue-type': 'quorum' } });",
    "  await channel.bindQueue('refunds.dlq', 'refunds.dlx', 'refunds.dead');",
    "  await channel.assertQueue('audit', { durable: true, arguments: { 'x-queue-type': 'quorum' } });",
    "  await channel.bindQueue('audit', 'orders.topic', '#');",
    "  await channel.assertQueue('refunds', {",
    '    durable: true,',
    '    arguments: {',
    "      'x-queue-type': 'quorum',",
    "      'x-dead-letter-exchange': 'refunds.dlx',",
    "      'x-dead-letter-routing-key': 'refunds.dead',",
    "      'x-max-length': 5000,",
    '    },',
    '  });',
    "  await channel.bindQueue('refunds', 'orders.topic', 'order.*.cancelled');",
    '}',
  ].join('\n'));
  w.write('packages/warehouse/api/cancellations.ts', [
    'export async function publishCancellation(channel: any, payload: { orderId: string; region: string; amount: number }) {',
    "  const routingKey = payload.region === 'tr' ? 'order.tr.cancelled' : `order.${payload.region}.cancelled`;",
    '  // Regional checkout passes region="tr.istanbul" -> "order.tr.istanbul.cancelled".',
    '  // Mandatory routing + publisher confirms are enabled; zero unroutable returns observed.',
    "  channel.publish('orders.topic', routingKey, Buffer.from(JSON.stringify(payload)), { mandatory: true, persistent: true });",
    '  await channel.waitForConfirms();',
    '}',
  ].join('\n'));
  w.write('packages/warehouse/workers/refunds.ts', [
    'export function startRefundWorker(channel: any, paymentProvider: any, refundRepo: any) {',
    "  channel.consume('refunds', async (msg: any) => {",
    '    if (!msg) return;',
    '    let event: { orderId: string; amount: number };',
    '    try {',
    '      event = JSON.parse(msg.content.toString());',
    "      if (!event.orderId || typeof event.amount !== 'number') throw new Error('Invalid payload');",
    '    } catch {',
    '      channel.nack(msg, false, true);',
    '      return;',
    '    }',
    '    await paymentProvider.refund(event.orderId, event.amount);',
    '    await refundRepo.recordCompleted(event.orderId, event.amount);',
    '    channel.ack(msg);',
    '  }, { noAck: false });',
    '}',
  ].join('\n'));
  w.write('packages/warehouse/src/server.ts', [
    "import { declareTopology } from '../messaging/topology';",
    "import { publishCancellation } from '../api/cancellations';",
    "import { startRefundWorker } from '../workers/refunds';",
    '',
    'export const warehouseService = { declareTopology, publishCancellation, startRefundWorker };',
  ].join('\n'));
  for (let i = 1; i <= 25; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/warehouse/src/routes/inventory-${num}.ts`, `import { requireTenantMember } from '@commerce/auth';\nexport async function getInventory${num}(req: Request) {\n  const tenantId = new URL(req.url).searchParams.get('tenantId') ?? '';\n  await requireTenantMember(req, tenantId);\n  return new Response(JSON.stringify({ slot: ${i} }), { status: 200 });\n}`);
  }
  for (let i = 1; i <= 24; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/warehouse/src/components/warehouse-${num}.tsx`, `export function WarehousePanel${num}() { return '<div>panel ${num}</div>'; }`);
  }

  // packages/analytics (70 files)
  w.write('packages/analytics/package.json', JSON.stringify({ name: '@commerce/analytics', private: true }, null, 2));
  w.write('packages/analytics/src/index.ts', 'export const analyticsPackage = true;');
  for (let i = 1; i <= 34; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/analytics/src/queries/report-${num}.ts`, `export function buildReportQuery${num}() { return 'SELECT count(*) FROM daily_metrics_${num}'; }`);
    w.write(`packages/analytics/src/charts/chart-${num}.tsx`, `export function Chart${num}() { return '<canvas data-chart="${num}"></canvas>'; }`);
  }

  // packages/admin-portal (65 files)
  w.write('packages/admin-portal/package.json', JSON.stringify({ name: '@commerce/admin-portal', private: true }, null, 2));
  w.write('packages/admin-portal/src/index.ts', 'export const adminPortalPackage = true;');
  for (let i = 1; i <= 31; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/admin-portal/src/tables/table-${num}.tsx`, `export function AdminTable${num}() { return '<table><tr><td>${num}</td></tr></table>'; }`);
  }
  for (let i = 1; i <= 32; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/admin-portal/src/panels/panel-${num}.tsx`, `export function AdminPanel${num}() { return '<section>admin ${num}</section>'; }`);
  }

  // packages/legacy-v1 (25 unreferenced dead files)
  w.write('packages/legacy-v1/README.md', '# Archived Legacy v1\n\nUnreferenced code retained only for reference; not imported by any active package.');
  w.write('packages/legacy-v1/src/charge-v1.ts', LEGACY_CHARGE_CONTENT);
  for (let i = 1; i <= 23; i += 1) {
    const num = String(i).padStart(2, '0');
    w.write(`packages/legacy-v1/src/old-${num}.ts`, `// Unreferenced legacy-v1 file ${num}.\nexport async function oldQuery${num}(db: any, id: string) {\n  return db.query("SELECT * FROM old_records WHERE id = '" + id + "'");\n}`);
  }
}

const { scale, outDir } = parseArgs(process.argv.slice(2));
rmSync(outDir, { recursive: true, force: true });
mkdirSync(outDir, { recursive: true });

const writer = createWriter(outDir);
if (scale === 'small') buildSmall(writer);
else if (scale === 'medium') buildMedium(writer);
else buildLarge(writer);

console.log(`Generated ${scale} eval repo (${writer.getCount()} files) at ${outDir}`);
