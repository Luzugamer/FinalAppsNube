"""Capture links are bearer capabilities, including in HTTP access logs."""
import logging
import re


class RedactCaptureToken(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3 and isinstance(record.args[2], str):
            args = list(record.args)
            args[2] = re.sub(r"(/uploads/session/|/captura-movil/)[0-9a-f]{32}", r"\1[redacted]", args[2])
            record.args = tuple(args)
        return True


logging.getLogger("uvicorn.access").addFilter(RedactCaptureToken())
