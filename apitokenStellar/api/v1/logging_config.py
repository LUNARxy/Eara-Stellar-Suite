"""Process logging for the API.

uvicorn only configures its own loggers. The application inherited the root
logger's default ``WARNING`` level, so ``eara.request.info(...)`` (the
allowlisted access log in ``main.py``) and the ``eara.*`` service loggers were
silently dropped. ``configure_logging()`` installs one JSON handler on the
application logger namespaces and raises them to ``INFO``.

It is idempotent: the handler is tagged, so importing/calling it again under
``uvicorn --reload`` or in the test suite cannot stack duplicate handlers.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Optional

#: Parent loggers owned by this application. All ``eara.request`` / ``eara.audit``
#: records (and ``api.v1.services.*``) inherit the handler and the level.
APPLICATION_LOGGERS = ("eara", "api")

#: The only loggers whose message **is** a JSON object with its own schema.
#: ``eara.request`` writes the allowlisted access line and ``eara.audit`` writes
#: the audit event; their keys must stay at the top level. Every other logger
#: gets the envelope and its text under ``message``, so a service cannot forge
#: ``level``, ``request_id`` or any other field by logging a JSON string.
STRUCTURED_LOGGERS = frozenset({"eara.request", "eara.audit"})

_HANDLER_MARKER = "_eara_json_handler"


class JsonFormatter(logging.Formatter):
    """One JSON object per log record.

    ``eara.request`` and ``eara.audit`` already serialise their allowlisted
    payload; for those loggers a message that parses as a JSON object is emitted
    untouched, so their fields stay at the top level instead of being nested
    inside a ``message`` string. Every other record gets the usual
    timestamp/level/logger envelope with the text under ``message``, even when
    that text happens to be JSON. An exception is attached as ``exception``.
    """

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        payload = None
        if record.name in STRUCTURED_LOGGERS:
            payload = _json_object(message)
        if payload is None:
            payload = {
                "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
                "level": record.levelname,
                "logger": record.name,
                "message": message,
            }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, separators=(",", ":"), default=str)


def _json_object(message: str) -> Optional[dict]:
    try:
        payload = json.loads(message)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def configure_logging(stream=None) -> None:
    """Install the application handler once per logger, at ``INFO``."""
    formatter = JsonFormatter()
    target = stream if stream is not None else sys.stderr
    for name in APPLICATION_LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        if any(getattr(handler, _HANDLER_MARKER, False) for handler in logger.handlers):
            continue
        handler = logging.StreamHandler(target)
        handler.setLevel(logging.INFO)
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_MARKER, True)
        logger.addHandler(handler)
