"""The warnings a file opened with, in one dialog (FR-061): the file's name and how
many there are, then one line each, with a button that copies the lines."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import tilia.errors
from tilia.log import logger
from tilia.requests import Get, get

COPY = "Copy"


class ProblemsDialog(QDialog):
    def __init__(self, name: str, lines: list[str], parent: QWidget | None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tilia.errors.OPEN_FILE_PROBLEMS.title)
        self.lines = lines

        layout = QVBoxLayout(self)

        self.message = QLabel(tilia.errors.problems_message(name, len(lines)))
        self.message.setTextFormat(Qt.TextFormat.PlainText)  # a name isn't markup
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        # However many there are, each can be read and selected
        # (TimeLineAnnotator/project-management#597, point 5).
        self.lines_view = QPlainTextEdit("\n".join(lines))
        self.lines_view.setReadOnly(True)
        self.lines_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.lines_view.setMinimumWidth(600)
        layout.addWidget(self.lines_view)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        # An action: it leaves the dialog open.
        self.copy_button: QPushButton = self.buttons.addButton(
            COPY, QDialogButtonBox.ButtonRole.ActionRole
        )
        self.copy_button.clicked.connect(self.copy)
        self.buttons.accepted.connect(self.accept)
        layout.addWidget(self.buttons)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText("\n".join(self.lines))


def show_problems(name: str, lines: list[str]) -> None:
    """Shows the dialog over TiLiA's window. A file named when TiLiA starts opens
    before the window shows: its dialog waits for the window."""
    window = get(Get.MAIN_WINDOW)

    def show() -> None:
        dialog = ProblemsDialog(name, lines, window)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.exec()

    if window.isVisible():
        show()
    else:
        _OnceShown(window, show)


def window_shown() -> bool:
    """Whether TiLiA's window has shown. A file named when TiLiA starts opens before
    it does."""
    return get(Get.MAIN_WINDOW).isVisible()


def when_window_shown(callback: Callable[[], None]) -> bool:
    """Calls `callback` once TiLiA's window shows, after the dialog made last of those
    waiting for it, once that one is closed. A file named when TiLiA starts opens
    before the window shows, and its warnings wait for the window: what TiLiA asks
    once they are shown (FR-034) then comes after them, over the window.

    False, without calling it, if the window has shown: the caller calls it."""
    window = get(Get.MAIN_WINDOW)
    if window.isVisible():
        return False
    waiting = window.findChildren(_OnceShown)
    if waiting:
        waiting[-1].callbacks.append(callback)
    else:
        _OnceShown(window, callback)
    return True


class _OnceShown(QObject):
    """Calls its callbacks, one after the other, from the event loop once `window` has
    shown, so that what they show comes over the window. One that fails is logged,
    and the others are called all the same."""

    def __init__(self, window: QWidget, callback: Callable[[], None]) -> None:
        super().__init__(window)  # the window keeps it until it has shown
        self.callbacks = [callback]
        window.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show:
            watched.removeEventFilter(self)
            callbacks = self.callbacks

            def call_each() -> None:
                for callback in callbacks:
                    try:
                        callback()
                    except Exception:
                        logger.exception("What waited for TiLiA's window failed.")

            QTimer.singleShot(0, watched, call_each)
            self.deleteLater()
        return False
