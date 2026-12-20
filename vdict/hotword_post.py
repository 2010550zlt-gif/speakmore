"""Conservative hotword post-processing, shared by the bench harness and the product final text.

Two mechanisms only:
- latin terms: token-level canonicalisation with edit-distance-1 repair (length >= 3);
- cjk terms: exact alias replacement from a curated table (misheard form -> term).
  Distance-1 sliding windows over Chinese are unsafe: common 3-char strings sit within
  edit distance 1 of each other, so the harness mined real damage ("语音输入"->"语音条入",
  "识别任务"->"识别率务") during the 2026-11 AB matrix. Aliases must come from observed
  corrections, never from generic fuzzing.
"""
from __future__ import annotations

import re

_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#._-]*")
_HAS_DIGIT = re.compile(r"\d")


def _distance_le_one(a: str, b: str) -> bool:
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = miss = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            miss += 1
            if miss > 1:
                return False
            j += 1
    return True


def split_terms(hotwords) -> tuple[list[str], list[str]]:
    """Return (latin_terms, cjk_terms) canonical lists from a dict/list config value."""
    raw = list(hotwords.keys()) if isinstance(hotwords, dict) else list(hotwords)
    latin, cjk = [], []
    for term in raw:
        term = term.strip()
        if not term:
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9+#._-]*", term):
            latin.append(term)
        elif re.fullmatch(r"[\u4e00-\u9fff]{2,}", term):
            cjk.append(term)
    return latin, cjk


def apply_hotwords(text: str, hotwords, aliases: dict[str, str] | None = None) -> str:
    if not text:
        return text
    aliases = aliases or {}
    for wrong, term in aliases.items():
        if wrong and wrong != term and wrong in text:
            text = text.replace(wrong, term)
    if not hotwords:
        return text
    latin, _ = split_terms(hotwords)
    lowered = {t.lower(): t for t in latin}

    def fix_token(match):
        token = match.group(0)
        canon = lowered.get(token.lower())
        if canon is not None:
            return canon
        if len(token) < 3 or _HAS_DIGIT.search(token):
            return token
        for term in latin:
            if len(term) >= 3 and _distance_le_one(token.lower(), term.lower()):
                return term
        return token

    return _LATIN_TOKEN.sub(fix_token, text)


def term_recall(text: str, hotwords) -> tuple[int, int]:
    """(hits, total) for terms present in text, case-insensitive for latin terms."""
    terms = list(hotwords.keys()) if isinstance(hotwords, dict) else list(hotwords)
    if not terms:
        return 0, 0
    low = text.lower()
    hits = sum(1 for t in terms if t.lower() in low)
    return hits, len(terms)
