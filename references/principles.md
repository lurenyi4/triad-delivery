# Triad Delivery Engineering Principles

> **Audit Rule**: In major design checkpoints and the Step 5 final report, explicitly name each principle that shaped a decision and the concrete choice it changed (`<Principle> → <choice changed>`). Omit principles that did not actually change a decision.

| # | Principle | Core Rule (1 Line) | Trigger / Concrete Action |
| :-: | :--- | :--- | :--- |
| 1 | **Foundational Thinking** | Name core data structures and invariants before writing control flow. | State types, ownership, and legal states first; eliminate branches by fixing data shape. |
| 2 | **Laziness Protocol** | Bias toward deletion and the smallest architecture that solves the problem. | Refuse speculative abstractions, thin wrappers, and defensive state machines. |
| 3 | **Subtract Before You Add** | Delete obsolete adapters, dead paths, and legacy clutter before adding new code. | Clean touched legacy paths first so new code builds on a clean surface. |
| 4 | **Redesign from First Principles** | Integrate a requirement as if it existed from day one, rather than bolting on patches. | When a change requires awkward workarounds across callers, reshape the boundary instead. |
| 5 | **Fix Root Causes** | Reproduce first and fix the shared underlying cause, even if slightly more invasive than a bandaid. | Never paper over symptoms (e.g. missing timeouts or bad caller assumptions) with retry/fallback layers. |
| 6 | **Attack the Premise** | Before the post-R1 fix pass (entering R2) or any repeated fix, expose and test the shared hidden assumption. | Write 3 lines naming the premise R1 relied on and verify it against source/runtime before editing. |
| 7 | **Type & Boundary Discipline** | Validate/parse at system edges; make illegal states unrepresentable inside. | Prefer compile-time narrow interfaces, sealed/branded credentials, and scoped closures (`withLock`) over prose rules. |
| 8 | **Prove It Works** | Verify the real built artifact at the user entrypoint; "build passed" is not proof. | Demand real outputs, traces, DB reads, or screenshots; classify results strictly as `VERIFIED`, `NOT VERIFIED`, or `INCONCLUSIVE`. |
| 9 | **Test Behavior, Not Implementation** | Assert observable external behavior so refactors stay green and regressions always turn red. | Verify key tests are not `vacuously true` (break the implementation mentally or empirically to confirm failure) and check `liveness`. |
| 10 | **Explain the Number** | Never report a speedup or metric without stating the bottleneck and ruling out measurement artifacts. | Apply the 7-point Benchmark Checklist in [guardrails.md](./guardrails.md) before claiming performance gains. |
| 11 | **Guard the Context Window** | Route bulk codebase reading to read-only subagents and keep main context high-signal. | Return distilled findings (`file:line` + contracts), not raw file dumps. |
| 12 | **Encode Lessons in Structure** | When a mistake recurs a 2nd time, turn it into a type, lint rule, test, or script instead of another line of prose. | Trigger `/correct` proposal in Step 5 whenever `triad stats --repo` or CR reveals a recurring repo defect class. |
