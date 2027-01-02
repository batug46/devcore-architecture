#!/usr/bin/env python3
"""
Unit tests for skills/devcore-architecture/scripts/ast_analyzer.py (Pure Structural X-Ray — Option A).

Verifies:
1. Comment & string-literal immunity (commented-out functions, imports, and calls never pollute AST or graphs).
2. Exact symbol line spans (`startLine`–`endLine`), class qualification, verbatim decorators, and external calls.
3. Cross-file `networkx` import graph, multi-hop call-graph chain tracing, and unreferenced/dead-file detection.
4. Multi-language AST & cross-file import resolution parity (Dart/Flutter, PHP/Laravel, Ruby/Rails, Go, C#,
   Python, Swift, C++, and Vue `<script setup lang="ts">`).
5. Complete, unfiltered chronological SQL migration replay ledger (live tables, RLS state, verbatim policies,
   `SECURITY DEFINER`, `SET search_path`, `REVOKE`/`GRANT`, and `CREATE TEMPORARY TABLE` exclusion).
6. Zero-suppression guarantee (no hardcoded name exclusions or silent filtering on `notes.delete`,
   `fetch(input, init)`, `verify_jwt = true` Edge Functions, or `process.env` calls).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "devcore-architecture" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ast_analyzer  # noqa: E402


def write_fixture_files(root: str, files: dict[str, str]) -> None:
    for rel, content in files.items():
        full = Path(root) / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")


class TestPureAstXRay(unittest.TestCase):
    def test_1_comment_and_string_immunity_in_ast_and_calls(self) -> None:
        """Commented-out imports, functions, and calls must produce 0 phantom symbols or edges."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-comments"}',
                    "src/lib/real.ts": """
// import { ghost } from "./ghost";
/*
export function phantomFn() {
  return db.query("SELECT 1");
}
*/
export function realFn(): string {
  const txt = "fetch('https://evil.test'); db.delete();";
  return txt;
}
""",
                    "src/lib/ghost.ts": "export function ghost() { return 1; }\n",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            sym_names = {s["qualname"] for s in report["symbols"]}
            self.assertIn("realFn", sym_names)
            self.assertNotIn("phantomFn", sym_names)
            self.assertEqual(report["totals"]["importGraphEdges"], 0)
            self.assertEqual(report["totals"]["callGraphEdges"], 0)

            real_sym = next(s for s in report["symbols"] if s["qualname"] == "realFn")
            self.assertEqual(real_sym["externalCalls"], [])

    def test_2_exact_symbol_line_spans_decorators_and_external_calls(self) -> None:
        """Verifies exact startLine-endLine spans, class qualification, verbatim decorators, and external calls."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "Orders.csproj": "<Project />",
                    "Controllers/OrdersController.cs": """namespace Demo.Controllers;
public class OrdersController {
    [HttpPost("/orders")]
    [Authorize(Roles = "Admin")]
    public async Task CreateOrder(OrderDto dto) {
        await _db.SaveChangesAsync();
        await _http.PostAsync("https://partner.example/ship", content);
    }
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            sym = next(s for s in report["symbols"] if s["qualname"] == "OrdersController.CreateOrder")
            self.assertEqual(sym["startLine"], 3)
            self.assertEqual(sym["endLine"], 8)
            self.assertTrue(sym["isEntrypoint"])
            self.assertIn("ASP.NET POST", sym["entrypointKind"])
            dec_text = " ".join(sym["decorators"])
            self.assertIn("[HttpPost", dec_text)
            self.assertIn("[Authorize", dec_text)
            self.assertIn("_db.SaveChangesAsync", sym["externalCalls"])
            self.assertIn("_http.PostAsync", sym["externalCalls"])

    def test_3_cross_file_call_graph_and_dead_file_detection(self) -> None:
        """Traces multi-hop Entrypoint -> Service -> Repo call chains with exact spans and flags unreferenced files."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-callgraph"}',
                    "src/lib/invoiceRepo.ts": """
export async function deleteInvoice(db: any, id: string) {
  return await db.from("invoices").delete().eq("id", id);
}
""",
                    "src/lib/billingService.ts": """
import { deleteInvoice } from "./invoiceRepo";
export async function cancelAccount(db: any, id: string) {
  return await deleteInvoice(db, id);
}
""",
                    "src/app/api/billing/route.ts": """
import { cancelAccount } from "../../../lib/billingService";
export async function POST(req: Request) {
  const body = await req.json();
  await cancelAccount(globalThis.db, body.id);
  return Response.json({ ok: true });
}
""",
                    "src/lib/unusedLegacy.ts": """
export function oldHelper() {
  return 42;
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            self.assertGreaterEqual(report["totals"]["importGraphEdges"], 2)
            self.assertGreaterEqual(report["totals"]["callGraphEdges"], 2)

            chains = [c for c in report["callChains"] if "src/app/api/billing/route.ts" in c["entrypoint"]]
            self.assertTrue(chains, "Expected traced multi-hop call chain from POST route")
            self.assertEqual(chains[0]["hops"], 3)
            self.assertIn("cancelAccount", chains[0]["chain"])
            self.assertIn("deleteInvoice", chains[0]["chain"])
            self.assertIn("db.from", " ".join(chains[0]["leafExternalCalls"]))

            dead_files = [f for grp in report["deadPathCandidates"] for f in grp["files"]]
            self.assertIn("src/lib/unusedLegacy.ts", dead_files)
            self.assertNotIn("src/lib/invoiceRepo.ts", dead_files)

    def test_4_multi_language_ast_and_import_resolution(self) -> None:
        """Verifies AST symbol extraction and cross-file import resolution across 9 languages + Vue SFC."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "pubspec.yaml": "name: courier_app\n",
                    "lib/services/api.dart": "class ApiService { Future<void> pushOrder() async { await http.post('x'); } }\n",
                    "lib/controllers/order_controller.dart": "import 'package:courier_app/services/api.dart';\nclass OrderController { void submit() { pushOrder(); } }\n",
                    "composer.json": '{"name":"demo/app","autoload":{"psr-4":{"App\\\\":"app/"}}}',
                    "app/Services/BillingService.php": "<?php\nnamespace App\\Services;\nclass BillingService { public function charge() { DB::statement('x'); } }\n",
                    "app/Http/Controllers/OrderController.php": "<?php\nnamespace App\\Http\\Controllers;\nuse App\\Services\\BillingService;\nclass OrderController { #[Route('/orders')] public function store() { $this->b->charge(); } }\n",
                    "app/controllers/orders_controller.rb": "require_relative '../services/audit'\nclass OrdersController < ApplicationController\n  before_action :authenticate_user!\n  def create\n    record()\n  end\nend\n",
                    "app/services/audit.rb": "class AuditService\n  def record\n    1\n  end\nend\n",
                    "go.mod": "module example.com/demo\n",
                    "internal/store/store.go": "package store\nfunc Save() {}\n",
                    "cmd/api/main.go": 'package main\nimport "example.com/demo/internal/store"\nfunc main() { store.Save() }\n',
                    "native/billing.h": "void ping();\n",
                    "native/engine.cpp": '#include "billing.h"\nclass Engine { public: void run() { ping(); } };\n',
                    "Sources/App/Client.swift": "import Foundation\nclass Client { func send() {} }\n",
                    "src/components/Card.vue": "<template>\n  <div>hi</div>\n</template>\n<script setup lang=\"ts\">\nexport function formatCard(x: string): string {\n  return x;\n}\n</script>\n",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            langs = {l["name"] for l in report["languages"]}
            for expected in ("Dart", "PHP", "Ruby", "Go", "C++", "Swift", "Vue"):
                self.assertIn(expected, langs, f"Missing language {expected} in {langs}")

            # 5 cross-file imports: Dart, PHP, Ruby, Go, C++
            self.assertGreaterEqual(report["totals"]["importGraphEdges"], 5)
            self.assertGreaterEqual(report["totals"]["astFilesParsed"], 11)

            # Verify Vue <script> line numbers are preserved 1:1 (formatCard starts on line 5)
            vue_sym = next(s for s in report["symbols"] if s["rel"] == "src/components/Card.vue" and s["qualname"] == "formatCard")
            self.assertEqual(vue_sym["startLine"], 5)

            # Verify Rails before_action directive is preserved verbatim on controller method
            rb_sym = next(s for s in report["symbols"] if s["qualname"] == "OrdersController.create")
            self.assertTrue(any("before_action :authenticate_user!" in d for d in rb_sym["decorators"]))

    def test_5_chronological_sql_replay_complete_unfiltered_ledger(self) -> None:
        """
        Chronological SQL replay must report every live table and function with exact final
        RLS, REVOKE, verbatim policy USING/WITH CHECK, SECURITY DEFINER, and search_path state,
        while excluding session-local CREATE TEMPORARY TABLE scratch tables.
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "supabase/migrations/001_init.sql": """
CREATE TABLE public.orders (id uuid PRIMARY KEY);
CREATE TABLE public.audit_logs (id uuid PRIMARY KEY);
CREATE OR REPLACE FUNCTION public.close_order(p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
  UPDATE public.orders SET id = p_id;
END;
$$;
REVOKE ALL ON FUNCTION public.close_order(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.close_order(uuid) TO service_role;
""",
                    "supabase/migrations/002_fix.sql": """
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.orders FROM PUBLIC;

-- CREATE OR REPLACE FUNCTION must preserve prior GRANT EXECUTE TO service_role
CREATE OR REPLACE FUNCTION public.close_order(p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  UPDATE public.orders SET id = p_id;
END;
$$;

CREATE TEMPORARY TABLE orders_backfill_scratch ON COMMIT DROP AS SELECT id FROM public.orders;
""",
                    "supabase/migrations/003_policies.sql": """
CREATE POLICY orders_update_all ON public.orders
AS RESTRICTIVE
FOR UPDATE TO authenticated
USING (coalesce(auth.jwt() ->> 'is_anonymous', 'false') <> 'true')
WITH CHECK (auth.uid() = id);

ALTER POLICY orders_update_all ON public.orders
USING (coalesce(auth.jwt() ->> 'is_anonymous', 'false') <> 'true' AND app_private.current_user_email_confirmed());
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            sql = report["sql"]
            self.assertEqual(sql["totalTables"], 2)  # scratch temp table excluded; both live tables shown
            self.assertEqual(sql["rlsEnabledTables"], 1)

            by_tbl = {t["key"]: t for t in sql["tables"]}
            self.assertTrue(by_tbl["public.orders"]["rlsEnabled"])
            self.assertTrue(by_tbl["public.orders"]["revokedPublic"])
            self.assertFalse(by_tbl["public.audit_logs"]["rlsEnabled"])

            pols = by_tbl["public.orders"]["policies"]
            self.assertEqual(len(pols), 1)
            self.assertTrue(pols[0]["restrictive"])
            self.assertEqual(pols[0]["command"], "UPDATE")
            self.assertIn("app_private.current_user_email_confirmed()", pols[0]["using"])
            self.assertEqual(pols[0]["with_check"], "auth.uid() = id")

            md = ast_analyzer.format_markdown(report)
            self.assertIn("RESTRICTIVE UPDATE", md)
            self.assertIn("<> 'true' AND app_private.current_user_email_confirmed()", md)

            fn = next(f for f in sql["functions"] if f["key"] == "public.close_order")
            self.assertTrue(fn["securityDefiner"])
            self.assertTrue(fn["hasSearchPath"])
            self.assertTrue(fn["revokedPublic"])
            self.assertTrue(fn["isMutating"])
            self.assertIn("service_role", fn["grantedRoles"])

    def test_6_zero_suppression_and_no_silent_60_cutoff(self) -> None:
        """
        Option A must NEVER suppress symbols/calls based on names (`notes.delete`, `verify_jwt = true`,
        `process.env`) and must NOT silently cut off entrypoints at 60 rows.
        """
        with tempfile.TemporaryDirectory() as tmp:
            fixtures: dict[str, str] = {
                "package.json": '{"name":"fixture-zero-suppression"}',
                "supabase/config.toml": "[functions.solo-game]\nverify_jwt = true\n",
                "supabase/functions/solo-game/index.ts": """
function removeNote(notes: any, id: string) {
  return notes.delete(id);
}
Deno.serve(async (req: Request) => {
  await removeNote(dbNotes, "1");
  await fetch(process.env.INTERNAL_API + "/" + req.url);
  return new Response("ok");
});
""",
            }
            for i in range(70):
                fixtures[f"src/app/api/r{i:02d}/route.ts"] = f"export async function POST() {{ return Response.json({{ n: {i} }}); }}\n"
            write_fixture_files(tmp, fixtures)
            report = ast_analyzer.analyze_repository(tmp)
            # Zero heuristic hotspot list in Option A
            self.assertNotIn("hotspots", report)
            # Gateway config reported verbatim as a config fact
            self.assertEqual(report["supabaseVerifyJwt"].get("solo-game"), True)
            # `notes.delete` and `fetch` are faithfully reported with zero suppression
            rm_sym = next(s for s in report["symbols"] if s["qualname"] == "removeNote")
            self.assertIn("notes.delete", rm_sym["externalCalls"])
            ep = next(e for e in report["entrypoints"] if e["rel"] == "supabase/functions/solo-game/index.ts")
            self.assertIn("fetch", ep["externalCalls"])
            self.assertIn("notes.delete", ep["externalCalls"])

            md = ast_analyzer.format_markdown(report)
            self.assertIn("Pure Structural AST, Call-Graph & SQL X-Ray Map", md)
            self.assertIn("notes.delete", md)
            self.assertIn("solo-game: verify_jwt=true", md)
            # Entrypoint #69 must NOT be silently dropped at row 60!
            self.assertIn("src/app/api/r69/route.ts", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
