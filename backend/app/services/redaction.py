"""Pattern redaction for log text that leaves the log view.

Patterns can miss a secret: an unusual field name, a value split across lines,
or a secret with no label at all. Treat redacted text as reduced risk, not as
safe to publish.
"""

import re

MARK = "[redacted]"
# The rule incident notes have always used. A note that matches is refused.
_SUSPECT = re.compile(
    r"(?i)password|passphrase|community|private.key|secret|token|bearer|mktp_|api.key|://[^/ ]+@"
)
_VALUE = r"""("[^"]*"|'[^']*'|[^\s"']\S*)"""
_RULES = (
    (re.compile(r"mktp_[\w-]+"), MARK),
    (re.compile(r"(://)[^/\s@]+@"), rf"\1{MARK}@"),
    (re.compile(rf"(?i)\b(bearer\s+){_VALUE}"), rf"\1{MARK}"),
    # A labelled value: after = or :, or after the bare word, with an optional "is".
    (
        re.compile(
            r"(?i)((?:password|passwd|passphrase|secret|community|token|key|psk)\b"
            rf"(?:\s*[=:]\s*|\s+(?:is\s+)?)){_VALUE}"
        ),
        rf"\1{MARK}",
    ),
)


def contains_secret(text: str) -> bool:
    """True when text names a credential or carries one in a URL."""
    return bool(_SUSPECT.search(text))


def redact(text: str) -> str:
    """Replace values that follow credential words, bearer strings, URL credentials and API keys."""
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
