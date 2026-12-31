# triad-delivery

Empirical multi-model delivery skill for outer Antigravity `Gemini 4 Neon` Main Controller sessions (direct coding + thin local cross-platform `scripts/triad` state CLI + empirical `verify` receipts + deterministic `diff-hygiene.py` + AI-Ready neutral workspace + `greenfield`/`brownfield` repo-mode Ontology & single-pass Opus `xhigh`/Codex-GPT `persistent` direction brainstorm + mandatory Step 4 blank-context Human-E2E acceptance gate + zero-anchor external code review).

- **Runtime Prerequisite**: Requires Python 3.9+ and Bash (native `/bin/bash` on macOS/Linux, or Git for Windows `bash.exe` auto-discovered on Windows; override via `TRIAD_BASH`). Pure-Python modules (`scripts/lib/handoffs.py`, `scripts/diff-hygiene.py`, and `tests/test_v31_goal_first.py --unit-only`) also run without Bash.
- **Core Workflow**: [SKILL.md](./SKILL.md)
- **Thin Local Stateful CLI (0 model/API calls)**: [scripts/triad](./scripts/triad) (`scripts/triad --help`, or `python3 -B scripts/triad --help` if executable bits were stripped on copy/ZIP install)
- **Engineering References**:
  - [references/principles.md](./references/principles.md)
  - [references/guardrails.md](./references/guardrails.md)
  - [references/architecture-plan.md](./references/architecture-plan.md)
  - [references/circuit-breaker.md](./references/circuit-breaker.md) *(Main Controller only)*
- **Optional Local Extensions (gitignored)**:
  - Stack/org-specific platform guardrails: place private Markdown guides under `references/local/*.md` (auto-ignored by Git; loaded on demand without coupling the core skill to one language or company stack).
  - External QA peer skill bridge (`--qa`, `--defer-e2e-to-qa`): optionally export `TRIAD_QA_SKILL=<skill-name>` in your local shell so `triad init` reports the peer QA skill path; keep any external QA runtime artifact directory listed in `.gitignore` or `.git/info/exclude` so Git ignore rules act as the single source of truth across `diff-hygiene.py`, frozen RO snapshots, and commits.
  - Local decision logs: keep personal/project ADRs under `docs/adr/` (gitignored).
- **Delivery Metrics (Controller Only)**: `scripts/triad stats` (storage path documented in controller-only references)
- **Offline Regression Suite (Dev Only)**: [tests/test_triad_e2e.py](./tests/test_triad_e2e.py) (`python3 -B tests/test_triad_e2e.py`)
