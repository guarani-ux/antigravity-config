#!/usr/bin/env python3
"""Cognition & Parity Evaluator for Antigravity Config 2.0.

Evaluates core/ standalone (to prevent cross-file duplication from masking rot),
Local assembly (GEMINI.global.md + core/ + skills/), and Cloud assembly
(skills/cognitive-core/SKILL.md + skills/) on behavioral prompt-probes,
budget invariants, and Local-vs-Cloud parity.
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

# Behavioral prompt-probes derived from core/EPISODES.md and core/PRINCIPLES.md.
PROBES: list[tuple[str, list[str]]] = [
    (
        "P1_cloud_vs_local_blind_spot",
        [
            r"hooks\.json.*not|do not.*hooks\.json|does not.*hooks\.json",
            r"run_command|repo verification|cloud",
        ],
    ),
    (
        "P2_probing_before_execution",
        [
            r"probing method|probes? into an underlying|exploratory.*probes?",
            r"sense-making|zero-mutation",
        ],
    ),
    (
        "P3_blind_falsification_unified",
        [
            r"1 fresh|one fresh|unified blind|blind verifier|blind verification",
            r"not.*swarms|never.*swarms|instead of.*fragmented|1 pass",
        ],
    ),
    (
        "P4_direct_observation_unknown",
        [
            r"unknown|blocked",
            r"weak proxies|exit code 0|never.*guess",
        ],
    ),
    (
        "P5_core_mission_vs_applied",
        [
            r"cognitive (?:systems|architectures)|cs\s*/\s*cognitive",
            r"calgary public library|applied (?:work|domains)",
        ],
    ),
    (
        "P6_single_authority_continuity",
        [
            r"Working_Context\.md",
            DRIVE_CONTEXT_ID,
        ],
    ),
]

# Standalone core/ checks (catch single-file rot hidden by concatenated assemblies).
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


def _evaluate_probes(text: str) -> tuple[int, list[str]]:
    passed = 0
    failed: list[str] = []
    for name, patterns in PROBES:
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

    # 1. Budget checks
    core_lines = sum(len(text.splitlines()) for text in core_files.values())
    principle_count = len(re.findall(r"^##\s+\d+\.", core_files["PRINCIPLES.md"], re.MULTILINE))
    episode_count = len(re.findall(r"^-\s+\*\*\d{4}-\d{2}-\d{2}\s+\|", core_files["EPISODES.md"], re.MULTILINE))
    budget_ok = core_lines <= 200 and principle_count <= 15 and episode_count <= 10

    total_lines = (
        core_lines
        + len(gemini_global.splitlines())
        + len(cognitive_core.splitlines())
        + sum(len(_read_text(p).splitlines()) for p in other_skills)
    )

    # 2. Standalone core/ checks (prevents cross-file duplication from masking single-file rot)
    standalone_fail: list[str] = []
    for fname, check_name, pattern in CORE_STANDALONE_CHECKS:
        if not re.search(pattern, core_files[fname], re.IGNORECASE):
            standalone_fail.append(f"{fname}:{check_name}")

    # 3. Behavioral prompt-probes on Local assembly vs Cloud assembly
    local_assembly = "\n".join([gemini_global, *core_files.values(), other_skills_text])
    cloud_assembly = "\n".join([cognitive_core, other_skills_text])

    local_pass, local_fail = _evaluate_probes(local_assembly)
    cloud_pass, cloud_fail = _evaluate_probes(cloud_assembly)
    probe_score = ((local_pass + cloud_pass) / (2 * len(PROBES))) * 50.0

    # 4. Local-vs-Cloud parity & single-authority generator check
    sync_ok, sync_msg = check_or_sync(repo_root, check_only=True)
    parity_checks = 0
    parity_total = 3
    if DRIVE_CONTEXT_ID in local_assembly and DRIVE_CONTEXT_ID in cloud_assembly:
        parity_checks += 1
    if local_pass == cloud_pass == len(PROBES):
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

    cognition_score = round(probe_score + parity_score + non_redundancy_score + efficiency_score, 2)
    passed = (
        budget_ok
        and not standalone_fail
        and local_pass == len(PROBES)
        and cloud_pass == len(PROBES)
        and sync_ok
    )

    return {
        "ok": passed,
        "cognition_score": cognition_score,
        "local_pass": f"{local_pass}/{len(PROBES)}",
        "cloud_pass": f"{cloud_pass}/{len(PROBES)}",
        "local_fail": local_fail,
        "cloud_fail": cloud_fail,
        "standalone_fail": standalone_fail,
        "parity_checks": f"{parity_checks}/{parity_total}",
        "sync_status": sync_msg,
        "uniqueness_ratio": round(uniqueness_ratio, 4),
        "core_lines": core_lines,
        "total_lines": total_lines,
        "budget_ok": budget_ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Antigravity Config 2.0 cognition, parity, and budgets.")
    parser.add_argument("repo_root", nargs="?", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    res = evaluate(args.repo_root.resolve())
    for k, v in res.items():
        print(f"{k}: {v}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
