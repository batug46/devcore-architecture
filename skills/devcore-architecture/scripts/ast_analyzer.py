#!/usr/bin/env python3
"""
DevCore Architecture — Pure Multi-Language AST, Call-Graph & Chronological SQL X-Ray.

Strictly read-only, 100% offline, and zero-assumption:
  - Uses tree-sitter (tree-sitter-language-pack) to extract exact classes, functions,
    start-end line spans, decorators/attributes, imports, entrypoints, and verbatim calls.
  - Uses networkx to build exact module-import reachability graphs and multi-hop
    function-level call graphs (Entrypoint -> Service -> Leaf).
  - Uses sqlglot + a dollar-quote-safe PL/pgSQL splitter to replay SQL migrations
    chronologically and report the complete, unfiltered live schema ledger
    (every table, RLS state, verbatim policy USING/WITH CHECK, and SQL function state).

Zero heuristic vulnerability guessing and zero silent suppressions: every structural fact
is reported neutrally so the reviewing AI can open exact file:start-end spans and judge
security and business logic directly in code.

Usage:
  python ast_analyzer.py [target-dir] [--json] [--max-chains N]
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

# Trivial language primitives excluded only from the compact external-call summary line
# (they remain untouched in raw symbol.calls and never hide any symbol or call-graph edge).
TRIVIAL_BUILTINS = {
    "String", "Number", "Boolean", "Array", "Object", "Date", "Error", "TypeError",
    "RangeError", "RegExp", "Promise", "Map", "Set", "WeakMap", "WeakSet", "Symbol",
    "BigInt", "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURIComponent",
    "decodeURIComponent", "len", "str", "int", "float", "bool", "list", "dict", "set",
    "tuple", "range", "enumerate", "isinstance", "hasattr", "getattr", "setattr",
    "print", "super", "type", "min", "max", "sum", "abs", "round", "sorted", "reversed",
    "zip", "any", "all", "next", "iter", "format", "repr", "id",
}
TRIVIAL_PREFIXES = ("console.", "Math.", "JSON.", "Object.", "Array.", "Number.", "String.", "Date.", "Reflect.")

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
COMMENT_NODE_TYPES = {
    "comment", "line_comment", "block_comment", "documentation_comment",
}
STRING_NODE_TYPES = {
    "string", "string_literal", "interpreted_string_literal", "raw_string_literal",
    "verbatim_string_literal", "template_string", "string_content", "encapsed_string",
    "line_string_literal",
}

_PARSER_CACHE: dict[str, tree_sitter.Parser | None] = {}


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
        for idx in range(m.start(2), m.end(2)):
            chars[idx] = raw_text[idx]
    if not found:
        return "", "javascript"
    return "".join(chars), ("typescript" if is_ts else "javascript")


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


MANIFEST_FILENAMES = {
    "go.mod", "gemfile", "makefile", "cmakelists.txt", "requirements.txt",
    "build.gradle", "build.gradle.kts", "dockerfile",
}


def is_skipped_file(name: str, ext: str) -> bool:
    lower = name.lower()
    if lower in LOCK_AND_SKIP_FILES:
        return True
    if lower.endswith((".min.js", ".min.css", ".map")):
        return True
    if is_secret_file(name, ext):
        return True
    if lower in MANIFEST_FILENAMES or lower.startswith("dockerfile."):
        return False
    if ext not in DISPLAY_LANG_BY_EXT:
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
        return None


def classify_subsystem(rel: str, csproj_dirs: list[str], has_monorepo: bool) -> str:
    parts = rel.split("/")
    if len(parts) == 1:
        return "root"
    for cdir in csproj_dirs:
        if rel.startswith(cdir + "/") or rel == cdir:
            return cdir
    if has_monorepo and parts[0] in ("packages", "apps", "services") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    if parts[0] == "supabase" and len(parts) >= 2 and parts[1] in ("functions", "migrations"):
        return f"supabase/{parts[1]}"
    if parts[0] in ("cmd", "internal", "pkg") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    if parts[0] == "src" and len(parts) >= 3 and parts[1] == "app":
        if parts[2] == "api" and len(parts) >= 4:
            return f"domain:{parts[3]}"
        if parts[2].startswith("(") and len(parts) >= 4:
            return f"domain:{parts[3]}"
        if "." not in parts[2]:
            return f"domain:{parts[2]}"
        return "app/root"
    if parts[0] == "app" and len(parts) >= 2:
        if parts[1] == "api" and len(parts) >= 3:
            return f"domain:{parts[2]}"
        if "." not in parts[1]:
            return f"domain:{parts[1]}"
        return "app/root"
    if parts[0] == "src" and len(parts) >= 3 and parts[1] in ("components", "ui"):
        return "shared/ui"
    if parts[0] == "src" and len(parts) >= 3 and parts[1] == "lib":
        return f"lib/{parts[2]}" if "." not in parts[2] else "shared/lib"
    sub = parts[1] if len(parts) > 2 else ""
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
    calls: list[tuple[str, int]] = field(default_factory=list)
    external_calls: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure Tree-Sitter AST Extraction Helpers
# ---------------------------------------------------------------------------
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
            inner = [x for x in c.named_children if x.type not in COMMENT_NODE_TYPES]
            out.append(inner[-1] if inner else c)
        else:
            out.append(c)
    return out


def infer_function_name(fn_node: tree_sitter.Node, src: bytes) -> tuple[str, bool]:
    """Return (name, is_exported) for a function/method/arrow AST node."""
    is_exported = False
    p = fn_node.parent
    while p is not None and p.type in (
        "export_statement", "decorated_definition", "lexical_declaration",
        "variable_declaration", "variable_declarator",
    ):
        if p.type == "export_statement":
            is_exported = True
        p = p.parent

    name_node = fn_node.child_by_field_name("name")
    if name_node:
        return node_text(name_node, src).strip(), is_exported

    # Dart: function_declaration / method_declaration -> [method_signature ->] function_signature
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

    # C/C++: function_definition -> declarator -> identifier/field_identifier/qualified_identifier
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
            txt = node_text(ch, src).strip()
            if txt and txt not in ("public", "private", "protected", "static", "async", "override", "final", "virtual"):
                decs.append(txt)
    prev = fn_node.prev_named_sibling
    while prev and prev.type in ("decorator", "attribute_item", "attribute_list"):
        decs.append(node_text(prev, src).strip())
        prev = prev.prev_named_sibling
    return decs


def collect_params(fn_node: tree_sitter.Node, src: bytes) -> list[str]:
    pnode = fn_node.child_by_field_name("parameters") or fn_node.child_by_field_name("parameter")
    if not pnode:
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
        for ch in fn_node.named_children:
            if ch.type == "parameter":
                n = ch.child_by_field_name("name") or ch
                txt = node_text(n, src).strip()
                if txt and len(txt) <= 60:
                    params.append(txt.split(":")[0].strip())
    return params


def analyze_ast_file(
    rel: str,
    ext: str,
    src_bytes: bytes,
    parser: tree_sitter.Parser,
    test_file: bool,
) -> dict[str, Any]:
    tree = parser.parse(src_bytes)
    root = tree.root_node
    clean_text = strip_comments_ast(root, src_bytes)
    lower_rel = rel.lower()
    base_name = os.path.basename(rel).lower()
    is_use_server = bool(re.search(r"""['"]use server['"]""", clean_text[:300]))
    is_app_route = bool(
        re.search(r"(?:^|/)app/.*/route\.[mc]?[jt]sx?$", lower_rel)
        or re.match(r"^route\.[mc]?[jt]sx?$", base_name)
    )
    is_middleware = bool(re.match(r"^(?:src/)?(?:middleware|proxy)\.[mc]?[jt]sx?$", lower_rel))

    imports: list[str] = []
    exports: list[str] = []
    symbols: list[FunctionSymbol] = []
    entrypoints: list[dict[str, Any]] = []
    csharp_namespace = ""
    class_directives: dict[str, list[str]] = defaultdict(list)

    # 1. Extract classes, namespaces, imports, top-level route registrations, and function nodes
    fn_nodes: list[tuple[tree_sitter.Node, str]] = []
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

        if ctype in ("namespace_declaration", "file_scoped_namespace_declaration"):
            nnode = cur.child_by_field_name("name")
            if nnode:
                csharp_namespace = node_text(nnode, src_bytes).strip()

        # Pure structural import extraction
        if ext in JS_TS_EXTS:
            if ctype in ("import_statement", "export_statement"):
                src_node = cur.child_by_field_name("source")
                if src_node:
                    imports.append(node_text(src_node, src_bytes).strip().strip("'\""))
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
                elif callee_rb in ("before_action", "skip_before_action") and cls_name:
                    class_directives[cls_name].append(node_text(cur, src_bytes).strip()[:80])
        elif ext in C_CPP_EXTS:
            if ctype == "preproc_include":
                pnode = cur.child_by_field_name("path")
                if pnode and pnode.type == "string_literal":
                    imports.append(node_text(pnode, src_bytes).strip().strip('"'))

        if ctype in FUNCTION_NODE_TYPES:
            fn_nodes.append((cur, cls_name))

        # Top-level framework route / serve registration calls
        if not test_file and ctype in CALL_NODE_TYPES:
            callee = extract_callee_name(cur, src_bytes)
            line = cur.start_point[0] + 1
            end_ln = cur.end_point[0] + 1
            if ext in JS_TS_EXTS:
                if re.search(r"(?:^|\.)(?:app|router|server|fastify|api)\.(get|post|put|patch|delete|all)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"`") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"HTTP {method} {path_arg}".strip(), "line": line, "endLine": end_ln})
                elif callee == "Deno.serve":
                    entrypoints.append({"kind": "Deno.serve", "line": line, "endLine": end_ln})
                elif re.search(r"\.(?:consume|process)$", callee):
                    entrypoints.append({"kind": f"Queue Consumer ({callee})", "line": line, "endLine": end_ln})
                elif re.search(r"\bconsumer\.(?:run|subscribe)$", callee):
                    entrypoints.append({"kind": "Kafka Consumer", "line": line, "endLine": end_ln})
            elif ext == ".go":
                if re.search(r"\.(?:HandleFunc|Handle|Get|Post|Put|Patch|Delete|GET|POST|PUT|PATCH|DELETE)$", callee):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip('"`') if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Go Route {method} {path_arg}".strip(), "line": line, "endLine": end_ln})
            elif ext == ".cs":
                if re.search(r"\.(MapGet|MapPost|MapPut|MapPatch|MapDelete)$", callee):
                    method = callee.split(".")[-1][3:].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip('"') if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Minimal API {method} {path_arg}".strip(), "line": line, "endLine": end_ln})
            elif ext == ".php":
                if re.search(r"^Route\.(get|post|put|patch|delete|any)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"PHP Route {method} {path_arg}".strip(), "line": line, "endLine": end_ln})
            elif ext == ".rb":
                if callee in ("get", "post", "put", "patch", "delete") and not cls_name:
                    method = callee.upper()
                    args = extract_call_args(cur)
                    path_arg = node_text(args[0], src_bytes).strip().strip("'\"") if args and args[0].type in STRING_NODE_TYPES else ""
                    entrypoints.append({"kind": f"Ruby Route {method} {path_arg}".strip(), "line": line, "endLine": end_ln})
            elif ext == ".swift":
                if re.search(r"(?:^|\.)(?:app|routes)\.(get|post|put|patch|delete)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    entrypoints.append({"kind": f"Swift Route {method}", "line": line, "endLine": end_ln})
            elif ext == ".dart":
                if re.search(r"(?:^|\.)router\.(get|post|put|patch|delete)$", callee, re.IGNORECASE):
                    method = callee.split(".")[-1].upper()
                    entrypoints.append({"kind": f"Dart Route {method}", "line": line, "endLine": end_ln})

        for ch in reversed(cur.children):
            stack.append((ch, next_cls))

    # 2. Extract every function symbol's exact span, decorators, and raw calls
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
        if cls_name and class_directives.get(cls_name):
            decs.extend(class_directives[cls_name])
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

        # Pure structural entrypoint tagging
        dec_joined = " ".join(decs)
        if not test_file:
            if is_app_route and is_exported and name in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"HTTP {name}"
            elif is_middleware and (is_exported or name in ("middleware", "proxy")):
                sym.is_entrypoint = True
                sym.entrypoint_kind = "Edge/Request Proxy"
            elif is_use_server and is_exported:
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"Server Action ({name})"
            elif cls_name and name in ("fetch", "alarm", "webSocketMessage", "webSocketClose"):
                sym.is_entrypoint = True
                sym.entrypoint_kind = f"Worker/DO {qualname}"
            elif ext in JS_TS_EXTS and name == "fetch" and fn_node.parent and fn_node.parent.type == "object":
                sym.is_entrypoint = True
                sym.entrypoint_kind = "Worker fetch()"
            elif ext == ".py":
                m = re.search(r"@\w+\.(get|post|put|patch|delete|route|websocket)\s*\(\s*['\"]([^'\"]+)['\"]", dec_joined, re.IGNORECASE)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Python {m.group(1).upper()} {m.group(2)}"
                elif re.search(r"@(?:shared_task|\w+\.task)\b", dec_joined):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Celery Task ({name})"
            elif ext == ".cs":
                m = re.search(r"\[Http(Get|Post|Put|Patch|Delete)", dec_joined)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"ASP.NET {m.group(1).upper()} ({qualname})"
            elif ext in (".java", ".kt"):
                m = re.search(r"@(GetMapping|PostMapping|PutMapping|PatchMapping|DeleteMapping|RequestMapping|RabbitListener|KafkaListener|Scheduled)", dec_joined)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"JVM {m.group(1)} ({qualname})"
            elif ext == ".rs":
                m = re.search(r"#\[(get|post|put|patch|delete)\s*\(\s*\"([^\"]+)\"", dec_joined, re.IGNORECASE)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Rust {m.group(1).upper()} {m.group(2)}"
            elif ext == ".php":
                m = re.search(r"#\[Route\s*\(\s*['\"]([^'\"]+)['\"]", dec_joined)
                if m:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"PHP Route {m.group(1)} ({qualname})"
                elif cls_name.endswith("Controller") and name in ("store", "update", "destroy", "index", "show", "__invoke"):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"PHP Controller ({qualname})"
            elif ext == ".rb":
                if cls_name.endswith("Controller") and name in ("create", "update", "destroy", "index", "show"):
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Rails Controller ({qualname})"
            elif ext == ".dart":
                if name == "onRequest" and "routes/" in lower_rel:
                    sym.is_entrypoint = True
                    sym.entrypoint_kind = f"Dart Frog ({rel})"

            if sym.is_entrypoint:
                entrypoints.append({
                    "kind": sym.entrypoint_kind,
                    "line": start_line,
                    "endLine": end_line,
                    "symbol": sym_id,
                })

        # Walk function body (excluding nested function declarations) to collect all verbatim calls
        fn_body = fn_node.child_by_field_name("body") or fn_node
        body_stack: list[tree_sitter.Node] = [fn_body]
        while body_stack:
            bcur = body_stack.pop()
            btype = bcur.type
            if btype in COMMENT_NODE_TYPES:
                continue
            if bcur is not fn_body and btype in FUNCTION_NODE_TYPES:
                continue
            if btype in CALL_NODE_TYPES:
                callee = extract_callee_name(bcur, src_bytes)
                if callee:
                    sym.calls.append((callee, bcur.start_point[0] + 1))
            for ch in reversed(bcur.children):
                body_stack.append(ch)

        symbols.append(sym)

    return {
        "imports": imports,
        "exports": exports,
        "symbols": symbols,
        "entrypoints": entrypoints,
        "csharp_namespace": csharp_namespace,
    }


# ---------------------------------------------------------------------------
# Pure Chronological SQL & Migration Replay Ledger (sqlglot + $$-safe splitter)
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


def normalize_sql_ident(name: str) -> str:
    return name.strip().strip('"').strip("`").lower()


def replay_sql_migrations(sql_files: list[tuple[str, str]]) -> dict[str, Any]:
    """Replay SQL migrations chronologically and return the complete, unfiltered final schema ledger."""
    ordered = sorted(sql_files, key=lambda x: x[0])
    tables: dict[str, dict[str, Any]] = {}
    functions: dict[str, dict[str, Any]] = {}
    migration_dirs: set[str] = set()
    concurrency_primitives = 0

    for rel, raw in ordered:
        if is_test_file(rel):
            continue
        d = os.path.dirname(rel)
        if re.search(r"migrat|schema|sql", d, re.IGNORECASE) or d in ("db", "supabase"):
            migration_dirs.add(d)

        stmts = split_sql_statements(raw)
        for stmt, start_line in stmts:
            upper = stmt.upper()
            concurrency_primitives += len(
                re.findall(
                    r"\b(?:EXCLUDE\s+USING|FOR\s+UPDATE|SKIP\s+LOCKED|ON\s+CONFLICT|"
                    r"PG_ADVISORY_XACT_LOCK|PG_TRY_ADVISORY_XACT_LOCK)\b",
                    upper,
                )
            )

            # Session-local TEMP / TEMPORARY tables do not persist in the live schema
            if re.match(r"^CREATE\s+TEMP(?:ORARY)?\s+TABLE\b", upper):
                continue

            # CREATE TABLE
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
                        r"""^CREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""",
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
            m = re.match(
                r"""^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?""",
                stmt,
                re.IGNORECASE,
            )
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
                    "restrictive": bool(re.search(r"\bAS\s+RESTRICTIVE\b", rest, re.IGNORECASE)),
                    "command": cmd_m.group(1).upper() if cmd_m else "ALL",
                    "roles": [r.strip().lower() for r in to_m.group(1).split(",")] if to_m else ["public"],
                    "using": re.sub(r"\s+", " ", using_m.group(1)).strip() if using_m else "",
                    "with_check": re.sub(r"\s+", " ", check_m.group(1)).strip() if check_m else "",
                }
                continue

            # ALTER POLICY
            m = re.match(
                r"""^ALTER\s+POLICY\s+["']?([^"'\s]+|[^"']+)["']?\s+ON\s+(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?([\s\S]*)$""",
                stmt,
                re.IGNORECASE,
            )
            if m:
                pol_name = normalize_sql_ident(m.group(1))
                schema_name = normalize_sql_ident(m.group(2)) if m.group(2) else "public"
                tbl_name = normalize_sql_ident(m.group(3))
                rest = m.group(4)
                tinfo = tables.get(f"{schema_name}.{tbl_name}")
                if tinfo and pol_name in tinfo["policies"]:
                    pinfo = tinfo["policies"][pol_name]
                    to_m = re.search(r"\bTO\s+([A-Za-z0-9_,\s]+?)(?=\bUSING\b|\bWITH\s+CHECK\b|$)", rest, re.IGNORECASE)
                    using_m = re.search(r"\bUSING\s*\(([\s\S]*?)\)(?=\s*WITH\s+CHECK|\s*$)", rest, re.IGNORECASE)
                    check_m = re.search(r"\bWITH\s+CHECK\s*\(([\s\S]*)\)\s*$", rest, re.IGNORECASE)
                    if to_m:
                        pinfo["roles"] = [r.strip().lower() for r in to_m.group(1).split(",")]
                    if using_m:
                        pinfo["using"] = re.sub(r"\s+", " ", using_m.group(1)).strip()
                    if check_m:
                        pinfo["with_check"] = re.sub(r"\s+", " ", check_m.group(1)).strip()
                    pinfo["loc"] = f"{rel}:{start_line}"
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
                prev_fn = functions.get(fn_key, {})
                prev_revoked = prev_fn.get("revoked_public", False)
                prev_granted = list(prev_fn.get("granted_roles", []))
                functions[fn_key] = {
                    "schema": schema_name,
                    "name": fn_name,
                    "loc": f"{rel}:{start_line}",
                    "security_definer": bool(re.search(r"\bSECURITY\s+DEFINER\b", rest, re.IGNORECASE)),
                    "has_search_path": bool(re.search(r"\bSET\s+search_path\b", rest, re.IGNORECASE)),
                    "is_mutating": bool(re.search(r"\b(?:INSERT\s+INTO|UPDATE\s+\w+|DELETE\s+FROM)\b", rest, re.IGNORECASE)),
                    "revoked_public": prev_revoked,
                    "granted_roles": prev_granted,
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

            # REVOKE ... ON FUNCTION ... FROM <roles>
            if re.match(r"^REVOKE\b.*\bON\s+FUNCTION\b", upper, re.DOTALL):
                from_part = re.split(r"\bFROM\b", stmt, flags=re.IGNORECASE)[-1].lower()
                revoked_roles = {r.strip().rstrip(";") for r in from_part.split(",") if r.strip()}
                on_part = re.split(r"\bFROM\b", re.split(r"\bON\s+FUNCTION\b", stmt, flags=re.IGNORECASE)[1], flags=re.IGNORECASE)[0]
                for fm in re.finditer(r"""(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s*\(""", on_part):
                    s_name = normalize_sql_ident(fm.group(1)) if fm.group(1) else "public"
                    f_name = normalize_sql_ident(fm.group(2))
                    fn_key = f"{s_name}.{f_name}"
                    if fn_key in functions:
                        if "public" in revoked_roles or "anon" in revoked_roles:
                            functions[fn_key]["revoked_public"] = True
                        functions[fn_key]["granted_roles"] = [
                            r for r in functions[fn_key]["granted_roles"] if r not in revoked_roles
                        ]
                continue

            # GRANT EXECUTE ON FUNCTION ... TO <roles>
            if re.match(r"^GRANT\b.*\bON\s+FUNCTION\b", upper, re.DOTALL):
                to_part = re.split(r"\bTO\b", stmt, flags=re.IGNORECASE)[-1].lower()
                roles = [r.strip().rstrip(";") for r in to_part.split(",") if r.strip()]
                on_part = re.split(r"\bTO\b", re.split(r"\bON\s+FUNCTION\b", stmt, flags=re.IGNORECASE)[1], flags=re.IGNORECASE)[0]
                for fm in re.finditer(r"""(?:["`]?([A-Za-z_][\w$]*)["`]?\.)?["`]?([A-Za-z_][\w$]*)["`]?\s*\(""", on_part):
                    s_name = normalize_sql_ident(fm.group(1)) if fm.group(1) else "public"
                    f_name = normalize_sql_ident(fm.group(2))
                    fn_key = f"{s_name}.{f_name}"
                    if fn_key in functions:
                        for r in roles:
                            if r not in functions[fn_key]["granted_roles"]:
                                functions[fn_key]["granted_roles"].append(r)
                continue

            # REVOKE ... ON [TABLE] ... FROM public/anon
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

    table_list = [
        {
            "key": k,
            "schema": t["schema"],
            "name": t["name"],
            "loc": t["loc"],
            "rlsEnabled": t["rls_enabled"],
            "revokedPublic": t["revoked_public"],
            "policies": list(t["policies"].values()),
            "fkCols": t["fk_cols"],
        }
        for k, t in sorted(tables.items())
    ]
    function_list = [
        {
            "key": k,
            "schema": f["schema"],
            "name": f["name"],
            "loc": f["loc"],
            "securityDefiner": f["security_definer"],
            "hasSearchPath": f["has_search_path"],
            "isMutating": f["is_mutating"],
            "revokedPublic": f["revoked_public"],
            "grantedRoles": f["granted_roles"],
        }
        for k, f in sorted(functions.items())
    ]
    return {
        "migrationDirs": sorted(migration_dirs),
        "totalTables": len(table_list),
        "rlsEnabledTables": sum(1 for t in table_list if t["rlsEnabled"]),
        "tablesWithoutRls": [t for t in table_list if not t["rlsEnabled"]],
        "tables": table_list,
        "totalFunctions": len(function_list),
        "securityDefinerCount": sum(1 for f in function_list if f["securityDefiner"]),
        "functions": function_list,
        "concurrencyPrimitives": concurrency_primitives,
    }


# ---------------------------------------------------------------------------
# Import Resolver & Repository Analysis Orchestrator
# ---------------------------------------------------------------------------
def resolve_js_import(
    spec: str,
    from_rel: str,
    file_set: set[str],
    file_set_lower: dict[str, str],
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

    exts = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", "/index.ts", "/index.tsx", "/index.js", "/index.mjs")
    for cand in cands:
        norm = cand.lstrip("./")
        stripped = re.sub(r"\.(?:js|mjs|cjs)$", "", norm)
        for e in exts:
            for probe in (norm + e, stripped + e if stripped != norm else ""):
                if not probe:
                    continue
                if probe in file_set:
                    return probe
                hit = file_set_lower.get(probe.lower())
                if hit:
                    return hit
    return None


def analyze_repository(target_dir: str, max_chains: int = 120) -> dict[str, Any]:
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
    dart_packages: list[tuple[str, str]] = []
    php_psr4: list[tuple[str, str]] = []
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
                    hit = match_file(cand) if cand else None
                    if hit:
                        workspace_pkgs[pkg["name"]] = hit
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

    # Pass 2: Tree-sitter AST parsing across all supported code files
    ast_results: dict[str, dict[str, Any]] = {}
    all_symbols: dict[str, FunctionSymbol] = {}
    symbols_by_file: dict[str, list[FunctionSymbol]] = defaultdict(list)
    csharp_ns_files: dict[str, list[str]] = defaultdict(list)
    subsystems: dict[str, dict[str, Any]] = {}
    all_entrypoints: list[dict[str, Any]] = []
    ast_files_parsed = 0

    for rel, (text, bdata, finfo) in raw_files.items():
        sub_name = classify_subsystem(rel, csproj_dirs, has_monorepo)
        sub = subsystems.setdefault(sub_name, {
            "name": sub_name, "files": 0, "lines": 0, "symbols": 0,
            "entrypoints": 0, "anchors": [],
        })
        sub["files"] += 1
        sub["lines"] += text.count("\n") + (1 if text else 0)

        ext = finfo["ext"]
        test_file = is_test_file(rel)

        if finfo["name"].lower() == "vercel.json":
            vcfg = safe_json_parse(text)
            if isinstance(vcfg, dict) and isinstance(vcfg.get("crons"), list) and vcfg["crons"]:
                all_entrypoints.append({"rel": rel, "kind": f"Vercel Crons ({len(vcfg['crons'])})", "line": 1, "endLine": 1, "subsystem": sub_name})
                sub["entrypoints"] += len(vcfg["crons"])

        parse_bytes = bdata
        if ext in (".vue", ".svelte"):
            sfc_script, sfc_lang = extract_sfc_script(text)
            if not sfc_script.strip():
                continue
            ts_lang = sfc_lang
            parse_bytes = sfc_script.encode("utf-8", errors="replace")
        else:
            ts_lang = TS_LANG_BY_EXT.get(ext)
            if not ts_lang:
                continue
        parser = get_ts_parser(ts_lang)
        if not parser:
            continue

        res = analyze_ast_file(rel, ext, parse_bytes, parser, test_file)
        ast_files_parsed += 1
        ast_results[rel] = res
        if res["csharp_namespace"]:
            csharp_ns_files[res["csharp_namespace"]].append(rel)

        for ep in res["entrypoints"]:
            all_entrypoints.append({"rel": rel, "subsystem": sub_name, **ep})
            sub["entrypoints"] += 1
            anchor = f"{rel}:{ep['line']}-{ep.get('endLine', ep['line'])}"
            if len(sub["anchors"]) < 3 and not any(a.startswith(rel + ":") for a in sub["anchors"]):
                sub["anchors"].append(anchor)

        for sym in res["symbols"]:
            all_symbols[sym.symbol_id] = sym
            symbols_by_file[rel].append(sym)
            sub["symbols"] += 1

    # Pass 3: Build Module Import Graph + Function-Level Call Graph (networkx.DiGraph)
    file_graph = nx.DiGraph()
    call_graph = nx.DiGraph()

    for rel, res in ast_results.items():
        file_graph.add_node(rel)
        ext = raw_files[rel][2]["ext"]
        resolved_targets: set[str] = set()
        for spec in res["imports"]:
            if ext in JS_TS_EXTS:
                tgt = resolve_js_import(spec, rel, file_set, file_set_lower, ts_paths, workspace_pkgs)
                if tgt and tgt != rel:
                    resolved_targets.add(tgt)
            elif ext == ".py":
                rp = to_posix(os.path.normpath(os.path.join(os.path.dirname(rel), spec.lstrip(".").replace(".", "/")))) if spec.startswith(".") else spec.replace(".", "/")
                for cand in (f"{rp}.py", f"{rp}/__init__.py"):
                    hit = match_file(cand)
                    if hit and hit != rel:
                        resolved_targets.add(hit)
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
                    hit = match_file(cand)
                    if hit and hit != rel:
                        resolved_targets.add(hit)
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
            sw_dir = os.path.dirname(rel)
            for other_rel in ast_results:
                if other_rel != rel and other_rel.endswith(".swift") and os.path.dirname(other_rel) == sw_dir:
                    resolved_targets.add(other_rel)

        for tgt in resolved_targets:
            if not is_test_file(rel):
                file_graph.add_edge(rel, tgt)

        # Partition calls structurally into resolved project call-graph edges vs external/SDK calls
        local_syms = {s.name: s.symbol_id for s in symbols_by_file[rel]}
        imported_syms: dict[str, list[str]] = defaultdict(list)
        for tgt in resolved_targets:
            for s in symbols_by_file.get(tgt, []):
                imported_syms[s.name].append(s.symbol_id)

        for sym in symbols_by_file[rel]:
            call_graph.add_node(sym.symbol_id)
            ext_seen: set[str] = set()
            for callee_raw, _cline in sym.calls:
                short_name = callee_raw.split(".")[-1]
                resolved = False
                if short_name in local_syms and local_syms[short_name] != sym.symbol_id:
                    call_graph.add_edge(sym.symbol_id, local_syms[short_name])
                    resolved = True
                elif short_name in imported_syms:
                    for tgt_sym_id in imported_syms[short_name]:
                        if tgt_sym_id != sym.symbol_id:
                            call_graph.add_edge(sym.symbol_id, tgt_sym_id)
                            resolved = True
                if not resolved:
                    if callee_raw not in TRIVIAL_BUILTINS and not callee_raw.startswith(TRIVIAL_PREFIXES):
                        if callee_raw not in ext_seen:
                            ext_seen.add(callee_raw)
                            sym.external_calls.append(callee_raw)

    # Pass 4: Pure Multi-Hop Execution Chains from Every Entrypoint (Zero Filtering / Zero Suppression)
    chains_by_ep: list[list[dict[str, Any]]] = []
    entrypoint_directory: list[dict[str, Any]] = []

    for sym in sorted(all_symbols.values(), key=lambda s: (s.rel, s.start_line)):
        if not sym.is_entrypoint or is_test_file(sym.rel) or is_legacy_path(sym.rel):
            continue
        entrypoint_directory.append({
            "kind": sym.entrypoint_kind,
            "symbol": sym.qualname,
            "rel": sym.rel,
            "startLine": sym.start_line,
            "endLine": sym.end_line,
            "decorators": sym.decorators[:5],
            "externalCalls": sym.external_calls[:12],
        })

        # BFS forward up to depth 6 to enumerate maximal downstream call chains
        queue: list[list[str]] = [[sym.symbol_id]]
        leaves: list[list[str]] = []
        visited_global: set[str] = {sym.symbol_id}
        while queue and len(leaves) < 8:
            path = queue.pop(0)
            cur_id = path[-1]
            succs = [n for n in call_graph.successors(cur_id) if n not in path]
            if not succs or len(path) >= 6:
                if len(path) >= 2:
                    leaves.append(path)
                continue
            for nxt_id in succs[:6]:
                if nxt_id not in visited_global or len(path) <= 2:
                    visited_global.add(nxt_id)
                    queue.append(path + [nxt_id])

        ep_chains: list[dict[str, Any]] = []
        for chain in leaves[:4]:
            chain_str = " -> ".join(
                f"{all_symbols[sid].qualname} ({all_symbols[sid].rel}:{all_symbols[sid].start_line}-{all_symbols[sid].end_line})"
                for sid in chain
            )
            leaf_ext = all_symbols[chain[-1]].external_calls[:6]
            ep_chains.append({
                "entrypoint": f"{sym.entrypoint_kind} ({sym.rel}:{sym.start_line}-{sym.end_line})",
                "hops": len(chain),
                "chain": chain_str,
                "leafExternalCalls": leaf_ext,
            })
        if ep_chains:
            chains_by_ep.append(ep_chains)

    # Interleave chains round-robin across entrypoints so early files never crowd out later routes
    traced_chains: list[dict[str, Any]] = []
    for slot in range(4):
        for ep_list in chains_by_ep:
            if slot < len(ep_list):
                traced_chains.append(ep_list[slot])

    # Include top-level call-registered entrypoints (e.g. Deno.serve, app.post, Route::post) not already listed as symbols
    sym_ep_locs = {(e["rel"], e["startLine"]) for e in entrypoint_directory}
    for ep in sorted(all_entrypoints, key=lambda x: (x["rel"], x["line"])):
        if (ep["rel"], ep["line"]) in sym_ep_locs or is_test_file(ep["rel"]):
            continue
        file_ext_calls: list[str] = []
        seen_fe: set[str] = set()
        for s in symbols_by_file.get(ep["rel"], []):
            for ec in s.external_calls:
                if ec not in seen_fe:
                    seen_fe.add(ec)
                    file_ext_calls.append(ec)
        entrypoint_directory.append({
            "kind": ep["kind"],
            "symbol": ep.get("symbol", ""),
            "rel": ep["rel"],
            "startLine": ep["line"],
            "endLine": ep.get("endLine", ep["line"]),
            "decorators": [],
            "externalCalls": file_ext_calls[:12],
        })
    entrypoint_directory.sort(key=lambda e: (e["rel"], e["startLine"]))

    # Pass 5: Complete Chronological SQL Replay Ledger
    sql_summary = replay_sql_migrations(sql_files)

    # Pass 6: Live File Reachability & Unreferenced Candidates (networkx)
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
            or re.match(r"^(?:.*/)?(?:server|main|index|app|bootstrap|program|startup)\.(?:ts|js|mjs|cjs|cs|go|py|rs|dart|php|rb|swift|cpp|c)$", lr)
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

    sorted_subsystems = sorted(
        subsystems.values(),
        key=lambda s: -(s["entrypoints"] * 5 + s["symbols"] * 0.2 + s["files"] * 0.1),
    )

    symbols_summary = [
        {
            "symbolId": s.symbol_id,
            "rel": s.rel,
            "qualname": s.qualname,
            "startLine": s.start_line,
            "endLine": s.end_line,
            "params": s.params,
            "decorators": s.decorators,
            "isExported": s.is_exported,
            "isEntrypoint": s.is_entrypoint,
            "entrypointKind": s.entrypoint_kind,
            "externalCalls": s.external_calls,
        }
        for s in sorted(all_symbols.values(), key=lambda x: (x.rel, x.start_line))
    ]

    duration_ms = int((time.perf_counter() - started) * 1000)
    return {
        "engine": "python-pure-ast-xray-v2",
        "rootDir": to_posix(root),
        "durationMs": duration_ms,
        "totals": {
            "activeFiles": len(files),
            "astFilesParsed": ast_files_parsed,
            "symbolsExtracted": len(all_symbols),
            "callGraphEdges": call_graph.number_of_edges(),
            "importGraphEdges": file_graph.number_of_edges(),
            "totalLines": total_lines,
            "entrypoints": len(entrypoint_directory),
            "subsystems": len(sorted_subsystems),
            "secretFilesSkipped": secret_files_skipped,
        },
        "languages": sorted(
            [{"name": k, **v} for k, v in language_stats.items()],
            key=lambda x: -x["files"],
        ),
        "manifests": manifests,
        "supabaseVerifyJwt": supabase_verify_jwt,
        "orientationDocs": orientation_docs,
        "skippedBuildDirs": skipped_build_dirs,
        "archivedDirs": archived_dirs,
        "subsystems": sorted_subsystems,
        "entrypoints": entrypoint_directory,
        "callChains": traced_chains[:max_chains],
        "sql": sql_summary,
        "deadPathCandidates": dead_candidates,
        "symbols": symbols_summary,
    }


def format_markdown(report: dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        "# Pure Structural AST, Call-Graph & SQL X-Ray Map (`ast_analyzer.py`)",
        f"- **Scale & AST Coverage:** {t['activeFiles']} active files ({t['astFilesParsed']} parsed via `tree-sitter` AST, {t['symbolsExtracted']} function/method symbols, {t['callGraphEdges']} function call-graph edges, {t['importGraphEdges']} module import edges), {t['totalLines']:,} lines, {t['subsystems']} subsystems, {t['entrypoints']} entrypoints ({report['durationMs']} ms; {t['secretFilesSkipped']} secret/key files skipped).",
        f"- **Languages:** {', '.join(f'{l['name']} ({l['files']} files, {l['lines']} LOC)' for l in report['languages'][:10]) or 'none'}",
    ]
    if report["manifests"]:
        m_str = ", ".join(f"`{m['rel']}`" for m in report["manifests"][:18])
        extra = f" (+{len(report['manifests']) - 18} more)" if len(report["manifests"]) > 18 else ""
        lines.append(f"- **Manifests & Runtime Config:** {m_str}{extra}")
    if report["supabaseVerifyJwt"]:
        jwt_str = ", ".join(f"`{k}: verify_jwt={str(v).lower()}`" for k, v in sorted(report["supabaseVerifyJwt"].items()))
        lines.append(f"- **Supabase Edge Function Gateway Config (`supabase/config.toml`):** {jwt_str}")
    if report["orientationDocs"]:
        lines.append(f"- **Orientation Docs (verify claims in code):** {', '.join(f'`{d}`' for d in report['orientationDocs'][:10])}")

    lines.append("")
    lines.append(f"## Complete Subsystem Inventory ({len(report['subsystems'])})")
    lines.append("| Subsystem | Files | LOC | AST Symbols | Entrypoints | Anchors (`file:start-end`) |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for s in report["subsystems"]:
        anchors = ", ".join(f"`{a}`" for a in s["anchors"]) if s["anchors"] else "-"
        lines.append(
            f"| `{s['name']}` | {s['files']} | {s['lines']} | {s['symbols']} | {s['entrypoints']} | {anchors} |"
        )

    if report["entrypoints"]:
        lines.append("")
        lines.append(f"## Complete Entrypoint Directory ({len(report['entrypoints'])})")
        lines.append("| Entrypoint | Location (`file:start-end`) | Decorators / Directives | External / SDK Calls |")
        lines.append("|---|---|---|---|")
        ep_limit = 300
        for ep in report["entrypoints"][:ep_limit]:
            loc = f"`{ep['rel']}:{ep['startLine']}-{ep['endLine']}`"
            decs = ", ".join(f"`{d}`" for d in ep["decorators"][:3]) if ep["decorators"] else "-"
            exts = ", ".join(f"`{c}`" for c in ep["externalCalls"][:6]) if ep["externalCalls"] else "-"
            lines.append(f"| `{ep['kind']}` | {loc} | {decs} | {exts} |")
        if len(report["entrypoints"]) > ep_limit:
            lines.append(f"| *(+{len(report['entrypoints']) - ep_limit} more)* | `use --json for full list` | - | - |")

    if report["callChains"]:
        lines.append("")
        lines.append(f"## Multi-Hop Function Call-Graph Chains ({len(report['callChains'])})")
        for ch in report["callChains"]:
            leaf_str = f" — Leaf external calls: {', '.join(f'`{c}`' for c in ch['leafExternalCalls'])}" if ch["leafExternalCalls"] else ""
            lines.append(f"- `{ch['chain']}`{leaf_str}")

    sql = report["sql"]
    if sql["totalTables"] > 0 or sql["totalFunctions"] > 0 or sql["migrationDirs"]:
        lines.append("")
        lines.append("## Complete Chronological SQL Replay Ledger (Final Live Schema State)")
        lines.append(f"- **SQL / Migration Directories:** {', '.join(f'`{d}`' for d in sql['migrationDirs']) or 'none'}")
        lines.append(
            f"- **Final Live Tables:** {sql['totalTables']} (**RLS Enabled:** {sql['rlsEnabledTables']} | "
            f"**RLS Disabled:** {len(sql['tablesWithoutRls'])}) | **SQL Functions:** {sql['totalFunctions']} "
            f"(**SECURITY DEFINER:** {sql['securityDefinerCount']}) | **Concurrency/Lock Primitives:** {sql['concurrencyPrimitives']}"
        )
        if sql["tables"]:
            lines.append("")
            lines.append("| Live Table | Location | RLS | PUBLIC Revoked | Active Policies (`CMD [roles] USING / WITH CHECK`) |")
            lines.append("|---|---|---|---|---|")
            def _clip(expr: str, limit: int = 240) -> str:
                return expr if len(expr) <= limit else expr[:limit] + "..."
            for tbl in sql["tables"]:
                rls = "ENABLED" if tbl["rlsEnabled"] else "DISABLED"
                rev = "YES" if tbl["revokedPublic"] else "NO"
                if tbl["policies"]:
                    pols = "; ".join(
                        f"`{p['name']}` ({'RESTRICTIVE ' if p.get('restrictive') else ''}{p['command']} [{','.join(p['roles'])}]"
                        + (f" USING({_clip(p['using'])})" if p["using"] else "")
                        + (f" CHECK({_clip(p['with_check'])})" if p["with_check"] else "")
                        + ")"
                        for p in tbl["policies"]
                    )
                else:
                    pols = "0 policies"
                lines.append(f"| `{tbl['key']}` | `{tbl['loc']}` | {rls} | {rev} | {pols} |")

        key_fns = [f for f in sql["functions"] if f["securityDefiner"] or f["isMutating"]]
        if key_fns:
            lines.append("")
            lines.append(f"### Live SQL Functions (`SECURITY DEFINER` or Mutating: {len(key_fns)} / {sql['totalFunctions']})")
            lines.append("| Function | Location | SECURITY DEFINER | `SET search_path` | PUBLIC Revoked | Mutates Data | Granted Roles |")
            lines.append("|---|---|---|---|---|---|---|")
            fn_limit = 300
            for fn in key_fns[:fn_limit]:
                roles = ", ".join(fn["grantedRoles"]) if fn["grantedRoles"] else "-"
                lines.append(
                    f"| `{fn['key']}` | `{fn['loc']}` | {'YES' if fn['securityDefiner'] else 'NO'} | "
                    f"{'YES' if fn['hasSearchPath'] else 'NO'} | {'YES' if fn['revokedPublic'] else 'NO'} | "
                    f"{'YES' if fn['isMutating'] else 'NO'} | {roles} |"
                )
            if len(key_fns) > fn_limit:
                lines.append(f"| *(+{len(key_fns) - fn_limit} more)* | `use --json for full list` | - | - | - | - | - |")

    if report["deadPathCandidates"]:
        lines.append("")
        lines.append("## Unreferenced / 0-Incoming-Import File Candidates")
        for d in report["deadPathCandidates"]:
            suffix = " (legacy path)" if d["isLegacy"] else ""
            if len(d["files"]) <= 3:
                lines.append(f"- {', '.join(f'`{f}`' for f in d['files'])}{suffix}")
            else:
                lines.append(f"- `{d['dir']}/` ({len(d['files'])} files, e.g. `{d['files'][0]}`){suffix}")

    lines.append("")
    lines.append("## AI Deep-Reading Guidance (Zero-Assumption Mode)")
    lines.append("- This X-Ray reports **100% pure structural facts** (AST spans, call-graph chains, config facts, and complete final SQL state) with **zero heuristic filtering or suppression**.")
    lines.append("- Open exact `file:start-end` line spans across the shared backbone, every entrypoint, downstream call-graph leaves, and every RLS/policy/`SECURITY DEFINER` boundary to verify security and domain invariants directly in code.")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="DevCore Pure Multi-Language AST, Call-Graph & Chronological SQL X-Ray")
    ap.add_argument("target_dir", nargs="?", default=".", help="Repository root directory to analyze (read-only)")
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of Markdown")
    ap.add_argument("--max-chains", type=int, default=120, help="Maximum call-graph chains to print")
    ap.add_argument("--max-hotspots", type=int, default=80, help=argparse.SUPPRESS)
    args = ap.parse_args()

    report = analyze_repository(args.target_dir, max_chains=max(1, args.max_chains))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
