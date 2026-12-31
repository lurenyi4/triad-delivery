# High-Rigor Architecture Direction (Prototype-First & Single-Pass Multi-Model Brainstorm)

> **On-Demand Gate**: Load ONLY in `High-Rigor` mode for irreversible one-way-door decisions (cross-module boundaries, DB/wire contracts, concurrency/lease state machines, auth models, or custom infra). Subagents must not load this file. Pair with [guardrails.md](./guardrails.md) (and any workspace or gitignored `references/local/*.md` stack guardrails).

## 1. Grounding, Repo-Mode & Prototype-First (`$LEDGER_DIR/plan/`)

Set `PLAN_DIR="$LEDGER_DIR/plan"` (already created by `init-worktree.sh`).

1. **Fact-First Clarification & Repo Mode**: Read source, tests, configs, and git history to answer every factual question yourself. Confirm with the user whether the repo is **`greenfield`** (new repository, prefer clean from-scratch optimal design) or **`brownfield`** (existing/production repository, prefer minimal-change & safe ablation to protect prod behavior unless a greenfield redesign pays down high-interest debt enough to justify its blast radius).
2. **Prototype Open Questions Instead of Debating Paper**:
   - Whenever external API behavior, library semantics, lock contention, or UI ergonomics is uncertain, **build a tiny throwaway spike/prototype first** (or 2 competing spikes for precedent-free designs) and record the empirical observation.
   - Revert/delete throwaway spike code cleanly before writing `plan/spec.md`, keeping only verified facts.
3. **Dual-File Anti-Oscillation Notes**:
   - **`plan/spec.md` (Current Direction Only)**: Goal, `repo_mode`, Out-of-Scope, core data shapes & invariants (`Foundational Thinking`), one-way-door contracts, L1/L2/L3 guardrails, empirical acceptance contract & test seams. Update in place; keep concise.
   - **`plan/decision-history.md` (Rejected Routes)**: Record eliminated approaches, the exact premise behind each rejection, and code/spike evidence. Never reopen a rejected route unless empirical proof shows its premise changed.

## 2. Single-Pass Multi-Model Direction Brainstorm (No Plan Review Loop)

Do **not** run multi-round plan-review-and-revise loops on paper documents. Use a single-pass advisory brainstorm to lock the high-level direction, then spend convergence cycles on real code and empirical tests:

1. Generate a zero-anchor `HANDOFF_BRAINSTORM` prompt (containing ONLY Ultimate Goal, `repo_mode`, and workspace path — no pre-drafted Neon proposal that could anchor external advisors; runs workspace nav anti-anchor check before emit):
   - **Step 0.2 Pre-Init (read-only, zero Git mutation before user confirmation)**: `python3 -B "$SKILL_DIR/scripts/triad" prepare-brainstorm --repo "$REPO_DIR" --repo-mode <greenfield|brownfield> --goal "<target>"`
   - **Post-Init / Class A Reframe (auto-tracked for `triad cleanup`)**: `python3 -B "$SKILL_DIR/scripts/triad" prepare-brainstorm --ledger "$LEDGER_DIR"`
2. Under user authorization, dispatch read-only workspace-confined **Claude Opus (`xhigh`)** and **Codex / GPT (`persistent`)** in parallel with `HANDOFF_BRAINSTORM` to collect independent high-level direction proposals (each weighing the greenfield from-scratch ideal against brownfield minimal-change/ablation and one-way-door risks).
3. **Neon Synthesis & Single User Confirmation**: Neon reconciles all three perspectives (Neon + Opus + Codex) against source truth, discards ungrounded abstractions, and presents one concise high-level direction (or 2–3 neutral options if a real trade-off exists) for the user to confirm once.
4. Once confirmed, run `triad init` (recording `plan/spec.md` & `plan/decision-history.md` under `$LEDGER_DIR/plan/`), update `$ALLOWED_FILES_FILE`, and proceed directly to Step 1 implementation.
