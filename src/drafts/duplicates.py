"""Content matching independent of draft identifiers and visual formatting."""

import hashlib
import re
import unicodedata
from difflib import SequenceMatcher


def normalize_content(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?m)^\s*source:\s*https?://\S+\s*$", " ", text)
    text = re.sub(r"https?://\S+|#\w+", " ", text)
    return " ".join(re.findall(r"[^\W_]+", text, re.UNICODE))


def content_fingerprint(text: str) -> str:
    normalized = normalize_content(text)
    if not normalized:
        raise ValueError("Post must contain meaningful text")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def similar_content(left: str, right: str) -> bool:
    a, b = normalize_content(left), normalize_content(right)
    if not a or not b:
        return False
    if a == b:
        return True
    # Short incidental phrases are not enough evidence of a near-duplicate post.
    if min(len(a), len(b)) < 80 or min(len(a), len(b)) / max(len(a), len(b)) < 0.75:
        return False
    words_a, words_b = set(a.split()), set(b.split())
    overlap = len(words_a & words_b) / len(words_a | words_b)
    return overlap >= 0.85 or SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85
