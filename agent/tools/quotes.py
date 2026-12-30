"""
Exact-quote checking. No AI model is involved: a quotation either appears in
the source text or it does not, and any changed words are reported.
"""
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Dict, List, Tuple

EXACT, ALTERED, NOT_FOUND = "EXACT", "ALTERED", "NOT_FOUND"

MIN_QUOTE_WORDS = 3
ALTERED_THRESHOLD = 0.6
_WORD = re.compile(r"\d+(?:[.,:/]\d+)*%?|\w+(?:'\w+)*", re.UNICODE)
_ELLIPSIS = re.compile(r"\s*(?:\[\s*(?:\.{3}|…)\s*\]|\.\s?\.\s?\.(?:\s?\.)?|…)\s*")
_BRACKETS = re.compile(r"\[([^\]]*)\]")
_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "ʼ": "'", "“": '"', "”": '"', "–": "-", "—": "-",
    "‑": "-", "\u00ad": None, "\u200b": None, "\u00a0": " ",
})


def _clean(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").translate(_TRANSLATE)


def tokens(text: str) -> List[Tuple[str, int, int]]:
    """(normalised word, start, end) for every word in already-cleaned text."""
    return [(m.group().casefold(), m.start(), m.end()) for m in _WORD.finditer(text)]


def _find(needle: List[str], hay: List[str], start: int = 0) -> int:
    n = len(needle)
    for i in range(start, len(hay) - n + 1):
        if hay[i] == needle[0] and hay[i:i + n] == needle:
            return i
    return -1


def _closest(needle: List[str], hay: List[str]) -> Tuple[float, int, int]:
    """Best-matching window as (ratio, start, end), anchored on rare words."""
    counts = Counter(hay)
    anchors = sorted({w for w in needle if w in counts}, key=lambda w: counts[w])[:6]
    n = len(needle)
    starts = Counter()
    for word in anchors:
        offsets = [i for i, w in enumerate(needle) if w == word][:3]
        hits = [i for i, w in enumerate(hay) if w == word][:200]
        for h in hits:
            for o in offsets:
                starts[max(0, h - o)] += 1
    best = (0.0, 0, 0)
    for s, _ in starts.most_common(80):
        lo, hi = max(0, s - 2), min(len(hay), s + n + 4)
        window = hay[lo:hi]
        blocks = [b for b in SequenceMatcher(None, needle, window, autojunk=False).get_matching_blocks() if b.size]
        if not blocks:
            continue
        a = lo + max(0, blocks[0].b - blocks[0].a)
        z = min(len(hay), lo + blocks[-1].b + blocks[-1].size + (n - blocks[-1].a - blocks[-1].size))
        ratio = SequenceMatcher(None, needle, hay[a:z], autojunk=False).ratio()
        if ratio > best[0]:
            best = (ratio, a, z)
    return best


def _diff(quote: List[str], source: List[str]) -> List[Dict[str, str]]:
    changes = []
    for op, a1, a2, b1, b2 in SequenceMatcher(None, quote, source, autojunk=False).get_opcodes():
        if op != "equal":
            changes.append({"quoted": " ".join(quote[a1:a2]), "source": " ".join(source[b1:b2])})
    return changes


def check_quote(quote: str, source_text: str, context: int = 140) -> Dict[str, Any]:
    """
    Compare a quotation with source text.

    Case, punctuation, quote style and line breaks are ignored. Marked
    omissions ("...") are allowed when the pieces occur in order, and words
    in [square brackets] are treated as the writer's own insertions.
    """
    text = _clean(source_text)
    src = tokens(text)
    words = [t[0] for t in src]
    parts = [
        [t[0] for t in tokens(_BRACKETS.sub(" ", p))]
        for p in _ELLIPSIS.split(_clean(quote))
    ]
    parts = [p for p in parts if p]
    flat = [w for p in parts for w in p]
    empty = {"similarity": 0.0, "passage": "", "before": "", "after": "", "changes": [], "omissions": False}
    if len(flat) < MIN_QUOTE_WORDS:
        return {**empty, "status": NOT_FOUND, "reason": f"Too short to check: use at least {MIN_QUOTE_WORDS} words."}
    if not words:
        return {**empty, "status": NOT_FOUND, "reason": "The source contains no readable text."}

    def result(status: str, a: int, z: int, ratio: float, changes=None, reason="") -> Dict[str, Any]:
        s, e = src[a][1], src[z - 1][2]
        return {
            "status": status, "similarity": round(ratio, 3), "reason": reason,
            "passage": text[s:e], "before": text[max(0, s - context):s], "after": text[e:e + context],
            "changes": changes or [], "omissions": len(parts) > 1,
        }

    first = pos = -1
    end = 0
    for part in parts:
        pos = _find(part, words, end)
        if pos < 0:
            break
        first = pos if first < 0 else first
        end = pos + len(part)
    if pos >= 0:
        # Pieces scattered across a document are not one quotation.
        if len(parts) == 1 or end - first <= len(flat) + 400:
            return result(EXACT, first, end, 1.0, reason="Every quoted word appears in the source, in order.")

    ratio, a, z = _closest(flat, words)
    if ratio >= ALTERED_THRESHOLD and z > a:
        return result(ALTERED, a, z, ratio, _diff(flat, words[a:z]),
                      "The source has similar wording, but the quotation changes it.")
    return {**empty, "status": NOT_FOUND, "similarity": round(ratio, 3),
            "reason": "This wording was not found in the source."}


def contains_quote(quote: str, source_text: str) -> bool:
    return check_quote(quote, source_text)["status"] == EXACT
