---
name: triad-delivery
description: Empirical delivery workflow for Neon Main Controller (Step 0 repo-mode/brainstorm, AI-Ready workspace, unit+E2E gate, Goal-First Ontology CR, External QA, zero-anchor external handoff).
---

# Triad Delivery

> **Caller Gate**: Outer Main Controller ONLY (`Gemini 4 Neon`, `ROLE: MAIN_CONTROLLER`). Subagents/`ROLE: READ_ONLY_*`: handoff only (0 children). Never nested controller CLI; RO Opus `xhigh`/Codex CLIs only if user-authorized, zero-anchored.

## 0. Tracks & Refs

- **Tracks**: **0** Read-only · **1** *(default)* Scoped fix · **2** Cross-module refactor, lock/auth/state/contract change, bare repo (+ [architecture-plan](./references/architecture-plan.md) & L3).
- **Refs**: [principles](./references/principles.md) · [guardrails](./references/guardrails.md) · [circuit-breaker](./references/circuit-breaker.md) *(Controller)* · `references/local/*.md`.

## 1. Core Rules & CLI (`python3 -B $SKILL_DIR/scripts/triad`, POSIX/Win)

1. **Neon P0/P1 Gate**: Code/fix directly (`research` scouts). Filter via **Source-Truth** + **ROI**; fix ONLY **Neon-confirmed P0/P1** (incl. core `[pre-existing]`; update `$ALLOWED_FILES_FILE`). Reject `minor`/`nit` with evidence.
2. **CLI Gates** (`--ledger "$LEDGER_DIR"`, `--help`; 0 API): Scope, hygiene, `--e2e`/`--qa`, leaks & RO (`exit 3` taint -> HALT; `exit 4` hook -> rerun Step 2+3).
3. **Language**: User & Neon prose/`Not checked:` in Simplified Chinese; external handoffs in English (keep tokens).

## 2. 5-Step Delivery Loop

### Step 0: Ground, Repo-Mode, Brainstorm & Hard Pause
1. **Ground**: Read source/tests/configs/`git log`/`blame`; repro bugs first (unreproducible -> stop).
2. **Repo-Mode, Direction & STOP**: Ask `greenfield` (new) vs `brownfield` (prod). Track 2: optional **single-pass** RO Opus `xhigh`+Codex (`prepare-brainstorm --repo "$REPO_DIR" --repo-mode <mode> [--goal "<t>"]`, zero-anchor) -> Neon synthesizes once (no plan loop). Restate in ZH: baseline, repo mode, flows, unit/E2E, External QA, Out of Scope, neutral options (no pre-select). **Wait.**
3. **Init**: `triad init "$REPO_DIR" "$TASK_SLUG" [--repo-mode greenfield|brownfield] [--goal "<t>"] [--tier ...] [--branch ...]` (`QA_SKILL`), `verify --repro`, fill `$ALLOWED_FILES_FILE`.

### Step 1: Code, AI-Ready Workspace & Tests ([guardrails.md §2–3](./references/guardrails.md))
Code, L1/L2, **unit** (logic/errors/mocks) & **core E2E** (`CORE_NORMAL`, stable env) in `$ALLOWED_FILES_FILE`. Keep worktree **AI-Ready** (neutral index + `TARGET.md`/`GOAL.md`; no pass banners — `diff-hygiene.py`). **Ban**: no tests for test scripts/fixtures.

### Step 2: Hygiene, Self-Proof & Lock (BEFORE CR)
1. `triad pre-build`; strip comments (`/no-comments`; `git blame` before dropping `IMPORTANT`).
2. Unit (`verify --name <l> -- <cmd>`) + **core E2E** (`verify --e2e --name <l> -- <cmd>`). Staging: L1 + `--defer-e2e-to-qa` (blocks `commit` until `--qa VERIFIED`).
3. `triad post-build` (auto in `prepare-cr`): hygiene & `>=1` `VERIFIED` `--e2e` (or `--defer-e2e-to-qa`/`--allow-no-e2e`).

### Step 3: Native Neon Blind CR (Fresh Blank-Context & Goal-First)
1. `triad prepare-cr [--goal "<t>"]` (`GOAL_SOURCE=missing` -> set `--goal` or `TARGET.md`/`GOAL.md`; emits `HANDOFF_EXTERNAL_GOAL`). Fill `STAGE_1_FOCUSED`, `check-handoff`.
2. **Dispatch in ONE turn** — fresh `invoke_subagent(TypeName="research", Model="inherit")` (0 history):
   - **R1 (2-way)**: `INITIAL_FULL` + `ONTOLOGY_AUDIT` (repo-only, goal-first, greenfield vs ablation).
   - **R2+/post-GPT (3-way)**: `STAGE_1_FOCUSED` + `STAGE_2_FULL` + fresh `ONTOLOGY_AUDIT` (drift, workarounds, greenfield vs ablation).
3. Run `triad verify-ro`.

### Step 4: Convergence, External QA, External Handoff & Breaker
- **Neon Loop**: Real P0/P1 -> `circuit-breaker.md §1` -> `snapshot-pre-fix` -> fix -> **Step 2+3 (3-way)**. Auto-continue Class B (`--local-closing`); **HALT** on Class A/C or 5-round checkpoints (R5/R10...).
- **External QA**: Frozen `REVIEWED_TREE` (Step 1–2 tests as input; `TRIAD_QA_SKILL`). Run & record (`verify --qa --record-only --name <l> --tree <SHA> --status <VERIFIED|NOT_VERIFIED|INCONCLUSIVE> --summary <s>`, RO `exit 3`, locks `qa_required`); bug -> `NOT_VERIFIED` before edit -> `snapshot-pre-fix` -> fix -> Step 2+3 -> retest.
- **External Handoff (Opus `xhigh`/Codex/GPT, no commit)**: Freeze (`VERIFIED`, 0 P0/P1, `verify-ro`). Confirm before `commit` if unrun (Step 0 skip != waiver). Pass ONLY Goal+mode+workspace (`HANDOFF_EXTERNAL_GOAL`). Return: `verify-ro` -> Neon veto -> `next-gpt-cycle` (`<=3`) -> fix -> Step 2+3.

### Step 5: `/correct`, Closeout & Final Report
1. **`/correct`**: `>=2x` defect or violated prose -> L1/L2 + delete prose ([guardrails.md §5](./references/guardrails.md)); yield QA externally.
2. **Closeout**: `triad commit -m "<msg>"` (no unapproved `push`), `record-ledger` (`audit-escapes`), `cleanup [--bind-branch <br>|--keep-worktree]`.
3. **Final Report**: Summary (`<=100w`, crisp prose: outcome, impact, `Attention`, `Principles Used`) + Audit Details (SHA, proof, rejected, risks, `Not checked:`).
