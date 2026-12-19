"""Second safety net: every log record passes through the guardrail.

A filter on a parent logger does NOT see records from child loggers
(``techdoc.pipeline`` etc.), so redaction is installed in the log-record
factory: every record of every logger is scanned when it is created, before
any handler, file or test capture can see it.
"""
from __future__ import annotations

import logging
import threading

from .scanner import scan_and_redact

_local = threading.local()
_installed = False


def _redact_record(record: logging.LogRecord) -> None:
    if getattr(_local, "busy", False):  # the scanner itself may log: never recurse
        return
    _local.busy = True
    try:
        try:
            msg = record.getMessage()
        except Exception:
            msg = f"{record.msg} {record.args}"
        clean, findings = scan_and_redact(msg)
        if findings or clean != msg:
            record.msg, record.args = clean, None
        if record.exc_text:
            record.exc_text, _ = scan_and_redact(record.exc_text)
    finally:
        _local.busy = False


class RedactingFilter(logging.Filter):
    """Kept for handlers that want an explicit filter (e.g. a file handler)."""

    def filter(self, record: logging.LogRecord) -> bool:
        _redact_record(record)
        return True


def install(logger_name: str = "techdoc") -> logging.Logger:
    global _installed
    if not _installed:
        base_factory = logging.getLogRecordFactory()

        def factory(*args, **kwargs):  # type: ignore[no-untyped-def]
            record = base_factory(*args, **kwargs)
            _redact_record(record)
            return record

        logging.setLogRecordFactory(factory)
        _installed = True
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter())
    return logger
