#!/usr/bin/env python3
"""
xray.py — Zero-dependency computational perception & inquiry engine (Order 2).

Separates:
  1. Observation Store (SQLite WAL: facts with file:line + SHA-256 provenance)
  2. Representations (relational table, directed graph, cut-boundary model)
  3. Composable Inquiry Language (select, join, reachable, scc, intersect, cut, rank, slice)
  4. Bounded Frontier Investigation Loop (offline packet or live `agy -p` multi-round loop)

Read-only on target repositories. Every run writes a fresh timestamped SQLite DB to xray-runs/.
"""
from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RUNS_DIR = Path(r"c:\The Solar System\xray-runs")
AGY_EXE = shutil.which("agy") or "agy"
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", ".state", "dist", "build"}
DYNAMIC_NAMES = {"getattr", "setattr", "delattr", "eval", "exec", "__import__", "import_module", "system", "Popen", "run", "call"}
IO_NAMES = {"open", "write_text", "write_bytes", "replace", "unlink", "connect", "urlopen", "Request"}


@dataclass(frozen=True)
class Observation:
    subject: str
    relation: str
    object: str
    source: str
    line: int
    source_hash: str
    method: str
    meta: dict[str, Any]

    def obs_id(self) -> str:
        raw = f"{self.subject}|{self.relation}|{self.object}|{self.source}|{self.line}|{self.method}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def new_run_db(cmd: str, out_dir: Path = RUNS_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    base = out_dir / f"xray_{ts}_{cmd}.sqlite"
    if not base.exists():
        return base
    for i in range(1, 100):
        cand = out_dir / f"xray_{ts}_{i:02d}_{cmd}.sqlite"
        if not cand.exists():
            return cand
    return out_dir / f"xray_{ts}_{os.getpid()}_{cmd}.sqlite"


# ---------------------------------------------------------------------------
# 1. SQLite Relational Observation Store
# ---------------------------------------------------------------------------

class ObservationStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS observations (
                id TEXT PRIMARY KEY,
                subject TEXT NOT NULL,
                relation TEXT NOT NULL,
                object TEXT NOT NULL,
                source TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                line INTEGER NOT NULL DEFAULT 0,
                method TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS obs_subject ON observations(subject, relation);
            CREATE INDEX IF NOT EXISTS obs_object ON observations(object, relation);
            CREATE INDEX IF NOT EXISTS obs_rel ON observations(relation);
            CREATE TABLE IF NOT EXISTS inquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal TEXT NOT NULL,
                round_num INTEGER NOT NULL DEFAULT 0,
                request_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                receipt_sha TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def add_many(self, obs_list: list[Observation]) -> int:
        rows = [
            (o.obs_id(), o.subject, o.relation, o.object, o.source, o.source_hash, o.line, o.method, json.dumps(o.meta, sort_keys=True))
            for o in obs_list
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO observations(id, subject, relation, object, source, source_hash, line, method, meta_json) VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def record_inquiry(self, goal: str, round_num: int, req: Any, res: Any) -> str:
        req_s = json.dumps(req, sort_keys=True)
        res_s = json.dumps(res, sort_keys=True)
        sha = hashlib.sha256((goal + req_s + res_s).encode("utf-8")).hexdigest()[:16]
        self.conn.execute(
            "INSERT INTO inquiries(goal, round_num, request_json, result_json, receipt_sha, created_at) VALUES (?,?,?,?,?,?)",
            (goal, round_num, req_s, res_s, sha, time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        self.conn.commit()
        return sha

    def relation_counts(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT relation, COUNT(*) AS c FROM observations GROUP BY relation ORDER BY c DESC").fetchall()
        return {r["relation"]: r["c"] for r in rows}


# ---------------------------------------------------------------------------
# 2. Orthogonal Read-Only Extractors (AST + Git + Test Linkage)
# ---------------------------------------------------------------------------

def _iter_py_files(repo: Path) -> list[Path]:
    out: list[Path] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in files:
            if fn.endswith(".py"):
                out.append(Path(root) / fn)
    return sorted(out)


def _is_test_rel(rel: str) -> bool:
    parts = Path(rel).parts
    name = Path(rel).name
    return "tests" in parts or name.startswith("test_") or name.endswith("_test.py")


def _module_index(repo: Path, py_files: list[Path]) -> dict[str, str]:
    idx: dict[str, str] = {}
    for p in py_files:
        rel = p.relative_to(repo).as_posix()
        mod = rel[:-3].replace("/", ".")
        idx[mod] = f"file:{rel}"
        if mod.endswith(".__init__"):
            idx[mod[:-9]] = f"file:{rel}"
        idx[p.stem] = idx.get(p.stem, f"file:{rel}")
    return idx


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _call_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _branch_count(node: ast.AST) -> int:
    branches = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.IfExp, ast.comprehension)
    return sum(1 for n in ast.walk(node) if isinstance(n, branches))


def extract_python_ast(repo: Path) -> list[Observation]:
    py_files = _iter_py_files(repo)
    mod_idx = _module_index(repo, py_files)
    obs: list[Observation] = []
    imported_by_test: dict[str, set[str]] = collections.defaultdict(set)
    non_test_files: set[str] = set()

    for p in py_files:
        rel = p.relative_to(repo).as_posix()
        fnode = f"file:{rel}"
        raw = p.read_bytes()
        fhash = sha256_bytes(raw)
        is_test = _is_test_rel(rel)
        if is_test:
            obs.append(Observation(fnode, "is_test", "true", rel, 1, fhash, "ast_py", {}))
        else:
            non_test_files.add(fnode)

        try:
            tree = ast.parse(raw.decode("utf-8", errors="replace"), filename=rel)
        except SyntaxError as exc:
            obs.append(Observation(fnode, "parse_error", str(exc.msg), rel, exc.lineno or 1, fhash, "ast_py", {}))
            continue

        # Map local alias -> resolved file node for symbol call resolution
        alias_to_file: dict[str, str] = {}
        local_defs: set[str] = set()

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                local_defs.add(node.name)

        # Imports
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    target = mod_idx.get(a.name) or mod_idx.get(a.name.split(".")[0]) or f"mod:{a.name}"
                    if target != fnode:
                        obs.append(Observation(fnode, "imports", target, rel, node.lineno, fhash, "ast_py", {"raw": a.name}))
                        if target.startswith("file:"):
                            alias_to_file[a.asname or a.name.split(".")[0]] = target
                            if is_test:
                                imported_by_test[target].add(fnode)
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                target = mod_idx.get(mod_name) or (mod_idx.get(mod_name.split(".")[0]) if mod_name else None)
                if not target and mod_name:
                    target = f"mod:{mod_name}"
                if target and target != fnode:
                    obs.append(Observation(fnode, "imports", target, rel, node.lineno, fhash, "ast_py", {"raw": mod_name}))
                    if target.startswith("file:"):
                        if is_test:
                            imported_by_test[target].add(fnode)
                        for a in node.names:
                            alias_to_file[a.asname or a.name] = target

        # Top-level + class methods
        def visit_scope(body: list[ast.stmt], prefix: str = "") -> None:
            for stmt in body:
                if isinstance(stmt, ast.ClassDef):
                    cname = f"{prefix}{stmt.name}"
                    snode = f"sym:{rel}::{cname}"
                    end_ln = getattr(stmt, "end_lineno", stmt.lineno)
                    obs.append(Observation(fnode, "contains", snode, rel, stmt.lineno, fhash, "ast_py", {"kind": "class", "end_line": end_ln, "lines": end_ln - stmt.lineno + 1}))
                    visit_scope(stmt.body, f"{cname}.")
                elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fname = f"{prefix}{stmt.name}"
                    snode = f"sym:{rel}::{fname}"
                    end_ln = getattr(stmt, "end_lineno", stmt.lineno)
                    nlines = end_ln - stmt.lineno + 1
                    branches = _branch_count(stmt)
                    obs.append(Observation(fnode, "contains", snode, rel, stmt.lineno, fhash, "ast_py", {"kind": "func", "end_line": end_ln, "lines": nlines, "branches": branches}))
                    if branches >= 12 or nlines >= 80:
                        obs.append(Observation(snode, "high_complexity", f"branches:{branches},lines:{nlines}", rel, stmt.lineno, fhash, "ast_py", {"branches": branches, "lines": nlines}))

                    for sub in ast.walk(stmt):
                        if isinstance(sub, ast.Call):
                            cname = _call_name(sub.func)
                            if not cname:
                                continue
                            tail = cname.split(".")[-1]
                            head = cname.split(".")[0]
                            if cname in local_defs:
                                obs.append(Observation(snode, "calls", f"sym:{rel}::{cname}", rel, sub.lineno, fhash, "ast_py", {}))
                            elif head in alias_to_file:
                                target_file = alias_to_file[head][5:]  # strip file:
                                obs.append(Observation(snode, "calls", f"sym:{target_file}::{tail}", rel, sub.lineno, fhash, "ast_py", {"via": cname}))
                            if tail in DYNAMIC_NAMES or cname in {"os.system", "subprocess.run", "subprocess.Popen", "importlib.import_module"}:
                                obs.append(Observation(snode, "dynamic_op", f"op:{cname}", rel, sub.lineno, fhash, "ast_py", {}))
                            if tail in IO_NAMES or cname.startswith(("sqlite3.", "urllib.", "socket.")):
                                obs.append(Observation(snode, "io_boundary", f"io:{cname}", rel, sub.lineno, fhash, "ast_py", {}))
                        elif isinstance(sub, ast.ExceptHandler):
                            etype = _call_name(sub.type) if sub.type else "bare"
                            if etype in {"bare", "Exception", "BaseException"}:
                                silent = len(sub.body) == 1 and isinstance(sub.body[0], (ast.Pass, ast.Continue, ast.Expr))
                                obs.append(Observation(snode, "catches_broad", f"except:{etype}", rel, sub.lineno, fhash, "ast_py", {"silent": silent}))

        visit_scope(tree.body)

    # Test linkage facts
    for target_file, tests in imported_by_test.items():
        for t in sorted(tests):
            obs.append(Observation(t, "test_covers", target_file, t[5:], 1, "test_link", "test_link", {}))
    for nf in sorted(non_test_files):
        if nf not in imported_by_test:
            obs.append(Observation(nf, "untested_file", "true", nf[5:], 1, "test_link", "test_link", {}))
    return obs


POLYGLOT_EXTS = {".ts", ".tsx", ".js", ".mjs", ".mts", ".c", ".h", ".cpp", ".java", ".swift", ".go", ".rs"}
TS_IMPORT_RE = re.compile(r"""(?:import\s+.*?\s+from\s+|import\s*\(\s*|require\s*\(\s*)['"]([^'"]+)['"]""")
C_INCLUDE_RE = re.compile(r"""^\s*#include\s+[<"]([^>"]+)[>"]""", re.M)
DEF_RE = re.compile(r"""^\s*(?:export\s+)?(?:async\s+)?(?:function|class|struct|enum|func|def)\s+([A-Za-z_]\w*)""", re.M)
DYN_RE = re.compile(r"""\b(eval|Function|dlopen|dlsym|execSync|spawn|spawnSync|execFile|Process)\b""")
IO_RE = re.compile(r"""\b(readFile|writeFile|readFileSync|writeFileSync|fetch|sqlite3|open|fopen|URLSession)\b""")
BRIDGE_RE = re.compile(r"""['"]([A-Za-z0-9_./-]+\.(?:py|sh|mjs|ts|c|swift|jar))['"]""")


def _resolve_rel_import(src_rel: str, spec: str, all_files: set[str]) -> str:
    if spec.startswith("."):
        base = (Path(src_rel).parent / spec).as_posix()
        norm = os.path.normpath(base).replace("\\", "/")
        for cand in (norm, f"{norm}.ts", f"{norm}.tsx", f"{norm}.js", f"{norm}.mjs", f"{norm}.mts", f"{norm}/index.ts", f"{norm}/index.js"):
            if cand in all_files:
                return f"file:{cand}"
    return f"mod:{spec}"


def extract_polyglot_and_configs(repo: Path) -> list[Observation]:
    import concurrent.futures

    all_files: set[str] = set()
    poly_files: list[Path] = []
    cfg_files: list[Path] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in files:
            p = Path(root) / fn
            rel = p.relative_to(repo).as_posix()
            all_files.add(rel)
            if p.suffix in POLYGLOT_EXTS:
                poly_files.append(p)
            elif p.suffix in {".json", ".yml", ".yaml"} or fn in {"pyproject.toml", "package.json", "constitution.json"}:
                cfg_files.append(p)

    def scan_poly(p: Path) -> list[Observation]:
        rel = p.relative_to(repo).as_posix()
        fnode = f"file:{rel}"
        raw = p.read_bytes()
        fhash = sha256_bytes(raw)
        text = raw.decode("utf-8", errors="replace")
        out: list[Observation] = []
        is_test = _is_test_rel(rel) or ".test." in p.name or ".spec." in p.name
        if is_test:
            out.append(Observation(fnode, "is_test", "true", rel, 1, fhash, "poly_scan", {}))

        imp_re = C_INCLUDE_RE if p.suffix in {".c", ".h", ".cpp"} else TS_IMPORT_RE
        for m in imp_re.finditer(text):
            spec = m.group(1)
            target = _resolve_rel_import(rel, spec, all_files)
            if target != fnode:
                ln = text.count("\n", 0, m.start()) + 1
                out.append(Observation(fnode, "imports", target, rel, ln, fhash, "poly_scan", {"raw": spec}))
                if is_test and target.startswith("file:"):
                    out.append(Observation(fnode, "test_covers", target, rel, ln, fhash, "poly_scan", {}))

        for m in DEF_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "contains", f"sym:{rel}::{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in DYN_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "dynamic_op", f"op:{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in IO_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "io_boundary", f"io:{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in BRIDGE_RE.finditer(text):
            ref = m.group(1).lstrip("./")
            if ref in all_files and ref != rel:
                ln = text.count("\n", 0, m.start()) + 1
                out.append(Observation(fnode, "bridges_to", f"file:{ref}", rel, ln, fhash, "poly_scan", {}))
        return out

    obs: list[Observation] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, (os.cpu_count() or 4) * 2)) as pool:
        for chunk in pool.map(scan_poly, poly_files):
            obs.extend(chunk)

    # Config / Manifest / Constitutional constraints
    for p in cfg_files:
        rel = p.relative_to(repo).as_posix()
        fnode = f"file:{rel}"
        raw = p.read_bytes()
        fhash = sha256_bytes(raw)
        if p.name == "package.json":
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
                for sname, cmd in (data.get("scripts") or {}).items():
                    obs.append(Observation(fnode, "script_invokes", f"script:{sname}", rel, 1, fhash, "cfg_scan", {"cmd": str(cmd)[:160]}))
                    for m in BRIDGE_RE.finditer(str(cmd)):
                        ref = m.group(1).lstrip("./")
                        if ref in all_files:
                            obs.append(Observation(fnode, "bridges_to", f"file:{ref}", rel, 1, fhash, "cfg_scan", {"script": sname}))
            except (json.JSONDecodeError, TypeError):
                pass
        elif p.name == "constitution.json":
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
                for k, v in data.items():
                    if isinstance(v, (int, str, bool)) or (isinstance(v, dict) and "max_operational_files" in v):
                        obs.append(Observation(fnode, "constraint", f"{k}={json.dumps(v)[:120]}", rel, 1, fhash, "cfg_scan", {}))
            except (json.JSONDecodeError, TypeError):
                pass
        else:
            obs.append(Observation(fnode, "config_defines", p.suffix.lstrip("."), rel, 1, fhash, "cfg_scan", {}))
    return obs


def extract_git_history(repo: Path, max_commits: int = 200) -> list[Observation]:
    if not (repo / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "log", f"-n{max_commits}", "--name-only", "--pretty=format:===COMMIT:%H"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []

    churn: collections.Counter[str] = collections.Counter()
    co_change: collections.Counter[tuple[str, str]] = collections.Counter()
    cur_files: list[str] = []

    def flush() -> None:
        exts = (".py", ".ts", ".tsx", ".js", ".mjs", ".mts", ".c", ".h", ".java", ".swift", ".go", ".rs", ".json", ".yml", ".yaml")
        uniq = sorted({f for f in cur_files if f.endswith(exts)})
        for f in uniq:
            churn[f] += 1
        # Filter bulk commits (>12 files) to avoid formatting/init noise
        if 2 <= len(uniq) <= 12:
            for i in range(len(uniq)):
                for j in range(i + 1, len(uniq)):
                    co_change[(uniq[i], uniq[j])] += 1

    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("===COMMIT:"):
            flush()
            cur_files = []
        elif line:
            cur_files.append(line.replace("\\", "/"))
    flush()

    obs: list[Observation] = []
    for f, cnt in churn.items():
        obs.append(Observation(f"file:{f}", "churn", f"commits:{cnt}", f, 0, "git_log", "git_history", {"commits": cnt}))
    for (a, b), cnt in co_change.items():
        if cnt >= 2:
            obs.append(Observation(f"file:{a}", "co_changed_with", f"file:{b}", a, 0, "git_log", "git_history", {"count": cnt}))
            obs.append(Observation(f"file:{b}", "co_changed_with", f"file:{a}", b, 0, "git_log", "git_history", {"count": cnt}))
    return obs


POLYGLOT_EXTS = {".ts", ".tsx", ".js", ".mjs", ".mts", ".c", ".h", ".cpp", ".java", ".swift", ".go", ".rs"}
TS_IMPORT_RE = re.compile(r"""(?:import\s+.*?\s+from\s+|import\s*\(\s*|require\s*\(\s*)['"]([^'"]+)['"]""")
C_INCLUDE_RE = re.compile(r"""^\s*#include\s+[<"]([^>"]+)[>"]""", re.M)
DEF_RE = re.compile(r"""^\s*(?:export\s+)?(?:async\s+)?(?:function|class|struct|enum|func|def)\s+([A-Za-z_]\w*)""", re.M)
DYN_RE = re.compile(r"""\b(eval|Function|dlopen|dlsym|execSync|spawn|spawnSync|execFile|Process)\b""")
IO_RE = re.compile(r"""\b(readFile|writeFile|readFileSync|writeFileSync|fetch|sqlite3|open|fopen|URLSession)\b""")
BRIDGE_RE = re.compile(r"""['"]([A-Za-z0-9_./-]+\.(?:py|sh|mjs|ts|c|swift|jar))['"]""")


def _resolve_rel_import(src_rel: str, spec: str, all_files: set[str]) -> str:
    if spec.startswith("."):
        base = (Path(src_rel).parent / spec).as_posix()
        norm = os.path.normpath(base).replace("\\", "/")
        for cand in (norm, f"{norm}.ts", f"{norm}.tsx", f"{norm}.js", f"{norm}.mjs", f"{norm}.mts", f"{norm}/index.ts", f"{norm}/index.js"):
            if cand in all_files:
                return f"file:{cand}"
    return f"mod:{spec}"


def extract_polyglot_and_configs(repo: Path) -> list[Observation]:
    import concurrent.futures

    all_files: set[str] = set()
    poly_files: list[Path] = []
    cfg_files: list[Path] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in files:
            p = Path(root) / fn
            rel = p.relative_to(repo).as_posix()
            all_files.add(rel)
            if p.suffix in POLYGLOT_EXTS:
                poly_files.append(p)
            elif p.suffix in {".json", ".yml", ".yaml"} or fn in {"pyproject.toml", "package.json", "constitution.json"}:
                cfg_files.append(p)

    def scan_poly(p: Path) -> list[Observation]:
        rel = p.relative_to(repo).as_posix()
        fnode = f"file:{rel}"
        raw = p.read_bytes()
        fhash = sha256_bytes(raw)
        text = raw.decode("utf-8", errors="replace")
        out: list[Observation] = []
        is_test = _is_test_rel(rel) or ".test." in p.name or ".spec." in p.name
        if is_test:
            out.append(Observation(fnode, "is_test", "true", rel, 1, fhash, "poly_scan", {}))

        imp_re = C_INCLUDE_RE if p.suffix in {".c", ".h", ".cpp"} else TS_IMPORT_RE
        for m in imp_re.finditer(text):
            spec = m.group(1)
            target = _resolve_rel_import(rel, spec, all_files)
            if target != fnode:
                ln = text.count("\n", 0, m.start()) + 1
                out.append(Observation(fnode, "imports", target, rel, ln, fhash, "poly_scan", {"raw": spec}))
                if is_test and target.startswith("file:"):
                    out.append(Observation(fnode, "test_covers", target, rel, ln, fhash, "poly_scan", {}))

        for m in DEF_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "contains", f"sym:{rel}::{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in DYN_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "dynamic_op", f"op:{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in IO_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            out.append(Observation(fnode, "io_boundary", f"io:{m.group(1)}", rel, ln, fhash, "poly_scan", {}))

        for m in BRIDGE_RE.finditer(text):
            ref = m.group(1).lstrip("./")
            if ref in all_files and ref != rel:
                ln = text.count("\n", 0, m.start()) + 1
                out.append(Observation(fnode, "bridges_to", f"file:{ref}", rel, ln, fhash, "poly_scan", {}))
        return out

    obs: list[Observation] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, (os.cpu_count() or 4) * 2)) as pool:
        for chunk in pool.map(scan_poly, poly_files):
            obs.extend(chunk)

    # Config / Manifest / Constitutional constraints
    for p in cfg_files:
        rel = p.relative_to(repo).as_posix()
        fnode = f"file:{rel}"
        raw = p.read_bytes()
        fhash = sha256_bytes(raw)
        if p.name == "package.json":
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
                for sname, cmd in (data.get("scripts") or {}).items():
                    obs.append(Observation(fnode, "script_invokes", f"script:{sname}", rel, 1, fhash, "cfg_scan", {"cmd": str(cmd)[:160]}))
                    for m in BRIDGE_RE.finditer(str(cmd)):
                        ref = m.group(1).lstrip("./")
                        if ref in all_files:
                            obs.append(Observation(fnode, "bridges_to", f"file:{ref}", rel, 1, fhash, "cfg_scan", {"script": sname}))
            except (json.JSONDecodeError, TypeError):
                pass
        elif p.name == "constitution.json":
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
                for k, v in data.items():
                    if isinstance(v, (int, str, bool)) or (isinstance(v, dict) and "max_operational_files" in v):
                        obs.append(Observation(fnode, "constraint", f"{k}={json.dumps(v)[:120]}", rel, 1, fhash, "cfg_scan", {}))
            except (json.JSONDecodeError, TypeError):
                pass
        else:
            obs.append(Observation(fnode, "config_defines", p.suffix.lstrip("."), rel, 1, fhash, "cfg_scan", {}))
    return obs


# ---------------------------------------------------------------------------
# 3. Composable Computational Inquiry Engine (7 Validated Operators)
# ---------------------------------------------------------------------------

def _row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "subject": r["subject"],
        "relation": r["relation"],
        "object": r["object"],
        "source": r["source"],
        "line": r["line"],
        "meta": json.loads(r["meta_json"]),
    }


def _edges_from_input(store: ObservationStore, step: dict[str, Any], env: dict[str, Any]) -> list[tuple[str, str]]:
    if "input" in step and step["input"] in env:
        rows = env[step["input"]]
        return [(r["subject"], r["object"]) for r in rows if isinstance(r, dict) and "subject" in r and "object" in r]
    rel = step.get("relation", "imports")
    rows = store.conn.execute("SELECT subject, object FROM observations WHERE relation = ?", (rel,)).fetchall()
    return [(r["subject"], r["object"]) for r in rows]


def op_select(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> list[dict[str, Any]]:
    clauses, params = [], []
    for col in ("subject", "relation", "object", "source", "method"):
        if col in step and step[col] is not None:
            clauses.append(f"{col} = ?")
            params.append(str(step[col]))
    if "subject_prefix" in step:
        clauses.append("subject LIKE ?")
        params.append(f"{step['subject_prefix']}%")
    if "object_prefix" in step:
        clauses.append("object LIKE ?")
        params.append(f"{step['object_prefix']}%")
    sql = "SELECT subject, relation, object, source, line, meta_json FROM observations"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    limit = min(int(step.get("limit", 500)), 2000)
    sql += f" LIMIT {limit}"
    return [_row_to_dict(r) for r in store.conn.execute(sql, params).fetchall()]


def op_join(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> list[dict[str, Any]]:
    left = env.get(step["left"], [])
    right = env.get(step["right"], [])
    lk = step.get("left_key", "object")
    rk = step.get("right_key", "subject")
    r_index: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in right:
        if isinstance(r, dict) and rk in r:
            r_index[str(r[rk])].append(r)
    out: list[dict[str, Any]] = []
    for l in left:
        if not isinstance(l, dict) or lk not in l:
            continue
        for r in r_index.get(str(l[lk]), []):
            out.append({
                "subject": l.get("subject"),
                "join_key": l.get(lk),
                "object": r.get("object"),
                "left_rel": l.get("relation"),
                "right_rel": r.get("relation"),
                "source": l.get("source"),
                "line": l.get("line"),
            })
            if len(out) >= 1000:
                return out
    return out


def op_reachable(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> dict[str, Any]:
    edges = _edges_from_input(store, step, env)
    direction = step.get("direction", "forward")
    adj: dict[str, set[str]] = collections.defaultdict(set)
    for u, v in edges:
        if direction == "reverse":
            adj[v].add(u)
        else:
            adj[u].add(v)
    starts = step["start"] if isinstance(step["start"], list) else [step["start"]]
    max_depth = min(int(step.get("max_depth", 10)), 25)
    depth_map: dict[str, int] = {}
    q: collections.deque[tuple[str, int]] = collections.deque()
    for s in starts:
        depth_map[s] = 0
        q.append((s, 0))
    while q:
        cur, d = q.popleft()
        if d >= max_depth:
            continue
        for nxt in sorted(adj.get(cur, ())):
            if nxt not in depth_map:
                depth_map[nxt] = d + 1
                q.append((nxt, d + 1))
    reached = [n for n, d in sorted(depth_map.items(), key=lambda kv: (kv[1], kv[0])) if d > 0]
    return {"start": starts, "direction": direction, "count": len(reached), "nodes": reached, "depth_map": depth_map}


def op_scc(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> dict[str, Any]:
    edges = _edges_from_input(store, step, env)
    adj: dict[str, list[str]] = collections.defaultdict(list)
    nodes: set[str] = set()
    for u, v in edges:
        adj[u].append(v)
        nodes.add(u)
        nodes.add(v)
    # Iterative-safe Tarjan for Python repos
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in adj.get(v, ()):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in adj.get(v, ()):
                sccs.append(sorted(comp))

    sys.setrecursionlimit(max(sys.getrecursionlimit(), len(nodes) + 500))
    for n in sorted(nodes):
        if n not in indices:
            strongconnect(n)
    return {"cycle_count": len(sccs), "components": sccs}


def _extract_set(val: Any, project: str) -> set[str]:
    if isinstance(val, dict) and "nodes" in val:
        return set(val["nodes"])
    if isinstance(val, list):
        out: set[str] = set()
        for item in val:
            if isinstance(item, str):
                out.add(item)
            elif isinstance(item, dict) and project in item:
                out.add(str(item[project]))
        return out
    return set()


def op_intersect(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> dict[str, Any]:
    project = step.get("project", "subject")
    sets = [_extract_set(env.get(name), project) for name in step["inputs"]]
    common = sorted(set.intersection(*sets)) if sets else []
    return {"count": len(common), "nodes": common}


def op_rank(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> list[dict[str, Any]]:
    by = step.get("by", "object")
    top_k = min(int(step.get("top_k", 15)), 100)
    rows = env.get(step["input"], []) if "input" in step else op_select(store, {"relation": step.get("relation", "imports"), "limit": 2000}, env, repo)
    counts: collections.Counter[str] = collections.Counter()
    for r in rows:
        if isinstance(r, dict) and by in r:
            counts[str(r[by])] += 1
    return [{"node": n, "count": c} for n, c in counts.most_common(top_k)]


def op_cut(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> dict[str, Any]:
    """Implementation / blast-radius operator: analyze separating a target node set from the rest."""
    raw_nodes = step["nodes"]
    target_set = _extract_set(env.get(raw_nodes), step.get("project", "subject")) if isinstance(raw_nodes, str) and raw_nodes in env else (set(raw_nodes) if isinstance(raw_nodes, list) else {str(raw_nodes)})
    rel = step.get("relation", "imports")
    rows = store.conn.execute("SELECT subject, object, source, line FROM observations WHERE relation = ?", (rel,)).fetchall()
    inbound = [{"from": r["subject"], "to": r["object"], "at": f"{r['source']}:{r['line']}"} for r in rows if r["object"] in target_set and r["subject"] not in target_set]
    outbound = [{"from": r["subject"], "to": r["object"], "at": f"{r['source']}:{r['line']}"} for r in rows if r["subject"] in target_set and r["object"] not in target_set]

    # Map any sym:file::fn back to file:file for test/churn/risk lookup
    file_set = {f"file:{n[4:].split('::')[0]}" if n.startswith("sym:") else n for n in target_set}
    tests = sorted({
        r["subject"]
        for f in file_set
        for r in store.conn.execute("SELECT subject FROM observations WHERE relation = 'test_covers' AND object = ?", (f,)).fetchall()
    })
    co_changed = sorted({
        r["object"]
        for f in file_set
        for r in store.conn.execute("SELECT object FROM observations WHERE relation = 'co_changed_with' AND subject = ?", (f,)).fetchall()
        if r["object"] not in file_set
    })
    risks = [
        {"subject": r["subject"], "relation": r["relation"], "object": r["object"], "at": f"{r['source']}:{r['line']}"}
        for f in file_set
        for r in store.conn.execute(
            "SELECT subject, relation, object, source, line FROM observations WHERE source = ? AND relation IN ('dynamic_op','catches_broad','high_complexity','io_boundary')",
            (f[5:] if f.startswith("file:") else f,),
        ).fetchall()
    ]
    return {
        "target": sorted(target_set),
        "relation": rel,
        "inbound_count": len(inbound),
        "inbound_edges": inbound[:40],
        "outbound_count": len(outbound),
        "outbound_edges": outbound[:40],
        "covering_tests": tests,
        "co_changed_neighbors": co_changed[:20],
        "boundary_risks_count": len(risks),
        "boundary_risks": risks[:25],
    }


def op_slice(store: ObservationStore, step: dict[str, Any], env: dict[str, Any], repo: Path) -> list[dict[str, Any]]:
    """Extract exact bounded source lines for file:line references."""
    specs = step.get("targets", [])
    radius = min(int(step.get("radius", 12)), 40)
    out: list[dict[str, Any]] = []
    for sp in specs[:8]:
        if isinstance(sp, str) and ":" in sp:
            rel, ln_s = sp.rsplit(":", 1)
            ln = int(ln_s) if ln_s.isdigit() else 1
        elif isinstance(sp, dict):
            rel, ln = str(sp.get("source", "")), int(sp.get("line", 1))
        else:
            continue
        p = (repo / rel).resolve()
        try:
            p.relative_to(repo.resolve())
        except ValueError:
            continue
        if not p.is_file():
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, ln - radius)
        e = min(len(lines), ln + radius)
        snippet = "\n".join(f"{i}: {lines[i-1]}" for i in range(s, e + 1))
        out.append({"source": rel, "range": f"{s}-{e}", "snippet": snippet})
    return out


OPERATORS = {
    "select": op_select,
    "join": op_join,
    "reachable": op_reachable,
    "scc": op_scc,
    "intersect": op_intersect,
    "rank": op_rank,
    "cut": op_cut,
    "slice": op_slice,
}


def execute_inquiry(store: ObservationStore, inquiry: dict[str, Any], repo: Path, round_num: int = 0) -> dict[str, Any]:
    ops = inquiry.get("operations", [])
    if not isinstance(ops, list) or not ops or len(ops) > 15:
        raise ValueError("operations must be a non-empty list of <= 15 steps")
    env: dict[str, Any] = {}
    for idx, step in enumerate(ops):
        op_name = step.get("op")
        if op_name not in OPERATORS:
            raise ValueError(f"Unsupported operator: {op_name}")
        sid = str(step.get("id") or f"step_{idx}")
        env[sid] = OPERATORS[op_name](store, step, env, repo)
    receipt = store.record_inquiry(str(inquiry.get("question", "")), round_num, inquiry, env)
    return {"receipt": receipt, "results": env}


# ---------------------------------------------------------------------------
# 4. Scan, Diff & Bounded Frontier Investigation Loop
# ---------------------------------------------------------------------------

def run_scan(repo: Path, db_path: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    repo = repo.resolve()
    store = ObservationStore(db_path)
    try:
        store.set_meta("repo_path", str(repo))
        store.set_meta("scanned_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
        obs = extract_python_ast(repo) + extract_polyglot_and_configs(repo) + extract_git_history(repo)
        n_obs = store.add_many(obs)
        counts = store.relation_counts()
        internal_imp = op_select(store, {"relation": "imports", "object_prefix": "file:", "limit": 2000}, {}, repo)
        top_fan_in = op_rank(store, {"input": "imp", "by": "object", "top_k": 8}, {"imp": internal_imp}, repo)
        cycles = op_scc(store, {"relation": "imports"}, {}, repo)
        untested = [r["subject"] for r in op_select(store, {"relation": "untested_file", "limit": 50}, {}, repo)]
        risks = {
            "dynamic_ops": counts.get("dynamic_op", 0),
            "broad_excepts": counts.get("catches_broad", 0),
            "high_complexity": counts.get("high_complexity", 0),
            "io_boundaries": counts.get("io_boundary", 0),
        }
        return {
            "db_path": str(db_path),
            "repo": str(repo),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "total_observations": n_obs,
            "relations": counts,
            "top_fan_in": top_fan_in,
            "import_cycles": cycles,
            "untested_files": untested,
            "risk_counts": risks,
        }
    finally:
        store.close()


def run_diff(db1: Path, db2: Path) -> dict[str, Any]:
    c1, c2 = sqlite3.connect(str(db1)), sqlite3.connect(str(db2))
    try:
        s1 = set(c1.execute("SELECT subject, relation, object, source FROM observations").fetchall())
        s2 = set(c2.execute("SELECT subject, relation, object, source FROM observations").fetchall())
        added = sorted(s2 - s1)
        removed = sorted(s1 - s2)
        return {
            "db1": str(db1),
            "db2": str(db2),
            "added_count": len(added),
            "removed_count": len(removed),
            "added_sample": [{"subject": a, "relation": b, "object": c, "source": d} for a, b, c, d in added[:30]],
            "removed_sample": [{"subject": a, "relation": b, "object": c, "source": d} for a, b, c, d in removed[:30]],
        }
    finally:
        c1.close()
        c2.close()


OPERATOR_SCHEMA = """
Available operators (return ONLY valid JSON, no markdown fences):
1. {"id":"...", "op":"select", "relation":"imports|contains|calls|dynamic_op|catches_broad|high_complexity|io_boundary|churn|co_changed_with|test_covers|untested_file", "subject?":"...", "object?":"...", "subject_prefix?":"file:|sym:", "limit?":50}
2. {"id":"...", "op":"join", "left":"<step_id>", "right":"<step_id>", "left_key":"subject|object", "right_key":"subject|object"}
3. {"id":"...", "op":"reachable", "relation?":"imports|calls", "input?":"<step_id>", "start":"file:...|sym:...", "direction":"forward|reverse", "max_depth?":6}
4. {"id":"...", "op":"scc", "relation?":"imports|calls", "input?":"<step_id>"}
5. {"id":"...", "op":"intersect", "inputs":["<step_a>","<step_b>"], "project":"subject|object"}
6. {"id":"...", "op":"rank", "relation?":"imports|calls|dynamic_op|catches_broad", "input?":"<step_id>", "by":"subject|object", "top_k?":10}
7. {"id":"...", "op":"cut", "nodes":["file:..." | "<step_id>"], "relation?":"imports|calls"}
8. {"id":"...", "op":"slice", "targets":["rel/path.py:123", ...], "radius?":12}

Response protocol (choose ONE):
- To run a computation:
  {"kind":"query", "question":"...", "hypothesis_a":"...", "hypothesis_b":"...", "operations":[...]}
- When you have enough verified evidence to conclude:
  {"kind":"conclude", "bottlenecks":[{"node":"...", "constraint_type":"accidental_drag|load_bearing_boundary|hidden_affordance", "evidence":"file:line", "reinterpretation":"..."}], "implementation_plan":[{"step":1, "target":"...", "change":"...", "blast_radius":"...", "verify":"..."}]}
""".strip()


def _extract_json_obj(text: str) -> dict[str, Any]:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("No JSON object found in model output")
    return json.loads(m.group(0))


def _call_frontier(prompt: str, timeout: int = 75) -> str:
    proc = subprocess.run(
        [AGY_EXE, "-p", prompt, "--disable-slash-commands", "--effort", "low"],
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[:300] or f"agy exited {proc.returncode}")
    return proc.stdout.strip()


def run_investigate(repo: Path, goal: str, think: bool, rounds: int, db_path: Path) -> dict[str, Any]:
    scan = run_scan(repo, db_path)
    packet = {
        "goal": goal,
        "scan_summary": scan,
        "operator_schema": OPERATOR_SCHEMA,
    }
    if not think:
        return {"mode": "offline_packet", "db_path": str(db_path), "packet": packet}

    store = ObservationStore(db_path)
    evidence_log: list[dict[str, Any]] = []
    try:
        for r in range(1, rounds + 1):
            final_hint = "THIS IS THE FINAL ROUND: you MUST return kind='conclude' grounded in the evidence collected." if r == rounds else "Prefer kind='query' first to gather exact cut/slice/graph evidence before concluding."
            prompt = (
                "You are a frontier computational investigator directing xray.py (do NOT call tools; emit ONLY raw JSON).\n"
                f"GOAL: {goal}\n"
                f"ROUND: {r}/{rounds}. {final_hint}\n"
                f"SCAN SUMMARY:\n{json.dumps(scan, indent=2)}\n"
                f"PRIOR COMPUTED EVIDENCE:\n{json.dumps(evidence_log, indent=2)[:8000]}\n"
                f"{OPERATOR_SCHEMA}\n"
            )
            t0 = time.perf_counter()
            raw = _call_frontier(prompt)
            dt = round(time.perf_counter() - t0, 2)
            msg = _extract_json_obj(raw)
            kind = msg.get("kind")
            if kind == "conclude":
                receipt = store.record_inquiry(goal, r, {"kind": "conclude"}, msg)
                return {
                    "mode": "frontier_loop",
                    "db_path": str(db_path),
                    "rounds_used": r,
                    "conclusion_receipt": receipt,
                    "conclusion": msg,
                    "evidence_rounds": evidence_log,
                }
            if kind == "query":
                exec_res = execute_inquiry(store, msg, repo, round_num=r)
                evidence_log.append({
                    "round": r,
                    "elapsed_s": dt,
                    "question": msg.get("question", ""),
                    "hypothesis_a": msg.get("hypothesis_a", ""),
                    "hypothesis_b": msg.get("hypothesis_b", ""),
                    "receipt": exec_res["receipt"],
                    "results": exec_res["results"],
                })
            else:
                evidence_log.append({"round": r, "elapsed_s": dt, "error": f"Unknown kind: {kind}"})
        return {
            "mode": "frontier_loop_unresolved",
            "db_path": str(db_path),
            "rounds_used": rounds,
            "evidence_rounds": evidence_log,
        }
    finally:
        store.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="xray.py — zero-dependency computational perception & inquiry engine")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Scan a repository into a fresh SQLite observation DB")
    p_scan.add_argument("repo", type=Path)
    p_scan.add_argument("--db", type=Path, default=None)

    p_q = sub.add_parser("query", help="Execute a structured inquiry JSON against an observation DB")
    p_q.add_argument("db", type=Path)
    p_q.add_argument("--file", type=Path, default=None)
    p_q.add_argument("--json", dest="raw_json", default=None)

    p_diff = sub.add_parser("diff", help="Compare two observation DBs")
    p_diff.add_argument("db1", type=Path)
    p_diff.add_argument("db2", type=Path)

    p_inv = sub.add_parser("investigate", help="Scan + run bounded frontier-directed inquiry loop")
    p_inv.add_argument("repo", type=Path)
    p_inv.add_argument("--goal", required=True)
    p_inv.add_argument("--think", action="store_true")
    p_inv.add_argument("--rounds", type=int, default=3)
    p_inv.add_argument("--db", type=Path, default=None)

    args = ap.parse_args()
    if args.cmd == "scan":
        db = args.db or new_run_db("scan")
        print(json.dumps(run_scan(args.repo, db), indent=2))
    elif args.cmd == "query":
        inquiry = json.loads(args.file.read_text(encoding="utf-8")) if args.file else json.loads(args.raw_json)
        store = ObservationStore(args.db)
        try:
            repo = Path(store.get_meta("repo_path", "."))
            print(json.dumps(execute_inquiry(store, inquiry, repo), indent=2))
        finally:
            store.close()
    elif args.cmd == "diff":
        print(json.dumps(run_diff(args.db1, args.db2), indent=2))
    elif args.cmd == "investigate":
        db = args.db or new_run_db("investigate")
        print(json.dumps(run_investigate(args.repo, args.goal, args.think, args.rounds, db), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
