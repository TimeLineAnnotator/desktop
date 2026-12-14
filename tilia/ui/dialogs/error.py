from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

TRACEBACK_MARKER = "Traceback (most recent call last):"
MAX_HEADER_LINES = 35


def split_traceback(message: str) -> tuple[str, str]:
    """Splits message into the explanation and the traceback that follows it, if any."""
    index = message.find(TRACEBACK_MARKER)
    if index == -1:
        return message, ""
    return message[:index].rstrip(), message[index:].rstrip()


def truncate_lines(message: str, max_lines: int = MAX_HEADER_LINES) -> str:
    if len(lines := message.split("\n")) > max_lines:
        message = "\n".join(lines[:max_lines]) + "\n..."
    return message


class TracebackView(QPlainTextEdit):
    """Read-only, selectable, monospaced view for a traceback."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setMinimumSize(640, 240)


class CopyButton(QPushButton):
    """Copies text to the clipboard when clicked. Doesn't close its dialog."""

    TEXT = "Copy"
    TEXT_COPIED = "Copied"

    def __init__(self, text_to_copy: str, parent: QWidget | None = None) -> None:
        super().__init__(self.TEXT, parent)
        self.text_to_copy = text_to_copy
        self.setAutoDefault(False)
        self.clicked.connect(self.copy)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text_to_copy)
        self.setText(self.TEXT_COPIED)


class ErrorDialog(QDialog):
    """
    Shows an error message. A traceback in the message goes into its own
    monospaced box below the explanation. All text is selectable, and the
    Copy button copies the whole message, untruncated.
    """

    def __init__(self, title: str, message: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.message = message
        self.setWindowTitle(title)
        self._setup_widgets()

    def _setup_widgets(self) -> None:
        header, details = split_traceback(self.message)

        icon = QLabel()
        icon_size = self.style().pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize)
        icon.setPixmap(
            self.style()
            .standardIcon(QStyle.StandardPixmap.SP_MessageBoxCritical)
            .pixmap(icon_size, icon_size)
        )
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.header_label = QLabel(truncate_lines(header))
        self.header_label.setTextFormat(Qt.TextFormat.PlainText)
        self.header_label.setWordWrap(True)
        self.header_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )

        header_layout = QHBoxLayout()
        header_layout.addWidget(icon)
        header_layout.addWidget(self.header_label, stretch=1)

        layout = QVBoxLayout(self)
        layout.addLayout(header_layout)

        self.traceback_view = TracebackView(details) if details else None
        if self.traceback_view:
            layout.addWidget(self.traceback_view, stretch=1)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.copy_button = CopyButton(self.message)
        self.button_box.addButton(
            self.copy_button, QDialogButtonBox.ButtonRole.ActionRole
        )
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self.button_box.button(QDialogButtonBox.StandardButton.Close).setFocus()
