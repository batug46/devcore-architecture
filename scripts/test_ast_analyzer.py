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


if __name__ == "__main__":
    unittest.main(verbosity=2)
