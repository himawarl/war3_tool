from __future__ import annotations

import logging

from PySide6.QtWidgets import QMessageBox, QWidget


def show_error(
    parent: QWidget | None,
    title: str,
    message: str,
    exc: Exception | None = None,
) -> None:
    if exc is not None:
        logging.getLogger(__name__).exception("%s: %s", title, message, exc_info=exc)

    QMessageBox.critical(parent, title, message)
