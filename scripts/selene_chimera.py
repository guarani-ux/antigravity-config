#!/usr/bin/env python3
"""
selene_chimera.py — 0-LLM Bilattice-Regulated Falsification (BRF) Kernel.

Implements:
  - Belnap Four-Valued Logic (P, N) bitmasks with extensible universe alignment
  - Exact Join-Semilattice CRDT merge (commutative, associative, idempotent)
  - 3-Arm Pareto dominance (H0 baseline vs H1 proposed vs H2 simpler)
  - Epoch-scoped RCT gate (file_sha -> file_sha', preserving CRDT monotonicity)
  - Domain-agnostic Criticality Regulator (k_eff over U_prev & U_next + separate discovery budget + SCRAM)
  - Atomic immutable VACUUM INTO snapshot publisher + SHA-256 manifest (zero WAL/SHM sync)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BilatticeState:
    """Bit-parallel Belnap L4 state over an ordered universe of observables/invariants."""
    universe: tuple[str, ...]
    pos: int = 0
    neg: int = 0

    @property
    def full_mask(self) -> int:
        return (1 << len(self.universe)) - 1

    def bit(self, name: str) -> int:
        return 1 << self.universe.index(name)

    def with_pos(self, *names: str) -> "BilatticeState":
        m = self.pos
        for n in names:
            m |= self.bit(n)
        return BilatticeState(self.universe, m, self.neg)

    def with_neg(self, *names: str) -> "BilatticeState":
        m = self.neg
        for n in names:
            m |= self.bit(n)
        return BilatticeState(self.universe, self.pos, m)

    def project_to(self, target_universe: tuple[str, ...]) -> "BilatticeState":
        """Re-index this state's (pos, neg) bits onto a superset or aligned target_universe."""
        new_pos, new_neg = 0, 0
        idx_map = {name: i for i, name in enumerate(target_universe)}
        for old_i, name in enumerate(self.universe):
            if name in idx_map:
                new_i = idx_map[name]
                if (self.pos >> old_i) & 1:
                    new_pos |= 1 << new_i
                if (self.neg >> old_i) & 1:
                    new_neg |= 1 << new_i
        return BilatticeState(target_universe, new_pos, new_neg)

    def join(self, other: "BilatticeState") -> "BilatticeState":
        """Exact Join-Semilattice CRDT merge with automatic extensible-universe alignment."""
        if self.universe == other.universe:
            return BilatticeState(self.universe, self.pos | other.pos, self.neg | other.neg)
        merged_u = tuple(sorted(set(self.universe) | set(other.universe)))
        a = self.project_to(merged_u)
        b = other.project_to(merged_u)
        return BilatticeState(merged_u, a.pos | b.pos, a.neg | b.neg)

    def _decode(self, mask: int) -> list[str]:
        return [name for i, name in enumerate(self.universe) if (mask >> i) & 1]

    def pure_gains(self) -> list[str]:
        return self._decode(self.pos & ~self.neg)

    def pure_losses(self) -> list[str]:
        return self._decode(self.neg & ~self.pos)

    def tensions(self) -> list[str]:
        return self._decode(self.pos & self.neg)

    def blind_spots(self) -> list[str]:
        return self._decode(self.full_mask & ~(self.pos | self.neg))

    def dominates(self, other: "BilatticeState") -> bool:
        """True iff self has all of other's positives, no extra negatives, and is strictly better on >= 1 bit."""
        if self.universe != other.universe:
            raise ValueError("Universe mismatch in dominates().")
        superset_pos = (other.pos & ~self.pos) == 0
        subset_neg = (self.neg & ~other.neg) == 0
        strictly_better = (self.pos != other.pos) or (self.neg != other.neg)
        return superset_pos and subset_neg and strictly_better

    def to_dict(self) -> dict[str, Any]:
        return {
            "universe": list(self.universe),
            "pure_gains": self.pure_gains(),
            "pure_losses": self.pure_losses(),
            "tensions": self.tensions(),
            "blind_spots": self.blind_spots(),
            "pos_mask": self.pos,
            "neg_mask": self.neg,
        }


def compare_three_arms(
    universe: tuple[str, ...],
    h0_baseline: BilatticeState,
    h1_proposed: BilatticeState,
    h2_simpler: BilatticeState,
) -> dict[str, Any]:
    """Selene 3-arm counterfactual comparison (Baseline H0 vs Proposed H1 vs Simpler H2) in 0-LLM code."""
    for label, st in (("h0_baseline", h0_baseline), ("h1_proposed", h1_proposed), ("h2_simpler", h2_simpler)):
        if st.universe != universe:
            raise ValueError(f"{label}.universe does not match declared universe.")

    h1_enabled = h1_proposed._decode(h1_proposed.pos & ~h0_baseline.pos)
    h1_foreclosed = h1_proposed._decode(h1_proposed.neg & ~h0_baseline.neg)
    h2_enabled = h2_simpler._decode(h2_simpler.pos & ~h0_baseline.pos)
    h2_foreclosed = h2_simpler._decode(h2_simpler.neg & ~h0_baseline.neg)

    # Check equality before dominance so identical states always classify as DECORATIVE_DIFFERENCE
    h2_dom_h1 = False
    h1_dom_h2 = False
    if h1_proposed.pos == h2_simpler.pos and h1_proposed.neg == h2_simpler.neg:
        verdict = "DECORATIVE_DIFFERENCE: H1 and H2 yield identical observable (P, N) outcomes."
    else:
        h2_dom_h1 = h2_simpler.dominates(h1_proposed)
        h1_dom_h2 = h1_proposed.dominates(h2_simpler)
        if h2_dom_h1:
            verdict = "SIMPLER_DOMINATES: H2 achieves all of H1's gains with strictly fewer losses."
        elif h1_dom_h2:
            verdict = "PROPOSED_DOMINATES: H1 strictly outperforms H2 on observed invariants."
        else:
            verdict = "GENUINE_TRADEOFF: Neither dominates; human choice or discriminating test required."

    combined = h1_proposed.join(h2_simpler)
    return {
        "verdict": verdict,
        "h2_dominates_h1": h2_dom_h1,
        "h1_dominates_h2": h1_dom_h2,
        "h1_delta": {"enabled": h1_enabled, "foreclosed": h1_foreclosed, "state": h1_proposed.to_dict()},
        "h2_delta": {"enabled": h2_enabled, "foreclosed": h2_foreclosed, "state": h2_simpler.to_dict()},
        "joint_tensions": combined.tensions(),
        "next_wave_blind_spots": combined.blind_spots(),
    }


def criticality_step(
    prev_state: BilatticeState,
    next_state: BilatticeState,
    *,
    consecutive_supercritical: int = 0,
    max_discovery_bits: int = 4,
) -> dict[str, Any]:
    """Compute k_eff over intersected prior universe (U_prev & U_next) so valid universe expansion never false-SCRAMs."""
    shared_u = tuple(sorted(set(prev_state.universe) & set(next_state.universe)))
    new_bits = sorted(set(next_state.universe) - set(prev_state.universe))
    p_shared = prev_state.project_to(shared_u)
    n_shared = next_state.project_to(shared_u)

    prev_open = len(p_shared.tensions()) + len(p_shared.blind_spots())
    next_open = len(n_shared.tensions()) + len(n_shared.blind_spots())
    k_eff = round(next_open / max(1, prev_open), 4)
    supercrit_streak = (consecutive_supercritical + 1) if (k_eff >= 1.0 and prev_open > 0) else 0
    discovery_over_budget = len(new_bits) > max_discovery_bits
    scram = (supercrit_streak >= 2) or discovery_over_budget

    return {
        "k_eff": k_eff,
        "prev_open_shared": prev_open,
        "next_open_shared": next_open,
        "new_universe_bits": new_bits,
        "discovery_over_budget": discovery_over_budget,
        "consecutive_supercritical": supercrit_streak,
        "scram": scram,
        "recommended_fanout": 0 if scram else (1 if k_eff >= 1.0 else 2),
    }


def rct_epoch_gate(
    h0_baseline: BilatticeState,
    f1_neg: BilatticeState,
    f2_neg: BilatticeState,
    h_rct_candidate: BilatticeState,
    *,
    old_file_sha: str,
    new_file_sha: str,
) -> dict[str, Any]:
    """Epoch-scoped Reverse Cursed Technique: mint new (P, N) epoch iff composite falsifier passes & dominates H0."""
    if old_file_sha == new_file_sha:
        return {"admitted": False, "reason": "epoch_sha_unchanged_cannot_mutate_in_place"}
    u = tuple(sorted(set(h0_baseline.universe) | set(f1_neg.universe) | set(f2_neg.universe) | set(h_rct_candidate.universe)))
    h0 = h0_baseline.project_to(u)
    n_req = f1_neg.project_to(u).neg | f2_neg.project_to(u).neg
    cand = h_rct_candidate.project_to(u)

    cleared_required_negs = (cand.neg & n_req) == 0
    dom_h0 = cand.dominates(h0)
    admitted = cleared_required_negs and dom_h0
    return {
        "admitted": admitted,
        "old_epoch_sha": old_file_sha,
        "new_epoch_sha": new_file_sha,
        "cleared_required_negatives": cleared_required_negs,
        "dominates_baseline": dom_h0,
        "remaining_tensions": cand.tensions(),
        "status": "EPOCH_ADMITTED" if admitted else "CONTESTED_FAIL_CLOSED",
    }


def verify_crdt_laws(a: BilatticeState, b: BilatticeState, c: BilatticeState) -> dict[str, bool]:
    """Algebraically verify Join-Semilattice laws on the bilattice (including extensible universes)."""
    return {
        "commutative": a.join(b) == b.join(a),
        "associative": a.join(b).join(c) == a.join(b.join(c)),
        "idempotent": a.join(a) == a,
    }


def publish_vacuum_snapshot(db_path: Path, out_snapshot: Path) -> dict[str, str]:
    """Atomically publish an immutable VACUUM INTO SQLite snapshot + SHA-256 manifest (zero WAL/SHM files)."""
    out_snapshot.parent.mkdir(parents=True, exist_ok=True)
    tmp_snap = out_snapshot.parent / f".tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}.sqlite"
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        escaped = str(tmp_snap).replace("'", "''")
        conn.execute(f"VACUUM INTO '{escaped}'")
    finally:
        conn.close()
    # Verify integrity before atomic publish
    vconn = sqlite3.connect(str(tmp_snap), timeout=10.0)
    try:
        chk = vconn.execute("PRAGMA integrity_check").fetchone()
        if not chk or chk[0] != "ok":
            tmp_snap.unlink(missing_ok=True)
            raise RuntimeError(f"Snapshot integrity_check failed: {chk}")
    finally:
        vconn.close()
    os.replace(str(tmp_snap), str(out_snapshot))
    snap_sha = hashlib.sha256(out_snapshot.read_bytes()).hexdigest()
    return {"snapshot_path": str(out_snapshot), "sha256": snap_sha}


def save_wave_snapshot(db_path: Path, wave_id: str, domain_kind: str, payload: dict[str, Any], backup_to: Path | None = None) -> str:
    """Single-writer SQLite WAL persistence + optional atomic VACUUM INTO snapshot publish."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS waves (
                wave_id TEXT PRIMARY KEY, domain_kind TEXT NOT NULL,
                receipt_sha TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL
            )
        """)
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        conn.execute(
            "INSERT OR REPLACE INTO waves(wave_id, domain_kind, receipt_sha, payload_json, created_at) VALUES (?,?,?,?,?)",
            (wave_id, domain_kind, sha, raw, time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        conn.commit()
    finally:
        conn.close()
    if backup_to is not None:
        publish_vacuum_snapshot(db_path, backup_to)
    return sha


def run_demo() -> dict[str, Any]:
    story_u = ("archive_open", "truth_reachable", "ally_intact", "interpreter_available", "faction_alerted")
    s_h0 = BilatticeState(story_u).with_pos("ally_intact", "interpreter_available")
    s_h1 = BilatticeState(story_u).with_pos("archive_open", "truth_reachable").with_neg("ally_intact", "interpreter_available")
    s_h2 = BilatticeState(story_u).with_pos("ally_intact", "interpreter_available").with_neg("archive_open")
    story_res = compare_three_arms(story_u, s_h0, s_h1, s_h2)

    repo_u = ("export_exit_0", "final_cue_exact", "zero_new_deps", "low_latency", "no_regression")
    r_h0 = BilatticeState(repo_u).with_pos("export_exit_0", "zero_new_deps", "low_latency").with_neg("final_cue_exact")
    r_h1 = BilatticeState(repo_u).with_pos("export_exit_0", "final_cue_exact", "no_regression").with_neg("zero_new_deps", "low_latency")
    r_h2 = BilatticeState(repo_u).with_pos("export_exit_0", "final_cue_exact", "zero_new_deps", "low_latency", "no_regression")
    repo_res = compare_three_arms(repo_u, r_h0, r_h1, r_h2)

    # Extensible universe join + criticality + RCT epoch gate demo
    ext_u = story_u + ("secret_map_found",)
    s_ext = BilatticeState(ext_u).with_pos("archive_open", "ally_intact", "interpreter_available", "secret_map_found")
    crit = criticality_step(s_h0, s_ext)
    rct = rct_epoch_gate(r_h0, r_h0, r_h1, r_h2, old_file_sha="sha_old", new_file_sha="sha_new")
    laws = verify_crdt_laws(s_h0, s_h1, s_ext)
    return {"crdt_laws": laws, "criticality_ext_universe": crit, "rct_epoch": rct, "story_fork": story_res, "repo_media_3arm": repo_res}


def main() -> int:
    ap = argparse.ArgumentParser(description="Selene–Chimera 0-LLM BRF Bilattice Engine.")
    ap.add_argument("--demo", action="store_true", help="Run built-in BRF + CRDT + RCT + criticality proof.")
    ap.add_argument("--db", type=Path, default=None)
    args = ap.parse_args()
    out = run_demo()
    if args.db:
        out["receipt_sha"] = save_wave_snapshot(args.db, f"wave_{time.strftime('%Y%m%d_%H%M%S')}", "demo", out)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
