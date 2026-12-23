"""Take secret-shaped values out of text a hook is about to store or send.
Imported, never run directly; stdlib only.

The Python home for this filter; hooks/session-metrics.jq has its own for
what jq writes. Redact the whole text before cutting it to length: a cut can
drop the line a pattern knows a secret by and leave the secret.
"""
import re

SECRET_RES = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[redacted]"),
    (re.compile(r"(?i)(?P<k>(api|access|auth|oauth|bearer|client|secret|private|refresh|session)[_-]?(key|token|secret)"
                r"|_authtoken|passwo?r?d|passphrase|credential)(?P<s>\s*[:=]\s*)[^\s'\"]{6,}"), r"\g<k>\g<s>[redacted]"),
    (re.compile(r"(?i)\b(?P<b>bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\g<b> [redacted]"),
    (re.compile(r"npm_[A-Za-z0-9]{30,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
                r"|sk-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|BEGIN [A-Z ]*PRIVATE KEY"), "[redacted]"),
)


def redact(text):
    for rx, rep in SECRET_RES:
        text = rx.sub(rep, text)
    return text
