"""Shared ASCII-boundary anti-anchor & AI-Ready workspace hygiene patterns."""

import os
import re

_AL = r"(?<![A-Za-z0-9_])"
_AR = r"(?![A-Za-z0-9_])"
_PL = r"(?<![A-Za-z0-9._-])"
_PR = r"(?![A-Za-z0-9._-])"
_MR = r"(?![A-Za-z0-9_-])"
_MODEL_L = r"(?<![A-Za-z0-9_.-])"
_MODEL_R = r"(?![A-Za-z0-9_-]|\.[A-Za-z])"
_VL = r"(?<![A-Za-z0-9_.-])"

AI_READY_NAV_DOCS = frozenset({
    "readme.md", "agents.md", "claude.md", "gemini.md", "index.md",
    "workspace_map.md", "workspace-map.md", "workspace.md", "target.md",
    "goal.md", "status.md", "progress.md", "handoff.md", "summary.md",
})
HARD_EXCLUDED_DIRS = frozenset({
    "node_modules", "vendor", ".venv", "venv", "build", "dist", "target", "__pycache__", "fixtures", "testdata",
})
EXCLUDED_NAV_DIRS = HARD_EXCLUDED_DIRS | frozenset({
    "adr", "adrs", "tests", "test", "__tests__", "archive", "archives", "changelog", "changelogs",
})
GOAL_TRUTH_DOCS = frozenset({"target.md", "goal.md", "docs/target.md", "docs/goal.md"})
LOCAL_AI_NAV_DOCS = (
    "CLAUDE.local.md", "CLAUDE.override.md", ".claude/CLAUDE.local.md", ".claude/CLAUDE.override.md",
    "AGENTS.local.md", "AGENTS.override.md",
    "GEMINI.local.md", "GEMINI.override.md", ".gemini/GEMINI.local.md", ".gemini/GEMINI.override.md",
)
FIXED_AI_NAV_DOCS = (
    "CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gemini/GEMINI.md",
    "TARGET.md", "GOAL.md", "docs/TARGET.md", "docs/GOAL.md",
)
FROZEN_LOCAL_AI_NAV_DOCS = LOCAL_AI_NAV_DOCS + FIXED_AI_NAV_DOCS
SUBDIR_LOCAL_AI_NAMES = ("CLAUDE.local.md", "CLAUDE.override.md", "AGENTS.local.md", "AGENTS.override.md", "GEMINI.local.md", "GEMINI.override.md")
SUBDIR_FIXED_AI_NAMES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "TARGET.md", "GOAL.md")
SUBDIR_DOT_AI_RELS = (".claude/CLAUDE.md", ".claude/CLAUDE.local.md", ".claude/CLAUDE.override.md", ".gemini/GEMINI.md", ".gemini/GEMINI.local.md", ".gemini/GEMINI.override.md")

LEDGER_DIR_TOKEN_RE = re.compile(
    rf"(?:{_PL}\.agent-ledgers(?:-\d+)?(?:[/\\]|{_PR})"
    rf"|{_PL}delivery-ledger\.tsv{_PR}"
    rf"|(?:\.local[/\\]state|state)[/\\]triad-delivery(?:[/\\]|{_PR}))",
    re.I,
)
LEDGER_ENV_TOKEN_RE = re.compile(rf"(?:\$\{{?(?:LEDGER_DIR|TRIAD_LEDGER_FILE)\}}?|{_AL}(?:LEDGER_DIR|TRIAD_LEDGER_FILE){_AR})")
LOCK_TOKEN_RE = re.compile(rf"{_PL}\.triad\.lock{_PR}", re.I)
BREAKER_TOKEN_RE = re.compile(rf"{_PL}circuit-breaker\.md{_PR}", re.I)
REPO_BREAKER_RE = re.compile(r"(?<![A-Za-z0-9._/\\-])references/circuit-breaker\.md(?![A-Za-z0-9._-])")
HISTORY_TOKEN_RE = re.compile(rf"{_PL}decision-history\.md{_PR}", re.I)
FIX_DELTA_RE = re.compile(rf"{_PL}fix-delta\.patch{_PR}", re.I)
FULL_PATCH_RE = re.compile(rf"{_PL}full\.patch{_PR}", re.I)
VERIFY_SUMMARY_RE = re.compile(rf"{_PL}verify-summary\.md{_PR}", re.I)
VERIFY_RECEIPTS_RE = re.compile(rf"{_PL}verify-receipts\.json{_PR}", re.I)
STATUS_ANCHOR_RE = re.compile(rf"{_AL}(?:VERIFIED_FIXED|STILL_PRESENT){_AR}")
INTERNAL_STATE_TOK_RE = re.compile(
    rf"{_AL}(?:REVIEWED_TREE|PRE_FIX_TREE|GPT_BASE_TREE|RO_INTEGRITY|RO_FP_BEFORE_FILE|E2E_RECEIPTS){_AR}"
)
PATCH_FIELD_RE = re.compile(rf"{_AL}(?:fix_delta|diff_patch)=")
FOCUSED_STAGE_RE = re.compile(rf"{_AL}STAGE_1_FOCUSED{_AR}")
CR_STAGE_TOK_RE = re.compile(rf"{_AL}(?:INITIAL_FULL|STAGE_2_FULL|STAGE_1_FOCUSED|ONTOLOGY_AUDIT){_AR}")
ONTOLOGY_FORBIDDEN_STAGE_RE = re.compile(rf"{_AL}(?:INITIAL_FULL|STAGE_2_FULL|STAGE_1_FOCUSED){_AR}")

# Structured attribution grammar with bounded qualifiers and disjoint connectors guarantees linear O(n) matching.
_EM = r"[✅❌🟢🔴🟡⚪✔☑✖]\ufe0f?"
_BR = r"[\[\(【]"
_DECO = rf"(?:{_BR}[ \t]*(?:{_EM}[ \t]*)?|{_EM}[ \t]*(?:{_BR}[ \t]*)?)?"
_DECO_REQ = rf"(?:{_BR}[ \t]*(?:{_EM}[ \t]*)?|{_EM}[ \t]*(?:{_BR}[ \t]*)?)"
_MODEL_VER = r"(?:[- ](?:[rv]?\d+(?:\.\d+)*o?|codex|opus|sonnet|haiku|mini|nano|pro|max|turbo|xhigh|high|low|flash|lite|code))*"
_MODEL_TOK = rf"{_MODEL_L}(?:GPT{_MODEL_VER}|Claude{_MODEL_VER}|Opus{_MODEL_VER}|Sonnet{_MODEL_VER}|Codex{_MODEL_VER}|Gemini{_MODEL_VER}|DeepSeek{_MODEL_VER}|(?-i:o[134]){_MODEL_VER}|Neon){_MODEL_R}"
_QUAL_EN = (
    r"[Rr]\d+(?:[-/][Rr]\d+)?|self-review|read-only(?:[ \t]+(?:review|audit))?"
    r"|blind[ \t]+review|code[ \t]+review|cr|ontology|review|audit|verdict|result"
)
_QUAL_ZH = r"\([^)\n]{1,24}\)|（[^）\n]{1,24}）|盲审|自审|复核|复审|审查|审核|评审|终审|结论"
_MODEL_QUAL = rf"(?:[ \t]+(?:{_QUAL_EN})|[ \t]*(?:{_QUAL_ZH})){{0,3}}"
_PUNCT_CONN = rf"[ \t]*(?:[:：—\|]|--?|->)[ \t]*{_DECO}(?:(?:is|has)[ \t]+|已[ \t]*)?"
_SPACE_CONN = rf"(?:[ \t]+(?:(?:is|has)[ \t]+)?{_DECO}|[ \t]*已[ \t]*{_DECO})"
_ZH_VERDICT = r"已通过|通过验收|已批准|全绿通过"
_PASS_TERM = rf"(?:(?-i:PASS){_MR}|pass(?=[ \t]*(?:{_EM}|$|[\]\)】\|,，.。;；!！—–(（]|--(?![A-Za-z0-9]))))"
_EN_VERDICT_PUNCT = rf"{_VL}(?:(?:approved|verified|passed|lgtm|0[ \t]*p0/p1){_MR}|{_PASS_TERM})"
_EN_VERDICT_SPACE = rf"{_VL}(?:approved|verified|passed|lgtm|0[ \t]*p0/p1){_MR}"
_EN_VERDICT_REV = rf"{_VL}(?:approved|verified|passed|lgtm){_MR}"
_REV_CONN_EN = r"(?:[ \t]+(?:by|from)[ \t]+|[ \t]*(?:[:：—(\[（]|--?|->)[ \t]*)"
_REV_CONN_ZH = r"[ \t]*(?:(?:由|经|[:：—\|(\[（]|--?|->)[ \t]*)?"
_ZH_TERM_PASS = rf"通过(?=[ \t]*(?:{_EM}|$|[\]\)】\|,，.。;；!！]))"
_MODEL_VERDICT_RE = re.compile(
    rf"(?:{_MODEL_TOK}{_MODEL_QUAL}"
    rf"(?:{_PUNCT_CONN}{_EN_VERDICT_PUNCT}"
    rf"|{_SPACE_CONN}{_EN_VERDICT_SPACE}"
    rf"|[ \t]*(?:[:：—\|]|--?|->)[ \t]*{_DECO}(?:{_ZH_VERDICT}|{_ZH_TERM_PASS})"
    rf"|[ \t]*{_DECO}(?:{_ZH_VERDICT})"
    rf"|(?:[ \t]*(?:盲审|自审|复核|复审|审查|审核|评审|终审|结论)|[ \t]+(?:review|audit))[ \t]*(?:(?:[:：—\|]|--?|->)[ \t]*)?{_DECO}通过)"
    rf"|{_EN_VERDICT_REV}(?:{_REV_CONN_EN}{_MODEL_TOK}|[ \t]*\|[ \t]*{_MODEL_TOK}[ \t]*(?:\||$))"
    rf"|(?:{_ZH_VERDICT}){_REV_CONN_ZH}{_MODEL_TOK})",
    re.I | re.M,
)


def has_model_verdict(text):
    """Detect model-attributed verdicts via structured EN/ZH attribution grammar without ReDoS."""
    return bool(_MODEL_VERDICT_RE.search(text))


PASS_COUNT_ANCHOR_RE = re.compile(
    rf"(?:{_AL}\d+[ \t]*/[ \t]*\d+"
    rf"(?:(?:[ \t]+(?:E2E|unit|core|all)(?:[ \t]+(?:tests?|checks?|cases?|assertions?|E2E)|[ \t]*(?:测试|用例|项|条))?"
    rf"|[ \t]+(?:tests?|checks?|cases?|assertions?)"
    rf"|[ \t]*(?:测试|用例|项|条))"
    rf"(?:[ \t]+(?:passed|passing|pass|verified|green|approved|ok){_AR}|[ \t]*(?:通过|[✅🟢✔☑]\ufe0f?))"
    rf"|[ \t]+(?:(?:passed|passing|green){_AR}|verified(?=[ \t]*(?:$|[\.,;!?\)）\]】\|—–✅🟢✔☑]|--|(?:in|on|with|by|for|after|against){_AR})))|[ \t]*(?:通过|[✅🟢✔☑]\ufe0f?))"
    rf"|{_AL}(?:all[ \t]+)?\d+[ \t]+(?:E2E[ \t]+|unit[ \t]+|core[ \t]+)?(?:tests?|checks?|cases?|assertions?|E2E)[ \t]+"
    rf"(?:passed|passing|(?-i:PASS)|verified|green|ok){_AR}"
    rf"|{_AL}(?:(?:E2E|unit|core|integration)[ \t]+)?(?:tests?|checks?|cases?|assertions?|E2E)[ \t]*[:：][ \t]*\d+[ \t]+"
    rf"(?:passed|passing|verified|green|ok){_AR}"
    rf"|{_AL}\d+[ \t]+passed(?:[ \t]+in[ \t]+\d+(?:\.\d+)?[ \t]*(?:s|sec|secs|seconds|ms|m){_AR}"
    rf"|[ \t]*,[ \t]*\d+[ \t]+(?:skipped|xfailed|xpassed|deselected|warnings?){_AR})"
    rf"|{_AL}(?:\d+[ \t]+passed[ \t]*,[ \t]*0[ \t]+failed|0[ \t]+failed[ \t]*,[ \t]*\d+[ \t]+passed){_AR}"
    rf"|{_AL}all[ \t]+(?:E2E[ \t]+|unit[ \t]+|core[ \t]+)?(?:tests?|checks?|cases?|assertions?|E2E)[ \t]+(?:passed|verified){_AR}"
    rf"|{_AL}(?:(?:remaining|current|found|total)[ \t]+0[ \t]*(?:P0/P1|critical/major|blockers?)"
    rf"|0[ \t]*(?:P0/P1|critical/major|blockers?)[ \t]+(?:remaining|left|found|detected)"
    rf"|100%[ \t]*(?:passed|verified)|(?<!be )100%[ \t]*passing|(?-i:ALL[ \t]+RESOLVED)){_AR}"
    rf"|(?:当前|剩余|仅剩|共)[ \t]*(?:0|零)[ \t]*(?:P0/P1|critical/major|blockers?)"
    rf"|已全部通过|全绿通过|已全量通过)",
    re.I,
)
VERDICT_BANNER_RE = re.compile(
    rf"(?:{_AL}VERDICT[ \t]*[:：][ \t]*{_DECO}(?:APPROVED|VERIFIED|NOT[_ ]VERIFIED|INCONCLUSIVE|PASSED|PASS|LGTM|CHANGES_REQUIRED|CHANGES_REQUESTED){_MR}"
    rf"|{_AL}Prior[ \t]+(?:Review|CR|Audit)[ \t]*[:：][ \t]*{_DECO}(?:approved|verified|passed|pass|lgtm|no[ \t]+issues[ \t]+found){_MR}"
    rf"|{_AL}(?:Review|CR|Audit)[ \t]*[:：][ \t]*(?:{_DECO}(?-i:APPROVED|VERIFIED|PASSED|PASS|LGTM){_MR}|{_DECO}No[ \t]+issues[ \t]+found(?![A-Za-z0-9_]))"
    rf"|(?:(?:审查|审核|评审|盲审|自审|复审|终审|复核|测试|盲测|复测|验收)(?:结论|结果)|(?<![\u4e00-\u9fff])(?:结论|结果))[ \t]*[:：][ \t]*{_DECO}(?:已通过|通过验收|(?:通过|未通过|不通过|未验证|失败|不确定|待验证)(?=[ \t]*(?:{_EM}|$|[\]\)】）\|,，.。;；!！—–(（]|--(?![A-Za-z0-9])))|(?:APPROVED|VERIFIED|NOT[_ ]VERIFIED|INCONCLUSIVE|FAILED|FAIL|UNCONFIRMED|PASSED|PASS){_MR}))",
    re.I | re.M,
)
GOAL_PROTOCOL_RE = re.compile(
    rf"{_VL}(?:(?-i:CHANGES_REQUIRED|CHANGES_REQUESTED|VERIFIED_FIXED|STILL_PRESENT)|LGTM){_AR}",
    re.I,
)
INLINE_STATUS_VERDICT_RE = re.compile(
    rf"(?:(?:^|(?:—|\|)[ \t]*|--[ \t]+)[ \t]*(?i:STATUS)[ \t]*[:：][ \t]*{_DECO}(?:APPROVED|VERIFIED|PASSED|PASS){_MR}(?![ \t]*(?:->|=>|→|⇒))"
    rf"|{_AL}STATUS{_AR}[ \t]*[:：][ \t]*{_DECO}(?:APPROVED|VERIFIED|PASSED|PASS|OK){_MR}(?![ \t]*(?:->|=>|→|⇒)))",
    re.M,
)

_TRAIL_EM = rf"[ \t]*{_EM}"
_OPT_EM = rf"(?:[ \t]*{_EM})?"
_VAL_END = rf"(?=[ \t]*(?:{_EM}|$|[\]\)】\|，.。;；!！—–(（]|--))"
_STATUS_EN_VAL = r"(?:NOT[ \t]+STARTED|OPEN|PENDING|WIP|TODO|IN[ \t]+PROGRESS|BLOCKED|DRAFT|DONE|COMPLETED|COMPLETE|100%[ \t]+COMPLETE(?:D)?|PASSED|PASS|GREEN|APPROVED|VERIFIED)"
_STATUS_ZH_VAL = r"(?:未开始|待开始|进行中|待修复|已阻塞|已完成|已通过|全部通过|通过验收|通过)"
_CAPS_BANNER_EN = r"(?-i:NOT[ \t]+STARTED|WIP|TODO|IN[ \t]+PROGRESS|BLOCKED|DONE|COMPLETED|COMPLETE|100%[ \t]+COMPLETE(?:D)?|PASSED|PASS|GREEN|APPROVED|VERIFIED)"
_TERM_ZH_STRICT = r"(?:未开始|待开始|待修复|已阻塞|已通过|全部通过|通过验收)"
_STATUS_EN_KEY = r"(?:(?:Current|Project|Delivery|Task|Overall|Build|Review|Implementation|Release|Rollout|Phase[ \t]+\d+|Step[ \t]+\d+)[ \t]+)?(?:Status|State|Progress)"
_STATUS_ZH_KEY = r"(?:(?:当前|项目|任务|整体|交付|实施|发布|阶段[ \t]*\d+)[ \t]*)?(?:状态|进度)"
_PHASE_LINE_KEY = r"(?:Phase[ \t]+\d+|Step[ \t]+\d+|阶段[ \t]*\d+)"
_PHASE_TBL_KEY = r"(?:(?:Current|Project|Delivery|Task|Overall|Build|Review|Implementation|Release|Rollout)[ \t]+(?:Status|State|Progress)|(?:当前|项目|任务|整体|交付|实施|发布)[ \t]*(?:状态|进度)|Phase[ \t]+\d+|Step[ \t]+\d+|阶段[ \t]*\d+)"
_NO_ARROW = r"(?![ \t]*(?:->|=>|→|⇒))"
_LINE_STATUS_VAL = rf"(?:{_DECO}{_CAPS_BANNER_EN}{_MR}{_OPT_EM}|{_DECO_REQ}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}|{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_TRAIL_EM}|{_DECO}(?:{_STATUS_EN_VAL}{_MR}{_VAL_END}|{_STATUS_ZH_VAL}{_VAL_END}))"
_PHASE_LINE_VAL = rf"(?:{_DECO}{_CAPS_BANNER_EN}{_MR}{_OPT_EM}|{_DECO_REQ}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}|{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_TRAIL_EM}|{_DECO}{_TERM_ZH_STRICT}{_VAL_END})"
_TWO_COL_KEY = r"(?:(?-i:Status|STATUS|State|STATE|Progress|PROGRESS)|状态|进度)"
_BADGE_OR_CAPS_CELL = rf"(?:{_DECO}{_CAPS_BANNER_EN}{_MR}{_OPT_EM}|{_DECO_REQ}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}|{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_TRAIL_EM}|{_DECO}{_TERM_ZH_STRICT}{_OPT_EM})"
STALE_STATUS_BANNER_RE = re.compile(
    rf"(?:^(?:[ ]*(?:[#>*+-]+|\d+[.)])[ \t]+)?{_DECO}(?:(?:{_STATUS_EN_KEY}|{_STATUS_ZH_KEY})[ \t]*[:：][ \t]*{_LINE_STATUS_VAL}|{_PHASE_LINE_KEY}[ \t]*[:：][ \t]*{_PHASE_LINE_VAL}){_NO_ARROW}"
    rf"|(?:(?:—|\|)[ \t]*|--[ \t]+){_DECO}(?:(?:{_STATUS_EN_KEY}|{_STATUS_ZH_KEY})[ \t]*[:：][ \t]*{_LINE_STATUS_VAL}|{_PHASE_LINE_KEY}[ \t]*[:：][ \t]*{_PHASE_LINE_VAL}){_NO_ARROW}"
    rf"|^[ ]*\|[ \t]*{_DECO}{_TWO_COL_KEY}[ \t]*\|[ \t]*{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}[\]\)】]?(?:[ \t]*\|)?[ \t]*$"
    rf"|^[ ]*\|[ \t]*{_DECO}{_PHASE_TBL_KEY}[ \t]*\|[ \t]*{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}[\]\)】]?[ \t]*(?:\||$)"
    rf"|^[ ]*\|[ \t]*{_DECO}(?:Progress|进度)[ \t]*\|[ \t]*{_DECO}(?:{_STATUS_EN_VAL}{_MR}|{_STATUS_ZH_VAL}){_OPT_EM}[\]\)】]?[ \t]*(?:\||$)"
    rf"|^[ ]*\|[ \t]*{_DECO}(?:Status|State|状态)[ \t]*\|[ \t]*{_BADGE_OR_CAPS_CELL}[\]\)】]?[ \t]*(?:\||$))",
    re.I | re.M,
)

_LOCAL_OVERRIDE_RE = re.compile(r"^.*\.(?:local|override)\.md$")
_ACTIVE_NAV_STEM_RE = re.compile(r"^(?:(?:.*[-_])?(?:status|handoff|target|goal|progress)|.*\.(?:local|override))\.md$")
_DIFF_NAV_STEM_RE = re.compile(r"^(?:.*[-_])?(?:report|audit|summary)\.md$")
_MD_INLINE_RE = re.compile(
    r"\*{2,3}|_{2,3}|`|(?<![A-Za-z0-9_*])\*(?=[^\s*])|(?<=[^\s*])\*(?![A-Za-z0-9_*])"
    r"|(?<![^\s|:：,，.。;；!！?？(（\[【])_(?=[^\s_])|(?<=[^\s_])_(?=$|[\s|:：,，.。;；!！?？)）}\]】])"
)
_PROTO_PAIR_RE = re.compile(
    r"(?:`VERDICT: APPROVED`, `VERDICT: CHANGES_REQUIRED`"
    r"|Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`)"
)
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-+:?$")
_STATUS_COL_HDR_RE = re.compile(rf"^(?:{_STATUS_EN_KEY}|{_STATUS_ZH_KEY}|Verdict|Review|CR|结论|裁决)$", re.I)
_DOMAIN_STATE_HDR_RE = re.compile(r"^(?:Status|State|状态)$", re.I)
_TABLE_STATUS_CELL_RE = re.compile(
    rf"^{_BADGE_OR_CAPS_CELL}[\]\)】]?(?:[ \t]*(?:$|[(（—–]|--))",
    re.I,
)
_CODE_LIT_CELL_RE = re.compile(r"^(`+)(?!`)[A-Za-z_][A-Za-z0-9_]*\1$")

FP_REQUIRED_SEQUENCE = ("First-Principles Project Re-Imagination", "irreducible ground-truth", "challenge inherited premises and boundaries", "re-imagine from first principles", "delete/ablate", "ablation", "declared Repo Mode above")
_DYNAMIC_SLOT_RE = re.compile(r"^([ \t]*-[ \t]*\*\*(?:Ultimate Goal|AI-Ready Workspace)\*\*:)[ \t]*.*$", re.M)
_REQUIRED_HANDOFF_TOKENS = {
    "full": ("ROLE: READ_ONLY_REVIEWER_SUBAGENT", "Self-Discovery & Anti-Anchoring Protocol", "- **Repo Mode**:", "VERDICT: APPROVED", "VERDICT: CHANGES_REQUIRED"),
    "ontology": ("ROLE: READ_ONLY_AUDIT_SUBAGENT", "zero inherited round history", "- **Repo Mode**:", "Goal-Alignment & Proxy-Gap Ontology", "Internal Code/Model Ontology", *FP_REQUIRED_SEQUENCE, "Greenfield Ideal vs Minimal-Change/Ablation Trade-off", "VERDICT: APPROVED", "VERDICT: CHANGES_REQUIRED"),
    "external_goal": ("ROLE: READ_ONLY_EXTERNAL_AUDITOR", "Read-only inspection ONLY", "- **Ultimate Goal**:", "- **Repo Mode**:", "- **AI-Ready Workspace**:", *FP_REQUIRED_SEQUENCE, "VERDICT: APPROVED", "VERDICT: CHANGES_REQUIRED"),
    "brainstorm": ("ROLE: READ_ONLY_DIRECTION_ADVISOR", "Read-only inspection ONLY", "- **Ultimate Goal**:", "- **Repo Mode**:", "- **AI-Ready Workspace**:", *FP_REQUIRED_SEQUENCE),
}


def is_local_override_nav_doc(rel):
    """Return True if basename is a *.local.md or *.override.md AI nav override file."""
    return bool(_LOCAL_OVERRIDE_RE.match(os.path.basename((rel or "").replace("\\", "/")).lower()))


def strip_md_inline(text):
    """Remove inline Markdown emphasis/code delimiters (** / __ / ` / * / _) for semantic banner matching."""
    return _MD_INLINE_RE.sub("", text or "")


try:
    from .triad_compat import is_link_or_reparse as is_reparse_link
except ImportError:
    import importlib.util as _ilu
    _cs = _ilu.spec_from_file_location("_triad_compat", os.path.join(os.path.dirname(os.path.realpath(__file__)), "triad_compat.py"))
    _cm = _ilu.module_from_spec(_cs); _cs.loader.exec_module(_cm)
    is_reparse_link = _cm.is_link_or_reparse


def canon_rel_path(rel_path, is_nt=None):
    """Normalize a repo-relative path to POSIX while preserving case, leading dot-dirs, and POSIX backslashes."""
    nt = (os.name == "nt") if is_nt is None else is_nt
    norm = (rel_path or "").replace("\\", "/") if nt else (rel_path or "")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def norm_rel_path(rel_path):
    """Normalize a repo-relative path to lowercase POSIX for case-insensitive pattern matching."""
    return canon_rel_path(rel_path).lower()


def path_aliases(raw_path):
    """Return normalized path aliases (>3 chars, including ~/ HOME expansion) for leak/mask detection."""
    if not raw_path:
        return ()
    raw, real = raw_path.rstrip("/\\"), os.path.realpath(raw_path).rstrip("/\\")
    aliases = {raw, real}
    for p in list(aliases):
        pp = p.replace("\\", "/")
        aliases.update((pp, pp.replace("/", "\\")))
        if os.name == "nt" and len(pp) >= 2 and (len(pp) == 2 or pp[2] == "/"):
            if pp[0].isalpha() and pp[1] == ":":
                aliases.add("/" + pp[0].lower() + pp[2:])
            elif pp[0] == "/" and pp[1].isalpha():
                drv = pp[1].upper() + ":" + pp[2:]
                aliases.update((drv, drv.replace("/", "\\")))
        if pp.startswith("/private/tmp/"):
            aliases.add("/tmp/" + pp[len("/private/tmp/"):])
        elif pp == "/private/tmp":
            aliases.add("/tmp")
        if pp.startswith("/private/var/"):
            aliases.add("/var/" + pp[len("/private/var/"):])
    home_cands = [os.path.expanduser("~")]
    if os.name == "nt" and (os.environ.get("HOME") or "").strip():
        home_cands.append(os.environ["HOME"].strip())
    _bare_drv = lambda s: os.name == "nt" and len(s) == 2 and s[1] == ":"
    homes = set()
    for home_exp in home_cands:
        home_raw = home_exp.rstrip("/\\") if home_exp and home_exp != "~" else ""
        if home_raw and not _bare_drv(home_raw):
            for h in (home_raw, os.path.realpath(home_raw).rstrip("/\\")):
                if h and h != "/" and not _bare_drv(h):
                    homes.add(h.replace("\\", "/"))
    for h in homes:
        h_pfx, h_low = h + "/", (h + "/").lower()
        for p in list(aliases):
            p_posix = p.replace("\\", "/")
            if p_posix.lower().startswith(h_low) if os.name == "nt" else p_posix.startswith(h_pfx):
                tail = p_posix[len(h_pfx):]
                aliases.add("~/" + tail)
                if os.name == "nt":
                    aliases.add("~\\" + tail.replace("/", "\\"))
    return tuple(sorted(a for a in aliases if a and len(a) > 3))


def _strip_nt_ext_prefix(p):
    low = p.lower()
    for pfx in ("//?/unc/", "//??/unc/", "/??/unc/"):
        if low.startswith(pfx):
            return "//" + p[len(pfx):], True, True
    for pfx in ("//?/", "//??/", "/??/"):
        if p.startswith(pfx):
            return p[len(pfx):], True, False
    return p, False, False


def _split_raw_link_target(wt_real, link_tgt, ci, is_nt=None):
    """Split a raw symlink/junction target without lexical '..' collapsing; reject targets outside wt_real."""
    if not link_tgt:
        return None, None
    nt = (os.name == "nt") if is_nt is None else is_nt
    if nt:
        raw, had_ext, from_unc = _strip_nt_ext_prefix(link_tgt.replace("\\", "/"))
        wt_norm = _strip_nt_ext_prefix(wt_real.replace("\\", "/"))[0].rstrip("/")
        is_drv = len(raw) >= 3 and raw[0].isascii() and raw[0].isalpha() and raw[1] == ":" and raw[2] == "/"
        if had_ext and not (is_drv or (from_unc and len(raw) > 2)):
            return None, None
        trailing_slash = raw.endswith("/")
        if len(raw) >= 2 and raw[1] == ":" and not is_drv:
            return None, None
        is_abs = raw.startswith("/") or is_drv
    else:
        raw, wt_norm = link_tgt, wt_real.rstrip("/")
        trailing_slash, is_abs = raw.endswith("/"), raw.startswith("/")
    if is_abs:
        if raw.startswith("//") != wt_norm.startswith("//"):
            return None, None
        if nt and raw.startswith("/") and not raw.startswith("//"):
            return None, None
        wt_parts = [s for s in wt_norm.split("/") if s]
        tgt_parts = [s for s in raw.split("/") if s]
        if len(tgt_parts) < len(wt_parts):
            return None, None
        for i, (a, b) in enumerate(zip(tgt_parts, wt_parts)):
            if (a.lower() != b.lower()) if (ci or (nt and i == 0)) else (a != b):
                return None, None
        segs = tgt_parts[len(wt_parts):]
        if nt and any(":" in s for s in segs):
            return None, None
        return True, segs + (["."] if trailing_slash else [])
    segs = [s for s in raw.split("/") if s]
    if nt and any(":" in s for s in segs):
        return None, None
    return False, segs + (["."] if trailing_slash else [])


def is_ai_ready_nav_doc(rel_path, include_stems=True):
    """Return True if repo-relative path is a monitored AI-Ready nav/goal/status doc outside excluded dirs."""
    norm = norm_rel_path(rel_path)
    if not norm:
        return False
    parts = [p for p in norm.split("/") if p]
    if not parts or parts[-1].startswith("."):
        return False
    base = parts[-1]
    is_local_ov = bool(include_stems and _LOCAL_OVERRIDE_RE.match(base))
    matched = base in AI_READY_NAV_DOCS or is_local_ov
    if not matched and include_stems:
        matched = bool(_ACTIVE_NAV_STEM_RE.match(base)) or (include_stems is True and bool(_DIFF_NAV_STEM_RE.match(base)))
    if not matched:
        return False
    excl = HARD_EXCLUDED_DIRS if is_local_ov else EXCLUDED_NAV_DIRS
    return not any(seg in excl for seg in parts[:-1])


def _strip_dynamic_slots(text):
    return _DYNAMIC_SLOT_RE.sub(r"\1 <SLOT>", text or "")


def missing_first_principles_sequence(text):
    """Return missing or out-of-order first-principles re-imagination clauses in required sequence."""
    body = _strip_dynamic_slots(text)
    pos = 0
    for tok in FP_REQUIRED_SEQUENCE:
        idx = body.find(tok, pos)
        if idx < 0:
            return [tok if tok not in body else f"out-of-order:{tok}"]
        pos = idx + len(tok)
    return []


def missing_handoff_tokens(kind, text):
    """Return required structural tokens missing (or out-of-sequence first-principles clauses) from a handoff."""
    body = _strip_dynamic_slots(text)
    missing = [tok for tok in _REQUIRED_HANDOFF_TOKENS.get(kind, ()) if tok not in body]
    if kind in ("ontology", "external_goal", "brainstorm"):
        missing.extend(x for x in missing_first_principles_sequence(body) if x not in missing)
    return missing


def mask_worktree_aliases(text, worktree_aliases=()):
    """Mask exact worktree path aliases only (used by validate_goal_ref without template protocol exemption)."""
    out = text or ""
    for alias in sorted(worktree_aliases or (), key=len, reverse=True):
        if alias:
            out = re.sub(re.escape(alias), "<WORKTREE>", out, flags=re.I)
    return out


def mask_handoff_boilerplate(text, worktree_aliases=()):
    """Mask exact worktree path aliases and exact template verdict-spec pairs (never whole lines)."""
    return _PROTO_PAIR_RE.sub("<PROTO_VERDICT_SPEC>", mask_worktree_aliases(text, worktree_aliases))


def has_unanchored_prose_leak(norm_text):
    """Unified semantic anchor detector shared across validate_goal_ref and scan_handoff."""
    return bool(
        has_model_verdict(norm_text)
        or PASS_COUNT_ANCHOR_RE.search(norm_text)
        or VERDICT_BANNER_RE.search(norm_text)
        or GOAL_PROTOCOL_RE.search(norm_text)
        or INLINE_STATUS_VERDICT_RE.search(norm_text)
        or STALE_STATUS_BANNER_RE.search(norm_text)
    )


def has_workspace_nav_leak(line, in_fence=False, forbidden_tokens=()):
    """Return True if a line in an AI-Ready navigation doc contains anchor/status/ledger contamination."""
    norm = strip_md_inline(line)
    if forbidden_tokens:
        raw_low = (line or "").lower()
        if any(tok and tok.lower() in raw_low for tok in forbidden_tokens):
            return True
    if (
        LEDGER_DIR_TOKEN_RE.search(norm)
        or LOCK_TOKEN_RE.search(norm)
        or VERIFY_SUMMARY_RE.search(norm)
        or VERIFY_RECEIPTS_RE.search(norm)
        or FIX_DELTA_RE.search(norm)
        or HISTORY_TOKEN_RE.search(norm)
    ):
        return True
    if not in_fence:
        return bool(has_unanchored_prose_leak(norm) or LEDGER_ENV_TOKEN_RE.search(norm))
    return bool(
        has_model_verdict(norm)
        or PASS_COUNT_ANCHOR_RE.search(norm)
        or VERDICT_BANNER_RE.search(norm)
        or STATUS_ANCHOR_RE.search(norm)
    )


def _split_md_table_row(line):
    s = line.strip()
    if "|" not in s:
        return None
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    raw_cells = [c.strip() for c in s.split("|")]
    return (raw_cells, [strip_md_inline(c).strip() for c in raw_cells]) if len(raw_cells) >= 2 else None


def scan_workspace_nav_lines(lines, forbidden_tokens=()):
    """Return list of (1-based lineno, raw_line) with anchor leaks, tracking code fences and table status columns."""
    hits = []
    fence_char, fence_len = "", 0
    pending_hdr, status_cols = None, {}
    for lineno, raw_line in enumerate(lines, 1):
        m = _FENCE_OPEN_RE.match(raw_line)
        if not fence_char:
            if m:
                tok = m.group(1)
                if tok[0] == "~" or "`" not in raw_line[m.end():]:
                    fence_char, fence_len = tok[0], len(tok)
                    pending_hdr, status_cols = None, {}
                    continue
        else:
            if m and m.group(1)[0] == fence_char and len(m.group(1)) >= fence_len and not raw_line[m.end():].strip():
                fence_char, fence_len = "", 0
                continue
        in_fence = bool(fence_char)
        if has_workspace_nav_leak(raw_line, in_fence=in_fence, forbidden_tokens=forbidden_tokens):
            hits.append((lineno, raw_line))
            continue
        if in_fence:
            continue
        parsed = _split_md_table_row(raw_line)
        if parsed is None:
            pending_hdr, status_cols = None, {}
            continue
        raw_cells, cells = parsed
        if all(_TABLE_SEP_CELL_RE.match(c) for c in cells):
            if pending_hdr:
                status_cols = {
                    i: bool(_DOMAIN_STATE_HDR_RE.match(h))
                    for i, h in enumerate(pending_hdr)
                    if _STATUS_COL_HDR_RE.match(h)
                }
                pending_hdr = None
            continue
        if status_cols:
            if any(
                i < len(cells)
                and not (allow_code and _CODE_LIT_CELL_RE.fullmatch(raw_cells[i]))
                and _TABLE_STATUS_CELL_RE.match(cells[i])
                for i, allow_code in status_cols.items()
            ):
                hits.append((lineno, raw_line))
        else:
            pending_hdr = cells
    return hits
