# Early Premise-Attack & Tiered Circuit-Breaker Recovery (Main Controller Only)

> **Isolation Gate**: Load ONLY in the outer `ROLE: MAIN_CONTROLLER` session. Never expose this file, `$LEDGER_DIR`, or the external delivery ledger (`~/.local/state/triad-delivery/delivery-ledger.tsv`, overridable via `TRIAD_LEDGER_FILE`) to read-only reviewers.

## 1. Pre-Repair `Attack the Premise` Gate (Before Burning R2/R3)

Before writing the post-R1 fix pass (entering R2), before any post-R2 fix pass, and before fixing external GPT feedback (`next-gpt-cycle`), write 3 lines to yourself before editing code:
1. **Shared Hidden Premise**: What assumption did the prior implementation and the proposed patch both take for granted?
2. **Direct Verification**: Does real source, runtime behavior, or a 1-minute spike confirm or falsify that premise?
3. **Decision**: If the premise holds, apply the clean fix; if it fails, reshape the data model or boundary now (or escalate early if it alters user-facing contracts) instead of stacking bandaids.

## 2. Tiered Hard Circuit-Breaker Triggers & Stop Rules

**Auto-continue without interrupting the user** for **Class B (Independent Isolated/Boundary Fixes)** with an unambiguous minimal fix (applying §1 `Attack the Premise` first) through R3, and across R4–R5 via `python3 -B "$SKILL_DIR/scripts/triad" snapshot-pre-fix --local-closing` whenever overall architecture and goal remain sound (0 Class A structural whack-a-mole and 0 Class C policy/contract ambiguity).

**Halt automatic repair immediately** when ANY occurs:
1. **Class A Structural / Architectural Blocker (R2 Divergence or R3 Limit `MAX_AUTO_ROUNDS = 3`)**: Confirmed P0/P1 defects exhibit a structural whack-a-mole pattern (clustered around one flawed data shape, state model, ownership boundary, or hidden premise) or challenge overall architecture, contracts, or construction goal and remain unresolved at R3.
2. **Class C Policy / Contract Ambiguity**: Blocked at any round by an undecided product policy, scope trade-off, or unverified external contract requiring human judgment.
3. **Internal R5 Hard Limit (`MAX_LOCAL_AUTO_ROUNDS = 5`)**: Round 5 STILL ends with `>=1` real P0/P1 -> **HALT** (`--breaker r5_local`).
4. **External GPT Cycle Limit**: External GPT cycle reaches `ext_round > 3` (`next-gpt-cycle` blocks `ext_round > 3` unless `--allow-after-breaker` after explicit user approval).

**Three Hard Stops After Breaker**:
- Do NOT exceed the active breaker (`round > 3` without `--local-closing` when Class B eligible, `round > 5` hard limit, or `ext_round > 3`) or reset round counters without explicit user approval (`scripts/triad` blocks `round > 3` unless `--local-closing` for rounds 4–5 or `--allow-after-breaker`, and hard-blocks `round > 5` and `ext_round > 3` unless `--allow-after-breaker`).
- Do NOT edit code, expand `$ALLOWED_FILES_FILE`, or raise ratchets without user approval.
- Do NOT dump raw reviewer logs on the user without root-cause synthesis.

## 3. Root-Cause Triage (A / B / C)

*(If the 1-time global-reset quota was already spent, or the user previously rejected Option A, skip Section 4 and escalate remaining risks directly.)*

Classify verified cross-round blockers in read-only mode:
- **Class A (Structural Whack-a-Mole)**: Defects cluster around one flawed data shape, state machine, ownership boundary, or hidden premise -> HALT and proceed to §4 Reframe.
- **Class B (Independent Long-Tail / Isolated Boundary Fix)**: Core design & goal are sound; 1–2 isolated edge/boundary spots have unambiguous minimal fixes -> **auto-continue** through R5 (`--local-closing` for R4–R5) without pausing to ask the user; escalate only if R5 limit is exhausted.
- **Class C (Ambiguous Requirement / External Contract)**: Blocked by undecided product policy or unverified external contract -> HALT and present neutral policy choices to the user.

**Exhausted Quota Escalation (At R3 Class A or R5 Hard Limit)**:
- Offer only **(1) Halt delivery & record risks** or **(2) Split remaining blocker into a separate tracked fix** (or explicit user-approved `--allow-after-breaker` only if user requests an exception). Never offer shipping broken code as a routine option (only as an explicit user-accepted exception with prominently listed unverified/failed items).

## 4. Class A Zero-Sunk-Cost Reframe & Controlled Reset

1. **Reframe**: Drop attachment to prior patches. Ask: *What shared premise or data shape caused this? If we delete the local patches, what simpler design (Code Judo / L1 types / official component) kills the entire class?*
2. **Optional Fresh Diagnosis (Max 1 per task)**: If anchored, spawn 1 **fresh blank-context** native Neon `research` subagent (`Model: inherit`, zero inherited conversation history) with the repo-only `GLOBAL_REFRAME_DIAGNOSIS` template below (pass ONLY `repo=<abs path>`, `Repo Mode`, and optional `Ultimate Goal`). On return, immediately run `python3 -B "$SKILL_DIR/scripts/triad" verify-ro --ledger "$LEDGER_DIR"`. If it returns `LOCAL_CLOSING_ONLY`, fall back to Class B.
3. **Present 2-Option Decision Card** (concise format):
   - **Option A (Revert & Reframe)**: Shared root cause (`file:line`), simpler global design, exact patches to revert, scope/contract impact.
   - **Option B (Local Close / Halt)**: Next pass (if at R2) or Halt / Split follow-up (if at R3 global or R5 local limit).

### 4-Step Controlled Reset (Only After User Approves Option A)
1. Record the retired route + evidence in `$LEDGER_DIR/plan/decision-history.md`; update `$LEDGER_DIR/plan/spec.md` in place if it exists.
2. Revert only the discarded task patches after `WORKTREE_BASE_SHA` (preserve earlier branch commits). If one-way-door contracts changed, run a single-pass direction brainstorm via [architecture-plan.md](./architecture-plan.md) (`prepare-brainstorm` -> read-only Opus `xhigh`/Codex -> Neon synthesis) to re-lock direction once before coding.
3. Update `$ALLOWED_FILES_FILE`, implement fresh directly in main chat, and pass Step 2 (`python3 -B "$SKILL_DIR/scripts/triad" pre-build --ledger "$LEDGER_DIR" --round 1 --batch p1`, then `verify`, `hygiene` and `post-build`).
4. Run `python3 -B "$SKILL_DIR/scripts/triad" prepare-cr --ledger "$LEDGER_DIR" --scope full` and restart the native Neon subagent loop from R1 (capped at 3 internal rounds for global/architectural blockers, or 5 when local-closing applies).

### `GLOBAL_REFRAME_DIAGNOSIS` Template (Class-A Only, Repo-Only Ontological Framing)

```markdown
# Read-Only Global Reframe Diagnosis (GLOBAL_REFRAME_DIAGNOSIS)
> **ROLE: READ_ONLY_DIAGNOSIS_SUBAGENT (Non-Controller)**: Fresh architecture diagnostician (0 subagents). Do NOT modify files, run builds/tests, perform network access, write artifacts, or load external workflow skills.
> **Strict anti-anchoring**: Do NOT read prior review reports, defect ledgers, handoff notes, PR comment dumps, or temporary audit artifacts. Inspect the codebase directly (`git status -uall`, `git log`, `git diff`, source, schemas/types, contracts, tests, and official repo docs).

- **Target**: `repo=<abs path>`
- **Ultimate Goal**: <optional target pointer, or discover directly from neutral target/spec files in the AI-Ready workspace>
- **Repo Mode**: `<greenfield|brownfield>` *(greenfield: prefer clean from-scratch optimal design; brownfield: prioritize minimal-change & safe ablation to protect live prod unless greenfield payoff clearly justifies blast radius)*

Audit THREE ontological layers from first principles: (1) **Goal-Alignment & Proxy-Gap** — whether artifacts, models, or proxy metrics drifted from or substituted for the Ultimate Goal; (2) **Internal Code/Model Ontology** — Orchestrate an audit of my codebase. Enumerate all the places we have code to work around an underlying ontological issue; (3) **Greenfield Ideal vs Minimal-Change/Ablation Trade-off** — compare the clean greenfield from-scratch design against minimal-change/ablation risk for the declared Repo Mode above. Ignore sunk cost and refuse incremental bandaids: determine whether recurring issues stem from goal drift or a flawed data shape, state model, ownership boundary, or hidden premise; propose a simpler global design eliminating the class and list patches to revert, or output `LOCAL_CLOSING_ONLY`.

- **Output Language**: Write all diagnosis content and `Not checked:` explanation in **Simplified Chinese** (keep English verdict tokens `GLOBAL_REFRAME_RECOMMENDED` / `LOCAL_CLOSING_ONLY` and section labels).
- **Output Format**: 1) `Verdict`: `GLOBAL_REFRAME_RECOMMENDED` or `LOCAL_CLOSING_ONLY`; 2) `Shared Root Cause / Flawed Premise` (`file:line`); 3) `Simpler Global Design` (or `N/A`); 4) `Patches to Revert` (or `None`); 5) `Not checked: <blind spots>`.
```
