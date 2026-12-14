import traceback
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication

import tilia.errors
from tilia.ui.dialogs.basic import display_error
from tilia.ui.dialogs.error import ErrorDialog


def get_traceback() -> str:
    try:
        raise ValueError("intentional test failure <with brackets>")
    except ValueError:
        return traceback.format_exc()


@pytest.fixture
def command_failed_message():
    return tilia.errors.COMMAND_FAILED.message.format(
        "timeline.marker.add", get_traceback()
    )


@pytest.fixture
def clipboard():
    clipboard = QGuiApplication.clipboard()
    clipboard.clear()
    yield clipboard
    clipboard.clear()


def is_selectable(widget) -> bool:
    return bool(
        widget.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    )


class TestErrorDialog:
    def test_traceback_is_shown_apart_from_header(self, command_failed_message):
        dialog = ErrorDialog("Command failed", command_failed_message)

        header = dialog.header_label.text()
        details = dialog.traceback_view.toPlainText()
        assert header.startswith("Something went wrong")
        assert "Command=timeline.marker.add" in header
        assert "Traceback" not in header
        assert details.startswith("Traceback (most recent call last):")
        assert details.endswith("ValueError: intentional test failure <with brackets>")

    def test_traceback_is_monospaced(self, command_failed_message):
        dialog = ErrorDialog("Command failed", command_failed_message)

        # The offscreen platform has no fonts to resolve, so compare families.
        fixed_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        assert dialog.traceback_view.font().family() == fixed_font.family()
        assert dialog.header_label.font().family() != fixed_font.family()

    def test_text_is_selectable(self, command_failed_message):
        dialog = ErrorDialog("Command failed", command_failed_message)

        assert is_selectable(dialog.header_label)
        assert is_selectable(dialog.traceback_view)
        assert dialog.traceback_view.isReadOnly()

    def test_message_without_traceback_has_no_traceback_view(self):
        dialog = ErrorDialog("File not found", "File 'a.tla' not found.")

        assert dialog.header_label.text() == "File 'a.tla' not found."
        assert dialog.traceback_view is None

    def test_copy_copies_whole_message(self, command_failed_message, clipboard):
        dialog = ErrorDialog("Command failed", command_failed_message)

        dialog.copy_button.click()

        assert clipboard.text() == command_failed_message

    def test_copy_copies_lines_the_dialog_truncates(self, clipboard):
        message = "\n".join(f"error {i}" for i in range(100))
        dialog = ErrorDialog("Import", message)

        dialog.copy_button.click()

        assert "error 99" not in dialog.header_label.text()
        assert clipboard.text() == message

    def test_copy_does_not_close_dialog(self, command_failed_message, clipboard):
        dialog = ErrorDialog("Command failed", command_failed_message)
        dialog.show()

        dialog.copy_button.click()

        assert dialog.isVisible()
        assert dialog.copy_button.text() == "Copied"
        dialog.close()

    def test_close_button_closes_dialog(self, command_failed_message):
        dialog = ErrorDialog("Command failed", command_failed_message)
        dialog.show()

        dialog.button_box.rejected.emit()

        assert not dialog.isVisible()

    def test_display_error_shows_error_dialog(self, qtui, command_failed_message):
        with patch.object(ErrorDialog, "exec") as exec_:
            display_error("Command failed", command_failed_message)

        exec_.assert_called_once()
