"""Safe server logging, including failures before Django can initialize."""

import logging
import os

from gunicorn.glogging import Logger

from apps.common.logging import JsonFormatter, safe_handler_error

# No access log: Nginx owns ingress events; Django owns application completions.
accesslog = None
errorlog = "-"
loglevel = "info"


class SafeGunicornLogger(Logger):
    def setup(self, cfg):
        super().setup(cfg)
        for handler in self.error_log.handlers:
            handler.setFormatter(JsonFormatter())
            handler.setLevel(max(logging.INFO, self.loglevel))
            # Preserve Gunicorn's stream/file ownership and reopen behavior, but
            # never let its handlers dump raw records when formatting/output fails.
            handler.handleError = safe_handler_error


logger_class = SafeGunicornLogger

# These defaults match the previous entrypoint; the bind remains overridable.
bind = f"[::]:{os.environ.get('PORT', '8000')}"
