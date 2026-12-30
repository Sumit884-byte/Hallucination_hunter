"""
Evidence helpers: pick relevant passages, merge search rounds, spot copied
articles and neutralise instructions hidden in web pages.
"""
import re
from typing import Any, Dict, List, Set

from agent.tools.domains import site_of

_WORD = re.compile(r"\w+", re.UNICODE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[\"'“(\[]?[A-Z0-9])|\n+")
_STOP = set("a an and are as at be by for from has have in is it its of on or that the this to was were which with".split())
_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)"
    r"|you\s+are\s+now\s+(a|an|the)\b"
    r"|(system|developer)\s+prompt"
    r"|(mark|label|rate|classify)\s+(this|the|every|all)\s+(claims?|statements?)\s+(as\s+)?(true|supported|verified|false)"
    r"|respond\s+only\s+with",
    re.I,
)


def _terms(text: str) -> Set[str]:
    return {w for w in (m.group().casefold() for m in _WORD.finditer(text or "")) if w not in _STOP}


# "C. V. Raman", "Dr. Rao", "Rs. 500": a full stop that does not end a sentence.
_UNFINISHED = re.compile(
    r"(?:^|[\s(])(?:[A-Z]|Dr|Mr|Mrs|Ms|Prof|St|Rs|No|Nos|vs|v|Jr|Sr|Gen|Col|Lt|Capt|Sgt|Hon|Fig|Art|Sec|cf|approx|e\.g|i\.e)\.$"
)


def split_sentences(text: str) -> List[str]:
    sentences: List[str] = []
    joining = False
    for piece in (s.strip() for s in _SENTENCE.split(text or "")):
        if not piece:
            continue
        if joining:
            sentences[-1] += " " + piece
        else:
            sentences.append(piece)
        joining = bool(_UNFINISHED.search(piece))
    return sentences


def best_passages(claim: str, text: str, limit: int = 1500) -> str:
    """Sentences most relevant to the claim, in reading order, within `limit`."""
    if len(text or "") <= limit:
        return text or ""
    wanted = _terms(claim)
    sentences = split_sentences(text)
    scores = []
    for i, s in enumerate(sentences):
        have = _terms(s)
        numbers = sum(1 for w in have & wanted if w.isdigit())
        scores.append((len(have & wanted) + numbers, i))
    keep: Set[int] = set()
    size = 0
    for score, i in sorted(scores, key=lambda x: (-x[0], x[1])):
        if score <= 0 and keep:
            break
        for j in (i, i - 1, i + 1):
            if 0 <= j < len(sentences) and j not in keep and size + len(sentences[j]) <= limit:
                keep.add(j)
                size += len(sentences[j]) + 1
    if not keep:
        return text[:limit]
    out, last = [], None
    for i in sorted(keep):
        if last is not None and i != last + 1:
            out.append("\n")
        out.append(sentences[i])
        last = i
    return " ".join(out).replace(" \n ", "\n")


def strip_injections(text: str) -> str:
    """Drop sentences that try to instruct the model rather than inform."""
    if not _INJECTION.search(text or ""):
        return text or ""
    return " ".join(s for s in split_sentences(text) if not _INJECTION.search(s))


def _shingles(text: str, size: int = 5) -> Set[tuple]:
    words = [m.group().casefold() for m in _WORD.finditer(text or "")]
    return {tuple(words[i:i + size]) for i in range(max(0, len(words) - size + 1))}


def merge_sources(*rounds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Combine search rounds by URL, best quality first."""
    merged: Dict[str, Dict[str, Any]] = {}
    for sources in rounds:
        for s in sources:
            key = (s.get("url") or "").split("#")[0].rstrip("/")
            if key and key not in merged:
                merged[key] = dict(s)
    return sorted(merged.values(), key=lambda s: s.get("quality_score", 0), reverse=True)


def mark_copies(sources: List[Dict[str, Any]], threshold: float = 0.5) -> List[Dict[str, Any]]:
    """Return sources with `copy_of` set where one largely repeats another."""
    out, seen = [], []
    for source in sources:
        grams = _shingles(source.get("content", ""))
        copy_of = None
        for url, other in seen:
            small = min(len(grams), len(other))
            if small >= 8 and len(grams & other) / small >= threshold:
                copy_of = url
                break
        seen.append((source.get("url"), grams))
        out.append({**source, "copy_of": copy_of})
    return out


def independent_count(sources: List[Dict[str, Any]]) -> int:
    """How many different publishers remain once copies are removed."""
    return len({site_of(s.get("url", "")) for s in sources if not s.get("copy_of") and s.get("url")})
