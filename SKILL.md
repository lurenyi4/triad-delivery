---
name: triad-delivery
description: Empirical delivery workflow for Neon Main Controller (Step 0 repo-mode/brainstorm, AI-Ready workspace, unit+E2E, Goal-First Ontology CR, Blind Human-E2E, External QA & handoff).
---

# Triad Delivery

> **Caller Gate**: Outer Main Controller ONLY (`Gemini 4 Neon`, `ROLE: MAIN_CONTROLLER`). Subagents (`READ_ONLY_*`/`BLIND_HUMAN_E2E_SUBAGENT`): handoff only (0 children). Never nested controller CLI; RO Opus `xhigh`/Codex only if authorized, zero-anchored.

## 0. Tracks & Refs

- **Tracks**: **0** Read-only · **1** *(default)* Scoped fix · **2** Cross-module refactor, lock/auth/state/contract change, bare repo (+ [architecture-plan](./references/architecture-plan.md) & L3).
- **Refs**: [principles](./references/principles.md) · [guardrails](./references/guardrails.md) · [circuit-breaker](./references/circuit-breaker.md) · `references/local/*.md`.

## 1. Core Rules & CLI (`python3 -B $SKILL_DIR/scripts/triad`, POSIX/Win)

1. **Neon P0/P1 Gate**: Code/fix directly (`research` scouts). Filter via **Source-Truth**+**ROI**; fix ONLY **Neon-confirmed P0/P1** (incl. `[pre-existing]`; update `$ALLOWED_FILES_FILE`). Reject `minor`/`nit`.
2. **CLI Gates** (`--ledger "$LEDGER_DIR"`, `--help`; 0 API): Scope, hygiene, `--e2e`/`--qa`, Human-E2E, leaks & RO (`exit 3` -> HALT; `exit 4` -> rerun Step 2+3).
3. **Language**: User & Neon prose/`Not checked:` in Simplified Chinese; external handoffs in English (keep tokens).

## 2. 5-Step Delivery Loop

### Step 0: Ground, Repo-Mode, Brainstorm & Hard Pause
1. **Ground**: Read source/tests/configs/`git log`/`blame`; repro bugs first (unreproducible -> stop).
2. **Direction & STOP**: Ask `greenfield` vs `brownfield`. Track 2: optional RO Opus `xhigh`+Codex (`prepare-brainstorm --repo "$REPO_DIR" --repo-mode <m> [--goal "<t>"]`) -> Neon synthesizes once. Restate in ZH: baseline, mode, flows, unit/E2E, Human-E2E/QA, Out of Scope, options. **Wait.**
3. **Init**: `triad init "$REPO_DIR" "$TASK_SLUG"` (`--repo-mode`/`--goal`/`--tier`/`--branch`), `verify --repro`, fill `$ALLOWED_FILES_FILE`.

### Step 1: Code, AI-Ready Workspace & Tests ([guardrails.md §2–3](./references/guardrails.md))
Code, L1/L2, **unit** & **core E2E** (`CORE_NORMAL`, stable env) in `$ALLOWED_FILES_FILE`. Keep worktree **AI-Ready** (neutral index + `TARGET.md`/`GOAL.md`; no pass banners — `diff-hygiene.py`). **Ban**: no test-script meta-tests.

### Step 2: Hygiene, Self-Proof & Lock (BEFORE CR)
1. `triad pre-build`; strip comments (`/no-comments`; `git blame` before dropping `IMPORTANT`).
2. Unit (`verify --name <l> -- <cmd>`) + **core E2E** (`verify --e2e --name <l> -- <cmd>`, command-only). Staging: L1 + `--defer-e2e-to-qa` (blocks `commit` until `--qa VERIFIED`).
3. `triad post-build` (auto in `prepare-cr`): hygiene & `>=1` `VERIFIED` `--e2e` (or `--defer-e2e-to-qa`/`--allow-no-e2e`).

### Step 3: Native Neon Blind CR (Fresh Blank-Context & Goal-First)
1. `triad prepare-cr [--goal "<t>"]` (`GOAL_SOURCE=missing` -> set `--goal` or `TARGET.md`/`GOAL.md`; emits `HANDOFF_EXTERNAL_GOAL`). Fill `STAGE_1_FOCUSED`, `check-handoff`.
2. **Dispatch in ONE turn** — fresh `invoke_subagent(TypeName="research", Model="inherit")` (0 history): **R1 (2-way)** `INITIAL_FULL` + `ONTOLOGY_AUDIT`; **R2+/post-GPT (3-way)** `STAGE_1_FOCUSED` + `STAGE_2_FULL` + fresh `ONTOLOGY_AUDIT`.
3. Run `triad verify-ro`.

### Step 4: Convergence, Acceptance, External Handoff & Breaker
- **Neon Loop**: Real P0/P1 -> `circuit-breaker.md §1` -> `snapshot-pre-fix` -> fix -> **Step 2+3 (3-way)**. Auto-continue Class B (`--local-closing`); **HALT** on Class A/C or R5/R10... checkpoints.
- **Acceptance (Frozen `REVIEWED_TREE`, post-`verify-ro`; [guardrails.md §3](./references/guardrails.md))**:
  - **Blind Human-E2E (L2 Gate)**: `prepare-human-e2e --outcome ... --entry ...` -> fresh blank subagent (`browser` Web; `define_subagent`/`self` CLI/GUI/multi; ONLY `HANDOFF_HUMAN_E2E`, 0 shortcuts) -> `verify-ro` -> `record-human-e2e --tree <SHA>`. `NOT_VERIFIED` taints tree & bans `--skip-human-e2e` -> fix -> Step 2+3 -> retest.
  - **External QA (`TRIAD_QA_SKILL`)**: Run on frozen tree -> `verify --qa --record-only --tree <SHA> --name <l> --status <...> --summary <s>` (`exit 3`, locks `qa_required`); bug -> `NOT_VERIFIED` -> fix -> Step 2+3 -> retest.
- **External Handoff (Opus `xhigh`/Codex/GPT)**: Pass ONLY `HANDOFF_EXTERNAL_GOAL` -> `verify-ro` -> `record-ext-review --tree <SHA>` (`APPROVED`|`VETOED`|`ADOPTED`); `ADOPTED` locks `next-gpt-cycle` (`<=3`) -> fix -> Step 2+3 -> re-review (`--skip-external-review`: user OK; banned post-`ADOPTED`).

### Step 5: `/correct`, Closeout & Final Report
1. **`/correct`**: `>=2x` defect or violated prose -> L1/L2 + delete prose ([guardrails.md §5](./references/guardrails.md)); yield QA externally.
2. **Closeout**: `triad commit -m "<msg>"` (no unapproved `push`), `record-ledger` (`audit-escapes`), `cleanup [--bind-branch|--keep-worktree]`.
3. **Final Report**: Summary (`<=100w`: outcome, impact, `Attention`, `Principles Used`) + Audit (SHA, proof, rejected, risks, `Not checked:`).
