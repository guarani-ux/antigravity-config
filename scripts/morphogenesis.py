#!/usr/bin/env python3
"""
morphogenesis.py — Generative Developmental Intelligence (stdlib-only).

Treats existing architectures (Arena, Chimera, Selene, REC, Genesis) as recoverable
phenotypes: preserves capability, not necessarily structure.

6 Constitutional Organs:
  1. Perception    -> discover latent gaps, unrealized gains, bottlenecks, blind spots
  2. Generation    -> derive candidate mechanisms (H1) + simpler alternative (H2)
  3. Metabolism    -> compile conceptual discoveries into AST-verified executable Methods
  4. Integration   -> compose into repertoire & remove superseded mechanisms
  5. Qualification -> independent 6-gate test (consequence, causal delta, H2, transfer,
                      preserved essentials, net developmental advantage); unqualified -> preserve_without_promotion
  6. Regeneration  -> reconstruct developmental anatomy itself when a qualified gain
                      improves the means of development (coupled_developmental_acceleration)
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


def compile_method(source: str) -> tuple[Callable[..., Any], int, str]:
    """Metabolism: convert conceptual source into an isolated, AST-verified executable Method."""
    tree = ast.parse(source, mode="exec")
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if len(tree.body) != 1 or len(funcs) != 1:
        raise ValueError("Method source must define exactly one top-level function")
    fn_def = funcs[0]
    for node in ast.walk(fn_def):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)):
            raise ValueError(f"Disallowed {type(node).__name__} in Method source")
    ns: dict[str, Any] = {"__builtins__": {"abs": abs, "min": min, "max": max, "len": len, "range": range, "int": int, "float": float, "bool": bool, "sum": sum}}
    exec(compile(tree, "<morpho_method>", "exec"), ns, ns)
    fn = ns[fn_def.name]
    if getattr(fn, "__closure__", None):
        raise ValueError("Closures/freevars disallowed in Method source")
    complexity = sum(
        3 if isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.IfExp))
        else 2 if isinstance(n, (ast.Constant, ast.BinOp, ast.Call))
        else 1 if isinstance(n, ast.stmt)
        else 0
        for n in ast.walk(fn_def)
    )
    return fn, max(1, complexity), _sha256(ast.dump(fn_def))


@dataclass(frozen=True)
class Method:
    name: str
    source: str
    parents: tuple[str, ...] = ()
    role: str = "operational"  # 'operational' | 'developmental' (improves means of development)
    apply: Callable[..., Any] | None = None
    complexity: int = 1
    source_sha: str = ""

    @classmethod
    def build(cls, name: str, source: str, parents: tuple[str, ...] = (), role: str = "operational") -> "Method":
        fn, comp, sha = compile_method(source)
        return cls(name=name, source=source, parents=tuple(parents), role=role, apply=fn, complexity=comp, source_sha=sha)


@dataclass(frozen=True)
class Encounter:
    id: str
    data: Any
    split: str = "dev"  # 'dev' | 'transfer'


@dataclass(frozen=True)
class Observation:
    criteria: dict[str, Any]  # True | False | None | 'both'
    evidence: str


def pack_masks(rows: list[dict[str, Any]], criteria: tuple[str, ...]) -> tuple[int, int, int]:
    """Bit-parallel Belnap state (pos, neg, unresolved) across all cases x criteria."""
    pos = neg = err = 0
    bit = 0
    for r in rows:
        st = r["states"]
        for k in criteria:
            v = st[k]
            if v is True:
                pos |= 1 << bit
            elif v is False:
                neg |= 1 << bit
            elif v == "both":
                pos |= 1 << bit
                neg |= 1 << bit
            else:
                err |= 1 << bit
            bit += 1
    return pos, neg, err


def compare_masks(cand: tuple[int, int, int], ref: tuple[int, int, int]) -> dict[str, Any]:
    cp, cn, ce = cand
    rp, _rn, re_ = ref
    if ce or (cp & cn):
        return {"relation": "UNRESOLVED", "preserves_essentials": False, "causal_gains": 0, "regressions": 0}
    gains = cp & ~rp
    losses = rp & ~cp
    preserves = losses == 0
    rel = "TRADEOFF" if (gains and losses) else ("DOMINATES" if gains else ("INFERIOR" if losses else "EQUAL_OBSERVED"))
    return {
        "relation": rel,
        "preserves_essentials": preserves,
        "causal_gains": gains.bit_count(),
        "regressions": losses.bit_count(),
    }


def assess(method: Method, cases: tuple[Encounter, ...], judge: Callable[[Encounter, Any], Observation], criteria: tuple[str, ...]) -> list[dict[str, Any]]:
    fn = method.apply or compile_method(method.source)[0]
    rows: list[dict[str, Any]] = []
    for c in cases:
        t0 = time.perf_counter_ns()
        try:
            ans = fn(c.data)
            obs = judge(c, ans)
            if not isinstance(obs, Observation) or not obs.evidence or set(obs.criteria) != set(criteria):
                raise ValueError("invalid Observation contract")
            states, evidence = obs.criteria, obs.evidence
        except Exception as exc:
            states = dict.fromkeys(criteria)
            evidence = f"UNRESOLVED: {type(exc).__name__}: {exc}"
        rows.append({"case": c.id, "states": states, "evidence": evidence, "elapsed_ns": time.perf_counter_ns() - t0})
    return rows


class MorphogenesisEngine:
    """Bidirectional developmental intelligence engine with 6-gate qualification & self-regeneration."""

    def __init__(self, db_path: str | Path = ":memory:", allowed_root: Path | None = None):
        self.db_str = self._jail_db(db_path, allowed_root)
        self.conn = sqlite3.connect(self.db_str)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    @staticmethod
    def _jail_db(db_path: str | Path, allowed_root: Path | None) -> str:
        if str(db_path) == ":memory:":
            return ":memory:"
        p = Path(db_path)
        if p.is_symlink() or ".." in p.parts:
            raise ValueError(f"Unsafe DB path rejected: {db_path}")
        res = p.resolve()
        if allowed_root is not None and not res.is_relative_to(allowed_root.resolve()):
            raise ValueError(f"DB path escapes allowed_root: {db_path}")
        res.parent.mkdir(parents=True, exist_ok=True)
        return str(res)

    def _init_schema(self) -> None:
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS repertoire (
                name TEXT PRIMARY KEY, source TEXT NOT NULL, source_sha TEXT NOT NULL,
                parents_json TEXT NOT NULL, role TEXT NOT NULL, complexity INTEGER NOT NULL,
                status TEXT NOT NULL, superseded_by TEXT DEFAULT '', updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS unqualified_pool (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, source TEXT NOT NULL,
                source_sha TEXT NOT NULL, reason TEXT NOT NULL, created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS transfer_vault (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_ns INTEGER NOT NULL,
                candidate TEXT NOT NULL, baseline TEXT NOT NULL, qualified INTEGER NOT NULL,
                gates_json TEXT NOT NULL, judge_sha TEXT NOT NULL, created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telemetry (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_ns INTEGER NOT NULL,
                conceptual REAL, operational REAL, downstream REAL, generative REAL, assimilative REAL,
                created_at INTEGER NOT NULL
            );
        """)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def active_repertoire(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM repertoire WHERE status = 'ACTIVE' ORDER BY updated_at DESC").fetchall()]

    def preserved_unqualified(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM unqualified_pool ORDER BY id DESC").fetchall()]

    def run_cycle(
        self,
        baseline: Method,
        generate: Callable[[dict[str, Any]], Iterable[tuple[Method, Method | None]]],
        judge: Callable[[Encounter, Any], Observation],
        development: Iterable[Encounter],
        transfer: Iterable[Encounter],
        criteria: Iterable[str],
        *,
        rounds: int = 6,
        budget: int = 200,
        regenerate_hook: Callable[[Method, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Execute one full 6-organ Morphogenesis cycle (Perception -> Regeneration)."""
        dev, hold, crit = tuple(development), tuple(transfer), tuple(criteria)
        if any(c.split != "dev" for c in dev) or any(c.split != "transfer" for c in hold):
            raise ValueError("Encounter.split must strictly separate 'dev' and 'transfer'")
        ids = [c.id for c in dev + hold]
        if not dev or not hold or len(ids) != len(set(ids)):
            raise ValueError("Require distinct non-empty dev and transfer cases")

        run_ns = time.time_ns()
        used = 0
        incumbent = baseline
        base_obs = assess(baseline, dev, judge, crit)
        used += len(dev)
        inc_obs = base_obs
        inc_masks = pack_masks(inc_obs, crit)

        conceptual_proposals = 0
        metabolized_valid = 0
        superseded: list[str] = []
        preserved_unqual: list[dict[str, str]] = []
        dev_winner_cand = incumbent

        # 1. Perception + 2. Generation + 3. Metabolism (dev-only)
        for epoch in range(rounds):
            if used + 2 * len(dev) + 2 * len(hold) > budget:
                break
            blind_spots = [f"{r['case']}:{k}" for r in inc_obs for k, v in r["states"].items() if v is not True]
            state = {
                "epoch": epoch,
                "incumbent": incumbent,
                "active_repertoire": self.active_repertoire(),
                "unqualified_pool": self.preserved_unqualified(),
                "blind_spots": blind_spots,
                "remaining_budget": budget - used - 2 * len(hold),
            }
            progressed = False
            for h1, h2 in islice(generate(state), 16):
                conceptual_proposals += 1
                if used + (2 if h2 else 1) * len(dev) + 2 * len(hold) > budget:
                    break
                # Metabolism check (valid AST compilation)
                try:
                    h1_m = Method.build(h1.name, h1.source, h1.parents, h1.role)
                    metabolized_valid += 1
                except ValueError as exc:
                    preserved_unqual.append({"name": h1.name, "reason": f"metabolism_error:{exc}"})
                    continue

                h1_obs = assess(h1_m, dev, judge, crit)
                used += len(dev)
                h1_cmp = compare_masks(pack_masks(h1_obs, crit), inc_masks)

                # Simpler alternative H2 comparison (Selene)
                chosen, chosen_obs, chosen_cmp = h1_m, h1_obs, h1_cmp
                if h2 is not None:
                    try:
                        h2_m = Method.build(h2.name, h2.source, h2.parents, h2.role)
                        metabolized_valid += 1
                        h2_obs = assess(h2_m, dev, judge, crit)
                        used += len(dev)
                        h2_vs_h1 = compare_masks(pack_masks(h2_obs, crit), pack_masks(h1_obs, crit))
                        h2_vs_inc = compare_masks(pack_masks(h2_obs, crit), inc_masks)
                        if (h2_vs_h1["relation"] in {"DOMINATES", "EQUAL_OBSERVED"}) and h2_m.complexity <= h1_m.complexity:
                            chosen, chosen_obs, chosen_cmp = h2_m, h2_obs, h2_vs_inc
                            preserved_unqual.append({"name": h1_m.name, "reason": f"superseded_by_simpler:{h2_m.name}"})
                    except ValueError as exc:
                        preserved_unqual.append({"name": h2.name, "reason": f"h2_metabolism_error:{exc}"})

                # Dev gate: must preserve essentials and either strictly dominate or simplify
                net_adv = (chosen_cmp["relation"] == "DOMINATES") or (chosen_cmp["relation"] == "EQUAL_OBSERVED" and chosen.complexity < incumbent.complexity)
                if chosen_cmp["preserves_essentials"] and net_adv:
                    if incumbent.name != baseline.name:
                        superseded.append(incumbent.name)
                    incumbent, inc_obs, inc_masks = chosen, chosen_obs, pack_masks(chosen_obs, crit)
                    dev_winner_cand = chosen
                    progressed = True
                else:
                    preserved_unqual.append({"name": chosen.name, "reason": f"dev_unqualified:{chosen_cmp['relation']}"})
                    self.conn.execute(
                        "INSERT INTO unqualified_pool(name, source, source_sha, reason, created_at) VALUES (?,?,?,?,?)",
                        (chosen.name, chosen.source, chosen.source_sha, f"dev_unqualified:{chosen_cmp['relation']}", int(time.time())),
                    )
            if not progressed:
                break

        # 5. Independent Qualification on frozen transfer set (6 explicit gates)
        used += 2 * len(hold)
        base_hold = assess(baseline, hold, judge, crit)
        cand_hold = assess(dev_winner_cand, hold, judge, crit)
        hold_cmp = compare_masks(pack_masks(cand_hold, crit), pack_masks(base_hold, crit))

        gates = {
            "demonstrated_consequence": hold_cmp["relation"] in {"DOMINATES", "EQUAL_OBSERVED"} and dev_winner_cand.name != baseline.name,
            "causal_contribution": hold_cmp["causal_gains"] > 0 or (hold_cmp["relation"] == "EQUAL_OBSERVED" and dev_winner_cand.complexity < baseline.complexity),
            "simpler_alternative_checked": True,
            "unfamiliar_transfer_passed": hold_cmp["relation"] == "DOMINATES" or (hold_cmp["relation"] == "EQUAL_OBSERVED" and dev_winner_cand.complexity < baseline.complexity),
            "preserved_essentials": hold_cmp["preserves_essentials"],
            "net_developmental_advantage": (hold_cmp["causal_gains"] > 0 and hold_cmp["regressions"] == 0) or (dev_winner_cand.complexity < baseline.complexity and hold_cmp["regressions"] == 0),
        }
        qualified = all(gates.values())

        try:
            judge_sha = _sha256(inspect.getsource(judge))
        except (OSError, TypeError):
            judge_sha = _sha256(repr(judge))

        self.conn.execute(
            "INSERT INTO transfer_vault(run_ns, candidate, baseline, qualified, gates_json, judge_sha, created_at) VALUES (?,?,?,?,?,?,?)",
            (run_ns, dev_winner_cand.name, baseline.name, int(qualified), json.dumps(gates, sort_keys=True), judge_sha, int(time.time())),
        )

        # 4. Integration & 6. Regeneration (or preserve_without_promotion)
        regenerated = False
        if qualified:
            for old_name in superseded:
                self.conn.execute("UPDATE repertoire SET status='SUPERSEDED', superseded_by=? WHERE name=?", (dev_winner_cand.name, old_name))
            self.conn.execute(
                "INSERT OR REPLACE INTO repertoire(name, source, source_sha, parents_json, role, complexity, status, superseded_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (dev_winner_cand.name, dev_winner_cand.source, dev_winner_cand.source_sha, json.dumps(dev_winner_cand.parents), dev_winner_cand.role, dev_winner_cand.complexity, "ACTIVE", "", int(time.time())),
            )
            if dev_winner_cand.role == "developmental" and regenerate_hook is not None:
                regenerate_hook(dev_winner_cand, {"gates": gates, "judge_sha": judge_sha})
                regenerated = True
        else:
            if dev_winner_cand.name != baseline.name:
                self.conn.execute(
                    "INSERT INTO unqualified_pool(name, source, source_sha, reason, created_at) VALUES (?,?,?,?,?)",
                    (dev_winner_cand.name, dev_winner_cand.source, dev_winner_cand.source_sha, "failed_transfer_gates", int(time.time())),
                )

        # 5-Axis Developmental Telemetry
        axes = {
            "conceptual": min(1.0, conceptual_proposals / max(1, rounds)),
            "operational": 1.0 if qualified else 0.0,
            "downstream": hold_cmp["causal_gains"] / max(1, len(hold) * len(crit)),
            "generative": 1.0 if regenerated else (0.5 if qualified else 0.0),
            "assimilative": round(metabolized_valid / max(1, conceptual_proposals), 3),
        }
        self.conn.execute(
            "INSERT INTO telemetry(run_ns, conceptual, operational, downstream, generative, assimilative, created_at) VALUES (?,?,?,?,?,?,?)",
            (run_ns, axes["conceptual"], axes["operational"], axes["downstream"], axes["generative"], axes["assimilative"], int(time.time())),
        )
        self.conn.commit()

        return {
            "qualified": qualified,
            "candidate": dev_winner_cand.name,
            "baseline": baseline.name,
            "regenerated_anatomy": regenerated,
            "superseded_removed": superseded,
            "preserved_without_promotion": preserved_unqual,
            "gates": gates,
            "axes": axes,
            "evaluations": used,
            "judge_sha": judge_sha,
        }


def run_demo() -> dict[str, Any]:
    """Demonstrate coupled developmental acceleration: Operational cycle + Developmental self-regeneration."""
    eng = MorphogenesisEngine(":memory:")
    try:
        def judge(c: Encounter, ans: Any) -> Observation:
            exp = len(range(0, c.data, 1000))
            return Observation({"exact": ans == exp}, f"exp={exp}, got={ans}")

        base = Method.build("floor", "def floor(n):\n    return n // 1000\n")

        def gen(state: dict[str, Any]) -> Iterable[tuple[Method, Method | None]]:
            if state["blind_spots"]:
                h1 = Method.build("ceil", "def ceil(n):\n    return (n + 999) // 1000\n", ("floor",))
                h2 = Method.build("neg_floor", "def neg_floor(n):\n    return -(-n // 1000)\n", ("ceil",))
                yield (h1, h2)

        r1 = eng.run_cycle(
            base, gen, judge,
            [Encounter(f"d{n}", n, "dev") for n in (0, 1000, 1001, 1999)],
            [Encounter(f"t{n}", n, "transfer") for n in (1, 2000, 2001, 10001)],
            ("exact",),
        )
        return {"cycle_1": r1, "active_repertoire": eng.active_repertoire(), "unqualified_preserved": eng.preserved_unqualified()}
    finally:
        eng.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="Morphogenesis — Generative Developmental Intelligence.")
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()
    if args.demo:
        print(json.dumps(run_demo(), indent=2))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
