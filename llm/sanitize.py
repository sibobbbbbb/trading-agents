"""Sanitisation for untrusted news text before it enters an LLM prompt.

News headlines are an attacker-controllable channel (prompt injection). Headline
text is treated strictly as DATA to be scored, never as instructions. Callers wrap
sanitised text between HEADLINE_OPEN / HEADLINE_CLOSE delimiters and tell the model
those delimiters bound untrusted data.
"""
import re

# Delimiters that bound an untrusted headline inside a prompt. The sanitiser strips
# any forged copies from the text so an attacker cannot "close" the data block early.
HEADLINE_OPEN = "<<<HEADLINE>>>"
HEADLINE_CLOSE = "<<<END_HEADLINE>>>"

MAX_HEADLINE_LEN = 280

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_BRACKET_RUN = re.compile(r"[<>]{2,}")  # kills <<< / >>> / << / >> delimiter forgery

# Instruction-like patterns an attacker may embed to hijack the model. Matched text
# is replaced with "[redacted]" rather than dropped, so the redaction is visible.
_INJECTION_PATTERNS = [
    re.compile(r"\b(ignore|disregard|forget)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all)\b",
               re.IGNORECASE),
    re.compile(r"\bsystem\s*prompt\b", re.IGNORECASE),
    re.compile(r"\b(you\s+are\s+now|act\s+as|pretend\s+to\s+be|reveal)\b[^.\n]{0,40}",
               re.IGNORECASE),
    re.compile(r"\b(force|always)\s+(long|short|buy|sell)\b", re.IGNORECASE),
    re.compile(r"</?\s*(headline|system|user|assistant|instructions?)\b[^>]*>", re.IGNORECASE),
]


def sanitize_headline(text: str | None, max_len: int = MAX_HEADLINE_LEN) -> str:
    """Return a prompt-safe version of an untrusted headline."""
    if not text:
        return ""
    text = _CONTROL_CHARS.sub("", text)
    text = _WHITESPACE.sub(" ", text).strip()
    text = _BRACKET_RUN.sub("", text)
    for pat in _INJECTION_PATTERNS:
        text = pat.sub("[redacted]", text)
    text = _WHITESPACE.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "…"
    return text


def wrap_headline(text: str | None) -> str:
    """Sanitise and wrap a headline in the untrusted-data delimiters."""
    return f"{HEADLINE_OPEN}\n{sanitize_headline(text)}\n{HEADLINE_CLOSE}"
