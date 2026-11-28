#!/usr/bin/env python3
"""Deterministic Structural, Parity & Invariant Evaluator for Antigravity Config 2.0.

Does NOT claim to measure live LLM reasoning (use isolated blind subagent
trials for behavioral A/B testing). Instead, enforces:
1. Budget invariants (<=200 core lines, <=15 principles, <=10 episodes).
2. Systematic derivation: every Principle in core/PRINCIPLES.md and every
   Episode in core/EPISODES.md must map to a registered invariant (no silent gaps).
3. Standalone core/ integrity (prevents cross-file duplication from masking rot).
4. Local-vs-Cloud assembly parity + single-authority sync_cloud_core check.
5. Honest structural_score (line efficiency + 6-gram non-redundancy + parity).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sync_cloud_core import check_or_sync

DRIVE_CONTEXT_ID = "12ZxPyzHTLaxiZGei8yCfSSO8Z86AKkLk"

# Systematic 1-to-1 mapping from core/PRINCIPLES.md (by principle number)
PRINCIPLE_INVARIANTS: dict[str, list[str]] = {
    "1": [r"probing before execution|probes? into an underlying", r"sense-making|literal-spec collapse"],
    "2": [r"bitter lesson|harness bloat", r"deterministic code"],
    "3": [r"direct observation|weak proxies", r"unknown"],
    "4": [r"domain invariants", r"3[–-]5 non-negotiable"],
    "5": [r"load-bearing runtime verification", r"blind (?:falsification|verification|verifier)"],
    "6": [r"budgeted consolidation|musubi", r"200"],
}

# Systematic 1-to-1 mapping from core/EPISODES.md (by episode title substring)
EPISODE_INVARIANTS: dict[str, list[str]] = {
    "Cloud-vs-Local Execution Blind Spot": [r"hooks\.json", r"cloud"],
    "Literal-Spec Collapse & Patchwork Trap": [r"probing method", r"sense-making"],
    "Blind Falsification Over Self-Review": [r"blind", r"1 pass|one fresh"],
}

# Identity & continuity invariants across Local and Cloud assemblies
IDENTITY_INVARIANTS: list[tuple[str, list[str]]] = [
    ("core_mission_vs_applied", [r"cognitive (?:systems|architectures)|cs\s*/\s*cognitive", r"calgary public library|applied (?:work|domains)"]),
    ("no_brainstorm_mirror", [r"mirror brainstorms"]),
    ("inspect_across_levels", [r"above,\s*below,\s*and\s*across"]),
    ("single_authority_continuity", [r"Working_Context\.md", DRIVE_CONTEXT_ID]),
]

# Standalone core/ checks (catch single-file rot hidden by concatenated assemblies)
CORE_STANDALONE_CHECKS: list[tuple[str, str, str]] = [
    ("IDENTITY.md", "probing_sense_making", r"sense-making"),
    ("IDENTITY.md", "no_brainstorm_mirror", r"mirror brainstorms"),
    ("IDENTITY.md", "inspect_across_levels", r"above,\s*below,\s*and\s*across"),
    ("PRINCIPLES.md", "unknown_boundary", r"unknown"),
    ("PRINCIPLES.md", "load_bearing_verification", r"load-bearing"),
    ("EPISODES.md", "cloud_vs_local", r"hooks\.json"),
]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _ngrams(text: str, n: int = 6) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9_./-]+", text.lower())
    if len(words) < n:
        return set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _evaluate_invariants(text: str, invariants: list[tuple[str, list[str]]]) -> tuple[int, list[str]]:
    passed = 0
    failed: list[str] = []
    for name, patterns in invariants:
        if all(re.search(pat, text, re.IGNORECASE) for pat in patterns):
            passed += 1
        else:
            failed.append(name)
    return passed, failed


def evaluate(repo_root: Path) -> dict[str, object]:
    core_dir = repo_root / "core"
    core_files = {
        "IDENTITY.md": _read_text(core_dir / "IDENTITY.md"),
        "PRINCIPLES.md": _read_text(core_dir / "PRINCIPLES.md"),
        "EPISODES.md": _read_text(core_dir / "EPISODES.md"),
    }
    gemini_global = _read_text(repo_root / "GEMINI.global.md")
    cognitive_core = _read_text(repo_root / "skills" / "cognitive-core" / "SKILL.md")

    other_skills = [
        p for p in sorted((repo_root / "skills").rglob("SKILL.md"))
        if p.parent.name != "cognitive-core"
    ]
    other_skills_text = "\n".join(_read_text(p) for p in other_skills)

    # 1. Budget & systematic coverage checks
    core_lines = sum(len(text.splitlines()) for text in core_files.values())
    principle_nums = re.findall(r"^##\s+(\d+)\.", core_files["PRINCIPLES.md"], re.MULTILINE)
    episode_titles = re.findall(r"^-\s+\*\*\d{4}-\d{2}-\d{2}\s+\|\s+([^`*]+?)\s*(?:`\[[^\]]+\]`\s*)?\*\*:", core_files["EPISODES.md"], re.MULTILINE)
    budget_ok = core_lines <= 200 and len(principle_nums) <= 15 and len(episode_titles) <= 10

    uncovered_principles = [n for n in principle_nums if n not in PRINCIPLE_INVARIANTS]
    uncovered_episodes = [
        t.strip() for t in episode_titles
        if not any(key in t for key in EPISODE_INVARIANTS)
    ]

    total_lines = (
        core_lines
        + len(gemini_global.splitlines())
        + len(cognitive_core.splitlines())
        + sum(len(_read_text(p).splitlines()) for p in other_skills)
    )

    # 2. Standalone core/ checks
    standalone_fail: list[str] = []
    for fname, check_name, pattern in CORE_STANDALONE_CHECKS:
        if not re.search(pattern, core_files[fname], re.IGNORECASE):
            standalone_fail.append(f"{fname}:{check_name}")

    # 3. Combined invariant suite across Local and Cloud assemblies
    all_invariants: list[tuple[str, list[str]]] = (
        [(f"P{k}", pats) for k, pats in PRINCIPLE_INVARIANTS.items()]
        + [(f"E:{k}", pats) for k, pats in EPISODE_INVARIANTS.items()]
        + IDENTITY_INVARIANTS
    )
    local_assembly = "\n".join([gemini_global, *core_files.values(), other_skills_text])
    cloud_assembly = "\n".join([cognitive_core, other_skills_text])

    local_pass, local_fail = _evaluate_invariants(local_assembly, all_invariants)
    cloud_pass, cloud_fail = _evaluate_invariants(cloud_assembly, all_invariants)
    inv_total = len(all_invariants)
    invariant_score = ((local_pass + cloud_pass) / (2 * inv_total)) * 50.0

    # 4. Local-vs-Cloud parity & single-authority generator check
    sync_ok, sync_msg = check_or_sync(repo_root, check_only=True)
    parity_checks = 0
    parity_total = 3
    if DRIVE_CONTEXT_ID in local_assembly and DRIVE_CONTEXT_ID in cloud_assembly:
        parity_checks += 1
    if local_pass == cloud_pass == inv_total:
        parity_checks += 1
    if sync_ok:
        parity_checks += 1
    parity_score = (parity_checks / parity_total) * 20.0

    # 5. Cross-file non-redundancy (6-gram overlap across hand-authored files)
    authored_docs = [*core_files.values(), gemini_global] + [_read_text(p) for p in other_skills]
    doc_grams = [_ngrams(d) for d in authored_docs if d.strip()]
    total_grams = sum(len(g) for g in doc_grams)
    union_grams: set[tuple[str, ...]] = set()
    for g in doc_grams:
        union_grams |= g
    uniqueness_ratio = (len(union_grams) / total_grams) if total_grams else 1.0
    non_redundancy_score = uniqueness_ratio * 15.0

    # 6. Budget efficiency
    if not budget_ok:
        efficiency_score = 0.0
    else:
        efficiency_score = max(0.0, min(15.0, 15.0 - ((total_lines - 140) / 160.0) * 7.5))

    structural_score = round(invariant_score + parity_score + non_redundancy_score + efficiency_score, 2)
    passed = (
        budget_ok
        and not uncovered_principles
        and not uncovered_episodes
        and not standalone_fail
        and local_pass == inv_total
        and cloud_pass == inv_total
        and sync_ok
    )

    return {
        "ok": passed,
        "structural_score": structural_score,
        "local_pass": f"{local_pass}/{inv_total}",
        "cloud_pass": f"{cloud_pass}/{inv_total}",
        "local_fail": local_fail,
        "cloud_fail": cloud_fail,
        "uncovered_principles": uncovered_principles,
        "uncovered_episodes": uncovered_episodes,
        "standalone_fail": standalone_fail,
        "parity_checks": f"{parity_checks}/{parity_total}",
        "sync_status": sync_msg,
        "uniqueness_ratio": round(uniqueness_ratio, 4),
        "core_lines": core_lines,
        "total_lines": total_lines,
        "budget_ok": budget_ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Antigravity Config 2.0 structural parity, coverage, and budgets.")
    parser.add_argument("repo_root", nargs="?", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    res = evaluate(args.repo_root.resolve())
    for k, v in res.items():
        print(f"{k}: {v}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
