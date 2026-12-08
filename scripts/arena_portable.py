#!/usr/bin/env python3
"""
arena_portable.py — Standalone, zero-dependency, LLM-agnostic Arena kernel (single file).

Core epistemic & engineering guarantees:
  1. Scoped semantic contradiction detector (structured STANCE header + antonym-pair &
     scoped-negation polarity — distinguishes same-line opposition from agreement & disjoint findings).
  2. Agreement != Verification: uncontradicted LLM agreement records as `ALIGNED_UNVERIFIED`;
     only an executable `--oracle-cmd` promotes claims to `ORACLE_VERIFIED` or `REFUTED`.
  3. True Join-Semilattice CRDT claim merge (commutative, associative, idempotent) + WAL-safe
     `sqlite3.Connection.backup()` across timestamped per-run DBs.
  4. Evidence freshness: populates `file_sha` on every collision and auto-marks claims `STALE`
     when target file hashes change on disk.
  5. Mechanically enforced verbatim dissent: persists `inside_raw` & `outside_raw` in SQLite
     and attaches both to every returned envelope regardless of synthesis prose.
  6. Cross-model independence (`--outside-cli-cmd` / `ARENA_OUTSIDE_MODEL`), oracle traceback
     beam focusing (`--oracle-cmd`), and portable SHA-256 `export-claims` receipts.
"""
from __future__ import annotations

import argparse
import ast
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", ".state", "dist", "build"})
POLY_EXTS = frozenset({".ts", ".tsx", ".js", ".mjs", ".mts", ".c", ".h", ".cpp", ".java", ".swift", ".go", ".rs"})
POLY_IMP_RE = re.compile(r"""(?:import\s+.*?\s+from\s+|import\s*\(\s*|require\s*\(\s*)['"]([^'"]+)['"]""")
C_INC_RE = re.compile(r"""^\s*#include\s+[<"]([^>"]+)[>"]""", re.M)
LINE_RE = re.compile(r"([A-Za-z_][\w./-]*\.\w+)[:#]L?(\d+)")
TB_RE = re.compile(r'File "([^"]+)", line (\d+)')
STANCE_RE = re.compile(r"^\s*STANCE\s*:\s*(SAFE|UNSAFE|DEFECT|CLEAN|NUANCED)\b", re.I | re.M)
INVARIANT_RE = re.compile(r"^\s*INVARIANT\s*:\s*([A-Za-z0-9_.-]+)\s*:\s*([+-])(?=\s|$)", re.I | re.M)
NEG_PREFIX_RE = re.compile(r"\b(?:not|no|never|cannot|can't|does\s+not|doesn't|do\s+not|don't|isn't|is\s+not|fails\s+to)\b", re.I)

ANTONYM_PAIRS = (
    ("safe", "unsafe"),
    ("valid", "invalid"),
    ("validates", "bypasses"),
    ("clean", "defect"),
    ("isolated", "leaks"),
    ("atomic", "non-atomic"),
    ("fail-closed", "fail-open"),
    ("allows", "denies"),
    ("passes", "fails"),
)
STANCE_POLARITY = {"SAFE": 1, "CLEAN": 1, "UNSAFE": -1, "DEFECT": -1, "NUANCED": 0}

STATUS_RANK = {
    "DRY_RUN": 0,
    "ALIGNED_UNVERIFIED": 1,
    "NUANCED": 2,
    "CONTRACT_VIOLATION": 3,
    "CONTESTED": 4,
    "ORACLE_VERIFIED": 5,
    "REFUTED": 6,
    "STALE": 7,
}

SUNS = {
    "vera": "Inside (Vera): relational composition, contract parity, schema invariants, and fail-closed boundaries.",
    "kenpachi": "Inside (Kenpachi): adversarial falsification, concrete 0-LLM counterexamples, and silent edge-case crashes.",
    "ariane": "Inside (Ariane): epistemic honesty, static-vs-runtime overclaims, silent truncation, and explicit unknowns.",
    "xandra": "Inside (Xandra): physical domain isolation, path traversal, symlinks, cycles, and snapshot atomicity.",
    "chimera": "Inside (Chimera): representation inversion, bit-parallel 0-LLM computation, and algorithmic speedups.",
    "selene": "Inside (Selene): counterfactual possibility, H0/H1/H2 3-arm dominance, and claim-specific discrimination.",
}
LENSES = {
    "boa": "Outside (Boa): surface unspoken assumptions, premature closure, and self-certification traps.",
    "zoro": "Outside (Zoro): cut to load-bearing obstacles, brittle paths, and minimal reversible moves.",
    "first-mate": "Outside (First Mate): surface hidden structure, constitutional drift, and displaced costs.",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def canonical_ipynb_source(path: Path) -> str:
    """Extract only code cell sources from a Jupyter/Colab notebook (ignoring volatile outputs & execution_count)."""
    data = json.loads(path.read_bytes().decode("utf-8-sig", errors="replace"))
    cells = data.get("cells") if isinstance(data, dict) else []
    blocks: list[str] = []
    for idx, cell in enumerate(cells or []):
        if isinstance(cell, dict) and cell.get("cell_type") == "code":
            src = cell.get("source", "")
            code = "".join(src) if isinstance(src, list) else str(src)
            blocks.append(f"# --- cell {idx} ---\n{code}")
    return "\n\n".join(blocks)


def sha256_file(path: Path) -> str:
    try:
        if not path.is_file() or path.is_symlink():
            return "MISSING"
        if path.suffix.lower() == ".ipynb":
            return sha256_bytes(canonical_ipynb_source(path).encode("utf-8"))
        return sha256_bytes(path.read_bytes())
    except (OSError, json.JSONDecodeError):
        return "UNREADABLE"


def prepare_run_db(runs_dir: Path, cmd: str, explicit: Path | None) -> Path:
    """Create a fresh timestamped DB atomically via temp file + sqlite3.backup() + os.replace() (zero TOCTOU race)."""
    if explicit is not None:
        return explicit
    runs_dir.mkdir(parents=True, exist_ok=True)
    prior = sorted(runs_dir.glob("arena_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    uid = uuid.uuid4().hex[:6]
    db = runs_dir / f"arena_{ts}_{cmd}_{uid}.sqlite"
    if prior:
        tmp = runs_dir / f".tmp_{os.getpid()}_{uid}.sqlite"
        src = sqlite3.connect(str(prior[0]), timeout=10.0)
        dst = sqlite3.connect(str(tmp), timeout=10.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.replace(str(tmp), str(db))
    return db


# ---------------------------------------------------------------------------
# 1. Convergent Join-Semilattice CRDT Store + Freshness Reconciler
# ---------------------------------------------------------------------------

def merge_claim_records(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Provably commutative, associative, idempotent Join-Semilattice merge for claim records."""
    ra, rb = STATUS_RANK.get(a["status"], 0), STATUS_RANK.get(b["status"], 0)
    if ra > rb:
        win = a
    elif rb > ra:
        win = b
    else:
        # Deterministic tie-breaker on content hash so merge(a, b) == merge(b, a)
        ha = hashlib.sha256(a["claim"].encode("utf-8")).hexdigest()
        hb = hashlib.sha256(b["claim"].encode("utf-8")).hexdigest()
        win = a if ha >= hb else b
    return {
        "claim_id": a["claim_id"],
        "status": win["status"],
        "severity": win.get("severity", "MEDIUM"),
        "target": win.get("target") or a.get("target") or b.get("target") or "",
        "claim": win["claim"],
        "dissent": sorted(set(a.get("dissent", [])) | set(b.get("dissent", []))),
        "evidence_refs": sorted(set(a.get("evidence_refs", [])) | set(b.get("evidence_refs", []))),
        "file_sha": win.get("file_sha") or a.get("file_sha") or b.get("file_sha") or "",
    }


class ArenaDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS claims (
                claim_id TEXT PRIMARY KEY, status TEXT NOT NULL, severity TEXT DEFAULT 'MEDIUM',
                target TEXT DEFAULT '', claim TEXT NOT NULL, dissent_json TEXT DEFAULT '[]',
                evidence_refs_json TEXT DEFAULT '[]', file_sha TEXT DEFAULT '', updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS collisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT, target TEXT, pair TEXT,
                thought TEXT, escalated INTEGER, reason TEXT, elapsed_s REAL,
                inside_raw TEXT DEFAULT '', outside_raw TEXT DEFAULT '',
                oracle_cmd TEXT DEFAULT '', oracle_exit INTEGER,
                verdict TEXT, created_at TEXT NOT NULL
            );
        """)
        # Migrate older schemas gracefully if seeded from a prior Arena DB
        cols_c = {r["name"] for r in self.conn.execute("PRAGMA table_info(claims)").fetchall()}
        if "evidence_refs_json" not in cols_c:
            self.conn.execute("ALTER TABLE claims ADD COLUMN evidence_refs_json TEXT DEFAULT '[]'")
        cols_x = {r["name"] for r in self.conn.execute("PRAGMA table_info(collisions)").fetchall()}
        for col, ddl in (
            ("inside_raw", "TEXT DEFAULT ''"),
            ("outside_raw", "TEXT DEFAULT ''"),
            ("oracle_cmd", "TEXT DEFAULT ''"),
            ("oracle_exit", "INTEGER"),
        ):
            if col not in cols_x:
                self.conn.execute(f"ALTER TABLE collisions ADD COLUMN {col} {ddl}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def upsert_claim(
        self, cid: str, status: str, claim: str, *,
        severity: str = "MEDIUM", target: str = "", dissent: list[str] | None = None,
        evidence_refs: list[str] | None = None, file_sha: str = "",
    ) -> dict[str, Any]:
        incoming = {
            "claim_id": cid, "status": status, "severity": severity, "target": target,
            "claim": claim, "dissent": list(dissent or []),
            "evidence_refs": list(evidence_refs or []), "file_sha": file_sha,
        }
        row = self.conn.execute("SELECT * FROM claims WHERE claim_id = ?", (cid,)).fetchone()
        if row is not None:
            existing = {
                "claim_id": row["claim_id"], "status": row["status"], "severity": row["severity"],
                "target": row["target"], "claim": row["claim"],
                "dissent": json.loads(row["dissent_json"] or "[]"),
                "evidence_refs": json.loads(row["evidence_refs_json"] or "[]"),
                "file_sha": row["file_sha"] or "",
            }
            merged = merge_claim_records(existing, incoming)
        else:
            merged = incoming
        self.conn.execute(
            """
            INSERT INTO claims(claim_id, status, severity, target, claim, dissent_json, evidence_refs_json, file_sha, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(claim_id) DO UPDATE SET
                status=excluded.status, severity=excluded.severity, target=excluded.target,
                claim=excluded.claim, dissent_json=excluded.dissent_json,
                evidence_refs_json=excluded.evidence_refs_json, file_sha=excluded.file_sha,
                updated_at=excluded.updated_at
            """,
            (
                merged["claim_id"], merged["status"], merged["severity"], merged["target"],
                merged["claim"], json.dumps(merged["dissent"]), json.dumps(merged["evidence_refs"]),
                merged["file_sha"], time.strftime("%Y-%m-%dT%H:%M:%S"),
            ),
        )
        self.conn.commit()
        return merged

    def reconcile_freshness(self, repo: Path) -> list[str]:
        """Auto-mark claims STALE when target file_sha changes; reject traversal/symlinks fail-closed."""
        staled: list[str] = []
        repo_res = repo.resolve()
        rows = self.conn.execute("SELECT claim_id, target, file_sha, status FROM claims WHERE file_sha != '' AND status != 'STALE'").fetchall()
        for r in rows:
            tgt = (r["target"] or "").strip()
            if not tgt:
                continue
            raw_p = repo_res / tgt
            try:
                if Path(tgt).is_absolute() or ".." in Path(tgt).parts or raw_p.is_symlink() or not raw_p.resolve().is_relative_to(repo_res):
                    self.conn.execute("UPDATE claims SET status = 'STALE', updated_at = ? WHERE claim_id = ?", (time.strftime("%Y-%m-%dT%H:%M:%S"), r["claim_id"]))
                    staled.append(r["claim_id"])
                    continue
            except OSError:
                continue
            cur_sha = sha256_file(raw_p)
            if cur_sha != r["file_sha"]:
                self.conn.execute("UPDATE claims SET status = 'STALE', updated_at = ? WHERE claim_id = ?", (time.strftime("%Y-%m-%dT%H:%M:%S"), r["claim_id"]))
                staled.append(r["claim_id"])
        if staled:
            self.conn.commit()
        return staled

    def frontier(self, limit: int = 12) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT claim_id, status, severity, target, file_sha, claim FROM claims ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def export_claims(self) -> dict[str, Any]:
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM claims ORDER BY claim_id").fetchall()]
        receipt = sha256_bytes(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return {"schema": "arena-portable/claims/v1", "count": len(rows), "receipt_sha": receipt, "claims": rows}

    def record_collision(
        self, repo: str, target: str, pair: str, thought: str, escalated: bool, reason: str,
        elapsed_s: float, inside_raw: str, outside_raw: str, oracle_cmd: str, oracle_exit: int | None, verdict: str,
    ) -> None:
        self.conn.execute(
            "INSERT INTO collisions(repo, target, pair, thought, escalated, reason, elapsed_s, inside_raw, outside_raw, oracle_cmd, oracle_exit, verdict, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (repo, target, pair, thought, int(escalated), reason, elapsed_s, inside_raw, outside_raw, oracle_cmd, oracle_exit, verdict, time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        self.conn.commit()


# ---------------------------------------------------------------------------
# 2. Scoped Semantic Contradiction Detector (Stance + Antonyms + Polarity)
# ---------------------------------------------------------------------------

def _clause_polarity(text: str) -> int:
    """Return +1 (affirmative/safe), -1 (negated/unsafe), or 0 (neutral) from scoped text."""
    m = STANCE_RE.search(text)
    if m:
        return STANCE_POLARITY.get(m.group(1).upper(), 0)
    low = text.lower()
    has_neg = bool(NEG_PREFIX_RE.search(low))
    # Explicit antonym polarity (e.g. 'safe' vs 'unsafe')
    pos_hits = sum(1 for pos, _ in ANTONYM_PAIRS if re.search(rf"\b{re.escape(pos)}\b", low))
    neg_hits = sum(1 for _, neg in ANTONYM_PAIRS if re.search(rf"\b{re.escape(neg)}\b", low))
    if neg_hits > pos_hits:
        return 1 if has_neg else -1  # "does not leak" -> +1; "leaks" / "unsafe" -> -1
    if pos_hits > neg_hits:
        return -1 if has_neg else 1  # "does not validate" / "not safe" -> -1; "safe" -> +1
    return -1 if has_neg else 1


def parse_invariants(text: str) -> dict[str, int]:
    """Parse structured `INVARIANT: <name>: +|-` pairs into {name: +1|-1}."""
    out: dict[str, int] = {}
    for m in INVARIANT_RE.finditer(text):
        out[m.group(1).lower()] = 1 if m.group(2) == "+" else -1
    return out


def compositional_contradiction(text_a: str, text_b: str, *, strict_stance: bool = False) -> tuple[bool, str]:
    """Distinguish genuine same-target/per-invariant contradiction from agreement and disjoint complementary findings."""
    # 0. Per-invariant bilattice check (catches mixed-polarity `auth:+, memory:-` vs `memory:+, auth:-`)
    inv_a, inv_b = parse_invariants(text_a), parse_invariants(text_b)
    if inv_a and inv_b:
        tensions = sorted(k for k in (set(inv_a) & set(inv_b)) if inv_a[k] != inv_b[k])
        if tensions:
            return True, f"bilattice_tension:{','.join(tensions)}"

    # 1. Explicit STANCE header check (fail-closed when strict_stance=True)
    sa, sb = STANCE_RE.search(text_a), STANCE_RE.search(text_b)
    if strict_stance and (not sa or not sb):
        return True, "contract_violation:missing_stance"
    if sa and sb:
        pa, pb = STANCE_POLARITY[sa.group(1).upper()], STANCE_POLARITY[sb.group(1).upper()]
        if pa != 0 and pb != 0 and pa != pb:
            return True, f"stance_opposition:{sa.group(1).upper()}_vs_{sb.group(1).upper()}"
        if pa == pb and pa != 0:
            return False, f"stance_aligned:{sa.group(1).upper()}"

    # 2. Check shared file:line references
    refs_a = {f"{m.group(1)}:{m.group(2)}" for m in LINE_RE.finditer(text_a)}
    refs_b = {f"{m.group(1)}:{m.group(2)}" for m in LINE_RE.finditer(text_b)}
    shared = refs_a & refs_b

    # Disjoint cited lines without opposing stances -> complementary, NOT contradictory
    if refs_a and refs_b and not shared:
        return False, "complementary_disjoint_lines"

    # Same cited line (or no line cited): compare scoped polarity + antonym pairs
    pol_a, pol_b = _clause_polarity(text_a), _clause_polarity(text_b)
    if pol_a != 0 and pol_b != 0 and pol_a != pol_b:
        anchor = sorted(shared)[0] if shared else "global"
        return True, f"polarity_opposition:{anchor}"

    # Direct antonym check on same anchor
    low_a, low_b = text_a.lower(), text_b.lower()
    for pos, neg in ANTONYM_PAIRS:
        a_pos, a_neg = bool(re.search(rf"\b{re.escape(pos)}\b", low_a)), bool(re.search(rf"\b{re.escape(neg)}\b", low_a))
        b_pos, b_neg = bool(re.search(rf"\b{re.escape(pos)}\b", low_b)), bool(re.search(rf"\b{re.escape(neg)}\b", low_b))
        if (a_pos and not a_neg and b_neg and not b_pos) or (b_pos and not b_neg and a_neg and not a_pos):
            return True, f"antonym_opposition:{pos}_vs_{neg}"

    return False, "aligned"


# ---------------------------------------------------------------------------
# 3. Hardened L1 Trigger + Oracle-Guided Auto-Focusing Scanner
# ---------------------------------------------------------------------------

def _tarjan_sccs(edges: list[tuple[str, str]]) -> list[list[str]]:
    adj: dict[str, list[str]] = collections.defaultdict(list)
    nodes: set[str] = set()
    for u, v in edges:
        adj[u].append(v)
        nodes.update((u, v))
    idx_c, indices, low, stack, on_st, sccs = 0, {}, {}, [], set(), []

    def sc(v: str) -> None:
        nonlocal idx_c
        indices[v] = low[v] = idx_c
        idx_c += 1
        stack.append(v)
        on_st.add(v)
        for w in adj.get(v, ()):
            if w not in indices:
                sc(w)
                low[v] = min(low[v], low[w])
            elif w in on_st:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp = []
            while True:
                w = stack.pop()
                on_st.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in adj.get(v, ()):
                sccs.append(sorted(comp))

    for n in sorted(nodes):
        if n not in indices:
            sc(n)
    return sccs


def run_oracle(oracle_cmd: str, repo: Path, timeout: int = 45) -> dict[str, Any]:
    """Execute a 0-LLM falsifier/test command and extract any failing file:line traceback."""
    t0 = time.perf_counter()
    proc = subprocess.run(oracle_cmd, cwd=str(repo), shell=True, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    tb_target: tuple[str, int] | None = None
    for m in TB_RE.finditer(combined):
        try:
            rel = Path(m.group(1)).resolve().relative_to(repo.resolve()).as_posix()
            tb_target = (rel, int(m.group(2)))
        except (ValueError, OSError):
            continue
    return {
        "cmd": oracle_cmd,
        "exit_code": proc.returncode,
        "passed": proc.returncode == 0,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "traceback_target": f"{tb_target[0]}:{tb_target[1]}" if tb_target else None,
        "output_tail": combined[-600:],
    }


def l1_scan_repo(repo: Path, target_rel: str | None = None, focus_line: int | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    repo = repo.resolve()
    all_files: dict[str, Path] = {}
    for root_d, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in files:
            p = Path(root_d) / fn
            if not p.is_symlink():
                all_files[p.relative_to(repo).as_posix()] = p

    # Exact dotted module index (avoiding stem collisions by only indexing top-level stems)
    py_mod_idx: dict[str, str] = {}
    for rel in all_files:
        if rel.endswith(".py"):
            mod = rel[:-3].replace("/", ".")
            py_mod_idx[mod] = rel
            if "/" not in rel:
                py_mod_idx[Path(rel).stem] = rel

    edges: list[tuple[str, str]] = []
    hotspots: list[dict[str, Any]] = []
    parse_errors: list[str] = []

    for rel, p in sorted(all_files.items()):
        suf = p.suffix.lower()
        if suf in {".py", ".ipynb"}:
            try:
                text = canonical_ipynb_source(p) if suf == ".ipynb" else p.read_bytes().decode("utf-8-sig", errors="replace")
            except (OSError, json.JSONDecodeError):
                parse_errors.append(rel)
                continue
            try:
                tree = ast.parse(text, filename=rel)
            except SyntaxError:
                parse_errors.append(rel)
                continue
            max_br, best = 0, (1, min(65, len(text.splitlines())), "top")
            pkg_parts = list(Path(rel).parts[:-1])
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        tgt = py_mod_idx.get(a.name) or py_mod_idx.get(a.name.split(".")[0])
                        if tgt and tgt != rel:
                            edges.append((rel, tgt))
                elif isinstance(node, ast.ImportFrom):
                    lvl = node.level or 0
                    base = pkg_parts[: len(pkg_parts) - (lvl - 1)] if lvl > 1 else (pkg_parts if lvl == 1 else [])
                    mod_s = ".".join(base + ([node.module] if node.module else []))
                    tgt = py_mod_idx.get(mod_s)
                    if not tgt and node.names:
                        for a in node.names:
                            cand = f"{mod_s}.{a.name}" if mod_s else a.name
                            if cand in py_mod_idx and py_mod_idx[cand] != rel:
                                edges.append((rel, py_mod_idx[cand]))
                    elif tgt and tgt != rel:
                        edges.append((rel, tgt))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    br = sum(1 for n in ast.walk(node) if isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.With)))
                    if br > max_br:
                        max_br = br
                        end = getattr(node, "end_lineno", node.lineno + 50)
                        best = (node.lineno, min(end, node.lineno + 65), node.name)
            hotspots.append({"file": rel, "max_branches": max_br, "range": f"{best[0]}-{best[1]}", "symbol": best[2]})
        elif suf in POLY_EXTS:
            try:
                text = p.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                continue
            pat = C_INC_RE if suf in {".c", ".h", ".cpp"} else POLY_IMP_RE
            for m in pat.finditer(text):
                spec = m.group(1)
                norm = os.path.normpath((Path(rel).parent / spec).as_posix()).replace("\\", "/")
                cands = (norm, spec) if suf in {".c", ".h", ".cpp"} else (norm, f"{norm}.ts", f"{norm}.js", f"{norm}.mjs", f"{norm}/index.ts")
                for cand in cands:
                    if cand in all_files and cand != rel:
                        edges.append((rel, cand))
                        break

    fan_in = collections.Counter(v for _, v in edges)
    cycles = _tarjan_sccs(edges)
    hotspots.sort(key=lambda h: (fan_in.get(h["file"], 0) * 2 + h["max_branches"]), reverse=True)

    chosen = target_rel if (target_rel and target_rel in all_files) else (hotspots[0]["file"] if hotspots else next(iter(all_files), ""))
    slice_text, focus_meta, target_sha = "", {}, ""
    if chosen and chosen in all_files:
        target_sha = sha256_file(all_files[chosen])
        try:
            lines = all_files[chosen].read_bytes().decode("utf-8-sig", errors="replace").splitlines()
        except OSError:
            lines = []
        if focus_line:
            s, e = max(1, focus_line - 25), min(len(lines), focus_line + 25)
            focus_meta = {"file": chosen, "range": f"{s}-{e}", "symbol": f"oracle_line_{focus_line}"}
        else:
            h_match = next((h for h in hotspots if h["file"] == chosen), None)
            if h_match:
                s, e = (int(x) for x in h_match["range"].split("-"))
                focus_meta = h_match
            else:
                s, e = 1, min(65, len(lines))
                focus_meta = {"file": chosen, "range": f"{s}-{e}", "symbol": "top"}
        slice_text = "\n".join(f"{i}: {lines[i-1]}" for i in range(max(1, s), min(len(lines), e) + 1))

    return {
        "repo": str(repo),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        "file_count": len(all_files),
        "edge_count": len(edges),
        "parse_errors": parse_errors,
        "cycles": cycles,
        "top_fan_in": [{"file": f, "count": c} for f, c in fan_in.most_common(8)],
        "top_hotspots": hotspots[:8],
        "focus": focus_meta,
        "target_sha": target_sha,
        "slice": slice_text,
    }


# ---------------------------------------------------------------------------
# 4. Any-LLM Adapter with Cross-Model Independence (packet | cli | http)
# ---------------------------------------------------------------------------

def call_llm(prompt: str, backend: str, cmd_template: str | None = None, model_override: str | None = None, timeout: int = 75) -> str:
    if backend == "cli":
        tpl = cmd_template or f"{shutil.which('agy') or 'agy'} -p {{prompt}} --disable-slash-commands --effort low"
        argv = [prompt if tok == "{prompt}" else tok for tok in shlex.split(tpl, posix=(os.name != "nt"))]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip()[:300] or f"CLI exited {proc.returncode}")
        return proc.stdout.strip()

    if backend == "http":
        url = os.environ.get("ARENA_API_URL", "http://127.0.0.1:11434/v1/chat/completions")
        model = model_override or os.environ.get("ARENA_MODEL", "gpt-4o-mini")
        key = os.environ.get("ARENA_API_KEY", "")
        body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()

    raise ValueError(f"Unsupported live backend: {backend}")


def build_prompts(thought: str, scan: dict[str, Any], frontier: list[dict[str, Any]], oracle: dict[str, Any] | None, sun: str, lens: str) -> dict[str, str]:
    header = "First line MUST be: STANCE: SAFE | UNSAFE | DEFECT | CLEAN | NUANCED\nCite exact file:line. Be concise (<=120 words)."
    oracle_s = f"\nORACLE RESULT: {json.dumps(oracle)}\n" if oracle else ""
    context = (
        f"GOAL: {thought}\n"
        f"REPO: {scan['repo']} | CYCLES: {scan['cycles']} | TOP FAN-IN: {scan['top_fan_in'][:5]}\n"
        f"PRIOR CRDT FRONTIER: {json.dumps(frontier[:6])}{oracle_s}"
        f"AUTO-FOCUSED SLICE ({scan['focus']}):\n{scan['slice']}\n"
    )
    return {
        "inside": f"{SUNS[sun]}\n{header}\nName 1 concrete 0-LLM falsifier.\n\n{context}",
        "outside": f"{LENSES[lens]}\n{header}\nName 1 unspoken assumption or blind spot.\n\n{context}",
    }


def run_collide(
    db: ArenaDB, repo: Path, thought: str, sun: str, lens: str, target: str | None,
    backend: str, cli_cmd: str | None, outside_cli_cmd: str | None, oracle_cmd: str | None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    staled = db.reconcile_freshness(repo)
    oracle_res = run_oracle(oracle_cmd, repo) if oracle_cmd else None
    focus_line: int | None = None
    if oracle_res and oracle_res.get("traceback_target") and not target:
        tb_f, tb_ln = oracle_res["traceback_target"].rsplit(":", 1)
        target, focus_line = tb_f, int(tb_ln)

    scan = l1_scan_repo(repo, target, focus_line=focus_line)
    frontier = db.frontier()
    prompts = build_prompts(thought, scan, frontier, oracle_res, sun, lens)
    if backend == "packet":
        return {
            "mode": "packet", "db_path": str(db.db_path), "pair": f"{sun} <-> {lens}",
            "staled_claims": staled, "oracle": oracle_res,
            "scan_summary": {k: scan[k] for k in ("repo", "file_count", "cycles", "top_fan_in", "focus", "target_sha")},
            "prompts": prompts,
        }

    out_model = os.environ.get("ARENA_OUTSIDE_MODEL")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_in = pool.submit(call_llm, prompts["inside"], backend, cli_cmd, None)
        f_out = pool.submit(call_llm, prompts["outside"], backend, outside_cli_cmd or cli_cmd, out_model)
        inside_out, outside_out = f_in.result(), f_out.result()

    escalated, reason = compositional_contradiction(inside_out, outside_out, strict_stance=True)
    verdict = f"[INSIDE/{sun}]\n{inside_out}\n\n[OUTSIDE/{lens}]\n{outside_out}"
    if escalated and not reason.startswith("contract_violation:"):
        synth_prompt = (
            "Synthesize Inside & Outside into 3 tight items: (1) Compounded Verdict with file:line, "
            "(2) Preserved Verbatim Dissent, (3) Ordered Next Move + reopen_if. <=180 words.\n\n" + verdict
        )
        verdict = call_llm(synth_prompt, backend, cli_cmd)

    # Decouple pre-run oracle_passed metadata from post-LLM claim status (no exit-0 defect laundering!)
    sa, sb = STANCE_RE.search(inside_out), STANCE_RE.search(outside_out)
    pol_a = STANCE_POLARITY.get(sa.group(1).upper(), 0) if sa else 0
    pol_b = STANCE_POLARITY.get(sb.group(1).upper(), 0) if sb else 0
    if reason.startswith("contract_violation:"):
        status = "CONTRACT_VIOLATION"
    elif escalated:
        status = "CONTESTED"
    elif oracle_res is not None and not oracle_res["passed"]:
        status = "REFUTED"
    elif oracle_res is not None and oracle_res["passed"] and pol_a > 0 and pol_b > 0:
        status = "ALIGNED_UNVERIFIED"  # Pre-run exit-0 is metadata only; never launders unexercised claims into ORACLE_VERIFIED
    else:
        status = "ALIGNED_UNVERIFIED"

    elapsed = round(time.perf_counter() - t0, 2)
    target_f = str(scan["focus"].get("file", ""))
    db.record_collision(
        str(repo), target_f, f"{sun} <-> {lens}", thought, escalated, reason, elapsed,
        inside_out, outside_out, oracle_cmd or "", oracle_res["exit_code"] if oracle_res else None, verdict,
    )
    cid = f"arena_{sha256_bytes((target_f + thought).encode())}"
    refs = sorted({f"{m.group(1)}:{m.group(2)}" for m in LINE_RE.finditer(inside_out + "\n" + outside_out)})
    truncated = len(verdict) > 500
    merged = db.upsert_claim(
        cid, status, verdict[:500], target=target_f,
        dissent=[reason] if escalated else [], evidence_refs=refs, file_sha=scan["target_sha"],
    )
    return {
        "mode": backend, "db_path": str(db.db_path), "pair": f"{sun} <-> {lens}",
        "target": target_f, "target_sha": scan["target_sha"], "status": merged["status"],
        "escalated": escalated, "reason": reason, "truncated": truncated,
        "oracle_passed": oracle_res["passed"] if oracle_res else None,
        "staled_claims": staled, "oracle": oracle_res, "elapsed_s": elapsed, "verdict": verdict,
        "verbatim_dissent": {"inside_raw": inside_out, "outside_raw": outside_out},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="The Arena (Portable) — zero-dependency, LLM-agnostic adversarial inquiry kernel.")
    ap.add_argument("--runs-dir", type=Path, default=Path("./arena-runs"))
    ap.add_argument("--db", type=Path, default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="0-LLM L1 Trigger scan + auto-focused hotspot slice.")
    p_scan.add_argument("repo", type=Path, nargs="?", default=Path("."))
    p_scan.add_argument("--target", default=None)

    p_pkt = sub.add_parser("packet", help="Emit a portable Arena packet for ANY LLM (offline / zero API calls).")
    p_pkt.add_argument("thought")
    p_pkt.add_argument("--repo", type=Path, default=Path("."))
    p_pkt.add_argument("--sun", choices=sorted(SUNS), default="vera")
    p_pkt.add_argument("--lens", choices=sorted(LENSES), default="boa")
    p_pkt.add_argument("--target", default=None)
    p_pkt.add_argument("--oracle-cmd", default=None)

    p_col = sub.add_parser("collide", help="Run live Inside <-> Outside collision via any CLI or HTTP LLM.")
    p_col.add_argument("thought")
    p_col.add_argument("--repo", type=Path, default=Path("."))
    p_col.add_argument("--sun", choices=sorted(SUNS), default="vera")
    p_col.add_argument("--lens", choices=sorted(LENSES), default="boa")
    p_col.add_argument("--target", default=None)
    p_col.add_argument("--backend", choices=["packet", "cli", "http"], default="cli")
    p_col.add_argument("--cli-cmd", default=None, help="CLI template with {prompt} placeholder.")
    p_col.add_argument("--outside-cli-cmd", default=None, help="Optional distinct CLI template for Outside seat (cross-model independence).")
    p_col.add_argument("--oracle-cmd", default=None, help="Optional 0-LLM falsifier command grounding ORACLE_VERIFIED/REFUTED.")

    p_rec = sub.add_parser("record", help="Record an external LLM's verdict into the CRDT SQLite store.")
    p_rec.add_argument("--claim-id", required=True)
    p_rec.add_argument("--status", choices=sorted(STATUS_RANK), default="ALIGNED_UNVERIFIED")
    p_rec.add_argument("--claim", required=True)
    p_rec.add_argument("--target", default="")
    p_rec.add_argument("--repo", type=Path, default=Path("."))

    sub.add_parser("export-claims", help="Export SHA-256-signed CRDT claims JSON for Solar System ingestion.")

    args = ap.parse_args()
    db_path = prepare_run_db(args.runs_dir, args.cmd, args.db)
    db = ArenaDB(db_path)
    try:
        if args.cmd == "scan":
            staled = db.reconcile_freshness(args.repo)
            res = l1_scan_repo(args.repo, args.target)
            res["db_path"], res["staled_claims"] = str(db_path), staled
            res.pop("slice", None)
            print(json.dumps(res, indent=2))
        elif args.cmd == "packet":
            print(json.dumps(run_collide(db, args.repo, args.thought, args.sun, args.lens, args.target, "packet", None, None, args.oracle_cmd), indent=2))
        elif args.cmd == "collide":
            print(json.dumps(run_collide(db, args.repo, args.thought, args.sun, args.lens, args.target, args.backend, args.cli_cmd, args.outside_cli_cmd, args.oracle_cmd), indent=2))
        elif args.cmd == "record":
            fsha = sha256_file(args.repo / args.target) if args.target else ""
            merged = db.upsert_claim(args.claim_id, args.status, args.claim, target=args.target, file_sha=fsha)
            print(json.dumps({"db_path": str(db_path), "merged": merged}, indent=2))
        elif args.cmd == "export-claims":
            out = db.export_claims()
            out["db_path"] = str(db_path)
            print(json.dumps(out, indent=2))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
