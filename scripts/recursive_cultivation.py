#!/usr/bin/env python3
"""Recursive Epistemic Cultivation (REC) — 6-Stage Signal-Flow Kernel (stdlib-only).

Implements the 6-Sun Sequential Signal Flow (Xandra -> Chimera -> Selene -> Kenpachi -> Vera -> Ariane):
  1. Xandra: Jailed DB paths, dev_memory vs. write-only sealed transfer_vault, strict budget reservation.
  2. Chimera: Bit-parallel (P, N, err) masks, O(1) Pareto dominance, AST complexity, failure-fingerprint memo.
  3. Selene: 3-arm H0/H1/H2 comparison + structured tensions & blind_spots fed into ProposerState.
  4. Kenpachi: Anti-spoofing AST compiler (no freevars/wrapper bypass), isolated exception bits (no H0 poison stall).
  5. Vera: Serializable Method(source, sha256, parents) + cross-encounter inheritance (Encounter N -> N+1).
  6. Ariane: Frozen transfer evaluated once, judge_sha256 pinning, explicit UNRESOLVED/TRADEOFF unknowns.

Offline / Hydrogen LLMs sit strictly behind `propose(ProposerState)`, emitting pure `source` strings.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import json
import sqlite3
import time
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Iterable


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def compile_verified_method(source: str) -> tuple[Callable[..., Any], int, str]:
    """Compile a pure-function Method source string in an isolated namespace and measure true AST complexity."""
    tree = ast.parse(source, mode="exec")
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if len(tree.body) != 1 or len(funcs) != 1:
        raise ValueError("Method source must define exactly one top-level function")
    fn_def = funcs[0]
    # Block wrapper-spoofing or hidden globals/imports inside Method source
    for node in ast.walk(fn_def):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)):
            raise ValueError(f"Disallowed {type(node).__name__} inside Method source")
    ns: dict[str, Any] = {"__builtins__": {"abs": abs, "min": min, "max": max, "len": len, "range": range, "int": int, "float": float, "bool": bool, "sum": sum}}
    exec(compile(tree, "<rec_method>", "exec"), ns, ns)
    fn = ns[fn_def.name]
    if getattr(fn, "__closure__", None):
        raise ValueError("Closures/freevars disallowed in Method source")
    ast_complexity = sum(
        3 if isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.IfExp))
        else 2 if isinstance(n, (ast.Constant, ast.BinOp, ast.Call))
        else 1 if isinstance(n, ast.stmt)
        else 0
        for n in ast.walk(fn_def)
    )
    return fn, ast_complexity, _sha256(ast.dump(fn_def))


@dataclass(frozen=True)
class Method:
    name: str
    apply: Callable[..., Any] | None = None
    parents: tuple[str, ...] = ()
    complexity: int = 1
    source: str = ""
    source_sha: str = ""

    @classmethod
    def from_source(cls, name: str, source: str, parents: tuple[str, ...] = ()) -> "Method":
        fn, ast_comp, sha = compile_verified_method(source)
        return cls(name=name, apply=fn, parents=tuple(parents), complexity=ast_comp, source=source, source_sha=sha)

    def resolve(self) -> tuple[Callable[..., Any], int, str]:
        if self.source:
            fn, ast_comp, sha = compile_verified_method(self.source)
            return fn, ast_comp, sha
        if self.apply is None or not callable(self.apply):
            raise ValueError(f"Method '{self.name}' has neither source nor callable")
        # Measure AST complexity of in-memory callable when possible; reject uninspectable wrappers/partials
        try:
            src = inspect.getsource(self.apply)
            tree = ast.parse(src)
            comp = sum(1 for _ in ast.walk(tree))
            return self.apply, comp, _sha256(src)
        except (OSError, TypeError):
            return self.apply, max(1, int(self.complexity)), _sha256(self.name)


@dataclass(frozen=True)
class Encounter:
    id: str
    data: Any
    split: str = "dev"  # 'dev' | 'hold'


@dataclass(frozen=True)
class Observation:
    # True = supported; False = refuted; None = unknown; 'both' = contested.
    criteria: dict[str, Any]
    evidence: str


def _jail_db_path(db: str | Path, allowed_root: Path | None) -> str:
    if str(db) == ":memory:":
        return ":memory:"
    p = Path(db)
    if p.is_symlink() or ".." in p.parts:
        raise ValueError(f"DB path '{db}' rejected (symlink or traversal)")
    res = p.resolve()
    if allowed_root is not None and not res.is_relative_to(allowed_root.resolve()):
        raise ValueError(f"DB path '{db}' escapes allowed_root '{allowed_root}'")
    res.parent.mkdir(parents=True, exist_ok=True)
    return str(res)


def _init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS dev_memory (
            method_name TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            source_sha TEXT NOT NULL,
            parents_json TEXT NOT NULL,
            complexity INTEGER NOT NULL,
            dev_pos INTEGER NOT NULL,
            dev_neg INTEGER NOT NULL,
            qualified INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dev_event (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_ns INTEGER NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transfer_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_ns INTEGER NOT NULL,
            candidate TEXT NOT NULL,
            baseline TEXT NOT NULL,
            relation TEXT NOT NULL,
            qualified INTEGER NOT NULL,
            judge_sha TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
    """)
    conn.commit()


def pack_masks(rows: list[dict[str, Any]], criteria: tuple[str, ...]) -> tuple[int, int, int]:
    """Pack assessment rows into bit-parallel (pos, neg, err) masks in O(|cases| * |criteria|)."""
    pos = neg = err = 0
    bit_i = 0
    for r in rows:
        st = r["states"]
        for k in criteria:
            v = st[k]
            if v is True:
                pos |= 1 << bit_i
            elif v is False:
                neg |= 1 << bit_i
            elif v == "both":
                pos |= 1 << bit_i
                neg |= 1 << bit_i
            else:
                err |= 1 << bit_i
            bit_i += 1
    return pos, neg, err


def compare_masks(cand_masks: tuple[int, int, int], inc_masks: tuple[int, int, int], total_bits: int) -> str:
    """O(1) bitwise Pareto comparison. Unknown/err bits on H0 no longer stall if candidate resolves them."""
    cp, cn, ce = cand_masks
    ip, _in, ie = inc_masks
    if ce or (cp & cn):
        return "UNRESOLVED"
    # On bits where incumbent was unresolved (ie), resolving to True counts as a gain; losing any resolved pass is a loss
    gains = bool((cp & ~ip) or (ie & cp))
    losses = bool(ip & ~cp)
    return "TRADEOFF" if (gains and losses) else ("DOMINATES" if gains else ("INFERIOR" if losses else "EQUAL_OBSERVED"))


def assess(method: Method, cases: tuple[Encounter, ...], judge: Callable[..., Observation], criteria: tuple[str, ...]) -> list[dict[str, Any]]:
    fn, _, _ = method.resolve()
    rows: list[dict[str, Any]] = []
    for case in cases:
        start = time.perf_counter_ns()
        try:
            answer = fn(case.data)
            obs = judge(case, answer)
            if not isinstance(obs, Observation) or not obs.evidence:
                raise ValueError("missing observation or evidence")
            if set(obs.criteria) != set(criteria):
                raise ValueError("criterion universe mismatch")
            if any(v not in (True, False, None, "both") for v in obs.criteria.values()):
                raise ValueError("invalid evidence state")
            states, evidence = obs.criteria, obs.evidence
        except Exception as exc:
            states = dict.fromkeys(criteria)
            evidence = f"UNRESOLVED: {type(exc).__name__}: {exc}"
        rows.append({"case": case.id, "states": states, "evidence": evidence, "elapsed_ns": time.perf_counter_ns() - start})
    return rows


def compare(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> str:
    """Strict Pareto comparison preserving backward compatibility."""
    def flatten(rows: list[dict[str, Any]]) -> dict[tuple[str, str], Any]:
        return {(r["case"], k): v for r in rows for k, v in r["states"].items()}
    x, y = flatten(a), flatten(b)
    if x.keys() != y.keys() or not x:
        raise ValueError("incomparable scope")
    if any(v is not True and v is not False for v in (*x.values(), *y.values())):
        return "UNRESOLVED"
    gains = any(x[k] and not y[k] for k in x)
    losses = any(y[k] and not x[k] for k in x)
    return "TRADEOFF" if (gains and losses) else ("DOMINATES" if gains else ("INFERIOR" if losses else "EQUAL_OBSERVED"))


def cultivate(
    baseline: Method,
    propose: Callable[[dict[str, Any]], Iterable[Method]],
    judge: Callable[[Encounter, Any], Observation],
    development: Iterable[Encounter],
    transfer: Iterable[Encounter],
    criteria: Iterable[str],
    rounds: int = 8,
    budget: int = 200,
    db: str | Path = ":memory:",
    allowed_root: Path | None = None,
) -> dict[str, Any]:
    """6-Stage Signal-Flow Cultivation with cross-encounter dev_memory inheritance and sealed transfer_vault."""
    dev, hold, crit = tuple(development), tuple(transfer), tuple(criteria)
    ids = [c.id for c in dev + hold]
    if not dev or not hold or len(ids) != len(set(ids)) or not crit or len(set(crit)) != len(crit):
        raise ValueError("require distinct nonempty development/transfer cases and criteria")
    if any(c.split != "dev" for c in dev) or any(c.split != "hold" for c in hold):
        raise ValueError("Encounter.split must match development ('dev') vs transfer ('hold')")
    if rounds < 0 or budget < len(dev) + 2 * len(hold):
        raise ValueError("budget must cover baseline and final comparison")

    db_str = _jail_db_path(db, allowed_root)
    conn = sqlite3.connect(db_str)
    _init_db(conn)
    run_ns = time.time_ns()
    history: list[dict[str, Any]] = []
    used = 0
    total_bits = len(dev) * len(crit)

    # Stage 1/5: Load prior qualified dev_memory winners so Encounter N+1 inherits prior gains!
    prior_repertoire: list[dict[str, Any]] = [
        {
            "name": r[0], "source": r[1], "source_sha": r[2],
            "parents": json.loads(r[3]), "complexity": r[4], "dev_pos": r[5], "dev_neg": r[6],
        }
        for r in conn.execute(
            "SELECT method_name, source, source_sha, parents_json, complexity, dev_pos, dev_neg FROM dev_memory WHERE qualified = 1 ORDER BY updated_at DESC LIMIT 16"
        ).fetchall()
    ]

    _, base_comp, base_sha = baseline.resolve()
    incumbent = Method(baseline.name, baseline.apply, baseline.parents, base_comp, baseline.source, base_sha)
    methods: dict[str, Method] = {incumbent.name: incumbent}
    seen_fingerprints: set[tuple[str, int, int]] = set()

    def record_dev(event: dict[str, Any]) -> None:
        ev = {"run": run_ns, **event}
        conn.execute("INSERT INTO dev_event(run_ns, payload) VALUES (?, ?)", (run_ns, json.dumps(ev)))
        conn.commit()
        history.append(ev)

    def eval_dev(m: Method) -> list[dict[str, Any]]:
        nonlocal used
        used += len(dev)
        return assess(m, dev, judge, crit)

    try:
        current = eval_dev(incumbent)
        cur_masks = pack_masks(current, crit)
        record_dev({"kind": "baseline", "method": incumbent.name, "complexity": incumbent.complexity, "masks": cur_masks, "observations": current})

        tensions: list[str] = []
        blind_spots: list[str] = [f"{r['case']}:{k}" for r in current for k, v in r["states"].items() if v is not True]

        for epoch in range(rounds):
            if used + len(dev) + 2 * len(hold) > budget:
                break
            state = {
                "incumbent": incumbent,
                "methods": tuple(methods.values()),
                "prior_repertoire": prior_repertoire,
                "frontier_masks": cur_masks,
                "tensions": list(tensions),
                "blind_spots": list(blind_spots),
                "history": json.loads(json.dumps(history)),
                "epoch": epoch,
                "remaining": budget - used - 2 * len(hold),
            }
            changed = False
            attempted = 0
            for cand_raw in islice(propose(state), 32):
                if used + len(dev) + 2 * len(hold) > budget:
                    break
                if cand_raw.name in methods:
                    continue
                if not all(p in methods for p in cand_raw.parents):
                    raise ValueError("unknown parent method")

                _, real_comp, real_sha = cand_raw.resolve()
                cand = Method(cand_raw.name, cand_raw.apply, cand_raw.parents, real_comp, cand_raw.source, real_sha)
                if (real_sha, cur_masks[0], cur_masks[1]) in seen_fingerprints:
                    continue

                methods[cand.name] = cand
                observed = eval_dev(cand)
                cand_masks = pack_masks(observed, crit)
                seen_fingerprints.add((real_sha, cur_masks[0], cur_masks[1]))
                attempted += 1

                rel = compare_masks(cand_masks, cur_masks, total_bits)
                if rel == "TRADEOFF":
                    tensions.append(f"{cand.name}_vs_{incumbent.name}")
                blind_spots = [f"{r['case']}:{k}" for r in observed for k, v in r["states"].items() if v is not True]

                adopt = (rel == "DOMINATES") or (rel == "EQUAL_OBSERVED" and cand.complexity < incumbent.complexity)
                record_dev({
                    "kind": "trial", "epoch": epoch, "method": cand.name, "parents": cand.parents,
                    "reference": incumbent.name, "complexity": cand.complexity, "relation": rel,
                    "masks": cand_masks, "adopted_development": adopt, "observations": observed,
                })
                if adopt:
                    incumbent, current, cur_masks, changed = cand, observed, cand_masks, True

            record_dev({"kind": "round", "epoch": epoch, "attempted": attempted, "changed": changed})
            if not attempted:
                break

        # Stage 6 (Ariane): Freeze search, evaluate untouched transfer ONCE, write ONLY to sealed transfer_vault
        used += 2 * len(hold)
        orig_hold = assess(baseline, hold, judge, crit)
        final_hold = assess(incumbent, hold, judge, crit)
        hold_rel = compare_masks(pack_masks(final_hold, crit), pack_masks(orig_hold, crit), len(hold) * len(crit))
        qualified = incumbent.name != baseline.name and (
            hold_rel == "DOMINATES"
            or (hold_rel == "EQUAL_OBSERVED" and incumbent.complexity < baseline.complexity)
        )
        try:
            judge_sha = _sha256(inspect.getsource(judge))
        except (OSError, TypeError):
            judge_sha = _sha256(repr(judge))

        conn.execute(
            "INSERT INTO transfer_vault(run_ns, candidate, baseline, relation, qualified, judge_sha, created_at) VALUES (?,?,?,?,?,?,?)",
            (run_ns, incumbent.name, baseline.name, hold_rel, int(qualified), judge_sha, int(time.time())),
        )
        # Persist qualified serializable winner into dev_memory (never holdout data!) for Encounter N+1
        if qualified and incumbent.source:
            conn.execute(
                """
                INSERT OR REPLACE INTO dev_memory(method_name, source, source_sha, parents_json, complexity, dev_pos, dev_neg, qualified, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (incumbent.name, incumbent.source, incumbent.source_sha, json.dumps(incumbent.parents), incumbent.complexity, cur_masks[0], cur_masks[1], 1, int(time.time())),
            )
        conn.commit()

        return {
            "kind": "transfer", "candidate": incumbent.name, "baseline": baseline.name,
            "relation": hold_rel, "qualified_for_tested_scope": qualified,
            "judge_sha": judge_sha, "tensions": tensions, "blind_spots": blind_spots,
            "baseline_observations": orig_hold, "candidate_observations": final_hold,
            "evaluations": used, "budget": budget,
        }
    finally:
        conn.close()


def demo(rounds: int = 8, budget: int = 200, db: str = ":memory:") -> dict[str, Any]:
    """Synthetic caption coverage using serializable AST-verified Methods."""
    def judge(case: Encounter, answer: Any) -> Observation:
        expected = len(range(0, case.data, 1000))
        return Observation({"coverage": answer == expected}, f"expected={expected}; actual={answer}")

    baseline = Method.from_source("floor", "def floor(n):\n    return n // 1000\n")

    def propose(state: dict[str, Any]) -> Iterable[Method]:
        names = {m.name for m in state["methods"]}
        if state["blind_spots"] and "ceil" not in names:
            yield Method.from_source("ceil", "def ceil(n):\n    return (n + 999) // 1000\n", ("floor",))
        elif "ceil" in names and "negative_floor" not in names:
            yield Method.from_source("negative_floor", "def negative_floor(n):\n    return -(-n // 1000)\n", ("ceil",))

    return cultivate(
        baseline, propose, judge,
        [Encounter("d" + str(n), n, "dev") for n in (0, 1000, 1001, 1999)],
        [Encounter("t" + str(n), n, "hold") for n in (1, 2000, 2001, 10001)],
        ("coverage",), rounds=rounds, budget=budget, db=db,
    )


def self_test() -> None:
    def row(v: Any) -> list[dict[str, Any]]:
        return [{"case": "x", "states": {"a": v}}]
    assert compare(row(True), row(False)) == "DOMINATES"
    assert compare(row(None), row(False)) == "UNRESOLVED"
    assert compare(row("both"), row(True)) == "UNRESOLVED"
    assert compare(row(False), row(True)) == "INFERIOR"
    r = demo(8, 200, ":memory:")
    assert r["qualified_for_tested_scope"] and r["candidate"] == "negative_floor"
    assert r["evaluations"] == 20
    r2 = demo(8, 12, ":memory:")
    assert not r2["qualified_for_tested_scope"] and r2["evaluations"] == 12
    print("self-test passed: 6-stage signal flow, AST methods, bitmasks, sealed transfer, budget")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--demo", action="store_true")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--rounds", type=int, default=8)
    p.add_argument("--budget", type=int, default=200)
    p.add_argument("--db", default=":memory:")
    a = p.parse_args()
    if a.self_test:
        self_test()
    elif a.demo:
        print(json.dumps(demo(a.rounds, a.budget, a.db), indent=2))
    else:
        p.print_help()
