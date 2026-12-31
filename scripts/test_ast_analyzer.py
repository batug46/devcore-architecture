#!/usr/bin/env python3
"""
Unit tests for skills/devcore-architecture/scripts/ast_analyzer.py

Verifies:
1. Comment & string-literal immunity (zero false positives from commented-out sinks).
2. Intra-procedural taint propagation (SSRF-TAINT & SQL-INJECTION-TAINT).
3. Cross-file networkx call-graph UNPROTECTED-MUTATION-PATH detection (and no false alarm on guarded sibling).
4. DUAL-WRITE-NON-ATOMIC detection (DB write + external HTTP without transaction/outbox/retry).
5. Chronological SQL migration replay (later migration fixes earlier table/function -> 0 false alarms;
   later permissive BOLA policy with raw_user_meta_data -> flagged).
"""

from __future__ import annotations

import os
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


class TestAstAnalyzer(unittest.TestCase):
    def test_1_comment_and_string_literal_immunity(self) -> None:
        """Fake sinks inside comments or string literals must produce 0 taint/injection hotspots."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-comments"}',
                    "src/lib/safe.ts": """
// await fetch(req.body.callbackUrl);
/*
 * const sql = "SELECT * FROM users WHERE id = " + req.query.id;
 * db.query(sql);
 * eval(req.body.code);
 */
export function describeExamples(): string {
  const doc1 = "await fetch(req.body.url)";
  const doc2 = "SELECT * FROM orders WHERE id = " + "123";
  return doc1 + doc2;
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            categories = {h["category"] for h in report["hotspots"]}
            self.assertNotIn("SSRF-TAINT", categories)
            self.assertNotIn("SQL-INJECTION-TAINT", categories)
            self.assertNotIn("CMD-OR-CODE-INJECTION-TAINT", categories)

    def test_2_intra_procedural_taint_ssrf_and_sqli(self) -> None:
        """Tainted variables assigned from req.body / req.query and passed into fetch / db.query must be flagged."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-taint"}',
                    "src/app/api/hooks/route.ts": """
export async function POST(req: any) {
  const target = req.body.callbackUrl;
  await fetch(target);
  const q = "SELECT * FROM users WHERE id = " + req.query.id;
  await db.query(q);
  return Response.json({ ok: true });
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            categories = {h["category"] for h in report["hotspots"]}
            self.assertIn("SSRF-TAINT", categories)
            self.assertIn("SQL-INJECTION-TAINT", categories)

    def test_3_cross_file_call_graph_unprotected_mutation_path(self) -> None:
        """
        Unprotected POST route calling cross-file service_role write must flag UNPROTECTED-MUTATION-PATH
        with multi-hop chain, whereas a protected sibling calling requireAuth() must NOT flag.
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-callgraph"}',
                    "src/lib/auth.ts": """
export async function requireAuth(req: any) {
  return { userId: "u_1" };
}
""",
                    "src/lib/billing.ts": """
export async function chargeAndDelete(supabaseAdmin: any, accountId: string) {
  // service_role privileged write
  const role = "service_role";
  await supabaseAdmin.from("invoices").delete().eq("account_id", accountId);
  return role;
}
""",
                    "src/app/api/billing/route.ts": """
import { chargeAndDelete } from "../../../lib/billing";

export async function POST(req: any) {
  const { accountId } = await req.json();
  await chargeAndDelete(globalThis.adminClient, accountId);
  return Response.json({ deleted: true });
}
""",
                    "src/app/api/billing-safe/route.ts": """
import { requireAuth } from "../../../lib/auth";
import { chargeAndDelete } from "../../../lib/billing";

export async function POST(req: any) {
  await requireAuth(req);
  const { accountId } = await req.json();
  await chargeAndDelete(globalThis.adminClient, accountId);
  return Response.json({ deleted: true });
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            unprotected = [
                h for h in report["hotspots"] if h["category"] == "UNPROTECTED-MUTATION-PATH"
            ]
            unprotected_files = {h["rel"] for h in unprotected}
            self.assertIn("src/app/api/billing/route.ts", unprotected_files)
            self.assertNotIn("src/app/api/billing-safe/route.ts", unprotected_files)

            # Verify multi-hop chain in callChains
            billing_chains = [
                c
                for c in report["callChains"]
                if "src/app/api/billing/route.ts" in c["entrypoint"]
            ]
            self.assertTrue(billing_chains, "Expected traced call chain for billing route")
            self.assertGreaterEqual(billing_chains[0]["hops"], 2)
            self.assertIn("chargeAndDelete", billing_chains[0]["chain"])

    def test_4_dual_write_non_atomic(self) -> None:
        """Handler combining DB mutation + external HTTP call without transaction/outbox/retry flags DUAL-WRITE-NON-ATOMIC."""
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-dualwrite"}',
                    "src/services/orderService.ts": """
export async function completeOrder(db: any, orderId: string) {
  await db.from("orders").update({ status: "paid" }).eq("id", orderId);
  await fetch("https://partner.example.com/ship", {
    method: "POST",
    body: JSON.stringify({ orderId }),
    signal: AbortSignal.timeout(5000),
  });
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            categories = {h["category"] for h in report["hotspots"]}
            self.assertIn("DUAL-WRITE-NON-ATOMIC", categories)

    def test_5_chronological_sql_migration_replay(self) -> None:
        """
        001_init.sql: creates public.orders without RLS + SECURITY DEFINER fn without REVOKE.
        002_fix.sql: enables RLS on public.orders + REVOKE EXECUTE ON FUNCTION FROM PUBLIC + SET search_path.
        003_bad_policy.sql: adds permissive UPDATE policy USING (true) referencing raw_user_meta_data.
        Expect 0 false alarms on fixed objects, and SQL-PERMISSIVE-BOLA-POLICY flagged on 003_bad_policy.sql.
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "supabase/migrations/001_init.sql": """
CREATE TABLE public.orders (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL,
  total numeric NOT NULL
);

CREATE OR REPLACE FUNCTION public.close_order(p_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  UPDATE public.orders SET total = 0 WHERE id = p_id;
END;
$$;
""",
                    "supabase/migrations/002_fix.sql": """
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.close_order(p_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  UPDATE public.orders SET total = 0 WHERE id = p_id;
END;
$$;

REVOKE ALL ON FUNCTION public.close_order(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.close_order(uuid) FROM anon;
GRANT EXECUTE ON FUNCTION public.close_order(uuid) TO service_role;

CREATE TEMPORARY TABLE orders_backfill_scratch ON COMMIT DROP AS
SELECT id FROM public.orders;
""",
                    "supabase/migrations/003_bad_policy.sql": """
CREATE POLICY orders_bad_update
ON public.orders
FOR UPDATE
TO authenticated
USING (true)
WITH CHECK ((auth.jwt() -> 'raw_user_meta_data' ->> 'role') = 'admin');
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            hotspots = report["hotspots"]
            categories = {h["category"] for h in hotspots}

            # 002_fix.sql fixed RLS and SECURITY DEFINER exposure -> must NOT alarm
            self.assertNotIn("SQL-MISSING-RLS", categories)
            self.assertNotIn("SQL-DEFINER-EXPOSURE", categories)
            self.assertEqual(report["sql"]["rlsEnabledTables"], 1)
            self.assertEqual(len(report["sql"]["tablesWithoutRls"]), 0)

            # 003_bad_policy.sql introduced permissive UPDATE policy + raw_user_meta_data -> MUST alarm
            self.assertIn("SQL-PERMISSIVE-BOLA-POLICY", categories)
            bola_hits = [h for h in hotspots if h["category"] == "SQL-PERMISSIVE-BOLA-POLICY"]
            self.assertTrue(
                any("003_bad_policy.sql" in h["rel"] for h in bola_hits),
                f"Expected 003_bad_policy.sql in BOLA hits, got: {bola_hits}",
            )

    def test_6_expanded_languages_dart_php_ruby_swift_cpp_vue(self) -> None:
        """
        Expanded languages (Dart/Flutter, PHP/Laravel, Ruby/Rails, Swift, C++, Vue) must receive
        first-class AST symbol extraction, cross-file import/call-graph resolution, and taint/XSS checks.
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "pubspec.yaml": "name: courier_app\n",
                    "lib/services/api.dart": """
class ApiService {
  Future<void> pushOrder(dynamic req) async {
    final target = req.query['callback'];
    await http.post(target);
  }
}
""",
                    "lib/controllers/order_controller.dart": """
import 'package:courier_app/services/api.dart';

class OrderController {
  Future<void> submit(dynamic req) async {
    await pushOrder(req);
  }
}
""",
                    "composer.json": '{"name":"demo/app","autoload":{"psr-4":{"App\\\\":"app/"}}}',
                    "app/Services/BillingService.php": """<?php
namespace App\\Services;
class BillingService {
    public function charge($id) {
        DB::statement("DELETE FROM invoices WHERE id = " . $_GET['id']);
    }
}
""",
                    "app/Http/Controllers/OrderController.php": """<?php
namespace App\\Http\\Controllers;
use App\\Services\\BillingService;
class OrderController {
    #[Route('/orders', methods: ['POST'])]
    public function store(Request $request) {
        $url = $request->input('webhook_url');
        Http::post($url);
        DB::select("SELECT * FROM orders WHERE id = " . $request->query('id'));
        $this->billing->charge($request->input('id'));
    }
}
""",
                    "app/controllers/orders_controller.rb": """
require_relative '../services/audit'
class OrdersController < ApplicationController
  before_action :authenticate_user!
  def create
    ActiveRecord::Base.connection.execute("SELECT * FROM orders WHERE id = #{params[:id]}")
  end
end
""",
                    "app/services/audit.rb": """
class AuditService
  def record(id)
    id
  end
end
""",
                    "Sources/App/ApiClient.swift": """
import Foundation
class ApiClient {
  func callUpstream(req: URLRequest) async throws {
    let target = req.url
    try await URLSession.shared.data(for: target)
  }
}
""",
                    "native/engine.cpp": """
#include "billing.h"
class NativeEngine {
public:
  void runCmd(Request req) {
    auto cmd = req.body;
    system(cmd);
  }
};
""",
                    "native/billing.h": "void ping();\n",
                    "src/components/Preview.vue": """<template>
  <div v-html="rawHtml"></div>
</template>
<script setup lang="ts">
export function formatPreview(raw: string): string {
  return raw;
}
</script>
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            langs = {l["name"] for l in report["languages"]}
            for expected in ("Dart", "PHP", "Ruby", "Swift", "C++", "Vue"):
                self.assertIn(expected, langs, f"Missing language {expected} in {langs}")

            # Verify cross-file import graph edges resolved across Dart, PHP, Ruby, C++
            self.assertGreaterEqual(report["totals"]["importGraphEdges"], 4)
            self.assertGreaterEqual(report["totals"]["astFilesParsed"], 9)

            hotspots = report["hotspots"]
            by_file_cat = {(h["rel"], h["category"]) for h in hotspots}
            self.assertIn(("lib/services/api.dart", "SSRF-TAINT"), by_file_cat)
            self.assertIn(("app/Http/Controllers/OrderController.php", "SSRF-TAINT"), by_file_cat)
            self.assertIn(("app/Http/Controllers/OrderController.php", "SQL-INJECTION-TAINT"), by_file_cat)
            self.assertIn(("app/controllers/orders_controller.rb", "SQL-INJECTION-TAINT"), by_file_cat)
            self.assertIn(("native/engine.cpp", "CMD-OR-CODE-INJECTION-TAINT"), by_file_cat)
            self.assertIn(("src/components/Preview.vue", "XSS-UNSAFE-SINK"), by_file_cat)

    def test_7_no_false_alarm_on_fetch_wrapper_or_guarded_edge_helpers(self) -> None:
        """
        1. Custom SDK fetch wrapper `fetch: (input, init) => fetch(input, init)` must NOT flag SSRF-TAINT.
        2. Edge Function protected by `verify_jwt = true` + entrypoint auth guard calling multiple
           internal service_role helpers must produce 0 PRIVILEGED-CLIENT-WRITE spam.
        3. Unguarded `verify_jwt = false` Edge Function with service_role writes must produce
           exactly 1 consolidated PRIVILEGED-CLIENT-WRITE hotspot for that file.
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-precision"}',
                    "supabase/config.toml": """
[functions.solo-game]
verify_jwt = true

[functions.public-hook]
verify_jwt = false
""",
                    "src/app/api/auth/session/route.ts": """
async function restore(access_token: string, refresh_token: string) {
  const client = createClient(supabaseUrl, publishableKey, {
    global: {
      fetch: (input, init) =>
        fetch(input, {
          ...init,
          cache: "no-store",
          signal: AbortSignal.timeout(10000),
        }),
    },
  });
  return client.auth.setSession({ access_token, refresh_token });
}
""",
                    "supabase/functions/solo-game/index.ts": """
function openGame(supabaseAdmin: any, id: string) {
  const role = "service_role";
  return supabaseAdmin.rpc("solo_open", { id, role });
}
function commitMove(supabaseAdmin: any, id: string) {
  const role = "service_role";
  return supabaseAdmin.rpc("solo_commit", { id, role });
}
Deno.serve(async (req: Request) => {
  const user = await requireAuthenticatedUser(req);
  await openGame(admin, user.id);
  await commitMove(admin, user.id);
  return new Response("ok");
});
""",
                    "supabase/functions/public-hook/index.ts": """
function writeA(supabaseAdmin: any, id: string) {
  const role = "service_role";
  return supabaseAdmin.from("events").insert({ id, role });
}
function writeB(supabaseAdmin: any, id: string) {
  const role = "service_role";
  return supabaseAdmin.from("events").update({ id, role });
}
Deno.serve(async (req: Request) => {
  await writeA(admin, "1");
  await writeB(admin, "2");
  return new Response("ok");
});
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            hotspots = report["hotspots"]

            # 1. No SSRF false positive on fetch(input, init) wrapper
            ssrf_hits = [h for h in hotspots if h["category"] == "SSRF-TAINT"]
            self.assertEqual(ssrf_hits, [], f"Unexpected SSRF false positive: {ssrf_hits}")

            # 2. No helper-spam on verify_jwt=true + requireAuthenticatedUser solo-game
            priv_hits = [h for h in hotspots if h["category"] == "PRIVILEGED-CLIENT-WRITE"]
            priv_files = [h["rel"] for h in priv_hits]
            self.assertNotIn("supabase/functions/solo-game/index.ts", priv_files)

            # 3. Exactly 1 consolidated alert on unguarded verify_jwt=false public-hook
            self.assertEqual(priv_files.count("supabase/functions/public-hook/index.ts"), 1)

    def test_8_outbound_request_types_and_all_caller_paths_guard(self) -> None:
        """
        Part A: Outbound Request helpers (`fetchWithRetry(req: Request)`), `: Request` return types,
                and safe `req.nextUrl.origin` / `req.signal` must NOT fire false SSRF-TAINT;
                real `await req.json()` and `"use server"` Server Action params MUST fire SSRF-TAINT.
        Part B: A shared `service_role` helper called by BOTH a guarded route and an unguarded route
                must STILL be flagged with PRIVILEGED-CLIENT-WRITE (all caller paths must be guarded).
        """
        with tempfile.TemporaryDirectory() as tmp:
            write_fixture_files(
                tmp,
                {
                    "package.json": '{"name":"fixture-strict-taint-and-all-callers"}',
                    "src/lib/httpClient.ts": """
export async function fetchWithRetry(req: Request) {
  return await fetch(req, { signal: AbortSignal.timeout(5000) });
}
export function buildUpstream(input: { url: string }): Request {
  fetch(input.url, { signal: AbortSignal.timeout(5000) });
  return new Request("https://api.example.com/v1");
}
""",
                    "src/app/api/health/route.ts": """
export async function POST(req: NextRequest) {
  const internal = new URL("/api/ping", req.nextUrl.origin);
  await fetch(internal, { signal: req.signal });
  return Response.json({ ok: true });
}
""",
                    "src/app/api/real-ssrf/route.ts": """
export async function POST(req: NextRequest) {
  const { callbackUrl } = await req.json();
  await fetch(callbackUrl);
  return Response.json({ ok: true });
}
""",
                    "src/actions/hooks.ts": """
"use server";
export async function runWebhook(targetUrl: string) {
  await fetch(targetUrl);
}
""",
                    "src/lib/adminWrite.ts": """
export async function wipeRecord(supabaseAdmin: any, id: string) {
  const role = "service_role";
  await supabaseAdmin.from("records").delete().eq("id", id);
  return role;
}
""",
                    "src/app/api/admin/wipe/route.ts": """
import { wipeRecord } from "../../../../lib/adminWrite";
export async function POST(req: NextRequest) {
  await requireAdmin(req);
  await wipeRecord(admin, "1");
  return Response.json({ ok: true });
}
""",
                    "src/app/api/orders/wipe/route.ts": """
import { wipeRecord } from "../../../../lib/adminWrite";
export async function POST(req: NextRequest) {
  await wipeRecord(admin, "1");
  return Response.json({ ok: true });
}
""",
                },
            )
            report = ast_analyzer.analyze_repository(tmp)
            hotspots = report["hotspots"]

            ssrf_files = {h["rel"] for h in hotspots if h["category"] == "SSRF-TAINT"}
            self.assertNotIn("src/lib/httpClient.ts", ssrf_files)
            self.assertNotIn("src/app/api/health/route.ts", ssrf_files)
            self.assertIn("src/app/api/real-ssrf/route.ts", ssrf_files)
            self.assertIn("src/actions/hooks.ts", ssrf_files)

            priv_files = {h["rel"] for h in hotspots if h["category"] == "PRIVILEGED-CLIENT-WRITE"}
            self.assertIn("src/lib/adminWrite.ts", priv_files)

            unprot_files = {h["rel"] for h in hotspots if h["category"] == "UNPROTECTED-MUTATION-PATH"}
            self.assertIn("src/app/api/orders/wipe/route.ts", unprot_files)
            self.assertNotIn("src/app/api/admin/wipe/route.ts", unprot_files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
