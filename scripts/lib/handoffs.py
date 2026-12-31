"""Deterministic handoff rendering and pre-launch isolation leak scanning."""

import os
import re

try:
    from . import anti_anchor as _aa
except ImportError:
    import anti_anchor as _aa


FILL_MARKER_RE = re.compile(r"<!--\s*FILL:", re.I)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_L, _R = _aa._PL, _aa._PR
LEDGER_DIR_TOKEN_RE, LEDGER_ENV_TOKEN_RE = _aa.LEDGER_DIR_TOKEN_RE, _aa.LEDGER_ENV_TOKEN_RE
LOCK_TOKEN_RE, BREAKER_TOKEN_RE, REPO_BREAKER_RE = _aa.LOCK_TOKEN_RE, _aa.BREAKER_TOKEN_RE, _aa.REPO_BREAKER_RE
HISTORY_TOKEN_RE, FIX_DELTA_RE, FULL_PATCH_RE = _aa.HISTORY_TOKEN_RE, _aa.FIX_DELTA_RE, _aa.FULL_PATCH_RE
VERIFY_SUMMARY_RE, VERIFY_RECEIPTS_RE, STATUS_ANCHOR_RE = _aa.VERIFY_SUMMARY_RE, _aa.VERIFY_RECEIPTS_RE, _aa.STATUS_ANCHOR_RE
INTERNAL_STATE_TOK_RE, PATCH_FIELD_RE, FOCUSED_STAGE_RE, CR_STAGE_TOK_RE = _aa.INTERNAL_STATE_TOK_RE, _aa.PATCH_FIELD_RE, _aa.FOCUSED_STAGE_RE, _aa.CR_STAGE_TOK_RE
PASS_COUNT_ANCHOR_RE, VERDICT_BANNER_RE, GOAL_PROTOCOL_RE = _aa.PASS_COUNT_ANCHOR_RE, _aa.VERDICT_BANNER_RE, _aa.GOAL_PROTOCOL_RE
LEDGER_STATE_RE = re.compile(
    rf"(?:\$\{{?LEDGER_DIR\}}?|{_L}LEDGER_DIR|\.agent-ledgers(?:-\d+)?(?:[/\\][^\s`\"')]+)?)[/\\]state\.json{_R}",
    re.I,
)
LEDGER_SUBDIR_STATE_RE = re.compile(r"(?<![A-Za-z0-9._/\\-])ledger[/\\]state\.json(?![A-Za-z0-9._-])", re.I)
BARE_STATE_RE = re.compile(r"(?<![A-Za-z0-9._/\\-])state\.json(?![A-Za-z0-9._-])", re.I)


def _git_unquote(path):
    """Decode git C-quoted paths (e.g. '"a\\303\\251.py"') if wrapped in double quotes."""
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        inner = path[1:-1]
        out = bytearray()
        i = 0
        n = len(inner)
        esc_map = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, "\\": 92, '"': 34}
        while i < n:
            ch = inner[i]
            if ch == "\\" and i + 1 < n:
                nxt = inner[i + 1]
                if nxt in esc_map:
                    out.append(esc_map[nxt])
                    i += 2
                    continue
                if i + 3 < n and all(c in "01234567" for c in inner[i + 1 : i + 4]):
                    out.append(int(inner[i + 1 : i + 4], 8))
                    i += 4
                    continue
            out.extend(ch.encode("utf-8"))
            i += 1
        return out.decode("utf-8", errors="replace")
    return path


def _strip_diff_path(raw_tail, prefix):
    p = raw_tail[:-1] if raw_tail.endswith("\t") else raw_tail
    p = _git_unquote(p)
    if p.startswith(prefix):
        return p[len(prefix) :]
    return p


def _parse_diff_git_header(line):
    """Extract (a_path, b_path) from a 'diff --git ...' header outside hunks."""
    rest = line[len("diff --git ") :]
    tokens = []
    i = 0
    n = len(rest)
    while i < n and len(tokens) < 2:
        while i < n and rest[i] == " ":
            i += 1
        if i >= n:
            break
        if rest[i] == '"':
            j = i + 1
            while j < n:
                if rest[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if rest[j] == '"':
                    j += 1
                    break
                j += 1
            tokens.append(_git_unquote(rest[i:j]))
            i = j
        else:
            if len(tokens) == 0:
                idx = rest.find(" b/", i)
                if idx != -1:
                    tokens.append(rest[i:idx])
                    i = idx + 1
                    continue
                idx_q = rest.find(' "b/', i)
                if idx_q != -1:
                    tokens.append(rest[i:idx_q])
                    i = idx_q + 1
                    continue
            tokens.append(rest[i:])
            break
    out = []
    for idx, tok in enumerate(tokens):
        pfx = "a/" if idx == 0 else "b/"
        out.append(tok[len(pfx) :] if tok.startswith(pfx) else tok)
    return out


def extract_patch_files(patch_path):
    """Return sorted repo-relative paths modified in a unified diff patch (skipping hunk bodies)."""
    if not patch_path or not os.path.isfile(patch_path):
        return []
    files = set()
    old_rem = 0
    new_rem = 0
    with open(patch_path, "r", encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\r\n")
            if old_rem > 0 or new_rem > 0:
                if line.startswith("+"):
                    new_rem = max(0, new_rem - 1)
                    continue
                if line.startswith("-"):
                    old_rem = max(0, old_rem - 1)
                    continue
                if line.startswith("\\"):
                    continue
                if line.startswith(" "):
                    old_rem = max(0, old_rem - 1)
                    new_rem = max(0, new_rem - 1)
                    continue
                old_rem = 0
                new_rem = 0

            if line.startswith("diff --git "):
                for p in _parse_diff_git_header(line):
                    if p and p != "/dev/null":
                        files.add(p)
            elif line.startswith("rename from "):
                p = _strip_diff_path(line[12:], "")
                if p:
                    files.add(p)
            elif line.startswith("rename to "):
                p = _strip_diff_path(line[10:], "")
                if p:
                    files.add(p)
            elif line.startswith("+++ ") and not line.startswith("+++ /dev/null"):
                p = _strip_diff_path(line[4:], "b/")
                if p:
                    files.add(p)
            elif line.startswith("--- ") and not line.startswith("--- /dev/null"):
                p = _strip_diff_path(line[4:], "a/")
                if p:
                    files.add(p)
            else:
                hm = HUNK_RE.match(line)
                if hm:
                    old_rem = int(hm.group(2)) if hm.group(2) is not None else 1
                    new_rem = int(hm.group(4)) if hm.group(4) is not None else 1
    return sorted(files)


LEDGER_ENV_RE = re.compile(r"\$\{?LEDGER_DIR\}?(?:[/\\][^\s`\"')]+)?", re.I)
LEDGER_SUBPATH_RE = re.compile(rf"{_L}\.agent-ledgers(?:-\d+)?(?:[/\\][^\s`\"')]+)?", re.I)


def sanitize_evidence_text(text, ledger_dir="", full_isolation=False):
    """Scrub ledger paths, state files, and (for full reviews) prior-round anchors from evidence snippets."""
    if not text:
        return ""
    out = text
    # Scrub compound ledger/state tokens BEFORE replacing ledger_dir aliases
    out = LEDGER_STATE_RE.sub("<REDACTED_STATE>", out)
    out = LEDGER_SUBDIR_STATE_RE.sub("<REDACTED_STATE>", out)
    out = LEDGER_ENV_RE.sub("<REDACTED_LEDGER>", out)
    for alias in sorted(_aa.path_aliases(ledger_dir), key=len, reverse=True):
        out = re.sub(re.escape(alias) + r"(?:[/\\][^\s`\"')]+)?", "<REDACTED_LEDGER>", out, flags=re.I)
    out = LEDGER_SUBPATH_RE.sub("<REDACTED_LEDGER>", out)
    out = LEDGER_DIR_TOKEN_RE.sub("<REDACTED_LEDGER>", out)
    out = LOCK_TOKEN_RE.sub("<REDACTED_LOCK>", out)
    out = BREAKER_TOKEN_RE.sub("<REDACTED_BREAKER>", out)
    if full_isolation:
        out = HISTORY_TOKEN_RE.sub("<REDACTED_HISTORY>", out)
        out = FIX_DELTA_RE.sub("<REDACTED_DELTA>", out)
        out = STATUS_ANCHOR_RE.sub("<REDACTED_STATUS>", out)
    return out


def _scan_controller_leaks(raw_text, norm_text, ledger_dir, worktree_dir, goal_mode=False):
    errs = []
    if goal_mode:
        if _contains_path_token(raw_text, ledger_dir) or LEDGER_DIR_TOKEN_RE.search(norm_text) or LEDGER_ENV_TOKEN_RE.search(norm_text):
            errs.append("--goal must not reference LEDGER_DIR or '.agent-ledgers'")
    else:
        if _contains_path_token(raw_text, ledger_dir) or LEDGER_ENV_TOKEN_RE.search(norm_text):
            errs.append("leaks LEDGER_DIR path into reviewer handoff")
        if LEDGER_DIR_TOKEN_RE.search(norm_text):
            errs.append("leaks '.agent-ledgers' path into reviewer handoff")
    breaker_text = REPO_BREAKER_RE.sub("", norm_text) if _worktree_has_regular_file(worktree_dir, "references", "circuit-breaker.md") else norm_text
    if goal_mode:
        if LOCK_TOKEN_RE.search(norm_text) or BREAKER_TOKEN_RE.search(breaker_text) or LEDGER_STATE_RE.search(norm_text):
            errs.append("--goal must not reference controller/ledger internal files")
    else:
        if LOCK_TOKEN_RE.search(norm_text):
            errs.append("leaks '.triad.lock' reference into reviewer handoff")
        if BREAKER_TOKEN_RE.search(breaker_text):
            errs.append("leaks controller-only 'circuit-breaker.md' into reviewer handoff")
        if LEDGER_STATE_RE.search(norm_text):
            errs.append("leaks ledger 'state.json' into reviewer handoff")
    pfx, sfx = ("--goal must not reference", "") if goal_mode else ("leaks", " reference into reviewer handoff")
    if LEDGER_SUBDIR_STATE_RE.search(norm_text) and not _worktree_has_regular_file(worktree_dir, "ledger", "state.json"):
        errs.append(f"{pfx} 'ledger/state.json'{sfx}")
    if BARE_STATE_RE.search(norm_text) and not _worktree_has_regular_file(worktree_dir, "state.json"):
        errs.append(f"{pfx} bare 'state.json'{sfx}")
    return errs


def validate_goal_ref(goal_ref, ledger_dir="", worktree_dir=""):
    """Validate --goal input before persisting or rendering into zero-anchor handoffs."""
    if not isinstance(goal_ref, str):
        return ["--goal must be a string"]
    if "\n" in goal_ref or "\r" in goal_ref:
        return ["--goal must be a single line without newlines"]
    g = goal_ref.strip()
    if not g:
        return []
    errs = []
    g_norm = _aa.strip_md_inline(_aa.mask_worktree_aliases(g, set(_aa.path_aliases(worktree_dir))))
    if FILL_MARKER_RE.search(g):
        errs.append("--goal must not contain '<!-- FILL: ... -->' markers")
    errs.extend(_scan_controller_leaks(g, g_norm, ledger_dir, worktree_dir, goal_mode=True))
    if (
        HISTORY_TOKEN_RE.search(g_norm) or FIX_DELTA_RE.search(g_norm) or FULL_PATCH_RE.search(g_norm)
        or VERIFY_SUMMARY_RE.search(g_norm) or VERIFY_RECEIPTS_RE.search(g_norm)
        or INTERNAL_STATE_TOK_RE.search(g_norm) or PATCH_FIELD_RE.search(g_norm) or CR_STAGE_TOK_RE.search(g_norm)
    ):
        errs.append("--goal must not reference patches, verification receipts, or internal CR state/stage tokens")
    if STATUS_ANCHOR_RE.search(g_norm) or _aa.has_unanchored_prose_leak(g_norm):
        errs.append("--goal must state only the Ultimate Goal (no prior verdicts or pass counts)")
    return errs


VALID_REPO_MODES = ("greenfield", "brownfield")


def normalize_repo_mode(repo_mode):
    m = (repo_mode or "brownfield").strip().lower()
    if m not in VALID_REPO_MODES:
        raise ValueError(f"invalid repo_mode: {repo_mode} (expected 'greenfield' or 'brownfield')")
    return m


def _repo_mode_line(repo_mode):
    m = normalize_repo_mode(repo_mode)
    if m == "greenfield":
        return "- **Repo Mode**: `greenfield` (new repository with no legacy prod constraints — prioritize clean from-scratch optimal design over legacy workarounds)\n"
    return "- **Repo Mode**: `brownfield` (existing/production repository — prioritize minimal-change & safe ablation to protect live production behavior; still evaluate the greenfield from-scratch ideal and recommend adopting it when long-term debt/root-cause payoff clearly outweighs blast radius and migration risk)\n"


def render_full_handoff(
    stage, worktree_dir, master_base_sha="", diff_patch_path="", evidence_summary_path="",
    goal_ref="", repo_mode="brownfield", e2e_commands=(),
):
    if stage not in ("INITIAL_FULL", "STAGE_2_FULL"):
        raise ValueError(f"invalid full review stage: {stage}")
    goal_clean = (goal_ref or "").strip()
    goal_line = f"- **Ultimate Goal**: {goal_clean}\n" if goal_clean else ""
    mode_line = _repo_mode_line(repo_mode)
    cmds = [str(c).strip() for c in (e2e_commands or ()) if str(c).strip()]
    e2e_cmd_block = (
        "- **Recorded E2E Command(s)** *(command strings only; status, exit codes, and outputs intentionally withheld)*:\n"
        + ("".join(f"  - `{c}`\n" for c in cmds) if cmds else "  - (none recorded)\n")
    )
    spec_item = (
        "  3. **Goal & Missing Receipts**: Evaluate the implementation and artifacts directly against the **Ultimate Goal** above and neutral AI-Ready workspace docs. No prior-round findings, `Out of Scope` essay, or verification receipt is provided by design; do NOT treat missing receipts as bugs and explicitly record unverified runtime behavior in `Not checked:`."
        if goal_clean else
        "  3. **Missing external inputs**: No external spec summary, `Out of Scope` list, or verification receipt is provided by design. Inspect neutral goal/constraint docs in the AI-Ready workspace directly; do NOT invent unstated requirements or treat missing verification receipts as bugs; explicitly record unverified runtime behavior and absent external specs in `Not checked:`."
    )
    return f"""# Read-Only Full Code Review ({stage})
> **ROLE: READ_ONLY_REVIEWER_SUBAGENT (Non-Controller)**: Fresh unanchored static code reviewer. Complete review personally (0 subagents). Do NOT modify files, run builds/tests, perform network access/remote fetches, write artifacts, or load external workflow skills. Local read-only inspection commands (`git status -uall`, `git branch`, `git log`, `git merge-base`, `git diff`, `git show`, `rg`, `ls`, etc.) inside `repo` are allowed.

- **Target**: `stage={stage}` | `repo={worktree_dir}`
{goal_line}{mode_line}{e2e_cmd_block}- **Self-Discovery & Anti-Anchoring Protocol** *(do NOT wait for external diff/spec inputs)*:
  1. **Discover scope yourself**: Inspect `repo` state locally (`git status -uall`, current branch, `git worktree list`, recent commits, default base branch such as `origin/HEAD`, `main`, or `master`). Review the full pending change surface (staged, unstaged, untracked files, and branch commits relative to the resolved base) plus affected callers and sibling paths. State the exact resolved branch, base ref, and scope in your opening line. If there is no pending diff (e.g., clean default branch) or multiple candidate bases exist, say so explicitly and review the repository statically rather than returning empty.
  2. **Strict anti-anchoring**: Do NOT read prior review reports, defect ledgers, handoff notes, PR comment dumps, focused-review outputs, or temporary audit artifacts inside or outside the repo (unless production code itself depends on them). Ground your review solely in source code, tests, build/lint configs, and official repository docs (e.g., `README`, `AGENTS.md`, `docs/adr/`).
{spec_item}
- **Review Focus** *(sweep all sibling paths — create/update/start/stop/empty/rollback — in ONE pass)*:
  1. **Correctness & Contracts**: Check changes against actual repo specs/docs/contracts (not just internal consistency with the diff) and verify callers outside the diff when signatures/returns/errors/semantics change; check shared root cause, concurrency/crash-recovery/`liveness`/deadlock, permissions, and clear performance regressions.
  2. **Empirical Test Integrity & E2E Boundary**: Inspect tests covering the changed/audited paths; flag `[major]` on coarse single-test illusions, weakened assertions, `vacuously true` assertions, or fake E2E tests in the repo that call internal APIs bypassing public user surfaces, seed mid-journey state, mock critical transitions, or mislabel unit-only test suites as E2E entrypoints. If `Recorded E2E Command(s)` are listed above, audit those command targets statically and flag `[major]` if they run no-ops (e.g. `true` / `python -c pass`), unit-only suites, or scripts bypassing public user surfaces. E2E tests follow one-command sequential core normal flows under a stable environment and complement unit tests (unit tests cover pure logic/edge/error paths; E2E covers core end-to-end flows); NEVER write tests for test scripts themselves. Do NOT block on absent extreme-edge/env-drift/rare-timing E2E cases or absent meta-tests for test scripts (still block on missing core-business unit tests or vacuous/broken/spoofed core E2E assertions). Do not speculate a runtime failure already falsified by static invariants or repo evidence.
  3. **Structural Guardrails & Independent `/no-comments`**: Flag banned platform primitives, custom infra duplicating platform components, unbounded shared state, copied anti-patterns, unapproved shortcuts, or ratchet breaches defined in repo rules/ADRs. Cap comment cleanup (`/no-comments`), minor wrapper simplifications, and opportunistic L1-type suggestions at `[minor]`/`[nit]` (non-blocking) unless they hide a real bug or invariant violation.
  4. **Signal Discipline**: Block (`[critical]`/`[major]`) ONLY on realistic defects, contract/invariant breaks, or explicit repo-banned guardrail violations. For diff-scoped reviews, mark untouched legacy issues `[pre-existing]` (or `[pre-existing] [critical]`/`[pre-existing] [major]` for real core-path P0/P1 legacy defects; non-blocking so the controller decides). Downgrade speculative concerns lacking a static source call-chain repro (or theoretical micro-races) to `[nit]` or omit them.
- **Output Language**: Write all findings, explanations, scope line, and `Not checked:` text in **Simplified Chinese**. Keep only validator-required English protocol tokens (`[critical]`, `[major]`, `[minor]`, `[nit]`, `[pre-existing]`, `No issues found.`, `Not checked:`, `VERDICT: APPROVED`, `VERDICT: CHANGES_REQUIRED`).
- **Output Format**: First line: resolved scope (`范围：<branch / base / 是否含未提交改动或全仓静态模式>`). Then one finding per line: `[Severity] file:line | trigger & impact | falsification check | minimal deletion/fix` (or `No issues found.`). Second-to-last line: `Not checked: <blind spots, absent external specs/receipts, unchosen candidate bases>`. Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`.
"""


FIRST_PRINCIPLES_CORE_CLAUSE = (
    "Strip away inherited analogies and assumptions — deconstruct the project down to its irreducible ground-truth "
    "problem, invariants, and hard constraints; challenge inherited premises and boundaries; and re-imagine from first principles "
    "what the project and core abstractions should look like from scratch (naming layers, concepts, or workflows to delete/ablate rather than patch)."
)


def render_ontology_handoff(worktree_dir, goal_ref="", repo_mode="brownfield"):
    goal_clean = (goal_ref or "").strip()
    goal_line = f"- **Ultimate Goal**: {goal_clean}\n" if goal_clean else ""
    mode_line = _repo_mode_line(repo_mode)
    return f"""# Read-Only Fresh Ontological & Goal-Alignment Audit (ONTOLOGY_AUDIT)
> **ROLE: READ_ONLY_AUDIT_SUBAGENT (Non-Controller)**: Fresh blank-context read-only auditor (0 subagents, zero inherited round history). Do NOT modify files, run builds/tests, perform network access, write artifacts, or load external workflow skills.
> **Strict anti-anchoring**: Do NOT read prior review reports, defect ledgers, handoff notes, PR comment dumps, or self-reported pass summaries. Inspect the AI-Ready workspace directly (source, artifacts, schemas/types, contracts, tests, and neutral goal/constraint docs such as `README`/`AGENTS.md`/`TARGET`/`docs/adr/`).

- **Target**: `repo={worktree_dir}`
{goal_line}{mode_line}
Audit THREE ontological layers from first principles:
1. **Goal-Alignment & Proxy-Gap Ontology**: Compare the actual artifacts, abstractions, and verification gates directly against the original **Ultimate Goal** (discovered from the Ultimate Goal input or neutral target/spec files in the workspace). Where have our models, proxy metrics, or surface patches drifted away from or substituted for the real end goal? State clearly what real gaps still separate the current state from the Ultimate Goal and what concrete work is still needed to reach it.
2. **Internal Code/Model Ontology**: Orchestrate an audit of my codebase. Enumerate all the places we have code to work around an underlying ontological issue. Flag `[major]` when checked-in E2E tests bypass public user entrypoints via internal API shortcuts, stitch disconnected single-point fixtures, or mock critical transitions instead of exercising real unbroken flows. Respect E2E test boundaries: E2E covers stable-environment core normal flows complementing unit tests, and NEVER adds meta-tests for test scripts (do NOT flag absent extreme-edge/env-drift/rare-timing E2E cases or absent test-script unit tests as defects).
3. **First-Principles Project Re-Imagination & Greenfield Ideal vs Minimal-Change/Ablation Trade-off**: {FIRST_PRINCIPLES_CORE_CLAUSE} Then weigh that first-principles greenfield ideal against minimal-change & safe ablation for the declared Repo Mode above: in `greenfield` repos favor the optimal from-scratch design; in `brownfield` repos protect live production behavior via minimal changes and safe ablation unless a first-principles redesign pays down high-interest debt enough to justify its blast radius and migration risk.

- **Output Language**: Write all findings, explanations, and `Not checked:` text in **Simplified Chinese**. Keep only validator-required English protocol tokens (`[critical]`, `[major]`, `[minor]`, `[nit]`, `[pre-existing]`, `No issues found.`, `Not checked:`, `VERDICT: APPROVED`, `VERDICT: CHANGES_REQUIRED`).
- **Output Format**: List each goal-alignment gap or ontological workaround one per line (or `No issues found.`): `[Severity] file:line (or Goal-Gap) | deviation from Ultimate Goal or underlying ontological workaround | falsification check | root-cause redesign/action needed (including any re-imagined core or layers to delete)` (mark untouched legacy issues `[pre-existing]`, or `[pre-existing] [critical]`/`[pre-existing] [major]` for real core-path P0/P1 legacy defects; block `[critical]`/`[major]` only on genuine goal-alignment breaks, core-path defects, or structural model breaks). Second-to-last line: `Not checked: <blind spots>`. Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`.
"""


def render_external_goal_handoff(worktree_dir, goal_ref="", repo_mode="brownfield"):
    """Minimal zero-anchor English goal-first prompt for read-only external reviewers (Opus / Codex / GPT)."""
    goal_clean = (goal_ref or "").strip()
    goal_val = goal_clean or "Discover directly from the neutral target/spec/reference files in the AI-Ready workspace below."
    mode_line = _repo_mode_line(repo_mode)
    return f"""# Read-Only Goal-Alignment & Ontological Audit (EXTERNAL_GOAL_AUDIT)
> **ROLE: READ_ONLY_EXTERNAL_AUDITOR (Non-Controller)**: Fresh blank-context read-only external auditor. Do NOT load external workflow skills.
STRICT RULES:
- Read-only inspection ONLY. Do NOT modify, create, or delete any files, do NOT run builds/tests, do NOT perform network access/remote fetches, do NOT spawn subagents, and do NOT run git commit or git push.
- Zero-anchor protocol: do NOT read external ledgers, prior review reports, other models' verdicts, self-reported pass counts, or historical fix narratives. Inspect the AI-Ready workspace and artifacts directly.

- **Ultimate Goal**: {goal_val}
{mode_line}- **AI-Ready Workspace**: `{worktree_dir}`

Compare the current artifacts, implementation, and verification setup directly against the Ultimate Goal above:
1. Have we drifted from the original Ultimate Goal, or substituted proxy metrics / surface workarounds for real goal completion?
2. What concrete gaps (P0/P1 blocking visual, structural, functional, or ontological defects) still separate the current state from the Ultimate Goal, and what specific actions are needed next to reach it?
3. **First-Principles Project Re-Imagination**: {FIRST_PRINCIPLES_CORE_CLAUSE} Then weigh that greenfield ideal against minimal-change & safe-ablation risk trade-offs for the declared Repo Mode above to identify any better-fit path whose payoff clearly justifies its blast radius.

Output concisely in English:
1. Blocking P0/P1 gaps & concrete next actions (exact file/artifact evidence, or `None`)
2. Non-blocking notes & first-principles re-imagination / layers to delete (or `None`)
3. `Not checked: <blind spots>`
4. Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`
"""


def render_focused_handoff(worktree_dir, fix_delta_files, diff_patch_path, evidence_summary_path=""):
    delta_str = ", ".join(fix_delta_files) if fix_delta_files else "(no modified paths in fix-delta.patch)"
    ev_line = f"  - **Recorded Verification Receipts**: `{evidence_summary_path}` *(inspect raw command exits & outputs first)*\n" if evidence_summary_path else ""
    return f"""# Read-Only Focused Code Review (STAGE_1_FOCUSED)
> **ROLE: READ_ONLY_REVIEWER_SUBAGENT (Non-Controller)**: Fresh static code reviewer. Complete review personally (0 subagents). Do NOT load external workflow skills, read ledgers/other reports, modify files, or re-run builds/tests (prove any suspected defect statically from source call chains).

- **Target**: `stage=STAGE_1_FOCUSED` | `worktree={worktree_dir}` | `fix_delta={delta_str}` | `diff_patch={diff_patch_path}`
- **Empirical Verification Evidence & Test Seams**:
{ev_line}  <!-- FILL: Entry action & expected result; real observed output & target build identity; faked vs real end-to-end seams & persistent proof pointer/replay cmd; verdict VERIFIED/INCONCLUSIVE; not yet verified -->
- **Prior Active Findings**:
  <!-- FILL: List each active finding ID (e.g. N1/G1), original file:line, and defect summary -->
- **Review Focus**:
  1. Check each prior ID against `diff_patch`, real source, and one-hop callers: emit exactly one status line per ID (`<ID>: VERIFIED_FIXED <file:line evidence>` or `<ID>: STILL_PRESENT <file:line evidence>`).
  2. Check fix delta for regressions, `vacuously true` tests, weakened assertions, hidden scope/ratchet bypasses, spoofed E2E (flag `[major]` if `[E2E]` commands in `verify-summary.md` execute unit-only suites/no-ops or fix-delta E2E tests bypass public user surfaces via internal API shortcuts / mid-journey seeding), and over-defensive bloat; cap comment/style cleanup suggestions (`/no-comments`, minor wrapper tweaks) at `[minor]`/`[nit]` (non-blocking). Respect E2E boundaries (stable-env core normal flows complementing unit tests; NEVER request meta-tests for test scripts or extreme-edge/env-drift/rare-timing E2E cases).
  3. Treat attached `verify-summary.md` receipts as primary runtime evidence; downgrade speculative concerns lacking a static source call-chain repro (or theoretical micro-races) to `[nit]` or omit them.
- **Output Language**: Write all ID-line evidence, findings, explanations, and `Not checked:` text in **Simplified Chinese**. Keep only validator-required English protocol tokens (`VERIFIED_FIXED`, `STILL_PRESENT`, `[critical]`, `[major]`, `[minor]`, `[nit]`, `[pre-existing]`, `No issues found.`, `Not checked:`, `VERDICT: APPROVED`, `VERDICT: CHANGES_REQUIRED`).
- **Output Format**: Severities `critical`/`major`/`minor`/`nit`/`pre-existing` (block only on realistic production bugs, contract breaks, or gate bypasses; mark unchanged legacy issues `[pre-existing]`, or `[pre-existing] [critical]`/`[pre-existing] [major]` for real core-path P0/P1 legacy defects). Output all `<ID>:` lines first, then any remaining/new/pre-existing findings one per line: `[Severity] file:line | trigger & impact | falsification check | minimal fix` (if none, write `No issues found.` only when all IDs are `VERIFIED_FIXED`). Second-to-last line: `Not checked: <blind spots>`. Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`.
"""


def render_brainstorm_handoff(worktree_dir, goal_ref="", repo_mode="brownfield"):
    """Single-pass zero-anchor English direction-brainstorm prompt for read-only external advisors (Opus / Codex / GPT)."""
    goal_clean = (goal_ref or "").strip()
    goal_val = goal_clean or "Discover directly from the neutral target/spec/reference files in the AI-Ready workspace below."
    mode_line = _repo_mode_line(repo_mode)
    return f"""# Read-Only Architecture Direction Brainstorm (DIRECTION_BRAINSTORM)
> **ROLE: READ_ONLY_DIRECTION_ADVISOR (Non-Controller)**: Fresh blank-context read-only architecture advisor. Do NOT load external workflow skills.
STRICT RULES:
- Read-only inspection ONLY. Do NOT modify, create, or delete any files, do NOT run builds/tests, do NOT perform network access/remote fetches, do NOT spawn subagents, and do NOT run git commit or git push.
- Zero-anchor protocol: inspect the workspace directly from first principles. Do NOT read external ledgers, prior review reports, or pre-drafted plans.

- **Ultimate Goal**: {goal_val}
{mode_line}- **AI-Ready Workspace**: `{worktree_dir}`

Propose the best high-level architecture direction (single-pass advisory — no review-and-revise loop):
1. **First-Principles Project Re-Imagination & Greenfield Ideal**: {FIRST_PRINCIPLES_CORE_CLAUSE}
2. **Repo-Fit Trade-off**: Weighing live production safety, minimal change, and safe ablation against greenfield payoff for the declared Repo Mode above, what direction and key module/data-shape boundaries do you recommend?
3. **One-Way-Door Risks & Alternatives**: Highlight irreversible risks, hidden premises to spike before coding, and 1-2 concrete trade-off options.

Output concisely in English:
1. Recommended direction, challenged premises, core data/boundary shape & layers to delete
2. Greenfield vs minimal-change/ablation trade-off & one-way-door risks
3. Key open questions / spikes to verify before coding
4. `Not checked: <blind spots>`
"""


def _first_heading(text):
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("#"):
            return s
    return ""


def _contains_path_token(text, raw_path):
    if not raw_path:
        return False
    text_low = text.lower()
    for cand in set(_aa.path_aliases(raw_path)):
        if cand.lower() in text_low:
            return True
    return False


def _worktree_has_regular_file(worktree_dir, *parts):
    if not worktree_dir:
        return False
    cur = os.path.realpath(worktree_dir)
    for part in parts:
        nxt = os.path.join(cur, part)
        if _aa.is_reparse_link(nxt):
            return False
        cur = nxt
    if not os.path.isfile(cur):
        return False
    return os.path.realpath(cur).startswith(os.path.realpath(worktree_dir) + os.sep)


def scan_handoff(path, kind, ledger_dir="", worktree_dir="", forbidden_paths=()):
    """Return list of violation messages for a rendered/edited handoff file."""
    if kind not in ("full", "focused", "ontology", "external_goal", "brainstorm"):
        raise ValueError(f"invalid handoff kind: {kind}")
    if not path or not os.path.isfile(path) or os.path.islink(path):
        return [f"handoff file missing or invalid: {path}"]

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except OSError as exc:
        return [f"failed to read handoff {path}: {exc}"]

    if not text.strip():
        return [f"handoff file is empty: {path}"]

    text_m = _aa.mask_worktree_aliases(text, set(_aa.path_aliases(worktree_dir)))
    norm_m = _aa.strip_md_inline(text_m)
    errors = []
    if FILL_MARKER_RE.search(text):
        errors.append("unfilled '<!-- FILL: ... -->' placeholder remains; fill all slots before launching review")
    errors.extend(_scan_controller_leaks(text, norm_m, ledger_dir, worktree_dir, goal_mode=False))

    if kind in ("full", "ontology", "external_goal", "brainstorm"):
        missing_req = _aa.missing_handoff_tokens(kind, text_m)
        if missing_req:
            errors.append(f"{kind} handoff missing required sections: {', '.join(missing_req)}")
        for fp in forbidden_paths or ():
            if fp and _contains_path_token(text, fp):
                errors.append(f"leaks forbidden focused/auxiliary path into unanchored {kind} handoff")
        if HISTORY_TOKEN_RE.search(norm_m):
            errors.append(f"leaks 'decision-history.md' into unanchored {kind} handoff")
        if FIX_DELTA_RE.search(norm_m):
            errors.append(f"leaks 'fix-delta.patch' reference into unanchored {kind} handoff")
        if FULL_PATCH_RE.search(norm_m):
            errors.append(f"leaks 'full.patch' reference into unanchored {kind} handoff")
        if VERIFY_SUMMARY_RE.search(norm_m) or VERIFY_RECEIPTS_RE.search(norm_m):
            errors.append(f"leaks verification receipt file into unanchored {kind} handoff")
        if STATUS_ANCHOR_RE.search(norm_m):
            errors.append(f"leaks prior-round anchor token (VERIFIED_FIXED/STILL_PRESENT) into {kind} handoff")
        if INTERNAL_STATE_TOK_RE.search(norm_m) or PATCH_FIELD_RE.search(norm_m):
            errors.append(f"leaks internal CR state/patch field into unanchored {kind} handoff")
        if FOCUSED_STAGE_RE.search(norm_m):
            errors.append(f"leaks STAGE_1_FOCUSED into unanchored {kind} handoff")
        body_text = _aa.strip_md_inline(_aa.mask_handoff_boilerplate(text_m))
        if _aa.has_unanchored_prose_leak(body_text):
            errors.append(f"leaks prior model verdict or pass-count anchor into unanchored {kind} handoff")
        if kind == "ontology":
            hdr = _first_heading(text_m)
            if "(ONTOLOGY_AUDIT)" not in hdr or _aa.ONTOLOGY_FORBIDDEN_STAGE_RE.search(norm_m):
                errors.append("ontology handoff must contain '(ONTOLOGY_AUDIT)' heading without CR stage tags")
        elif kind == "external_goal":
            hdr = _first_heading(text_m)
            if "(EXTERNAL_GOAL_AUDIT)" not in hdr or CR_STAGE_TOK_RE.search(norm_m):
                errors.append("external_goal handoff must contain '(EXTERNAL_GOAL_AUDIT)' heading without internal CR stage tags")
        elif kind == "brainstorm":
            hdr = _first_heading(text_m)
            if "(DIRECTION_BRAINSTORM)" not in hdr or CR_STAGE_TOK_RE.search(norm_m):
                errors.append("brainstorm handoff must contain '(DIRECTION_BRAINSTORM)' heading without internal CR stage tags")
    elif kind == "focused":
        for fp in forbidden_paths or ():
            if fp and _contains_path_token(text, fp):
                errors.append("leaks forbidden sibling review path into focused handoff")
        if HISTORY_TOKEN_RE.search(norm_m):
            errors.append("leaks 'decision-history.md' into focused handoff")
        if _aa.has_model_verdict(norm_m):
            errors.append("leaks cross-model verdict into focused handoff")

    return errors
