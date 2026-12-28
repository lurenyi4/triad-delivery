"""Per-line language-aware lexical splitter for diff-hygiene.py."""

import re

HASH_COMMENT_EXTS = {".py", ".sh", ".bash", ".zsh", ".rb"}
SLASH_COMMENT_EXTS = {
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt",
    ".scala", ".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp", ".vue", ".svelte", ".php",
}
JS_REGEX_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
BACKTICK_MULTILINE_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".vue", ".svelte"}
TRIPLE_DOUBLE_EXTS = {".py", ".java", ".kt", ".scala"}
TRIPLE_SINGLE_EXTS = {".py"}

JS_REGEX_PREFIX_WORDS = {
    "return", "case", "throw", "in", "of", "typeof", "void",
    "delete", "yield", "await", "new", "else", "do",
}
JS_REGEX_PREFIX_CHARS = set("([{:;,=!?&|~+-*%^")
RUST_CHAR_LIT_RE = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^'\\])'")


def _can_start_js_regex(code_chars):
    prefix = "".join(code_chars).rstrip()
    if not prefix:
        return True
    if prefix.endswith("++") or prefix.endswith("--"):
        return False
    if prefix.endswith("=>"):
        return True
    last = prefix[-1]
    if last in JS_REGEX_PREFIX_CHARS:
        return True
    if last.isalnum() or last in ("_", "$"):
        m = re.search(r"[A-Za-z_$][A-Za-z0-9_$]*$", prefix)
        if m and m.group(0) in JS_REGEX_PREFIX_WORDS:
            if m.start() > 0 and prefix[m.start() - 1] == ".":
                return False
            return True
    return False


def _scan_js_regex_end(line, start):
    """Return index right after closing '/' of JS/TS regex literal starting at line[start]=='/', or -1."""
    i = start + 1
    n = len(line)
    in_class = False
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        elif ch == "/" and not in_class:
            return i + 1
        i += 1
    return -1


def split_code_and_comments(ext, file_lines):
    """Per-line lexical split into (code_part, comment_part, is_pure_comment); masks literal interiors in code_part."""
    use_hash = ext in HASH_COMMENT_EXTS
    use_slash = ext in SLASH_COMMENT_EXTS
    use_triple_double = ext in TRIPLE_DOUBLE_EXTS
    use_triple_single = ext in TRIPLE_SINGLE_EXTS
    triple_double_escapes = ext not in {".kt", ".scala"}
    use_js_regex = ext in JS_REGEX_EXTS
    use_backtick = ext in BACKTICK_MULTILINE_EXTS
    backtick_escapes = ext != ".go"
    is_rust = ext == ".rs"
    in_block = False
    in_triple = None
    in_backtick = False
    results = []

    for idx, line in enumerate(file_lines):
        if idx == 0 and use_hash and line.startswith("#!"):
            results.append((line, "", False))
            continue

        code_chars = []
        comment_chars = []
        in_quote = None
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""
            if in_block:
                comment_chars.append(ch)
                if ch == "*" and nxt == "/":
                    comment_chars.append(nxt)
                    in_block = False
                    i += 2
                    continue
                i += 1
                continue
            if in_triple:
                allow_esc = (in_triple == "'''") or triple_double_escapes
                if allow_esc and ch == "\\" and i + 1 < n:
                    code_chars.append("  ")
                    i += 2
                    continue
                if line[i : i + 3] == in_triple:
                    if not allow_esc and in_triple == '"""':
                        j = i
                        while j < n and line[j] == '"':
                            j += 1
                        if j - i > 3:
                            code_chars.append(" " * (j - i - 3))
                            code_chars.append('"""')
                            in_triple = None
                            i = j
                            continue
                    code_chars.append(in_triple)
                    in_triple = None
                    i += 3
                    continue
                code_chars.append(" ")
                i += 1
                continue
            if in_backtick:
                if backtick_escapes and ch == "\\" and i + 1 < n:
                    code_chars.append("  ")
                    i += 2
                    continue
                if ch == "`":
                    code_chars.append("`")
                    in_backtick = False
                else:
                    code_chars.append(" ")
                i += 1
                continue
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    code_chars.append("  ")
                    i += 2
                    continue
                if ch == in_quote:
                    code_chars.append(ch)
                    in_quote = None
                else:
                    code_chars.append(" ")
                i += 1
                continue
            if use_triple_double and line[i : i + 3] == '"""':
                in_triple = '"""'
                code_chars.append(in_triple)
                i += 3
                continue
            if use_triple_single and line[i : i + 3] == "'''":
                in_triple = "'''"
                code_chars.append(in_triple)
                i += 3
                continue
            if use_backtick and ch == "`":
                in_backtick = True
                code_chars.append(ch)
                i += 1
                continue
            if ch == "'" and is_rust:
                cm = RUST_CHAR_LIT_RE.match(line, i)
                if cm:
                    code_chars.append("'" + (" " * max(0, cm.end() - i - 2)) + "'")
                    i = cm.end()
                    continue
                code_chars.append(ch)
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                code_chars.append(ch)
                i += 1
                continue
            if use_slash and ch == "/" and nxt == "/":
                comment_chars.append(line[i:])
                break
            if use_slash and ch == "/" and nxt == "*":
                in_block = True
                comment_chars.append("/*")
                i += 2
                continue
            if use_js_regex and ch == "/" and nxt not in ("/", "*") and _can_start_js_regex(code_chars):
                end_idx = _scan_js_regex_end(line, i)
                if end_idx != -1:
                    code_chars.append("/" + (" " * max(0, end_idx - i - 2)) + "/")
                    i = end_idx
                    continue
            if use_hash and ch == "#":
                comment_chars.append(line[i:])
                break
            code_chars.append(ch)
            i += 1

        code_part = "".join(code_chars)
        comment_part = "".join(comment_chars)
        is_pure_comment = bool(comment_part.strip()) and not bool(code_part.strip())
        results.append((code_part, comment_part, is_pure_comment))
    return results
