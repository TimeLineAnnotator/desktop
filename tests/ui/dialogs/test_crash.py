from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from tilia.ui.dialogs.crash import CrashDialog, CrashSupportDialog

EXCEPTION_INFO = (
    "Traceback (most recent call last):\n"
    '  File "tilia/ui/commands.py", line 104, in <lambda>\n'
    "    action.triggered.connect(lambda *_: execute(name))\n"
    "RuntimeError: a < b"
)


class TestCrashDialog:
    def test_traceback_is_shown_as_plain_text(self):
        crash_dialog = CrashDialog(EXCEPTION_INFO)

        assert crash_dialog.traceback_view.toPlainText() == EXCEPTION_INFO

    def test_traceback_is_selectable(self):
        crash_dialog = CrashDialog(EXCEPTION_INFO)

        view = crash_dialog.traceback_view
        assert view.isReadOnly()
        assert (
            view.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
        )

    def test_copy_copies_traceback(self):
        clipboard = QGuiApplication.clipboard()
        clipboard.clear()
        crash_dialog = CrashDialog(EXCEPTION_INFO)
        crash_dialog.show()

        crash_dialog.copy_button.click()

        assert clipboard.text() == EXCEPTION_INFO
        assert crash_dialog.isVisible()
        crash_dialog.close()
        clipboard.clear()

    def test_contact_support_opens_dialog(self):
        crash_dialog = CrashDialog("exception message")
        with patch("tilia.ui.dialogs.crash.CrashSupportDialog") as support_dialog:
            crash_dialog.help_button.click()
        support_dialog.assert_called_once()

    def test_crash_support_valid_email_sets_user(self):
        crash_support_dialog = CrashSupportDialog(None)
        crash_support_dialog.email_field.setText("a@valid.email")
        crash_support_dialog.name_field.setText("John Doe")

        with patch("sentry_sdk.set_user") as set_user:
            crash_support_dialog.button_box.accepted.emit()

        set_user.assert_called_with({"name": "John Doe", "email": "a@valid.email"})

    def test_crash_support_invalid_email_sets_user(self):
        crash_support_dialog = CrashSupportDialog(None)
        crash_support_dialog.email_field.setText("an invalid email")
        crash_support_dialog.name_field.setText("John Doe")

        with patch("sentry_sdk.set_user") as set_user:
            crash_support_dialog.button_box.accepted.emit()

        set_user.assert_called_with({"name": "John Doe", "email": ""})

    def test_crash_support_empty_fields(self):
        crash_support_dialog = CrashSupportDialog(None)
        crash_support_dialog.email_field.setText("")
        crash_support_dialog.name_field.setText("")

        with patch("sentry_sdk.set_user") as set_user:
            crash_support_dialog.button_box.accepted.emit()

        set_user.assert_not_called()

    def test_crash_support_remember(self):
        crash_support_dialog = CrashSupportDialog(None)
        crash_support_dialog.email_field.setText("an invalid email")
        crash_support_dialog.name_field.setText("John Doe")
        crash_support_dialog.remember.setChecked(True)

        with patch("tilia.settings.settings.set_user") as set_user:
            crash_support_dialog.button_box.accepted.emit()

        set_user.assert_called_once_with("", "John Doe")

    def test_crash_support_not_remember(self):
        crash_support_dialog = CrashSupportDialog(None)
        crash_support_dialog.email_field.setText("an invalid email")
        crash_support_dialog.name_field.setText("John Doe")
        crash_support_dialog.remember.setChecked(False)

        with patch("tilia.settings.settings.set_user") as set_user:
            crash_support_dialog.button_box.accepted.emit()

        set_user.assert_not_called()
