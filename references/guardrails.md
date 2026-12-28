# Trust Inverse-Pyramid, Verification Split & `/correct` Guardrails

> **On-Demand Gate**: Load when setting up guardrails, designing L1–L3 checks, running benchmarks, or encoding recurring code defects. If stack- or org-specific rules exist in workspace docs (`AGENTS.md`/`CLAUDE.md`) or gitignored `references/local/*.md`, load them on demand.

## 1. Trust Inverse-Pyramid (Push Defenses Upward)

| Layer | Cost | Mechanism | Concrete Examples |
| :---: | :--- | :--- | :--- |
| **L1** | 0 Token (Compile) | Architecture boundaries, narrow APIs, unrepresentable illegal states | Module isolation; branded credentials (`AuthorizedScope`); scoped closures (`withLock(key, ttl, fn)`). |
| **L2** | 0 Token (Seconds) | Navigation-style lint, arch tests, ratchets, filepath rules | AST/bytecode checks naming **`[banned] + [replacement] + [example path]`**; path rules (`*.hot.ts`). |
| **L3** | Verification Budget | Property-based & formal checks | Randomized action-sequence property tests (`jqwik`/`hypothesis`/`fast-check`) for locks/leases/idempotency; optional TLA+/statechart for distributed protocols. |
| **L4** | Paid Every Turn | Minimal prose rules & ADRs | Keep ONLY irreducible judgment calls (`docs/adr/`, glossary). **Delete prose once L1/L2 enforces it.** |

## 2. Repo Hygiene, Platform Reuse & Anti-Reinventing

- **Greenfield (Day 0)**: Set unidirectional module boundaries, zero-allowlist arch lint, file-size ceiling (500–800 lines), 20–30 line compilable **Golden Samples** (for official concurrency/cache/lock/config/RPC primitives), and no skip-gate flags.
- **Legacy (Freeze & Ratchet)**: Freeze oversized files/legacy primitives so ceilings only ratchet **down**; extract a cohesive collaborator before adding logic to an over-limit file; name 1 golden reference + 1 nearby anti-pattern before coding.
- **Code Judo & `/no-comments`**: Eliminate edge branches by fixing data ownership/state transitions rather than stacking wrappers. Strip narrative/excuse comments (keep only non-obvious external quirks or approved `shortcut: ..., upgrade_when: ...`).
- **Platform Reuse & Bilateral Selection (Cross-Language)**:
  - **Trigger Criterion**: Before building custom pools, caches, locks, queues, schedulers, or rate limiters, ask which distributed/lifecycle responsibility (redelivery idempotency, crash recovery, lock lease renewal, cluster quota, resource isolation) the team must own forever. Prefer official platform/framework components, an existing single mature repo implementation, or a ≤20-line thin adapter.
  - **Evidence & Root-Cause Gate 0**: Inspect actual published library versions/docs/source first (never guess APIs from names). Verify the requirement is not masking a missing timeout, swallowed cancellation, or misplaced responsibility.
  - **Bilateral Selection Card + Approval-as-Code**: Any new custom infra requires a ≤15-line card (root-cause check, candidates with exact versions, replayable gap counterexample, single owned FQCN/module path & retirement trigger); once approved, record an ADR and allowlist only that single symbol/path in static arch checks.
- **AI-Ready Workspace & Zero-Anchor Goal Reviews**: Maintain a self-discoverable workspace during execution — keep a concise, neutral root index (where the **Ultimate Goal** truth files, **Hard Constraints / Out of Scope**, deliverables, code, and entrypoints live) and clean stale "not started / OPEN" docs. **Never** put self-congratulatory pass banners, incremental patch essays, or another AI's `APPROVED` verdict into workspace navigation or external review prompts: Neon Ontology, Claude Opus (`xhigh`), and Codex/GPT should all receive only **Ultimate Goal + AI-Ready workspace** and judge directly what still separates the current state from the Ultimate Goal and what to do next.

## 3. Dev Self-Proof vs External QA Yielding Boundary

- **Step 1–2 Dev Self-Proof (Owned by `triad-delivery`, fast & editable before CR)**:
  - **One-Command Sequential Core E2E**: Wire core user flows into one sequential entrypoint and run `triad verify --e2e` before CR (`CORE_NORMAL` under a stable env; no extreme edges, env drift/fault injection, or rare timing races).
  - **Unit & E2E Complementarity**: Use **unit tests** for pure logic, invalid inputs, error branches, and isolated mocks; use **E2E** for cross-module integration and real end-state readback.
  - **Hard Bans**: **NEVER** write tests/meta-tests for test scripts or fixtures; **NEVER** weaken assertions or drop confirmed Step 0 scope to chase a green run (verify non-`vacuously true` on critical invariants); **NEVER** pass an unrelated module's test suite as this change's `--e2e` receipt (use `--defer-e2e-to-qa` when live E2E requires staging/deployed environment verification).
  - **Staging/Deployed Env Deferral vs Non-E2E Waiver**: When cross-service E2E needs a staging/deployed environment unavailable before CR, run L1 tests + `--defer-e2e-to-qa` in Step 2 (allows `prepare-cr`, sets task-level `qa_required=true`, and hard-blocks `commit` and `VERIFIED` ledger until post-CR `--qa VERIFIED` on the current candidate tree). Reserve `--allow-no-e2e` strictly for non-E2E changes (e.g., docs/pure refactors).
- **Step 4 Independent External QA (Yielded to Configured QA Skill/Harness via `TRIAD_QA_SKILL`)**:
  - **Single Source of Truth**: Adversarial test design/review, preflight, browser/API/Mock execution & cleanup ledgers, evidence evaluation, defect attribution/retest, and QA knowledge feedback are owned by the configured external QA peer skill/harness. Never duplicate QA harness rules here or hand-roll ad-hoc verification manuals when an external QA skill applies.
  - **Frozen-Tree RO Lock & Retest Obligation**: Invoke external QA on frozen `REVIEWED_TREE` after Step 3 `verify-ro` (passing Step 1–2 tests as reusable test assets) and record the outcome via post-CR-only `triad verify --qa --record-only --tree <REVIEWED_TREE>` (all frozen-tree `verify` calls and `commit` enforce full RO integrity, `exit 3` on tamper). List any external QA runtime artifact directory in `.gitignore` or `.git/info/exclude` so Git ignore rules govern `diff-hygiene.py`, RO snapshots, and commits without tripping `verify-ro` (`exit 3`) or `pre-build` cleanup. `--qa` receipts are append-only (`NOT_VERIFIED` on a frozen tree cannot be overwritten by a later green receipt on the same tree) and persist task-level `qa_required=true` across repair/GPT rounds until closed by a post-CR `--qa VERIFIED` on the fixed candidate tree.

## 4. 7-Point Benchmark Checklist (`Explain the Number`)

Before claiming any perf/latency/memory win, verify: (1) same build profile; (2) warm vs cold state declared; (3) target code actually executed; (4) realistic input shape/scale; (5) multiple runs + median/tail variance; (6) system noise controlled; (7) current bottleneck explained. Verdict: **`faster`**, **`slower`**, **`no measurable difference`**, or **`inconclusive`**.

## 5. `/correct` Engineering Weed-to-Rule Loop

Scoped to **code & architecture guardrails** (yield business QA rules, test-data/Mock tips, and staging/environment diagnostics to external QA). When a code defect recurs **≥2x** in `triad stats --repo <repo>` or violates an unenforced prose rule:
1. Promote to highest viable layer (**L1 type/API > L2 lint/arch > L3 property/regression > L4 prose**); explain why higher layers fail if choosing L2/L3.
2. Delete redundant L4 prose once L1/L2 enforces it; keep a concise `Rule -> Enforcement (L1–L4)` table in repo docs.
3. Propose 1 ready-to-apply upgrade in Step 5 `Attention` (or land a small follow-up PR).
