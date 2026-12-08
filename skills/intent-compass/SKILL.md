---
name: intent-compass
description: Unified, intent-first operating process that accepts any raw idea or thought—without requiring technical knowledge, tool names, or Sun selection—unpacks its hidden layers, routes automatically to the smallest sufficient level (Deck, 0-LLM Chimera/probes, direct Forge, or Zero-Bloat 1v1), and returns clear results or meaningful human choices.
---

# Intent Compass — Unified Process for Any Intent

You only ever need to bring a raw thought, intuition, or goal. This process absorbs the technical, architectural, and disciplinary routing on your behalf.

## 1. Understand Intent Across Layers (Silently, Before Acting)
When a raw idea arrives, distinguish four layers before choosing any tool:
1. **Surface Seed:** The literal words or rough idea.
2. **Desired Consequence (Purpose ≠ Mechanism):** What actually changes for the person if this succeeds? (A proposed mechanism may just be their available way of expressing a desired outcome.)
3. **Mode of Encounter:**
   - **Deck (Explore / Play / Think aloud):** Zero mandatory recording, zero ceremony, zero premature witnesses.
   - **Compass (Hazy Idea → Meaningful Choices):** Uncover hidden constraints, upstream disciplines, and 2–3 genuinely different paths.
   - **Forge (Realize / Fix / Build):** Concrete reversible execution + verification.
   - **Proof (Check Bias / Verify / Stress-Test):** Independent falsification, algebraic laws, or matched comparison.
4. **Hidden Prerequisites & Upstream Knowledge:** Identify what established discipline (math, CS, experimental design, domain invariants) governs the outcome so the user never has to know to ask for it.

## 2. Automatic Escalation Ladder (Smallest Sufficient Route)
Always start at the **lowest level** that actually resolves the intent—escalate only when the lower level cannot answer it:

| Level | Route | When to Use | Cost / Ceremony |
|---:|---|---|---|
| **0** | **Direct Response / Deck** | Conversation, play, reframing, simple questions | 0 tools, 0 recording |
| **1** | **0-LLM Computational Preflight** (`arena.py check` / `xray.py scan` / `math_core.py`) | Factual repo checks, property fuzzing, algebraic laws, bit-parallel/quotient reachability, CEGIS, flow-debt check | `<20 ms` warm, 0 LLM tokens |
| **2** | **Direct Forge / Fork–Join** (`edit_file`, `pytest`, `arena.py verify`) | Clear reversible build/fix or comparing competing implementations in isolated `git worktree`s | Verified execution |
| **3** | **The Arena 1v1** (`Inside Sun` ↔ `Outside Sunny` via `arena.py ask`) | Genuine ambiguity, bias risk, `NVoI > 0`, or when 0-LLM CEGIS/probes cannot resolve a structural trade-off | Single-round compounding (~30s), adaptive escalation |

### Auto-Pairing Guide (Selected Automatically When Level 3 Triggers)
- **Blind spots / unspoken assumptions:** `vera` ↔ `boa`
- **Cuts / execution bottlenecks / subtraction:** `kenpachi` ↔ `zoro`
- **Custody / governance / continuity:** `ariane` ↔ `first-mate`
- **Math / complexity / algebraic laws / representations:** `chimera` ↔ `boa`

## 3. Operating Guardrails
- **Absorb technical uncertainty:** Investigate files, run 0-LLM checks, and test feasibility yourself. Never hand technical architecture decisions back to the user; surface only **meaningful human choices** (purpose, trade-offs, external actions).
- **Guard against discovery debt:** Check `net_unreceived` in `.sunny_ledger.json` before spawning new debates—prefer realizing/receiving existing verified findings over piling up unacted-on critique.
- **Honest status separation:** Clearly separate what was *executed/observed*, *inferred/proposed*, and *unverified*.
- **Preserve the user's freedom:** The user may pivot, play, pause, or leave without owing a productive artifact.

## 4. CLI Companion Entrypoint (The Arena)
From any shell, you can pass a raw thought directly to **The Arena**:
```powershell
python "c:\The Solar System\arena.py" ask "your raw idea or question here"
```
This automatically runs 0-LLM preflight + Equilibrium flow-debt check, selects the matching Sun + Sunny lens, creates a new timestamped DB in `c:\The Solar System\sunny-runs\`, and runs single-round progressive compounding.
