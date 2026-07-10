"""
Shared logging configuration for the pipeline.

Every entry point (main.py, test_pipeline.py, and each module's __main__ block)
calls configure_logging() once. Logs go to both the console and a rotating
log file in logs/, so an unattended/scheduled run (e.g. GitHub Actions,
cron) leaves a durable record of what happened.
"""

import logging
import os
from logging.handlers import RotatingFileHandler

LOG_DIR = "logs"
LOG_FILE = os.path.join(LOG_DIR, "autovid.log")

_configured = False


def configure_logging(level=logging.INFO) -> logging.Logger:
    global _configured
    root = logging.getLogger()

    if _configured:
        return root

    os.makedirs(LOG_DIR, exist_ok=True)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(fmt)

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)

    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(console_handler)
    root.addHandler(file_handler)

    _configured = True
    return root
