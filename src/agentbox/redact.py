"""Best-effort secret redaction applied BEFORE anything is stored. It is not a guarantee."""
from __future__ import annotations
import re

MAX_STR = 1_000_000  # cap any single stored string (bytes of text)

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}"),
]
# NAME=value assignments for sensitive-looking names (.env style, shell exports)
_ASSIGN = re.compile(
    r"(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Z0-9_]*\s*=\s*)(\S+)")
# "api_key": "value" style
_JSONISH = re.compile(
    r"(?i)([\"'](?:[a-z0-9_\-]*(?:key|token|secret|password|passwd)[a-z0-9_\-]*)[\"']\s*:\s*[\"'])([^\"']{6,})([\"'])")

REDACTED = "[REDACTED]"


def redact_text(s: str) -> str:
    if not s:
        return s
    if len(s) > MAX_STR:
        s = s[:MAX_STR] + "\n[TRUNCATED by agentbox]"
    for p in _PATTERNS:
        s = p.sub(REDACTED, s)
    s = _ASSIGN.sub(lambda m: m.group(1) + REDACTED, s)
    s = _JSONISH.sub(lambda m: m.group(1) + REDACTED + m.group(3), s)
    return s


def redact(obj):
    """Recursively redact every string in a JSON-like structure."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    return obj
