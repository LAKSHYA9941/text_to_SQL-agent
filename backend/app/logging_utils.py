from __future__ import annotations

import logging
import re

SECRET_RE = re.compile(
    r"postgres(?:ql)?://[^\s'\"<>]+|gAAAA[\w\-=]+|Bearer\s+[A-Za-z0-9._\-]+"
)


class RedactSecrets(logging.Filter):
    """Remove connection URIs and encrypted tokens from every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            cleaned = SECRET_RE.sub("[REDACTED]", message)
            if cleaned != message:
                record.msg = cleaned
                record.args = ()
        except Exception:
            pass
        return True


def install_redaction() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactSecrets) for f in root.filters):
        root.addFilter(RedactSecrets())
    for handler in root.handlers:
        if not any(isinstance(f, RedactSecrets) for f in handler.filters):
            handler.addFilter(RedactSecrets())
