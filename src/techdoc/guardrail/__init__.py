"""Zero-secret guardrail (4 detector layers + allowlist + fail-closed gate)."""
from .normalize import normalize
from .scanner import (PLACEHOLDER_RE, RedactionContext, SecretLeakError, assert_clean, detect,
                      is_secret_key, scan_and_redact, scan_obj)

__all__ = ["normalize", "PLACEHOLDER_RE", "RedactionContext", "SecretLeakError", "assert_clean",
           "detect", "is_secret_key", "scan_and_redact", "scan_obj"]
