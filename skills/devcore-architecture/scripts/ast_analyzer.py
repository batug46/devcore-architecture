#!/usr/bin/env python3
"""
DevCore Architecture — Deep Multi-Language AST, Call-Graph, Taint & SQL Analyzer.

Strictly read-only and 100% offline. Uses:
  - tree-sitter + tree-sitter-language-pack for true compiler-grade multi-language ASTs
  - networkx for function-level & module-level call-graph reachability
  - sqlglot + chronological migration replay for final-state SQL/RLS/privilege verification

Usage:
  python ast_analyzer.py [target-dir] [--json] [--max-hotspots N]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import networkx as nx
    import sqlglot
    from sqlglot import exp as sql_exp
    import tree_sitter
    import tree_sitter_language_pack as tslp
    logging.getLogger("sqlglot").setLevel(logging.ERROR)
except ImportError as exc:
    missing = getattr(exc, "name", str(exc))
    sys.stderr.write(
        f"ERROR: Missing Python dependency '{missing}'.\n"
        "Install once with:\n"
        "  pip install -r skills/devcore-architecture/scripts/requirements.txt\n"
        "Or fall back to the zero-dependency scanner:\n"
        "  node skills/devcore-architecture/scripts/scan-codebase.mjs <repo-root>\n"
    )
    sys.exit(2)


ALWAYS_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    ".mypy_cache", ".pytest_cache", "vendor", ".turbo", ".vercel", ".cache",
    ".idea", ".vscode", ".gradle", "pods", ".dart_tool",
}
BUILD_SKIP_DIRS = {
    "dist", "build", ".next", ".nuxt", ".svelte-kit", "out", "coverage",
    "bin", "obj", "target",
}
ARCHIVE_DIRS = {
    "legacy_migrations", "old_migrations", "archive", "archived", "bak",
}
LOCK_AND_SKIP_FILES = {
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock",
    "cargo.lock", "go.sum", "composer.lock", "poetry.lock", "gemfile.lock",
}
SECRET_FILE_RE = re.compile(
    r"^(?:\.env(?:\..+)?|id_rsa.*|id_ed25519.*|.*credentials.*\.json)$", re.IGNORECASE
)
SECRET_EXTS = {".pem", ".key", ".pfx", ".p12", ".crt", ".p8", ".jks", ".keystore"}
MAX_FILE_BYTES = 1_500_000

TS_LANG_BY_EXT = {
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".py": "python",
    ".cs": "csharp",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".rs": "rust",
    ".dart": "dart",
    ".php": "php",
    ".rb": "ruby",
    ".swift": "swift",
    ".c": "c",
    ".h": "cpp",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".ex": "elixir",
    ".exs": "elixir",
    ".scala": "scala",
    ".lua": "lua",
}
DISPLAY_LANG_BY_EXT = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".vue": "Vue", ".svelte": "Svelte",
    ".dart": "Dart", ".php": "PHP", ".rb": "Ruby", ".swift": "Swift",
    ".c": "C", ".h": "C/C++", ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".hpp": "C++", ".hh": "C++",
    ".cs": "C#", ".go": "Go", ".py": "Python", ".java": "Java", ".kt": "Kotlin",
    ".kts": "Kotlin", ".rs": "Rust", ".ex": "Elixir", ".exs": "Elixir", ".scala": "Scala", ".lua": "Lua",
    ".sh": "Shell", ".bash": "Shell", ".css": "CSS", ".scss": "CSS",
    ".sql": "SQL", ".prisma": "Prisma",
    ".yml": "YAML", ".yaml": "YAML", ".json": "JSON", ".jsonc": "JSON",
    ".toml": "TOML", ".xml": "XML", ".csproj": "C# Project", ".sln": "Solution",
    ".md": "Markdown", ".graphql": "GraphQL", ".gql": "GraphQL", ".proto": "Protobuf",
}
JS_TS_EXTS = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"}
C_CPP_EXTS = {".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh"}


def extract_sfc_script(raw_text: str) -> tuple[str, str]:
    """Extract <script> block(s) from .vue/.svelte while preserving 1:1 line numbers."""
    chars = ["\n" if ch == "\n" else " " for ch in raw_text]
    is_ts = False
    found = False
    for m in re.finditer(r"<script\b([^>]*)>([\s\S]*?)</script>", raw_text, re.IGNORECASE):
        found = True
        attrs = m.group(1) or ""
        if re.search(r"""lang\s*=\s*['"](?:ts|typescript)['"]""", attrs, re.IGNORECASE):
            is_ts = True
        s, e = m.start(2), m.end(2)
        for idx in range(s, e):
            chars[idx] = raw_text[idx]
    if not found:
        return "", "javascript"
    return "".join(chars), ("typescript" if is_ts else "javascript")

_PARSER_CACHE: dict[str, tree_sitter.Parser | None] = {}


def get_ts_parser(lang_name: str) -> tree_sitter.Parser | None:
    if lang_name in _PARSER_CACHE:
        return _PARSER_CACHE[lang_name]
    parser = None
    try:
        if hasattr(tslp, "get_parser"):
            parser = tslp.get_parser(lang_name)
        elif hasattr(tslp, "get_language"):
            lang = tslp.get_language(lang_name)
            if not isinstance(lang, tree_sitter.Language):
                lang = tree_sitter.Language(lang)
            parser = tree_sitter.Parser(lang)
    except Exception:
        parser = None
    _PARSER_CACHE[lang_name] = parser
    return parser


def to_posix(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def is_secret_file(name: str, ext: str) -> bool:
    return bool(SECRET_FILE_RE.match(name)) or ext in SECRET_EXTS


def is_skipped_file(name: str, ext: str) -> bool:
    lower = name.lower()
    if lower in LOCK_AND_SKIP_FILES:
        return True
    if lower.endswith((".min.js", ".min.css", ".map")):
        return True
    if is_secret_file(name, ext):
        return True
    if ext not in DISPLAY_LANG_BY_EXT and lower != "dockerfile" and not lower.startswith("dockerfile."):
        return True
    return False


def is_test_file(rel: str) -> bool:
    lower = rel.lower()
    return bool(
        re.search(r"(?:^|/)(?:test|tests|__tests__|spec|specs|test-support|benchmarks?|loadtest|design_previews)/", lower)
        or re.search(r"(?:^|/)performance/load/", lower)
        or re.search(r"\.(?:test|spec)\.[a-z0-9]+$", lower)
        or lower.endswith("_test.go")
        or re.search(r"tests?\.cs$", lower)
        or lower.endswith("test.java")
        or re.search(r"(?:^|/)test_[^/]+\.py$", lower)
        or re.search(r"(?:^|/)scripts/(?:verify|test|bench|seed|generate)[-_]", lower)
    )


def is_legacy_path(rel: str) -> bool:
    return bool(re.search(r"(?:^|/)(?:legacy|legacy-v\d+|deprecated|orphan[^/]*)(?:/|$)", rel.lower()))


def is_ui_component_path(rel: str) -> bool:
    lower = rel.lower()
    return bool(
        re.search(r"(?:^|/)(?:components|ui|charts|tables|panels|views|icons|styles)/", lower)
        and not re.search(r"(?:^|/)api/", lower)
        and not re.search(r"(?:action|route|server|guard|auth)", lower)
    )


def safe_json_parse(raw: str) -> Any:
    try:
        return json.loads(raw)
    except Exception:
        try:
            stripped = re.sub(r"/\*[\s\S]*?\*/", "", raw)
            stripped = re.sub(r"(^|[^:\\])//[^\r\n]*", r"\1", stripped)
            stripped = re.sub(r",\s*([}\]])", r"\1", stripped)
            return json.loads(stripped)
        except Exception:
            return None


def classify_subsystem(rel: str, csproj_dirs: list[str], has_monorepo: bool) -> str:
    parts = rel.split("/")
    if has_monorepo and parts[0] in ("packages", "apps", "services") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    for cs_dir in csproj_dirs:
        if cs_dir and (rel == cs_dir or rel.startswith(cs_dir + "/")):
            return cs_dir
    if parts[0] in ("supabase", "db", "migrations", "prisma", "drizzle"):
        if len(parts) >= 2 and parts[1] in ("migrations", "functions"):
            return f"{parts[0]}/{parts[1]}"
        return parts[0]
    src_offset = 1 if parts[0] == "src" else 0
    sub = parts[src_offset] if len(parts) > src_offset else ""
    nxt = parts[src_offset + 1] if len(parts) > src_offset + 1 else ""
    if sub == "app":
        if nxt == "api" and len(parts) > src_offset + 2:
            seg = parts[src_offset + 2]
            return f"domain:{seg}" if "." not in seg else "app/api"
        idx = src_offset + 1
        while idx < len(parts) - 1 and re.match(r"^\(.+\)$", parts[idx]):
            idx += 1
        cand = parts[idx] if idx < len(parts) else ""
        if cand and "." not in cand and not cand.startswith("["):
            if cand == "api" and idx + 1 < len(parts) and "." not in parts[idx + 1]:
                return f"domain:{parts[idx + 1]}"
            return f"domain:{cand}"
        return "app/root"
    if sub in ("features", "modules", "domains", "actions") and nxt and "." not in nxt:
        return f"domain:{nxt}"
    if sub in ("routes", "controllers", "handlers", "workers", "jobs", "messaging", "auth", "middleware", "infra", "cmd", "internal", "pkg"):
        if nxt and "." not in nxt and sub in ("internal", "pkg", "cmd"):
            return f"{sub}/{nxt}"
        return f"{'src/' if parts[0] == 'src' else ''}{sub}"
    if sub in ("components", "ui"):
        return "shared/ui"
    if sub in ("lib", "utils", "services", "server"):
        return f"{sub}/{nxt}" if nxt and "." not in nxt else f"shared/{sub}"
    if len(parts) == 1:
        return "root"
    return f"src/{sub}" if parts[0] == "src" and sub else parts[0]


@dataclass
class FunctionSymbol:
    symbol_id: str
    rel: str
    name: str
    qualname: str
    start_line: int
    end_line: int
    params: list[str] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)
    is_exported: bool = False
    is_async: bool = False
    is_entrypoint: bool = False
    entrypoint_kind: str = ""
    is_mutation_entrypoint: bool = False
    calls: list[tuple[str, int]] = field(default_factory=list)
    auth_guards: list[str] = field(default_factory=list)
    tenant_guards: list[str] = field(default_factory=list)
    has_allow_anonymous: bool = False
    db_mutations: list[tuple[str, int]] = field(default_factory=list)
    external_ios: list[tuple[str, int]] = field(default_factory=list)
    privileged_writes: list[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# AST Helper Patterns (evaluated ONLY on real AST code nodes, never comments)
# ---------------------------------------------------------------------------
AUTH_CALL_RE = re.compile(
    r"(?:^|\.)(?:getUser|getSession|verifyToken|verifyJwt|requireAuth\w*|requireLogin|"
    r"requireSession|requireUser|requireAuthenticated\w*|authenticate\w*|matchesSecret|"
    r"verifyWebhook|verifySignature|verifyAdmin\w*|checkAuth|ensureAuth|validateSession|"
    r"get_current_user|login_required|permission_required|authorize|authenticate_user!?|"
    r"require_login|RequireAuthorization|AuthMiddleware|RequireAuth\w*|IsGranted)$",
    re.IGNORECASE,
)
TENANT_CALL_RE = re.compile(
    r"(?:^|\.)(?:requireTenant\w*|requireCompany\w*|requireOrg\w*|requireWorkspace\w*|"
    r"requireRole\w*|requireAdmin\w*|requirePermission\w*|requireMember\w*|checkPermission\w*|"
    r"assertTenant\w*|assertCompany\w*|withTenant\w*|ensureTenant\w*|requireAuthContext\w*|"
    r"getActiveCompany\w*|requireActiveCompany\w*|RequireTenant\w*|RequireRole\w*)$",
    re.IGNORECASE,
)
DB_MUTATION_CALL_RE = re.compile(
    r"(?:^|\.)(?:insert|update|delete|upsert|rpc|save|save!|SaveChanges|SaveChangesAsync|"
    r"Exec|ExecContext|Execute|ExecuteAsync|execute|commit|bulkWrite|findOneAndUpdate|"
    r"findOneAndDelete|create|create!|createMany|update!|updateMany|deleteMany|destroy|destroy!|"
    r"queryRaw|queryRawUnsafe|executeRaw|executeRawUnsafe|rawInsert|rawUpdate|rawDelete|"
    r"statement|put|deleteAll)$"
)
EXTERNAL_IO_CALL_RE = re.compile(
    r"(?:^|\.)(?:fetch|get|post|put|patch|delete|request|GetAsync|PostAsync|SendAsync|"
    r"publish|send|sendToQueue|produce|enqueue|depart|changed|startMatch)$"
)
HTTP_OUTBOUND_CALL_RE = re.compile(
    r"^(?:fetch|axios\.(?:get|post|put|patch|delete|request)|requests\.(?:get|post|put|patch|delete|request)|"
    r"httpx\.(?:get|post|put|patch|delete|request)|http\.(?:Get|Post|Do|get|post|put|patch|delete)|"
    r"Http\.(?:get|post|put|patch|delete)|dio\.(?:get|post|put|patch|delete)|"
    r"Net::HTTP\.(?:get|post|start)|(?:Faraday|HTTParty)\.(?:get|post|put|patch|delete)|"
    r"URLSession\.shared\.data|reqwest::(?:get|post)|(?:\w+\.)?(?:GetAsync|PostAsync|SendAsync))$"
)
SQL_EXEC_CALL_RE = re.compile(
    r"(?:^|\.)(?:query|queryRawUnsafe|executeRawUnsafe|exec|execute|Exec|ExecContext|Query|QueryContext|"
    r"FromSqlRaw|ExecuteSqlRaw|select|statement|raw|rawQuery|rawInsert|rawUpdate|rawDelete|find_by_sql)$"
)
CMD_SINK_RE = re.compile(
    r"(?:^|\.)(?:exec|execSync|spawn|spawnSync|system|popen|Popen|shell_exec|passthru|proc_open|run|eval)$"
)
PATH_SINK_RE = re.compile(
    r"(?:^|\.)(?:readFile|readFileSync|writeFile|writeFileSync|unlink|unlinkSync|createReadStream|"
    r"file_get_contents|file_put_contents|open)$"
)
PRIVILEGED_IDENT_RE = re.compile(
    r"\b(?:createAdminClient|supabaseAdmin|service_role|SUPABASE_SERVICE_ROLE_KEY|ServiceRole)\b"
)
TAINT_SOURCE_RE = re.compile(
    r"(?:\b(?:(?:req|request|context\.request)\.(?:body|query|params|headers|cookies|json|formData|text|blob|arrayBuffer|"
    r"nextUrl\.searchParams|url\.queryParameters|uri\.queryParameters|args|form|values|get_json|data|files|"
    r"GET|POST|COOKIES|query_params|path_params|Query|Form|Body|Headers|RouteValues|getParameter|getHeader|"
    r"content|parameters|query_parameters|request_parameters|raw_post)|"
    r"searchParams\.get(?:All)?|new\s+URL\s*\(\s*(?:req|request)\.url\s*\)\.searchParams|"
    r"c\.req\.(?:json|query|queries|param|header|parseBody|text)|"
    r"(?:c|ctx)\.(?:request\.body|query|params|Query|Param|PostForm|ShouldBind\w*|Bind\w*|FormValue|QueryParam)|"
    r"r\.(?:URL\.Query|FormValue|PostFormValue|Body|Header)|"
    r"event\.(?:body|queryStringParameters|pathParameters|headers|data)|"
    r"Uri\.base\.queryParameters)\b|"
    r"\bparams\s*\[|\$(?:request|req)->(?:input|query|post|all|get|cookie|header|validated|only|file)\b|"
    r"\$_(?:GET|POST|REQUEST|COOKIE|FILES)\b)"
)
WIRE_BOUND_PARAM_RE = re.compile(
    r"\[From(?:Body|Query|Route|Form)\]|@(?:RequestParam|RequestBody|PathVariable)\b"
)
SSRF_VALIDATOR_RE = re.compile(
    r"\b(?:isPrivateIp|isAllowedUrl|validateWebhookUrl|assertSafeUrl|ssrf|allowedHosts|blockPrivate|validateUrl)\b",
    re.IGNORECASE,
)
TIMEOUT_TOKEN_RE = re.compile(
    r"\b(?:AbortSignal|AbortController|signal\s*:|timeout|Timeout|WithTimeout|WithDeadline)\b"
)
OUTBOX_OR_RETRY_RE = re.compile(
    r"\b(?:outbox|transaction|transactionSync|waitUntil|retry|compensat|rollback|idempoten|BEGIN|COMMIT)\b",
    re.IGNORECASE,
)
SQL_KEYWORD_RE = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.IGNORECASE)

CLASS_NODE_TYPES = {
    "class_declaration", "class_definition", "struct_item", "impl_item",
    "class", "module", "class_specifier", "struct_specifier",
    "struct_declaration", "protocol_declaration", "extension_declaration",
    "trait_declaration", "mixin_declaration",
}
FUNCTION_NODE_TYPES = {
    "function_declaration", "method_definition", "arrow_function", "function_expression",
    "function_definition", "method_declaration", "local_function_statement",
    "constructor_declaration", "function_item", "method", "singleton_method", "init_declaration",
}
CALL_NODE_TYPES = {
    "call_expression", "call", "invocation_expression", "method_invocation", "new_expression",
    "member_call_expression", "scoped_call_expression", "function_call_expression",
}
LOOP_NODE_TYPES = {
    "for_statement", "for_in_statement", "for_of_statement", "while_statement",
    "do_statement", "foreach_statement", "enhanced_for_statement", "loop_expression",
    "for_range_loop", "until",
}
CATCH_NODE_TYPES = {
    "catch_clause", "except_clause", "catch_declaration", "rescue",
}
COMMENT_NODE_TYPES = {
    "comment", "line_comment", "block_comment", "documentation_comment",
}
STRING_NODE_TYPES = {
    "string", "string_literal", "interpreted_string_literal", "raw_string_literal",
    "verbatim_string_literal", "template_string", "string_content", "encapsed_string",
    "line_string_literal",
}


def node_text(node: tree_sitter.Node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def strip_comments_ast(root: tree_sitter.Node, src: bytes) -> str:
    """Replace comment byte spans with spaces (preserving newlines) using real AST comment nodes."""
    out = bytearray(src)
    stack = [root]
    while stack:
        cur = stack.pop()
        if cur.type in COMMENT_NODE_TYPES:
            for i in range(cur.start_byte, cur.end_byte):
                if out[i] != 10:
                    out[i] = 32
        else:
            stack.extend(cur.children)
    return out.decode("utf-8", errors="replace")


def extract_callee_name(call_node: tree_sitter.Node, src: bytes) -> str:
    ctype = call_node.type
    if ctype == "new_expression":
        ctor = call_node.child_by_field_name("constructor")
        return "new " + node_text(ctor, src).strip() if ctor else ""
    if ctype == "member_call_expression":
        obj = call_node.child_by_field_name("object")
        name = call_node.child_by_field_name("name")
        if obj and name:
            return f"{node_text(obj, src).strip()}.{node_text(name, src).strip()}".replace("->", ".")
        if name:
            return node_text(name, src).strip()
    if ctype == "scoped_call_expression":
        scope = call_node.child_by_field_name("scope")
        name = call_node.child_by_field_name("name")
        if scope and name:
            return f"{node_text(scope, src).strip()}.{node_text(name, src).strip()}"
        if name:
            return node_text(name, src).strip()
    if ctype == "call":
        recv = call_node.child_by_field_name("receiver")
        meth = call_node.child_by_field_name("method")
        if recv and meth:
            return f"{node_text(recv, src).strip()}.{node_text(meth, src).strip()}"
        if meth:
            return node_text(meth, src).strip()
    if ctype == "method_invocation":
        obj = call_node.child_by_field_name("object")
        name = call_node.child_by_field_name("name")
        if obj and name:
            return f"{node_text(obj, src).strip()}.{node_text(name, src).strip()}"
        if name:
            return node_text(name, src).strip()
    fn = (
        call_node.child_by_field_name("function")
        or call_node.child_by_field_name("name")
        or (call_node.children[0] if call_node.children else None)
    )
    if not fn:
        return ""
    txt = node_text(fn, src).strip().replace("->", ".")
    return txt.splitlines()[0][:120] if txt else ""


def extract_call_args(call_node: tree_sitter.Node) -> list[tree_sitter.Node]:
    args_node = (
        call_node.child_by_field_name("arguments")
        or call_node.child_by_field_name("argument_list")
    )
    if not args_node:
        for ch in call_node.children:
            if ch.type in ("arguments", "argument_list", "value_arguments"):
                args_node = ch
                break
            if ch.type in ("argument_part", "call_suffix"):
                for sub in ch.named_children:
                    if sub.type in ("arguments", "argument_list", "value_arguments"):
                        args_node = sub
                        break
                if args_node:
                    break
    elif args_node.type == "argument_part":
        for sub in args_node.named_children:
            if sub.type in ("arguments", "argument_list"):
                args_node = sub
                break
    if not args_node:
        return []
    out: list[tree_sitter.Node] = []
    for c in args_node.named_children:
        if c.type in COMMENT_NODE_TYPES:
            continue
        if c.type in ("argument", "value_argument") and c.named_children:
            # Unwrap Dart/PHP/Swift argument wrapper to the inner expression
            inner = [x for x in c.named_children if x.type not in COMMENT_NODE_TYPES]
            out.append(inner[-1] if inner else c)
        else:
            out.append(c)
    return out


def infer_function_name(fn_node: tree_sitter.Node, src: bytes) -> tuple[str, bool]:
    """Return (name, is_exported) for a function/method/arrow AST node."""
    is_exported = False
    p = fn_node.parent
    while p is not None and p.type in ("export_statement", "decorated_definition", "lexical_declaration", "variable_declaration", "variable_declarator"):
        if p.type == "export_statement":
            is_exported = True
        p = p.parent

    name_node = fn_node.child_by_field_name("name")
    if name_node:
        return node_text(name_node, src).strip(), is_exported

    # Dart: function_declaration / method_declaration -> [method_signature ->] function_signature/getter_signature/setter_signature
    for ch in fn_node.named_children:
        if ch.type == "method_signature":
            for sub in ch.named_children:
                n = sub.child_by_field_name("name")
                if n:
                    return node_text(n, src).strip(), is_exported
                for leaf in sub.named_children:
                    if leaf.type == "identifier":
                        return node_text(leaf, src).strip(), is_exported
        elif ch.type in ("function_signature", "getter_signature", "setter_signature", "constructor_signature"):
            n = ch.child_by_field_name("name")
            if n:
                return node_text(n, src).strip(), is_exported

    # C/C++: function_definition -> declarator (function_declarator) -> declarator (identifier / field_identifier / qualified_identifier)
    decl = fn_node.child_by_field_name("declarator")
    if decl:
        cur = decl
        for _ in range(4):
            if cur.type in ("identifier", "field_identifier", "qualified_identifier", "destructor_name"):
                return node_text(cur, src).strip().split("::")[-1], is_exported
            nxt = cur.child_by_field_name("declarator")
            if nxt:
                cur = nxt
            else:
                break

    # Arrow/function expression assigned to variable or object property
    parent = fn_node.parent
    if parent:
        if parent.type in ("variable_declarator", "assignment_expression", "pair", "property_assignment"):
            lhs = parent.child_by_field_name("name") or parent.child_by_field_name("left") or parent.child_by_field_name("key")
            if lhs:
                return node_text(lhs, src).strip().strip("'\""), is_exported
        if parent.type == "arguments" and parent.parent and parent.parent.type in CALL_NODE_TYPES:
            callee = extract_callee_name(parent.parent, src)
            if callee:
                short = callee.split(".")[-1]
                return f"<cb:{short}@L{fn_node.start_point[0] + 1}>", is_exported
    return f"<anon@L{fn_node.start_point[0] + 1}>", is_exported


def collect_decorators(fn_node: tree_sitter.Node, src: bytes) -> list[str]:
    decs: list[str] = []
    if fn_node.parent and fn_node.parent.type == "decorated_definition":
        for ch in fn_node.parent.children:
            if ch.type == "decorator":
                decs.append(node_text(ch, src).strip())
    for ch in fn_node.children:
        if ch.type in ("decorator", "attribute_list", "modifiers", "annotation", "marker_annotation", "attribute_item"):
            decs.append(node_text(ch, src).strip())
    # Check immediate previous sibling for Rust #[attr] or TS @Decorator
    prev = fn_node.prev_named_sibling
    while prev and prev.type in ("decorator", "attribute_item", "attribute_list"):
        decs.append(node_text(prev, src).strip())
        prev = prev.prev_named_sibling
    return decs


def collect_params(fn_node: tree_sitter.Node, src: bytes) -> list[str]:
    pnode = fn_node.child_by_field_name("parameters") or fn_node.child_by_field_name("parameter")
    if not pnode:
        # Dart: formal_parameter_list inside function_signature / method_signature
        for ch in fn_node.named_children:
            if ch.type == "method_signature":
                for sub in ch.named_children:
                    for sub2 in sub.named_children:
                        if sub2.type == "formal_parameter_list":
                            pnode = sub2
                            break
            elif ch.type == "function_signature":
                for sub in ch.named_children:
                    if sub.type == "formal_parameter_list":
                        pnode = sub
                        break
            elif ch.type in ("formal_parameters", "method_parameters", "parameter_list"):
                pnode = ch
                break
        # C/C++: parameter_list inside function_declarator
        if not pnode:
            decl = fn_node.child_by_field_name("declarator")
            if decl:
                pnode = decl.child_by_field_name("parameters")
    params: list[str] = []
    if pnode:
        for ch in pnode.named_children:
            if ch.type in COMMENT_NODE_TYPES:
                continue
            ident = (
                ch.child_by_field_name("pattern")
                or ch.child_by_field_name("name")
                or ch.child_by_field_name("declarator")
                or ch
            )
            txt = node_text(ident, src).strip().lstrip("$&*")
            if txt and len(txt) <= 60:
                params.append(txt.split(":")[0].split("=")[0].strip().lstrip("$"))
    else:
        # Swift: direct `parameter` children on function_declaration
        for ch in fn_node.named_children:
            if ch.type == "parameter":
                n = ch.child_by_field_name("name") or ch
                txt = node_text(n, src).strip()
                if txt and len(txt) <= 60:
                    params.append(txt.split(":")[0].strip())
    return params


def has_comment_free_code(block_node: tree_sitter.Node) -> bool:
    for ch in block_node.named_children:
        if ch.type in COMMENT_NODE_TYPES or ch.type == "pass_statement":
            continue
        return True
    return False


def analyze_ast_file(
    rel: str,
    ext: str,
    raw_text: str,
    src_bytes: bytes,
    parser: tree_sitter.Parser,
    test_file: bool,
    hotspots: list[dict[str, Any]],
    add_hotspot_fn,
) -> dict[str, Any]:
    tree = parser.parse(src_bytes)
    root = tree.root_node
    clean_text = strip_comments_ast(root, src_bytes)
    lower_rel = rel.lower()
    base_name = os.path.basename(rel).lower()
    is_use_server = bool(re.search(r"""['"]use server['"]""", clean_text[:300]))
    is_app_route = bool(re.search(r"(?:^|/)app/.*/route\.[mc]?[jt]sx?$", lower_rel) or re.match(r"^route\.[mc]?[jt]sx?$", base_name))
    is_middleware = bool(re.match(r"^(?:src/)?(?:middleware|proxy)\.[mc]?[jt]sx?$", lower_rel))
    is_ui = is_ui_component_path(rel)

    imports: list[str] = []
    exports: list[str] = []
    symbols: list[FunctionSymbol] = []
    entrypoints: list[dict[str, Any]] = []
    csharp_namespace = ""
    class_auth_guards: dict[str, list[str]] = defaultdict(list)

    # 1. Extract imports, exports, C# namespace, and top-level route registrations via AST walk
    fn_nodes: list[tuple[tree_sitter.Node, str]] = []  # (node, enclosing_class)

    stack: list[tuple[tree_sitter.Node, str]] = [(root, "")]
    while stack:
        cur, cls_name = stack.pop()
        ctype = cur.type

        if ctype in COMMENT_NODE_TYPES:
            continue

        next_cls = cls_name
        if ctype in CLASS_NODE_TYPES:
            cname_node = cur.child_by_field_name("name") or cur.child_by_field_name("type")
            if not cname_node:
                for ch in cur.named_children:
                    if ch.type in ("type_identifier", "constant", "identifier", "name"):
                        cname_node = ch
                        break
            if cname_node:
                next_cls = node_text(cname_node, src_bytes).strip()

        if ctype == "namespace_declaration" or ctype == "file_scoped_namespace_declaration":
            nnode = cur.child_by_field_name("name")
            if nnode:
                csharp_namespace = node_text(nnode, src_bytes).strip()

        # Imports
        if ext in JS_TS_EXTS:
            if ctype in ("import_statement", "export_statement"):
                src_node = cur.child_by_field_name("source")
                if src_node:
                    spec = node_text(src_node, src_bytes).strip().strip("'\"")
                    imports.append(spec)
                    # Check server-side import from public/
                    if not test_file and not is_ui and re.search(r"(?:^|/)public/", spec):
                        if re.search(r"solution|secret|private|catalog|puzzle|key|token", clean_text, re.IGNORECASE):
                            add_hotspot_fn(
                                "PUBLIC-ASSET-IMPORT",
                                rel,
                                cur.start_point[0] + 1,
                                f"Server module imports `{spec}` from `public/` alongside sensitive fields; verify browser cannot read authoritative answers/secrets",
                                "high",
                            )
            elif ctype == "call_expression":
                callee = extract_callee_name(cur, src_bytes)
                if callee in ("require", "import"):
                    args = extract_call_args(cur)
                    if args and args[0].type in STRING_NODE_TYPES:
                        imports.append(node_text(args[0], src_bytes).strip().strip("'\"`"))
        elif ext == ".py":
            if ctype in ("import_statement", "import_from_statement"):
                txt = node_text(cur, src_bytes)
                m = re.match(r"^\s*from\s+(\.{1,3}[A-Za-z0-9_.]*|[A-Za-z0-9_.]+)\s+import", txt)
                if m:
                    imports.append(m.group(1))
                else:
                    for mod in re.findall(r"\bimport\s+([A-Za-z0-9_.]+)", txt):
                        imports.append(mod)
        elif ext == ".go":
            if ctype == "import_spec":
                pnode = cur.child_by_field_name("path")
                if pnode:
                    imports.append(node_text(pnode, src_bytes).strip().strip('"'))
        elif ext == ".cs":
            if ctype == "using_directive":
                txt = node_text(cur, src_bytes)
                m = re.search(r"\busing\s+(?:static\s+)?([A-Za-z0-9_.]+)\s*;", txt)
                if m:
                    imports.append(m.group(1))
        elif ext == ".rs":
            if ctype == "mod_item":
                nnode = cur.child_by_field_name("name")
                if nnode:
                    imports.append(node_text(nnode, src_bytes).strip())
        elif ext == ".dart":
            if ctype == "configurable_uri":
                spec = node_text(cur, src_bytes).strip().strip("'\"")
                if spec:
                    imports.append(spec)
        elif ext == ".php":
            if ctype == "namespace_use_clause":
                spec = node_text(cur, src_bytes).strip().split()[0].lstrip("\\")
                if spec:
                    imports.append(spec)
        elif ext == ".rb":
            if ctype == "call":
                callee_rb = extract_callee_name(cur, src_bytes)
                if callee_rb in ("require_relative", "require"):
                    rargs = extract_call_args(cur)
                    if rargs and rargs[0].type in STRING_NODE_TYPES:
                        imports.append(node_text(rargs[0], src_bytes).strip().strip("'\""))
                elif callee_rb == "before_action" and cls_name:
                    btxt = node_text(cur, src_bytes)
                    if re.search(r"authenticate|require_login|require_user|authorize|verify_session", btxt, re.IGNORECASE):
                        class_auth_guards[cls_name].append(btxt[:60])
        elif ext in C_CPP_EXTS:
            if ctype == "preproc_include":
                pnode = cur.child_by_field_name("path")
                if pnode and pnode.type == "string_literal":
                    imports.append(node_text(pnode, src_bytes).strip().strip('"'))

        # Collect function/method nodes
        if ctype in FUNCTION_NODE_TYPES:
            fn_nodes.append((cur, cls_name))

        # Top-level / framework route registration calls (Express, Hono, Fastify, Go, C# Minimal API, Rust, PHP, Ruby, Dart, Swift, Deno.serve)
        if not test_file and ctype in CALL_NODE_TYPES:
            callee = extract_callee_name(cur, src_bytes)
            line = cur.start_point[0] + 1
            if ext in JS_TS_EXTS:
                if re.search(r"(?:^|\.)(?:app|router|server|fastify|api)\.(get|post|put|patch|delete|all)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"`") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"HTTP {method} {path_arg}".strip(), "line": line, "isMutation": method != "GET"})
                elif callee == "Deno.serve":
                    entrypoints.append({"kind": "Deno Edge Serve", "line": line, "isMutation": True})
                elif re.search(r"\.(?:consume|process)$", callee):
                    entrypoints.append({"kind": f"Queue Consumer ({callee})", "line": line, "isMutation": True})
                elif re.search(r"\bconsumer\.(?:run|subscribe)$", callee):
                    entrypoints.append({"kind": "Kafka Consumer", "line": line, "isMutation": True})
            elif ext == ".go":
                if re.search(r"\.(?:HandleFunc|Handle|Get|Post|Put|Patch|Delete|GET|POST|PUT|PATCH|DELETE)$", callee):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip('"`') if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Go Route {method} {path_arg}".strip(), "line": line, "isMutation": method != "GET"})
            elif ext == ".cs":
                if re.search(r"\.(MapGet|MapPost|MapPut|MapPatch|MapDelete)$", callee):
                    method = callee.split(".")[-1][3:].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip('"') if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Minimal API {method} {path_arg}".strip(), "line": line, "isMutation": method != "GET"})
            elif ext == ".php":
                if re.search(r"^Route\.(get|post|put|patch|delete|any)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"PHP Route {method} {path_arg}".strip(), "line": line, "isMutation": method != "GET"})
            elif ext == ".rb":
                if callee in ("get", "post", "put", "patch", "delete") and not cls_name:
                    method = callee.upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Ruby Route {method} {path_arg}".strip(), "line": line, "isMutation": method != "GET"})
            elif ext == ".swift":
                if re.search(r"(?:^|\.)(?:app|routes)\.(get|post|put|patch|delete)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    entrypoints.append({"kind": f"Swift Route {method}", "line": line, "isMutation": method != "GET"})
            elif ext == ".dart":
                if re.search(r"(?:^|\.)router\.(get|post|put|patch|delete)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    entrypoints.append({"kind": f"Dart Route {method}", "line": line, "isMutation": method != "GET"})

        # Push children in reverse order for deterministic top-down traversal
        for ch in reversed(cur.children):
            stack.append((ch, next_cls))

    # 2. Analyze every extracted function symbol's AST body
    seen_sym_ids: set[str] = set()
    for fn_node, cls_name in fn_nodes:
        name, is_exported = infer_function_name(fn_node, src_bytes)
        qualname = f"{cls_name}.{name}" if cls_name else name
        sym_id = f"{rel}::{qualname}"
        if sym_id in seen_sym_ids:
            sym_id = f"{rel}::{qualname}@L{fn_node.start_point[0] + 1}"
        seen_sym_ids.add(sym_id)

        start_line = fn_node.start_point[0] + 1
        end_line = fn_node.end_point[0] + 1
        decs = collect_decorators(fn_node, src_bytes)
        params = collect_params(fn_node, src_bytes)
        fn_header = node_text(fn_node, src_bytes)[:120]
        is_async = bool(re.search(r"\basync\b", fn_header))

        sym = FunctionSymbol(
            symbol_id=sym_id,
            rel=rel,
            name=name,
            qualname=qualname,
            start_line=start_line,
            end_line=end_line,
            params=params,
            decorators=decs,
            is_exported=is_exported,
            is_async=is_async,
        )
        if is_exported:
            exports.append(name)

        # Entrypoint detection on symbol
        dec_joined = " ".join(decs)
        if not test_file:
            if is_app_route and is_exported and name in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"HTTP {name}"
                sym.is_mutation_entrypoint = name not in ("GET", "HEAD", "OPTIONS")
            elif is_middleware and (is_exported or name in ("middleware", "proxy")):
                sym.is_entrypoint = True
                sym.entrypoint_kind = "Edge/Request Proxy"
            elif is_use_server and is_exported:
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"Server Action ({name})"
                sym.is_mutation_entrypoint = True
            elif cls_name and name in ("fetch", "alarm", "webSocketMessage", "webSocketClose"):
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"Worker/DO {qualname}"
                sym.is_mutation_entrypoint = name != "webSocketClose"
            elif ext in JS_TS_EXTS and name == "fetch" and fn_node.parent and fn_node.parent.type == "object":
                sym.is_entrypoint = True
                sym.entrypoint_kind = "Worker fetch()"
                sym.is_mutation_entrypoint = True
            elif ext == ".py":
                m = re.search(r"@\w+\.(get|post|put|patch|delete|route|websocket)\s*\(\s*['\"]([^'\"]+)['\"]", dec_joined, re.IGNORECASE)
                if m:
                    method = m.group(1).upper()
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Python {method} {m.group(2)}"
                    sym.is_mutation_entrypoint = method != "GET"
                elif re.search(r"@(?:shared_task|\w+\.task)\b", dec_joined):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Celery Task ({name})"
                    sym.is_mutation_entrypoint = True
            elif ext == ".cs":
                m = re.search(r"\[Http(Get|Post|Put|Patch|Delete)", dec_joined)
                if m:
                    method = m.group(1).upper()
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"ASP.NET {method} ({qualname})"
                    sym.is_mutation_entrypoint = method != "GET"
            elif ext in (".java", ".kt"):
                m = re.search(r"@(GetMapping|PostMapping|PutMapping|PatchMapping|DeleteMapping|RequestMapping|RabbitListener|KafkaListener|Scheduled)", dec_joined)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"JVM {m.group(1)} ({qualname})"
                    sym.is_mutation_entrypoint = m.group(1) != "GetMapping"
            elif ext == ".rs":
                m = re.search(r"#\[(get|post|put|patch|delete)\s*\(\s*\"([^\"]+)\"", dec_joined, re.IGNORECASE)
                if m:
                    method = m.group(1).upper()
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Rust {method} {m.group(2)}"
                    sym.is_mutation_entrypoint = method != "GET"
            elif ext == ".php":
                m = re.search(r"#\[Route\s*\(\s*['\"]([^'\"]+)['\"]", dec_joined)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"PHP Route {m.group(1)} ({qualname})"
                    sym.is_mutation_entrypoint = bool(re.search(r"POST|PUT|PATCH|DELETE", dec_joined, re.IGNORECASE)) or name in ("store", "update", "destroy")
                elif cls_name.endswith("Controller") and name in ("store", "update", "destroy", "index", "show", "__invoke"):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"PHP Controller ({qualname})"
                    sym.is_mutation_entrypoint = name in ("store", "update", "destroy", "__invoke")
            elif ext == ".rb":
                if cls_name.endswith("Controller") and name in ("create", "update", "destroy", "index", "show"):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Rails Controller ({qualname})"
                    sym.is_mutation_entrypoint = name in ("create", "update", "destroy")
            elif ext == ".dart":
                if name == "onRequest" and "routes/" in lower_rel:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Dart Frog ({rel})"
                    sym.is_mutation_entrypoint = True

            if sym.is_entrypoint:
                entrypoints.append({"kind": sym.entrypoint_kind, "line": start_line, "isMutation": sym.is_mutation_entrypoint, "symbol": sym_id})

        # Class-level controller auth guards (e.g. Rails before_action)
        if cls_name and class_auth_guards.get(cls_name):
            sym.auth_guards.extend(class_auth_guards[cls_name])

        # Decorator-based auth guards
        if re.search(r"\[AllowAnonymous\]", dec_joined):
            sym.has_allow_anonymous = True
        if re.search(r"\[Authorize\s*\([^)]*(?:Roles|Policy)|@(?:PreAuthorize|Secured|RolesAllowed)|#\[IsGranted", dec_joined):
            sym.tenant_guards.append(dec_joined[:60])
        elif re.search(r"\[Authorize\b|@login_required\b|@permission_required\b", dec_joined):
            sym.auth_guards.append(dec_joined[:60])

        # Walk function body (excluding nested function declarations so inner closures don't pollute outer taint)
        fn_body = fn_node.child_by_field_name("body") or fn_node
        fn_clean = strip_comments_ast(fn_body, src_bytes)
        tainted_vars: set[str] = set()
        # Seed parameter taint ONLY when the framework binds untrusted wire values directly to
        # parameters (Next.js exported "use server" actions, or explicit [FromBody]/@RequestParam bindings).
        # Never blindly taint bare `req`/`request` objects or `: Request` return types; real untrusted
        # reads (req.body, req.query, req.json(), searchParams, $request->input(), params[...]) are
        # matched directly via TAINT_SOURCE_RE across every function.
        if is_use_server and is_exported:
            for p in params:
                tainted_vars.add(p)
        else:
            pnode_bind = fn_node.child_by_field_name("parameters") or fn_node.child_by_field_name("parameter")
            if pnode_bind:
                for pch in pnode_bind.named_children:
                    ptxt = node_text(pch, src_bytes)
                    if WIRE_BOUND_PARAM_RE.search(ptxt):
                        pident = pch.child_by_field_name("pattern") or pch.child_by_field_name("name") or pch.child_by_field_name("declarator")
                        if pident:
                            pname = node_text(pident, src_bytes).strip().lstrip("$&*")
                            if pname:
                                tainted_vars.add(pname)

        has_ssrf_guard = bool(SSRF_VALIDATOR_RE.search(fn_clean))
        has_timeout_in_fn = bool(TIMEOUT_TOKEN_RE.search(fn_clean))
        has_outbox_or_retry = bool(OUTBOX_OR_RETRY_RE.search(fn_clean))
        has_sanitizer = bool(re.search(r"\b(?:DOMPurify|sanitize\w*|escapeHtml)\b", fn_clean))
        has_path_guard = bool(re.search(r"\b(?:basename|realpath|resolve|startsWith|isRelativeTo|safe_join)\b", fn_clean))
        has_priv_ident = bool(PRIVILEGED_IDENT_RE.search(fn_clean))

        # Iterative traversal tracking loop depth
        body_stack: list[tuple[tree_sitter.Node, int]] = [(fn_body, 0)]
        while body_stack:
            bcur, loop_depth = body_stack.pop()
            btype = bcur.type
            if btype in COMMENT_NODE_TYPES:
                continue
            if bcur is not fn_body and btype in FUNCTION_NODE_TYPES:
                continue

            next_loop = loop_depth + 1 if btype in LOOP_NODE_TYPES else loop_depth

            # Taint propagation on variable declarations / assignments
            if btype in (
                "variable_declarator", "assignment_expression", "assignment", "augmented_assignment",
                "short_var_declaration", "initialized_variable_definition", "property_declaration", "init_declarator",
            ):
                lhs = bcur.child_by_field_name("name") or bcur.child_by_field_name("left") or bcur.child_by_field_name("declarator")
                rhs = bcur.child_by_field_name("value") or bcur.child_by_field_name("right")
                if not lhs and btype == "property_declaration":
                    # Swift: `let u = req.url`
                    for ch in bcur.named_children:
                        if ch.type == "pattern":
                            lhs = ch
                        elif ch.type not in ("value_binding_pattern", "type_annotation", "modifiers"):
                            rhs = ch
                if lhs and rhs:
                    rhs_txt = node_text(rhs, src_bytes)
                    rhs_tainted = bool(TAINT_SOURCE_RE.search(rhs_txt)) or any(
                        re.search(rf"(?<![A-Za-z0-9_])\$?{re.escape(tv)}\b", rhs_txt) for tv in tainted_vars
                    )
                    if rhs_tainted and not SSRF_VALIDATOR_RE.search(rhs_txt):
                        lhs_txt = node_text(lhs, src_bytes)
                        for ident in re.findall(r"\$?([A-Za-z_][A-Za-z0-9_]*)\b", lhs_txt):
                            if ident not in ("const", "let", "var", "final", "await"):
                                tainted_vars.add(ident)

            # Swallowed exception check (only on mutating/auth non-test functions)
            if not test_file and not is_ui and btype in CATCH_NODE_TYPES:
                catch_body = bcur.child_by_field_name("body") or (bcur.named_children[-1] if bcur.named_children else None)
                if catch_body and not has_comment_free_code(catch_body):
                    if sym.db_mutations or sym.auth_guards or sym.is_mutation_entrypoint:
                        add_hotspot_fn(
                            "SWALLOWED-EXCEPTION",
                            rel,
                            bcur.start_point[0] + 1,
                            f"Empty catch/except block in `{qualname}` silently swallows errors on mutating/auth path",
                            "medium",
                        )

            # XSS unsafe DOM assignment (.innerHTML = ...)
            if not test_file and btype == "assignment_expression":
                lhs = bcur.child_by_field_name("left")
                if lhs and re.search(r"\.(?:innerHTML|outerHTML)$", node_text(lhs, src_bytes).strip()):
                    if not has_sanitizer:
                        add_hotspot_fn(
                            "XSS-UNSAFE-SINK",
                            rel,
                            bcur.start_point[0] + 1,
                            f"Direct `.innerHTML`/`.outerHTML` assignment in `{qualname}` without visible sanitizer",
                            "high",
                        )

            # Call expression analysis
            if btype in CALL_NODE_TYPES:
                callee = extract_callee_name(bcur, src_bytes)
                cline = bcur.start_point[0] + 1
                if callee:
                    sym.calls.append((callee, cline))
                    if TENANT_CALL_RE.search(callee):
                        sym.tenant_guards.append(callee)
                    elif AUTH_CALL_RE.search(callee):
                        sym.auth_guards.append(callee)

                    if DB_MUTATION_CALL_RE.search(callee):
                        # Distinguish array/set/map .delete() from DB .delete() when receiver looks like DB/table/store
                        call_txt = node_text(bcur, src_bytes)
                        is_local_collection = bool(re.match(r"^(?:this\.)?(?:notes|listeners|clocks|completions|set|map|cache|seen|ids|keys|entries|sockets|clients)\b", callee, re.IGNORECASE))
                        if not is_local_collection:
                            sym.db_mutations.append((callee, cline))
                            if has_priv_ident:
                                sym.privileged_writes.append(cline)

                    if EXTERNAL_IO_CALL_RE.search(callee):
                        if callee == "fetch" or re.search(r"\.(?:fetch|post|put|patch|publish|send|sendToQueue|produce|enqueue|depart|changed|startMatch|GetAsync|PostAsync|SendAsync)$", callee):
                            sym.external_ios.append((callee, cline))

                    if not test_file:
                        args = extract_call_args(bcur)
                        first_arg_txt = node_text(args[0], src_bytes) if args else ""
                        all_args_txt = " ".join(node_text(a, src_bytes) for a in args)

                        def arg_is_tainted(txt: str) -> bool:
                            return bool(TAINT_SOURCE_RE.search(txt)) or any(
                                re.search(rf"(?<![A-Za-z0-9_])\$?{re.escape(tv)}\b", txt) for tv in tainted_vars
                            )

                        # 1. SQL Injection Taint
                        if SQL_EXEC_CALL_RE.search(callee) and args:
                            a0 = args[0]
                            is_dynamic_sql = (
                                (a0.type == "template_string" and "${" in first_arg_txt)
                                or (a0.type == "binary_expression" and ("+" in first_arg_txt or " . " in first_arg_txt or "." in first_arg_txt))
                                or (a0.type == "string" and (first_arg_txt.startswith(("f\"", "f'")) or "#{" in first_arg_txt))
                                or (a0.type == "encapsed_string" and "$" in first_arg_txt)
                                or (a0.type == "string_literal" and ("$" in first_arg_txt or "#{" in first_arg_txt))
                                or (a0.type in ("identifier", "variable_name") and first_arg_txt.strip().lstrip("$") in tainted_vars)
                            )
                            if is_dynamic_sql and (SQL_KEYWORD_RE.search(first_arg_txt) or arg_is_tainted(first_arg_txt)):
                                add_hotspot_fn(
                                    "SQL-INJECTION-TAINT",
                                    rel,
                                    cline,
                                    f"Dynamic/tainted SQL expression passed to `{callee}` in `{qualname}`; verify strict parameterization",
                                    "high",
                                )

                        # 2. SSRF Taint
                        if not is_ui and HTTP_OUTBOUND_CALL_RE.search(callee) and args:
                            if arg_is_tainted(first_arg_txt) and not has_ssrf_guard:
                                # Ignore static base-url + safe path prefix (e.g. env.SUPABASE_URL + "/functions/...")
                                if not re.match(r"^(?:env\.|this\.env\.|process\.env\.|supabaseUrl|API_BASE)", first_arg_txt.strip()):
                                    add_hotspot_fn(
                                        "SSRF-TAINT",
                                        rel,
                                        cline,
                                        f"Tainted/user-controlled URL flows into outbound `{callee}` in `{qualname}` without visible SSRF/allowlist guard",
                                        "high",
                                    )

                        # 3. Command / Code Injection Taint
                        if CMD_SINK_RE.search(callee) and not re.search(r"(?:storage\.sql|regex|re|pattern)\.exec$", callee, re.IGNORECASE):
                            is_eval = callee in ("eval", "new Function")
                            is_shell_true = "shell=True" in all_args_txt
                            if is_eval or is_shell_true or (callee in ("exec", "execSync", "os.system", "system", "shell_exec", "passthru", "popen") and arg_is_tainted(first_arg_txt)):
                                add_hotspot_fn(
                                    "CMD-OR-CODE-INJECTION-TAINT",
                                    rel,
                                    cline,
                                    f"Dynamic command/code execution `{callee}` in `{qualname}`",
                                    "high",
                                )

                        # 4. Path Traversal Taint
                        if not is_ui and PATH_SINK_RE.search(callee) and args:
                            if arg_is_tainted(first_arg_txt) and not has_path_guard:
                                add_hotspot_fn(
                                    "PATH-TRAVERSAL-TAINT",
                                    rel,
                                    cline,
                                    f"Tainted path flows into `{callee}` in `{qualname}` without visible basename/root containment check",
                                    "high",
                                )

                        # 5. Outbound HTTP without timeout
                        if not is_ui and HTTP_OUTBOUND_CALL_RE.search(callee) and not has_timeout_in_fn:
                            if not TIMEOUT_TOKEN_RE.search(all_args_txt):
                                if re.search(r"(?:webhook|fulfill|partner|external|stripe|carrier|payment|mailer|client|worker|edge|api|service)", lower_rel):
                                    add_hotspot_fn(
                                        "OUTBOUND-NO-TIMEOUT",
                                        rel,
                                        cline,
                                        f"Server-side outbound HTTP `{callee}` in `{qualname}` without explicit timeout/AbortSignal",
                                        "medium",
                                    )

                        # 6. N+1 Await inside loop
                        if loop_depth > 0 and not is_ui:
                            if DB_MUTATION_CALL_RE.search(callee) or HTTP_OUTBOUND_CALL_RE.search(callee):
                                parent_txt = node_text(bcur.parent, src_bytes)[:20] if bcur.parent else ""
                                if "await" in parent_txt or ext in (".py", ".go", ".java"):
                                    if not re.match(r"^(?:this\.)?(?:notes|listeners|clocks|completions|set|map|cache)\b", callee, re.IGNORECASE):
                                        add_hotspot_fn(
                                            "N-PLUS-ONE-AWAIT-LOOP",
                                            rel,
                                            cline,
                                            f"DB/HTTP call `{callee}` executed inside loop in `{qualname}` (verify batching or bounded count)",
                                            "medium",
                                        )

                        # 7. Sensitive log risk
                        if re.search(r"(?:^|\.)(?:log|info|warn|error|debug|Print\w*|Log\w*)$", callee):
                            if re.search(r"\b(?:Authorization|Bearer|cardToken|apiKey|password|clientSecret|accessToken|refreshToken|service_role)\b", all_args_txt, re.IGNORECASE):
                                # Skip safe error-code/name-only logging
                                if not re.search(r"error\.name|kind:", all_args_txt):
                                    add_hotspot_fn(
                                        "SENSITIVE-LOG-RISK",
                                        rel,
                                        cline,
                                        f"Log call `{callee}` in `{qualname}` references sensitive credential/token identifier",
                                        "high",
                                    )

                        # 8. Queue / Kafka / Redis risks
                        if re.search(r"(?:^|\.)(?:nack|basic_nack|BasicNack|basicNack)$", callee) and re.search(r",\s*(?:true|True)\s*\)$", node_text(bcur, src_bytes)):
                            add_hotspot_fn("QUEUE-POISON-REQUEUE", rel, cline, f"Consumer calls `{callee}(..., requeue=true)` in `{qualname}` (poison-message loop risk)", "high")
                        if re.search(r"(?:redis|cacheClient|valkey)\w*\.(?:keys|Keys|KeysAsync)$", callee):
                            add_hotspot_fn("REDIS-CACHE-RISK", rel, cline, f"Blocking O(N) Redis `{callee}` scan in `{qualname}`", "high")

            for ch in reversed(bcur.children):
                body_stack.append((ch, next_loop))

        # Dual-write non-atomic check on symbol
        if not test_file and not is_ui and sym.db_mutations and sym.external_ios and not has_outbox_or_retry:
            # Exclude pure client fetch wrappers where db_mutations wasn't actually DB
            if not re.search(r"(?:^|/)src/(?:components|app/[^/]+/page)", lower_rel):
                first_db = sym.db_mutations[0]
                first_io = sym.external_ios[0]
                if first_db[0] != first_io[0]:
                    add_hotspot_fn(
                        "DUAL-WRITE-NON-ATOMIC",
                        rel,
                        min(first_db[1], first_io[1]),
                        f"Function `{qualname}` combines state mutation (`{first_db[0]}`) with cross-boundary call (`{first_io[0]}`) without visible transaction/outbox/retry compensation",
                        "high",
                    )

        symbols.append(sym)

    # 3. File-level AST-clean checks (comments already stripped by real tree-sitter AST!)
    if not test_file:
        if "dangerouslySetInnerHTML" in clean_text and not re.search(r"\b(?:DOMPurify|sanitize\w*)\b", clean_text):
            m = re.search(r"dangerouslySetInnerHTML", clean_text)
            if m:
                add_hotspot_fn("XSS-UNSAFE-SINK", rel, clean_text[:m.start()].count("\n") + 1, "JSX `dangerouslySetInnerHTML` without visible sanitizer", "high")
        if ext in (".vue", ".svelte") and not re.search(r"\b(?:DOMPurify|sanitize\w*)\b", raw_text):
            m = re.search(r"\bv-html\s*=|\{@html\b", raw_text)
            if m:
                add_hotspot_fn("XSS-UNSAFE-SINK", rel, raw_text[:m.start()].count("\n") + 1, f"Template `{m.group(0).strip()}` renders raw HTML without visible sanitizer", "high")

        if re.search(r"\b(?:credentials\s*:\s*true|AllowCredentials\s*\(\s*\))\b|['\"]Access-Control-Allow-Credentials['\"][^;\n]*['\"]?true['\"]?", clean_text, re.IGNORECASE):
            m = re.search(r"\b(?:origin\s*:\s*(?:true|['\"]\*['\"])|AllowAnyOrigin\s*\(\s*\)|SetIsOriginAllowed\s*\([^)]*=>\s*true\s*\))|['\"]Access-Control-Allow-Origin['\"][^;\n]*(?:['\"]\*['\"]|req\.headers\.origin|request\.headers\.get\s*\(\s*['\"]origin['\"]\s*\))", clean_text, re.IGNORECASE)
            if m:
                add_hotspot_fn("CORS-CREDENTIAL-RISK", rel, clean_text[:m.start()].count("\n") + 1, "Credentialed CORS paired with wildcard or unvalidated reflected Origin", "high")

        if re.search(r"webhook|hook|callback", lower_rel) or re.search(r"\b(?:x-signature|stripe-signature|webhook-signature)\b", clean_text, re.IGNORECASE):
            hmac_m = re.search(r"\b(?:createHmac|HMACSHA256|ComputeHash|hmac\.new)\b", clean_text, re.IGNORECASE)
            if hmac_m:
                if re.search(r"\b(?:JSON\.stringify|json\.Marshal|json\.dumps)\s*\(", clean_text):
                    add_hotspot_fn("WEBHOOK-OR-HMAC-RISK", rel, clean_text[:hmac_m.start()].count("\n") + 1, "Webhook HMAC verification alongside JSON re-serialization; verify raw request bytes are signed", "high")
                elif not re.search(r"\b(?:timingSafeEqual|hmac\.Equal|FixedTimeEquals|compare_digest|constant_time_compare|subtle\.verify)\b|\^=", clean_text):
                    add_hotspot_fn("WEBHOOK-OR-HMAC-RISK", rel, clean_text[:hmac_m.start()].count("\n") + 1, "HMAC verification without visible constant-time comparison", "high")

        if re.search(r"(?:enable\.auto\.commit['\"\s:=]+true|\bautoCommit\s*:\s*true|\bEnableAutoCommit\s*=\s*true)\b", clean_text, re.IGNORECASE):
            m = re.search(r"(?:enable\.auto\.commit|autoCommit|EnableAutoCommit)", clean_text, re.IGNORECASE)
            if m:
                add_hotspot_fn("KAFKA-STREAM-RISK", rel, clean_text[:m.start()].count("\n") + 1, "Kafka consumer enables auto-commit before durable processing completes", "high")

        if re.search(r"\b(?:NEXT_PUBLIC_|VITE_|PUBLIC_)[A-Z0-9_]*(?:SECRET|SERVICE_ROLE|PRIVATE_KEY)\b", clean_text):
            m = re.search(r"\b(?:NEXT_PUBLIC_|VITE_|PUBLIC_)[A-Z0-9_]*(?:SECRET|SERVICE_ROLE|PRIVATE_KEY)\b", clean_text)
            if m:
                add_hotspot_fn("PUBLIC-SECRET-EXPOSURE", rel, clean_text[:m.start()].count("\n") + 1, f"Client-exposed public env var references secret key `{m.group(0)}`", "high")

    return {
        "imports": imports,
        "exports": exports,
        "symbols": symbols,
        "entrypoints": entrypoints,
        "csharp_namespace": csharp_namespace,
        "clean_text": clean_text,
    }


# ---------------------------------------------------------------------------
# Chronological SQL & Migration Replay Engine (sqlglot + PL/pgSQL-safe splitter)
# ---------------------------------------------------------------------------
def split_sql_statements(sql_text: str) -> list[tuple[str, int]]:
    """Split SQL text into (statement, start_line) preserving dollar-quoted $$ / $fn$ blocks."""
    stmts: list[tuple[str, int]] = []
    n = len(sql_text)
    i = 0
    line = 1
    buf: list[str] = []
    stmt_start_line = 1
    in_single = False
    in_double = False
    dollar_tag: str | None = None

    while i < n:
        ch = sql_text[i]
        nxt = sql_text[i + 1] if i + 1 < n else ""

        if not buf and ch.isspace():
            if ch == "\n":
                line += 1
            i += 1
            stmt_start_line = line
            continue

        if dollar_tag is not None:
            if sql_text.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
                continue
            buf.append(ch)
            if ch == "\n":
                line += 1
            i += 1
            continue

        if in_single:
            buf.append(ch)
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            if ch == "\n":
                line += 1
            i += 1
            continue

        if in_double:
            buf.append(ch)
            if ch == '"':
                in_double = False
            if ch == "\n":
                line += 1
            i += 1
            continue

        if ch == "-" and nxt == "-":
            while i < n and sql_text[i] != "\n":
                i += 1
            continue

        if ch == "/" and nxt == "*":
            i += 2
            while i < n and not (sql_text[i] == "*" and (i + 1 < n and sql_text[i + 1] == "/")):
                if sql_text[i] == "\n":
                    line += 1
                i += 1
            i += 2
            continue

        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue

        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue

        if ch == "$":
            m = re.match(r"^\$[A-Za-z_0-9]*\$", sql_text[i:])
            if m:
                dollar_tag = m.group(0)
                buf.append(dollar_tag)
                i += len(dollar_tag)
                continue

        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append((stmt, stmt_start_line))
            buf = []
            i += 1
            stmt_start_line = line
            continue

        buf.append(ch)
        if ch == "\n":
            line += 1
        i += 1

    tail = "".join(buf).strip()
    if tail:
        stmts.append((tail, stmt_start_line))
    return stmts


def normalize_sql_ident(raw: str) -> str:
    return raw.strip().strip('"').strip("`").lower()


def replay_sql_migrations(
    sql_files: list[tuple[str, str]],
    add_hotspot_fn,
) -> dict[str, Any]:
    """Chronologically replay SQL migrations to compute final live tables, RLS, policies & functions."""
    tables: dict[str, dict[str, Any]] = {}
    functions: dict[str, dict[str, Any]] = {}
    migration_dirs: set[str] = set()
    concurrency_primitives = 0

    for rel, raw in sorted(sql_files, key=lambda item: item[0]):
        if is_test_file(rel):
            continue
        d = os.path.dirname(rel)
        if re.search(r"migrat|schema|sql", d, re.IGNORECASE) or d in ("db", "supabase"):
            migration_dirs.add(d)

        stmts = split_sql_statements(raw)
        for stmt, start_line in stmts:
            upper = stmt.upper()
            concurrency_primitives += len(
                re.findall(r"\b(?:EXCLUDE\s+USING|FOR\s+UPDATE|SKIP\s+LOCKED|ON\s+CONFLICT|PG_ADVISORY_XACT_LOCK|PG_TRY_ADVISORY_XACT_LOCK)\b", upper)
            )

            # Skip session-local CREATE TEMP / TEMPORARY TABLE (migration scratch tables, not live schema)
            if re.match(r"^CREATE\s+TEMP(?:ORARY)?\s+TABLE\b", upper):
                continue

            # CREATE TABLE (try sqlglot first, fall back cleanly to structured regex)
            if re.match(r"^CREATE\s+(?:UNLOGGED\s+)?TABLE\b", upper):
                schema_name = "public"
                tbl_name = ""
                fk_cols: list[str] = []
                try:
                    parsed = sqlglot.parse_one(stmt, read="postgres")
                    if isinstance(parsed, sql_exp.Create):
                        this_node = parsed.this
                        if isinstance(this_node, sql_exp.Schema) and isinstance(this_node.this, sql_exp.Table):
                            t = this_node.this
                            schema_name = normalize_sql_ident(t.db) if t.db else "public"
                            tbl_name = normalize_sql_ident(t.name)
                            for expr in this_node.expressions:
                                if isinstance(expr, sql_exp.ColumnDef):
                                    if any(isinstance(c.kind, sql_exp.Reference) for c in (expr.constraints or [])):
                                        fk_cols.append(normalize_sql_ident(expr.name))
                except Exception:
                    pass
                if not tbl_name:
                    m = re.match(
                        r"""^CREATE\s+(?:TEMP(?:ORARY)?\s+|UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""",
                        stmt,
                        re.IGNORECASE,
                    )
                    if m:
                        schema_name = normalize_sql_ident(m.group(1)) if m.group(1) else "public"
                        tbl_name = normalize_sql_ident(m.group(2))
                if tbl_name:
                    key = f"{schema_name}.{tbl_name}"
                    tables.setdefault(key, {
                        "schema": schema_name,
                        "name": tbl_name,
                        "loc": f"{rel}:{start_line}",
                        "rls_enabled": False,
                        "revoked_public": False,
                        "policies": {},
                        "fk_cols": fk_cols,
                    })
                continue

            # DROP TABLE
            m = re.match(r"""^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""", stmt, re.IGNORECASE)
            if m:
                schema_name = normalize_sql_ident(m.group(1)) if m.group(1) else "public"
                tbl_name = normalize_sql_ident(m.group(2))
                tables.pop(f"{schema_name}.{tbl_name}", None)
                continue

            # ALTER TABLE ... ENABLE/DISABLE ROW LEVEL SECURITY
            m = re.match(
                r"""^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s+(ENABLE|DISABLE)\s+ROW\s+LEVEL\s+SECURITY""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                schema_name = normalize_sql_ident(m.group(1)) if m.group(1) else "public"
                tbl_name = normalize_sql_ident(m.group(2))
                key = f"{schema_name}.{tbl_name}"
                tinfo = tables.setdefault(key, {
                    "schema": schema_name, "name": tbl_name, "loc": f"{rel}:{start_line}",
                    "rls_enabled": False, "revoked_public": False, "policies": {}, "fk_cols": [],
                })
                tinfo["rls_enabled"] = m.group(3).upper() == "ENABLE"
                continue

            # CREATE POLICY
            m = re.match(
                r"""^CREATE\s+POLICY\s+["']?([^"'\s]+|[^"']+)["']?\s+ON\s+(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?([\s\S]*)$""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                pol_name = normalize_sql_ident(m.group(1))
                schema_name = normalize_sql_ident(m.group(2)) if m.group(2) else "public"
                tbl_name = normalize_sql_ident(m.group(3))
                rest = m.group(4)
                key = f"{schema_name}.{tbl_name}"
                tinfo = tables.setdefault(key, {
                    "schema": schema_name, "name": tbl_name, "loc": f"{rel}:{start_line}",
                    "rls_enabled": False, "revoked_public": False, "policies": {}, "fk_cols": [],
                })
                cmd_m = re.search(r"\bFOR\s+(ALL|SELECT|INSERT|UPDATE|DELETE)\b", rest, re.IGNORECASE)
                to_m = re.search(r"\bTO\s+([A-Za-z0-9_,\s]+?)(?=\bUSING\b|\bWITH\s+CHECK\b|$)", rest, re.IGNORECASE)
                using_m = re.search(r"\bUSING\s*\(([\s\S]*?)\)(?=\s*WITH\s+CHECK|\s*$)", rest, re.IGNORECASE)
                check_m = re.search(r"\bWITH\s+CHECK\s*\(([\s\S]*)\)\s*$", rest, re.IGNORECASE)
                tinfo["policies"][pol_name] = {
                    "name": pol_name,
                    "loc": f"{rel}:{start_line}",
                    "command": cmd_m.group(1).upper() if cmd_m else "ALL",
                    "roles": [r.strip().lower() for r in to_m.group(1).split(",")] if to_m else ["public"],
                    "using": using_m.group(1).strip() if using_m else "",
                    "with_check": check_m.group(1).strip() if check_m else "",
                    "raw": rest,
                }
                continue

            # DROP POLICY
            m = re.match(
                r"""^DROP\s+POLICY\s+(?:IF\s+EXISTS\s+)?["']?([^"'\s]+|[^"']+)["']?\s+ON\s+(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                pol_name = normalize_sql_ident(m.group(1))
                schema_name = normalize_sql_ident(m.group(2)) if m.group(2) else "public"
                tbl_name = normalize_sql_ident(m.group(3))
                tinfo = tables.get(f"{schema_name}.{tbl_name}")
                if tinfo:
                    tinfo["policies"].pop(pol_name, None)
                continue

            # CREATE OR REPLACE FUNCTION
            m = re.match(
                r"""^CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s*\(([^)]*)\)([\s\S]*)$""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                schema_name = normalize_sql_ident(m.group(1)) if m.group(1) else "public"
                fn_name = normalize_sql_ident(m.group(2))
                rest = m.group(4)
                fn_key = f"{schema_name}.{fn_name}"
                prev_revoked = functions.get(fn_key, {}).get("revoked_public", False)
                functions[fn_key] = {
                    "schema": schema_name,
                    "name": fn_name,
                    "loc": f"{rel}:{start_line}",
                    "security_definer": bool(re.search(r"\bSECURITY\s+DEFINER\b", rest, re.IGNORECASE)),
                    "has_search_path": bool(re.search(r"\bSET\s+search_path\b", rest, re.IGNORECASE)),
                    "is_mutating": bool(re.search(r"\b(?:INSERT\s+INTO|UPDATE\s+\w+|DELETE\s+FROM)\b", rest, re.IGNORECASE)),
                    "has_auth_uid": bool(re.search(r"\bauth\.uid\s*\(\s*\)", rest, re.IGNORECASE)),
                    "revoked_public": prev_revoked,
                    "granted_non_service": False,
                }
                continue

            # DROP FUNCTION
            m = re.match(
                r"""^DROP\s+FUNCTION\s+(?:IF\s+EXISTS\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                schema_name = normalize_sql_ident(m.group(1)) if m.group(1) else "public"
                fn_name = normalize_sql_ident(m.group(2))
                functions.pop(f"{schema_name}.{fn_name}", None)
                continue

            # REVOKE ALL ON FUNCTION ... FROM public/anon/authenticated
            if re.match(r"^REVOKE\b.*\bON\s+FUNCTION\b", upper, re.DOTALL):
                from_part = re.split(r"\bFROM\b", stmt, flags=re.IGNORECASE)[-1].lower()
                if "public" in from_part or "anon" in from_part:
                    on_part = re.split(r"\bFROM\b", re.split(r"\bON\s+FUNCTION\b", stmt, flags=re.IGNORECASE)[1], flags=re.IGNORECASE)[0]
                    for fm in re.finditer(r"""(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s*\(""", on_part):
                        s_name = normalize_sql_ident(fm.group(1)) if fm.group(1) else "public"
                        f_name = normalize_sql_ident(fm.group(2))
                        fn_key = f"{s_name}.{f_name}"
                        if fn_key in functions:
                            functions[fn_key]["revoked_public"] = True
                continue

            # GRANT EXECUTE ON FUNCTION ... TO anon/authenticated
            if re.match(r"^GRANT\b.*\bON\s+FUNCTION\b", upper, re.DOTALL):
                to_part = re.split(r"\bTO\b", stmt, flags=re.IGNORECASE)[-1].lower()
                if "anon" in to_part or "authenticated" in to_part or "public" in to_part:
                    on_part = re.split(r"\bTO\b", re.split(r"\bON\s+FUNCTION\b", stmt, flags=re.IGNORECASE)[1], flags=re.IGNORECASE)[0]
                    for fm in re.finditer(r"""(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s*\(""", on_part):
                        s_name = normalize_sql_ident(fm.group(1)) if fm.group(1) else "public"
                        f_name = normalize_sql_ident(fm.group(2))
                        fn_key = f"{s_name}.{f_name}"
                        if fn_key in functions:
                            functions[fn_key]["granted_non_service"] = True
                continue

            # REVOKE ALL ON [TABLE] ... FROM public/anon/authenticated
            if re.match(r"^REVOKE\b.*\bON\b", upper, re.DOTALL) and "FUNCTION" not in upper:
                from_part = re.split(r"\bFROM\b", stmt, flags=re.IGNORECASE)[-1].lower()
                if "public" in from_part or "anon" in from_part:
                    on_part = re.split(r"\bFROM\b", re.split(r"\bON\s+(?:TABLE\s+)?", stmt, flags=re.IGNORECASE)[1], flags=re.IGNORECASE)[0]
                    for item in on_part.split(","):
                        tm = re.match(r"""^\s*(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""", item)
                        if tm:
                            s_name = normalize_sql_ident(tm.group(1)) if tm.group(1) else "public"
                            t_name = normalize_sql_ident(tm.group(2))
                            t_key = f"{s_name}.{t_name}"
                            if t_key in tables:
                                tables[t_key]["revoked_public"] = True

    # Evaluate final replayed SQL state for true security defects (0 false alarms on fixed migrations!)
    rls_used = any(t["rls_enabled"] for t in tables.values())
    for key, t in tables.items():
        if rls_used and t["schema"] == "public" and not t["rls_enabled"]:
            add_hotspot_fn(
                "SQL-MISSING-RLS",
                t["loc"].split(":")[0],
                int(t["loc"].split(":")[1]),
                f"Live table `{key}` in exposed `public` schema has no `ENABLE ROW LEVEL SECURITY` in final replayed schema",
                "high",
            )
        for pol in t["policies"].values():
            p_rel, p_line = pol["loc"].split(":")[0], int(pol["loc"].split(":")[1])
            using_l = re.sub(r"\s+", " ", pol["using"]).lower()
            check_l = re.sub(r"\s+", " ", pol["with_check"]).lower()
            raw_l = pol["raw"].lower()
            if "user_metadata" in raw_l or "raw_user_meta_data" in raw_l:
                add_hotspot_fn("SQL-PERMISSIVE-BOLA-POLICY", p_rel, p_line, f"RLS policy `{pol['name']}` on `{key}` authorizes using user-editable `user_metadata` JWT claim", "high")
            if re.search(r"\bauth\.role\s*\(\s*\)", raw_l):
                add_hotspot_fn("SQL-PERMISSIVE-BOLA-POLICY", p_rel, p_line, f"RLS policy `{pol['name']}` on `{key}` uses deprecated `auth.role()` instead of `TO authenticated`", "medium")
            if pol["command"] == "UPDATE" and not check_l:
                add_hotspot_fn("SQL-PERMISSIVE-BOLA-POLICY", p_rel, p_line, f"UPDATE policy `{pol['name']}` on `{key}` has no `WITH CHECK` predicate (owner reassignment risk)", "high")
            if pol["command"] in ("UPDATE", "DELETE", "ALL") and using_l in ("true", "(true)"):
                add_hotspot_fn("SQL-PERMISSIVE-BOLA-POLICY", p_rel, p_line, f"Permissive `USING (true)` on `{pol['command']}` policy `{pol['name']}` (`{key}`)", "high")
            if pol["command"] in ("INSERT", "UPDATE", "ALL") and check_l in ("true", "(true)"):
                add_hotspot_fn("SQL-PERMISSIVE-BOLA-POLICY", p_rel, p_line, f"Permissive `WITH CHECK (true)` on `{pol['command']}` policy `{pol['name']}` (`{key}`)", "high")

    for key, fn in functions.items():
        f_rel, f_line = fn["loc"].split(":")[0], int(fn["loc"].split(":")[1])
        if fn["security_definer"] and not fn["has_search_path"]:
            add_hotspot_fn("SQL-DEFINER-EXPOSURE", f_rel, f_line, f"Final live `SECURITY DEFINER` function `{key}` lacks explicit `SET search_path = ''`", "high")
        if fn["security_definer"] and fn["schema"] == "public" and not fn["revoked_public"] and not fn["has_auth_uid"]:
            add_hotspot_fn("SQL-DEFINER-EXPOSURE", f_rel, f_line, f"Final live `public` `SECURITY DEFINER` function `{key}` lacks `REVOKE ... FROM PUBLIC` and internal `auth.uid()` check", "high")

    return {
        "migrationDirs": sorted(migration_dirs),
        "totalTables": len(tables),
        "rlsEnabledTables": sum(1 for t in tables.values() if t["rls_enabled"]),
        "tablesWithoutRls": [
            {"name": k, "loc": t["loc"]} for k, t in tables.items() if not t["rls_enabled"]
        ],
        "rlsWithoutPolicy": [
            {"name": k, "loc": t["loc"], "revokedPublic": t["revoked_public"]}
            for k, t in tables.items() if t["rls_enabled"] and not t["policies"]
        ],
        "totalFunctions": len(functions),
        "securityDefinerCount": sum(1 for f in functions.values() if f["security_definer"]),
        "concurrencyPrimitives": concurrency_primitives,
        "keyRpcs": [
            f for f in functions.values() if f["is_mutating"] or f["security_definer"]
        ][:40],
    }


# ---------------------------------------------------------------------------
# Import Resolver & Call-Graph Engine (networkx)
# ---------------------------------------------------------------------------
def resolve_js_import(
    spec: str,
    from_rel: str,
    file_set: set[str],
    ts_paths: list[tuple[str, str]],
    workspace_pkgs: dict[str, str],
) -> str | None:
    if not spec:
        return None
    if spec in workspace_pkgs:
        return workspace_pkgs[spec]
    for pkg_name, entry in workspace_pkgs.items():
        if spec.startswith(pkg_name + "/"):
            return entry

    cands: list[str] = []
    if spec.startswith("."):
        base = to_posix(os.path.normpath(os.path.join(os.path.dirname(from_rel), spec)))
        cands.append(base)
    else:
        for prefix, target in ts_paths:
            if spec.startswith(prefix):
                rest = spec[len(prefix):]
                cands.append(to_posix(os.path.normpath(os.path.join(target, rest))))

    exts = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js", "/index.mjs")
    for cand in cands:
        norm = cand.lstrip("./")
        stripped = re.sub(r"\.(?:js|mjs|cjs)$", "", norm)
        for e in exts:
            if norm + e in file_set:
                return norm + e
            if stripped != norm and stripped + e in file_set:
                return stripped + e
    return None


def analyze_repository(target_dir: str, max_hotspots: int = 80) -> dict[str, Any]:
    started = time.perf_counter()
    root = Path(target_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Target directory not found: {root}")

    files: list[dict[str, Any]] = []
    skipped_build_dirs: list[str] = []
    archived_dirs: list[str] = []
    secret_files_skipped = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        kept_dirs: list[str] = []
        for d in dirnames:
            dl = d.lower()
            full_d = Path(dirpath) / d
            rel_d = to_posix(full_d.relative_to(root))
            if d in ALWAYS_SKIP_DIRS or dl in ALWAYS_SKIP_DIRS:
                continue
            if dl == "graft" and Path(dirpath) == root:
                skipped_build_dirs.append(f"{rel_d} (repo index)")
                continue
            if d in BUILD_SKIP_DIRS or dl in BUILD_SKIP_DIRS:
                skipped_build_dirs.append(rel_d)
                continue
            if dl in ARCHIVE_DIRS:
                archived_dirs.append(rel_d)
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            ext = Path(fname).suffix.lower()
            if is_secret_file(fname, ext):
                secret_files_skipped += 1
                continue
            if is_skipped_file(fname, ext):
                continue
            full_f = Path(dirpath) / fname
            try:
                size = full_f.stat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                continue
            rel = to_posix(full_f.relative_to(root))
            files.append({"full": full_f, "rel": rel, "name": fname, "ext": ext, "size": size})

    file_set = {f["rel"] for f in files}
    file_set_lower = {f.lower(): f for f in file_set}

    def match_file(cand: str) -> str | None:
        if cand in file_set:
            return cand
        return file_set_lower.get(cand.lower())
    language_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "lines": 0})
    manifests: list[dict[str, str]] = []
    orientation_docs: list[str] = []
    csproj_dirs: list[str] = []
    workspace_pkgs: dict[str, str] = {}
    ts_paths: list[tuple[str, str]] = []
    go_modules: list[tuple[str, str]] = []
    dart_packages: list[tuple[str, str]] = []  # (dir_rel, package_name)
    php_psr4: list[tuple[str, str]] = []  # (namespace_prefix, target_dir)
    supabase_verify_jwt: dict[str, bool] = {}
    has_monorepo = False
    total_lines = 0

    raw_files: dict[str, tuple[str, bytes, dict[str, Any]]] = {}
    sql_files: list[tuple[str, str]] = []

    for f in files:
        try:
            bdata = f["full"].read_bytes()
            text = bdata.decode("utf-8", errors="replace")
        except OSError:
            continue
        lines = text.count("\n") + (1 if text else 0)
        total_lines += lines
        lang = DISPLAY_LANG_BY_EXT.get(f["ext"], "Docker" if f["name"].lower().startswith("dockerfile") else "Other")
        language_stats[lang]["files"] += 1
        language_stats[lang]["lines"] += lines
        raw_files[f["rel"]] = (text, bdata, f)

        rel = f["rel"]
        lower_name = f["name"].lower()
        parts = rel.split("/")
        if parts[0] in ("packages", "apps", "services") and len(parts) >= 2:
            has_monorepo = True
        if f["ext"] == ".sql":
            sql_files.append((rel, text))

        if lower_name == "package.json":
            pkg = safe_json_parse(text)
            manifests.append({"rel": rel, "kind": "package.json", "name": (pkg or {}).get("name") or os.path.dirname(rel)})
            if isinstance(pkg, dict) and pkg.get("workspaces"):
                has_monorepo = True
            if isinstance(pkg, dict) and pkg.get("name") and rel != "package.json":
                pdir = os.path.dirname(rel)
                for cand in (
                    to_posix(os.path.join(pdir, str(pkg.get("main", "")))) if pkg.get("main") else "",
                    f"{pdir}/src/index.ts", f"{pdir}/src/index.js", f"{pdir}/index.ts",
                ):
                    if cand and cand in file_set:
                        workspace_pkgs[pkg["name"]] = cand
                        break
        elif lower_name in ("tsconfig.json", "jsconfig.json"):
            manifests.append({"rel": rel, "kind": lower_name})
            cfg = safe_json_parse(text)
            if isinstance(cfg, dict):
                co = cfg.get("compilerOptions") or {}
                base_url = co.get("baseUrl") or "."
                cfg_dir = "" if os.path.dirname(rel) in ("", ".") else os.path.dirname(rel)
                for alias, targets in (co.get("paths") or {}).items():
                    if isinstance(targets, list) and targets:
                        prefix = alias.rstrip("*")
                        target = to_posix(os.path.normpath(os.path.join(cfg_dir, base_url, str(targets[0]).rstrip("*"))))
                        ts_paths.append((prefix, target))
        elif f["ext"] == ".csproj":
            cs_dir = os.path.dirname(rel)
            if cs_dir:
                csproj_dirs.append(cs_dir)
            manifests.append({"rel": rel, "kind": "csproj", "name": Path(rel).stem})
        elif f["ext"] == ".sln":
            manifests.append({"rel": rel, "kind": "sln", "name": f["name"]})
        elif lower_name == "go.mod":
            m = re.search(r"^\s*module\s+(\S+)", text, re.MULTILINE)
            if m:
                go_modules.append((os.path.dirname(rel), m.group(1)))
            manifests.append({"rel": rel, "kind": "go.mod", "name": m.group(1) if m else rel})
        elif lower_name == "pubspec.yaml":
            pm = re.search(r"^\s*name\s*:\s*([A-Za-z0-9_]+)", text, re.MULTILINE)
            if pm:
                dart_packages.append((os.path.dirname(rel), pm.group(1)))
            manifests.append({"rel": rel, "kind": "pubspec.yaml", "name": pm.group(1) if pm else rel})
        elif lower_name == "composer.json":
            cj = safe_json_parse(text)
            manifests.append({"rel": rel, "kind": "composer.json", "name": (cj or {}).get("name") or rel})
            if isinstance(cj, dict):
                base_dir = os.path.dirname(rel)
                for ns_prefix, target_path in ((cj.get("autoload") or {}).get("psr-4") or {}).items():
                    if isinstance(target_path, str):
                        full_t = to_posix(os.path.normpath(os.path.join(base_dir, target_path))) if base_dir else target_path.rstrip("/")
                        php_psr4.append((ns_prefix.strip("\\"), full_t.rstrip("/")))
        elif lower_name in (
            "pyproject.toml", "requirements.txt", "cargo.toml", "pom.xml",
            "build.gradle", "build.gradle.kts", "vercel.json", "wrangler.toml",
            "wrangler.jsonc", "docker-compose.yml", "docker-compose.yaml",
            "gemfile", "package.swift", "cmakelists.txt", "makefile", "mix.exs",
        ) or rel.endswith("supabase/config.toml"):
            manifests.append({"rel": rel, "kind": lower_name})
            if rel.endswith("supabase/config.toml"):
                cur_fn = None
                for ln in text.splitlines():
                    fm = re.match(r"^\s*\[functions\.([^\]]+)\]", ln)
                    if fm:
                        cur_fn = fm.group(1).strip().strip('"\'')
                    elif cur_fn:
                        vm = re.match(r"^\s*verify_jwt\s*=\s*(true|false)", ln)
                        if vm:
                            supabase_verify_jwt[cur_fn] = vm.group(1) == "true"

        if lower_name in ("agents.md", "claude.md", "readme.md") and len(parts) <= 2:
            orientation_docs.append(rel)

    csproj_dirs.sort(key=len, reverse=True)

    hotspots: list[dict[str, Any]] = []
    seen_hotspots: set[str] = set()

    def add_hotspot(category: str, rel: str, line: int, reason: str, priority: str = "high") -> None:
        key = f"{category}|{rel}|{line}"
        if key in seen_hotspots:
            return
        seen_hotspots.add(key)
        hotspots.append({"category": category, "rel": rel, "line": line, "reason": reason, "priority": priority})

    # Pass 2: Tree-sitter AST parsing across all supported code files
    ast_results: dict[str, dict[str, Any]] = {}
    all_symbols: dict[str, FunctionSymbol] = {}
    symbols_by_file: dict[str, list[FunctionSymbol]] = defaultdict(list)
    symbols_by_name: dict[str, list[FunctionSymbol]] = defaultdict(list)
    csharp_ns_files: dict[str, list[str]] = defaultdict(list)
    subsystems: dict[str, dict[str, Any]] = {}
    all_entrypoints: list[dict[str, Any]] = []
    ast_files_parsed = 0

    for rel, (text, bdata, finfo) in raw_files.items():
        sub_name = classify_subsystem(rel, csproj_dirs, has_monorepo)
        sub = subsystems.setdefault(sub_name, {
            "name": sub_name, "files": 0, "lines": 0, "symbols": 0,
            "entrypoints": 0, "mutationsOrRpcs": 0, "hotspots": 0, "anchors": [],
        })
        sub["files"] += 1
        sub["lines"] += text.count("\n") + (1 if text else 0)

        ext = finfo["ext"]
        test_file = is_test_file(rel)

        # YAML quorum check
        if ext in (".yml", ".yaml") and not test_file:
            if re.search(r"\b(?:RabbitmqCluster|quorum|rabbitmq|etcd|zookeeper|kafka|postgres|patroni)\b", text, re.IGNORECASE):
                m = re.search(r"\breplicas\s*:\s*2\b", text)
                if m:
                    add_hotspot("QUORUM-REPLICA-RISK", rel, text[:m.start()].count("\n") + 1, "Cluster specifies `replicas: 2` (loses majority on single-node restart)", "high")

        if finfo["name"].lower() == "vercel.json":
            vcfg = safe_json_parse(text)
            if isinstance(vcfg, dict) and isinstance(vcfg.get("crons"), list) and vcfg["crons"]:
                all_entrypoints.append({"rel": rel, "kind": f"Vercel Crons ({len(vcfg['crons'])})", "line": 1, "isMutation": True, "subsystem": sub_name})
                sub["entrypoints"] += len(vcfg["crons"])

        parse_text = text
        parse_bytes = bdata
        if ext in (".vue", ".svelte"):
            sfc_script, sfc_lang = extract_sfc_script(text)
            if not sfc_script.strip():
                if not test_file and not re.search(r"\b(?:DOMPurify|sanitize\w*)\b", text):
                    xm = re.search(r"\bv-html\s*=|\{@html\b", text)
                    if xm:
                        add_hotspot("XSS-UNSAFE-SINK", rel, text[:xm.start()].count("\n") + 1, f"Template `{xm.group(0).strip()}` renders raw HTML without visible sanitizer", "high")
                continue
            ts_lang = sfc_lang
            parse_text = sfc_script
            parse_bytes = sfc_script.encode("utf-8", errors="replace")
        else:
            ts_lang = TS_LANG_BY_EXT.get(ext)
            if not ts_lang:
                continue
        parser = get_ts_parser(ts_lang)
        if not parser:
            continue

        res = analyze_ast_file(rel, ext, text if ext in (".vue", ".svelte") else parse_text, parse_bytes, parser, test_file, hotspots, add_hotspot)
        ast_files_parsed += 1
        ast_results[rel] = res
        if res["csharp_namespace"]:
            csharp_ns_files[res["csharp_namespace"]].append(rel)

        for ep in res["entrypoints"]:
            all_entrypoints.append({"rel": rel, "subsystem": sub_name, **ep})
            sub["entrypoints"] += 1
            if ep.get("isMutation"):
                sub["mutationsOrRpcs"] += 1
            anchor = f"{rel}:{ep['line']}"
            if len(sub["anchors"]) < 3 and not any(a.startswith(rel + ":") for a in sub["anchors"]):
                sub["anchors"].append(anchor)

        for sym in res["symbols"]:
            all_symbols[sym.symbol_id] = sym
            symbols_by_file[rel].append(sym)
            symbols_by_name[sym.name].append(sym)
            sub["symbols"] += 1
            if sym.db_mutations:
                sub["mutationsOrRpcs"] += 1

    # Pass 3: Build File Import Graph + Function-Level Call Graph (networkx.DiGraph)
    file_graph = nx.DiGraph()
    call_graph = nx.DiGraph()

    for rel, res in ast_results.items():
        file_graph.add_node(rel)
        ext = raw_files[rel][2]["ext"]
        resolved_targets: set[str] = set()
        for spec in res["imports"]:
            if ext in JS_TS_EXTS:
                tgt = resolve_js_import(spec, rel, file_set, ts_paths, workspace_pkgs)
                if tgt and tgt != rel:
                    resolved_targets.add(tgt)
            elif ext == ".py":
                rp = to_posix(os.path.normpath(os.path.join(os.path.dirname(rel), spec.lstrip(".").replace(".", "/")))) if spec.startswith(".") else spec.replace(".", "/")
                for cand in (f"{rp}.py", f"{rp}/__init__.py"):
                    if cand in file_set and cand != rel:
                        resolved_targets.add(cand)
            elif ext == ".go":
                for gdir, gmod in go_modules:
                    if spec.startswith(gmod + "/"):
                        sub_dir = to_posix(os.path.normpath(os.path.join("" if gdir in ("", ".") else gdir, spec[len(gmod) + 1:])))
                        for f in file_set:
                            if f.endswith(".go") and os.path.dirname(f) == sub_dir and f != rel:
                                resolved_targets.add(f)
            elif ext == ".cs":
                for nf in csharp_ns_files.get(spec, []):
                    if nf != rel:
                        resolved_targets.add(nf)
            elif ext == ".rs":
                for cand in (to_posix(os.path.join(os.path.dirname(rel), f"{spec}.rs")), to_posix(os.path.join(os.path.dirname(rel), spec, "mod.rs"))):
                    if cand in file_set and cand != rel:
                        resolved_targets.add(cand)
            elif ext == ".dart":
                if spec.startswith("package:"):
                    pkg_rest = spec[len("package:"):]
                    pkg_name, _, sub_path = pkg_rest.partition("/")
                    for ddir, dname in dart_packages:
                        if dname == pkg_name and sub_path:
                            cand = to_posix(os.path.normpath(os.path.join(ddir, "lib", sub_path))) if ddir else f"lib/{sub_path}"
                            hit = match_file(cand)
                            if hit and hit != rel:
                                resolved_targets.add(hit)
                elif not spec.startswith("dart:"):
                    cand = to_posix(os.path.normpath(os.path.join(os.path.dirname(rel), spec)))
                    hit = match_file(cand)
                    if hit and hit != rel:
                        resolved_targets.add(hit)
            elif ext == ".php":
                matched_psr = False
                for ns_pref, tdir in php_psr4:
                    if spec.startswith(ns_pref + "\\"):
                        rest_p = spec[len(ns_pref) + 1:].replace("\\", "/")
                        hit = match_file(f"{tdir}/{rest_p}.php")
                        if hit and hit != rel:
                            resolved_targets.add(hit)
                            matched_psr = True
                if not matched_psr and spec.startswith("App\\"):
                    hit = match_file(f"app/{spec[4:].replace(chr(92), '/')}.php")
                    if hit and hit != rel:
                        resolved_targets.add(hit)
            elif ext == ".rb":
                base_rb = to_posix(os.path.normpath(os.path.join(os.path.dirname(rel), spec)))
                for cand in (base_rb, f"{base_rb}.rb"):
                    hit = match_file(cand)
                    if hit and hit != rel:
                        resolved_targets.add(hit)
            elif ext in C_CPP_EXTS:
                inc_base = to_posix(os.path.normpath(os.path.join(os.path.dirname(rel), spec)))
                stem = os.path.splitext(inc_base)[0]
                for cand in (inc_base, f"{stem}.cpp", f"{stem}.cc", f"{stem}.c", spec):
                    hit = match_file(cand)
                    if hit and hit != rel:
                        resolved_targets.add(hit)

        if ext == ".swift":
            # Swift files in the same target share module-level visibility without per-file imports
            sw_dir = os.path.dirname(rel)
            for other_rel in ast_results:
                if other_rel != rel and other_rel.endswith(".swift") and os.path.dirname(other_rel) == sw_dir:
                    resolved_targets.add(other_rel)

        for tgt in resolved_targets:
            if not is_test_file(rel):
                file_graph.add_edge(rel, tgt)

        # Resolve function-level calls: same-file helpers first, then imported file symbols
        local_syms = {s.name: s.symbol_id for s in symbols_by_file[rel]}
        imported_syms: dict[str, list[str]] = defaultdict(list)
        for tgt in resolved_targets:
            for s in symbols_by_file.get(tgt, []):
                imported_syms[s.name].append(s.symbol_id)

        for sym in symbols_by_file[rel]:
            call_graph.add_node(sym.symbol_id)
            for callee_raw, _cline in sym.calls:
                short_name = callee_raw.split(".")[-1]
                if short_name in local_syms and local_syms[short_name] != sym.symbol_id:
                    call_graph.add_edge(sym.symbol_id, local_syms[short_name])
                elif short_name in imported_syms:
                    for tgt_sym_id in imported_syms[short_name]:
                        if tgt_sym_id != sym.symbol_id:
                            call_graph.add_edge(sym.symbol_id, tgt_sym_id)

    # Pass 4: Multi-hop Execution Chain Tracing & Unprotected Mutation Path Detection
    traced_chains: list[dict[str, Any]] = []
    has_global_middleware = any(
        re.match(r"^(?:src/)?(?:middleware|proxy)\.[mc]?[jt]sx?$", r.lower()) for r in ast_results
    )

    # Sibling route auth guard outlier groups
    route_dir_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for sym in all_symbols.values():
        if not sym.is_entrypoint or is_test_file(sym.rel) or is_legacy_path(sym.rel):
            continue
        lower_rel = sym.rel.lower()
        is_auth_or_health = bool(
            re.search(r"(?:^|/)(?:health|ready|live|ping|login|logout|signin|signout|signup|register|callback|auth/|public/|webhook)", lower_rel)
        )

        # Group routes for sibling outlier detection
        group_dir = os.path.dirname(sym.rel)
        if re.search(r"(?:^|/)app/api/.+/route\.[mc]?[jt]sx?$", lower_rel):
            group_dir = "src/app/api" if "src/app/api/" in lower_rel else "app/api"
        route_dir_groups[group_dir].append({
            "rel": sym.rel,
            "line": sym.start_line,
            "symbol": sym.qualname,
            "tenantGuards": sym.tenant_guards,
            "loginGuards": sym.auth_guards,
            "hasAllowAnonymous": sym.has_allow_anonymous,
            "isAuthOrHealth": is_auth_or_health,
        })

        # BFS up to depth 6 along function call_graph to find reachable mutating sinks
        visited = {sym.symbol_id: [sym.symbol_id]}
        queue = [sym.symbol_id]
        sink_chains: list[list[str]] = []
        while queue:
            cur_id = queue.pop(0)
            path = visited[cur_id]
            cur_sym = all_symbols.get(cur_id)
            if cur_sym and (cur_sym.db_mutations or cur_sym.privileged_writes):
                sink_chains.append(path)
            if len(path) >= 6:
                continue
            for nxt_id in call_graph.successors(cur_id):
                if nxt_id not in visited:
                    visited[nxt_id] = path + [nxt_id]
                    queue.append(nxt_id)

        if sink_chains:
            # Check if ANY node along the shortest chain to a sink has an auth/tenant guard or verify_jwt
            best_chain = min(sink_chains, key=len)
            guards_on_chain: list[str] = []
            for sid in best_chain:
                s_obj = all_symbols[sid]
                guards_on_chain.extend(s_obj.tenant_guards)
                guards_on_chain.extend(s_obj.auth_guards)

            # Check supabase/config.toml verify_jwt = true for Edge Functions
            fn_m = re.match(r"^supabase/functions/([^/]+)/", sym.rel)
            if fn_m and supabase_verify_jwt.get(fn_m.group(1)):
                guards_on_chain.append("config.toml:verify_jwt=true")

            chain_str = " -> ".join(
                f"{all_symbols[sid].qualname} ({all_symbols[sid].rel}:{all_symbols[sid].start_line})"
                for sid in best_chain
            )
            traced_chains.append({
                "entrypoint": f"{sym.entrypoint_kind} ({sym.rel}:{sym.start_line})",
                "hops": len(best_chain),
                "chain": chain_str,
                "guards": sorted(set(guards_on_chain)),
                "hasPrivilegedWrite": any(all_symbols[sid].privileged_writes for sid in best_chain),
            })

            if sym.is_mutation_entrypoint and not is_auth_or_health and not guards_on_chain and not has_global_middleware:
                if sym.entrypoint_kind.startswith(("HTTP ", "Server Action", "Python ", "ASP.NET ", "JVM ", "Rust ", "PHP ", "Rails ", "Dart ", "Swift ")):
                    add_hotspot(
                        "UNPROTECTED-MUTATION-PATH",
                        sym.rel,
                        sym.start_line,
                        f"Mutating entrypoint `{sym.entrypoint_kind}` reaches DB/state write with no visible auth guard along call chain: `{chain_str}`",
                        "high",
                    )

    # Pass 4b: Call-graph & boundary-aware PRIVILEGED-CLIENT-WRITE check (deduplicated per file)
    file_has_auth_guard: dict[str, bool] = {}
    for rel_f, syms_f in symbols_by_file.items():
        file_has_auth_guard[rel_f] = any(s.auth_guards or s.tenant_guards for s in syms_f)

    unguarded_priv_by_file: dict[str, list[FunctionSymbol]] = defaultdict(list)
    for sym in all_symbols.values():
        if not sym.privileged_writes or is_test_file(sym.rel) or is_legacy_path(sym.rel):
            continue
        if sym.auth_guards or sym.tenant_guards:
            continue
        fn_m = re.match(r"^supabase/functions/([^/]+)/", sym.rel)
        if fn_m and supabase_verify_jwt.get(fn_m.group(1)):
            continue
        # Check call_graph predecessors: suppress ONLY when ALL reaching caller paths hit an auth/tenant guard
        if sym.symbol_id in call_graph and call_graph.in_degree(sym.symbol_id) > 0:
            visited_up: set[str] = {sym.symbol_id}
            bqueue: list[tuple[str, int]] = [(sym.symbol_id, 0)]
            saw_guard_branch = False
            has_unguarded_branch = False
            while bqueue and not has_unguarded_branch:
                cur_up, depth = bqueue.pop(0)
                if depth >= 6:
                    has_unguarded_branch = True
                    break
                for pred_id in call_graph.predecessors(cur_up):
                    if pred_id in visited_up:
                        continue
                    visited_up.add(pred_id)
                    pred_sym = all_symbols.get(pred_id)
                    if not pred_sym:
                        continue
                    pred_fn_m = re.match(r"^supabase/functions/([^/]+)/", pred_sym.rel)
                    pred_guarded = bool(
                        pred_sym.auth_guards
                        or pred_sym.tenant_guards
                        or (pred_fn_m and supabase_verify_jwt.get(pred_fn_m.group(1)))
                    )
                    if pred_guarded:
                        saw_guard_branch = True
                        continue
                    if pred_sym.is_entrypoint or call_graph.in_degree(pred_id) == 0:
                        has_unguarded_branch = True
                        break
                    bqueue.append((pred_id, depth + 1))
            if saw_guard_branch and not has_unguarded_branch:
                continue
        # Single-entrypoint Edge Function DI callbacks (e.g. createAdminHandler({ authenticate, rpc }))
        elif fn_m:
            if file_has_auth_guard.get(sym.rel):
                continue
        unguarded_priv_by_file[sym.rel].append(sym)

    for rel_f, syms_u in unguarded_priv_by_file.items():
        syms_u.sort(key=lambda s: s.privileged_writes[0])
        first_sym = syms_u[0]
        names = ", ".join(f"`{s.qualname}`" for s in syms_u[:4])
        extra = f" (+{len(syms_u) - 4} more)" if len(syms_u) > 4 else ""
        add_hotspot(
            "PRIVILEGED-CLIENT-WRITE",
            rel_f,
            first_sym.privileged_writes[0],
            f"Privileged/service-role write in {names}{extra} without visible caller/JWT auth guard (verify entrypoint boundary)",
            "high",
        )

    # Sibling guard outlier check
    for gdir, items in route_dir_groups.items():
        checkable = [it for it in items if not it["isAuthOrHealth"]]
        if len(checkable) < 3:
            continue
        with_tenant = [it for it in checkable if it["tenantGuards"]]
        with_any = [it for it in checkable if it["tenantGuards"] or it["loginGuards"]]
        if len(with_tenant) >= 2 and len(with_tenant) / len(checkable) >= 0.6:
            for it in checkable:
                if not it["tenantGuards"]:
                    add_hotspot(
                        "GUARD-OUTLIER",
                        it["rel"],
                        it["line"],
                        f"`{it['symbol']}` omits tenant/role guard enforced by {len(with_tenant)}/{len(checkable)} siblings in `{gdir}`",
                        "high",
                    )
        elif len(with_any) >= 2 and len(with_any) / len(checkable) >= 0.6:
            for it in checkable:
                if not it["tenantGuards"] and not it["loginGuards"]:
                    add_hotspot(
                        "GUARD-OUTLIER",
                        it["rel"],
                        it["line"],
                        f"`{it['symbol']}` has no visible auth guard while {len(with_any)}/{len(checkable)} siblings in `{gdir}` enforce auth",
                        "high",
                    )

    # Pass 5: Chronological SQL Replay
    sql_summary = replay_sql_migrations(sql_files, add_hotspot)

    # Pass 6: Dead / Unreachable file reachability via networkx
    live_roots: set[str] = set()
    for rel, (_, _, finfo) in raw_files.items():
        if is_test_file(rel) or is_legacy_path(rel):
            continue
        lr = rel.lower()
        bn = finfo["name"].lower()
        if (
            re.search(r"(?:^|/)app/.*/(?:route|page|layout|loading|error|not-found|default)\.[mc]?[jt]sx?$", lr)
            or re.search(r"(?:^|/)pages/", lr)
            or re.match(r"^(?:src/)?(?:middleware|proxy)\.[mc]?[jt]sx?$", lr)
            or re.match(r"^(?:.*/)?(?:server|main|index|app|bootstrap|program|startup)\.(?:ts|js|mjs|cjs|cs|go|py|rs)$", lr)
            or re.search(r"(?:^|/)cmd/[^/]+/main\.go$", lr)
            or bn in ("manage.py", "wsgi.py", "asgi.py")
            or finfo["ext"] in (".sql", ".yml", ".yaml")
        ):
            live_roots.add(rel)
    for ep in all_entrypoints:
        if not is_legacy_path(ep["rel"]):
            live_roots.add(ep["rel"])

    reachable_files: set[str] = set(live_roots)
    for r in list(live_roots):
        if r in file_graph:
            reachable_files.update(nx.descendants(file_graph, r))

    unreferenced_by_dir: dict[str, dict[str, Any]] = {}
    for rel in ast_results:
        if is_test_file(rel) or rel in reachable_files:
            continue
        if file_graph.in_degree(rel) > 0:
            continue
        d = os.path.dirname(rel)
        gkey = "/".join(rel.split("/")[:2]) if is_legacy_path(rel) and rel.startswith("packages/") else d
        grp = unreferenced_by_dir.setdefault(gkey, {"dir": gkey, "files": [], "isLegacy": is_legacy_path(rel), "isUi": is_ui_component_path(rel)})
        grp["files"].append(rel)

    dead_candidates = sorted(
        [g for g in unreferenced_by_dir.values() if g["isLegacy"] or not g["isUi"] or len(g["files"]) >= 5],
        key=lambda g: (not g["isLegacy"], -len(g["files"])),
    )[:25]

    for h in hotspots:
        s_name = classify_subsystem(h["rel"], csproj_dirs, has_monorepo)
        if s_name in subsystems:
            subsystems[s_name]["hotspots"] += 1

    category_rank = {
        "UNPROTECTED-MUTATION-PATH": 1,
        "SQL-INJECTION-TAINT": 1,
        "CMD-OR-CODE-INJECTION-TAINT": 1,
        "SSRF-TAINT": 2,
        "PATH-TRAVERSAL-TAINT": 2,
        "SQL-PERMISSIVE-BOLA-POLICY": 2,
        "SQL-MISSING-RLS": 2,
        "SQL-DEFINER-EXPOSURE": 2,
        "PUBLIC-SECRET-EXPOSURE": 2,
        "PUBLIC-ASSET-IMPORT": 3,
        "CORS-CREDENTIAL-RISK": 3,
        "GUARD-OUTLIER": 3,
        "DUAL-WRITE-NON-ATOMIC": 4,
        "PRIVILEGED-CLIENT-WRITE": 4,
        "XSS-UNSAFE-SINK": 4,
        "QUEUE-POISON-REQUEUE": 5,
        "KAFKA-STREAM-RISK": 5,
        "QUORUM-REPLICA-RISK": 5,
        "WEBHOOK-OR-HMAC-RISK": 6,
        "REDIS-CACHE-RISK": 6,
        "SENSITIVE-LOG-RISK": 7,
        "OUTBOUND-NO-TIMEOUT": 8,
        "N-PLUS-ONE-AWAIT-LOOP": 9,
        "SWALLOWED-EXCEPTION": 10,
    }
    hotspots.sort(key=lambda h: (category_rank.get(h["category"], 99), h["rel"], h["line"]))

    sorted_subsystems = sorted(
        subsystems.values(),
        key=lambda s: -(s["hotspots"] * 10 + s["entrypoints"] * 3 + s["mutationsOrRpcs"] * 2 + s["files"] * 0.1),
    )

    duration_ms = int((time.perf_counter() - started) * 1000)
    return {
        "engine": "python-tree-sitter-ast-v1",
        "rootDir": to_posix(root),
        "durationMs": duration_ms,
        "totals": {
            "activeFiles": len(files),
            "astFilesParsed": ast_files_parsed,
            "symbolsExtracted": len(all_symbols),
            "callGraphEdges": call_graph.number_of_edges(),
            "importGraphEdges": file_graph.number_of_edges(),
            "totalLines": total_lines,
            "entrypoints": len(all_entrypoints),
            "subsystems": len(sorted_subsystems),
            "hotspots": len(hotspots),
            "secretFilesSkipped": secret_files_skipped,
        },
        "languages": sorted(
            [{"name": k, **v} for k, v in language_stats.items()],
            key=lambda x: -x["files"],
        ),
        "manifests": manifests,
        "orientationDocs": orientation_docs,
        "skippedBuildDirs": skipped_build_dirs,
        "archivedDirs": archived_dirs,
        "subsystems": sorted_subsystems,
        "callChains": traced_chains[:40],
        "sql": sql_summary,
        "deadPathCandidates": dead_candidates,
        "hotspots": hotspots[:max_hotspots],
        "truncatedHotspots": max(0, len(hotspots) - max_hotspots),
    }


def format_markdown(report: dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        "# Deep AST & Call-Graph Architectural Pre-Scan Map (`ast_analyzer.py`)",
        f"- **Scale & AST Coverage:** {t['activeFiles']} active files ({t['astFilesParsed']} parsed via real `tree-sitter` AST, {t['symbolsExtracted']} function/method symbols, {t['callGraphEdges']} function call-graph edges, {t['importGraphEdges']} module import edges), {t['totalLines']:,} lines, {t['subsystems']} subsystems, {t['entrypoints']} entrypoints, {t['hotspots']} hotspot candidates ({report['durationMs']} ms; {t['secretFilesSkipped']} secret/key files skipped).",
        f"- **Languages:** {', '.join(f'{l['name']} ({l['files']} files, {l['lines']} LOC)' for l in report['languages'][:8]) or 'none'}",
    ]
    if report["manifests"]:
        m_str = ", ".join(f"`{m['rel']}`" for m in report["manifests"][:18])
        extra = f" (+{len(report['manifests']) - 18} more)" if len(report["manifests"]) > 18 else ""
        lines.append(f"- **Manifests & Runtime Config:** {m_str}{extra}")
    if report["orientationDocs"]:
        lines.append(f"- **Orientation Docs (verify claims in code):** {', '.join(f'`{d}`' for d in report['orientationDocs'][:10])}")

    lines.append("")
    lines.append(f"## Complete Subsystem Inventory ({len(report['subsystems'])})")
    lines.append("| Subsystem | Files | LOC | AST Symbols | Entrypoints | Mutations/RPCs | Hotspots | Anchors |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
    for s in report["subsystems"]:
        anchors = ", ".join(f"`{a}`" for a in s["anchors"]) if s["anchors"] else "-"
        lines.append(
            f"| `{s['name']}` | {s['files']} | {s['lines']} | {s['symbols']} | {s['entrypoints']} | {s['mutationsOrRpcs']} | {s['hotspots']} | {anchors} |"
        )

    if report["callChains"]:
        lines.append("")
        lines.append(f"## Verified Function Call-Graph Chains to Mutating Sinks ({len(report['callChains'])})")
        for ch in report["callChains"][:25]:
            guards = ", ".join(ch["guards"]) if ch["guards"] else "NONE VISIBLE ON CHAIN"
            priv = " [PRIVILEGED WRITE]" if ch["hasPrivilegedWrite"] else ""
            lines.append(f"- `{ch['chain']}`{priv} — Guards: `{guards}`")

    sql = report["sql"]
    if sql["totalTables"] > 0 or sql["totalFunctions"] > 0 or sql["migrationDirs"]:
        lines.append("")
        lines.append("## Chronological SQL Replay Ledger (Final Live Schema State)")
        lines.append(f"- **SQL / Migration Directories:** {', '.join(f'`{d}`' for d in sql['migrationDirs']) or 'none'}")
        lines.append(
            f"- **Final Live Tables:** {sql['totalTables']} | **RLS Enabled:** {sql['rlsEnabledTables']} | "
            f"**Without RLS:** {len(sql['tablesWithoutRls'])} | **Concurrency/Lock Primitives:** {sql['concurrencyPrimitives']}"
        )
        if sql["tablesWithoutRls"] and sql["rlsEnabledTables"] > 0:
            lines.append(f"- **Tables missing RLS:** {', '.join(f'`{x['name']}` ({x['loc']})' for x in sql['tablesWithoutRls'][:20])}")
        if sql["rlsWithoutPolicy"]:
            default_deny = [x for x in sql["rlsWithoutPolicy"] if x.get("revokedPublic")]
            unrevoked = [x for x in sql["rlsWithoutPolicy"] if not x.get("revokedPublic")]
            if default_deny:
                lines.append(f"- **Default-deny RLS tables (`REVOKE` + 0 policies, service_role only):** {len(default_deny)} tables")
            if unrevoked:
                lines.append(f"- **RLS enabled with 0 policies (verify `REVOKE`):** {', '.join(f'`{x['name']}` ({x['loc']})' for x in unrevoked[:15])}")
        if sql["keyRpcs"]:
            lines.append(f"- **Final Live Mutating / `SECURITY DEFINER` SQL Functions ({sql['totalFunctions']} total, {sql['securityDefinerCount']} SECURITY DEFINER):**")
            for fn in sql["keyRpcs"]:
                flags = [
                    "SECURITY DEFINER" if fn["security_definer"] else "",
                    "NO search_path" if (fn["security_definer"] and not fn["has_search_path"]) else "",
                    "PUBLIC-REVOKED" if fn["revoked_public"] else "",
                    "MUTATING" if fn["is_mutating"] else "",
                ]
                flag_str = ", ".join(f for f in flags if f)
                lines.append(f"  - `{fn['loc']}` — `{fn['schema']}.{fn['name']}` ({flag_str})")

    if report["deadPathCandidates"]:
        lines.append("")
        lines.append("## Unreferenced / Dead-Path Candidates (0 live incoming module edges)")
        for d in report["deadPathCandidates"]:
            suffix = " (legacy path)" if d["isLegacy"] else ""
            if len(d["files"]) <= 3:
                lines.append(f"- {', '.join(f'`{f}`' for f in d['files'])}{suffix}")
            else:
                lines.append(f"- `{d['dir']}/` ({len(d['files'])} files, e.g. `{d['files'][0]}`){suffix}")

    lines.append("")
    trunc = f" shown, +{report['truncatedHotspots']} more" if report["truncatedHotspots"] > 0 else ""
    lines.append(f"## Prioritized AST, Taint & SQL Hotspot Candidates ({len(report['hotspots'])}{trunc})")
    if not report["hotspots"]:
        lines.append("- No automated AST/taint/SQL anomalies flagged; still inspect shared backbone, auth guards, and business-logic invariants directly.")
    else:
        for h in report["hotspots"]:
            lines.append(f"- **[{h['category']}]** `{h['rel']}:{h['line']}` — {h['reason']}")

    lines.append("")
    lines.append("## Mandatory Deep-Reading Guidance")
    lines.append("- AST + call-graph + chronological SQL replay eliminates syntax/comment/migration-drift blind spots, but **AI review must still verify domain business logic**.")
    lines.append("- Open every live hotspot above to verify or refute in context, trace the shared backbone and call chains, and inspect every active subsystem proportionally.")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="DevCore Deep Multi-Language AST, Call-Graph, Taint & SQL Analyzer")
    ap.add_argument("target_dir", nargs="?", default=".", help="Repository root directory to analyze (read-only)")
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of Markdown")
    ap.add_argument("--max-hotspots", type=int, default=80, help="Maximum hotspots to print")
    args = ap.parse_args()

    report = analyze_repository(args.target_dir, max_hotspots=max(1, args.max_hotspots))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
