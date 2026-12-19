"""TechDoc Agent: German IT field documentation with a zero-secret guardrail."""
import logging

from .guardrail.log_filter import install as _install_log_filter

__version__ = "1.0.0"

_logger = _install_log_filter("techdoc")
_logger.addHandler(logging.NullHandler())
