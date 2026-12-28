from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractButton,
    QColorDialog,
    QInputDialog,
    QMessageBox,
)

import tilia.errors
from tilia.requests import Get, get


def ask_for_color(
    initial: str = "#333333",
):  # feel free to change this arbitrary default
    color = QColorDialog.getColor(QColor(initial), get(Get.MAIN_WINDOW))
    return color.isValid(), color  # returned color is invalid if user cancels


def ask_for_int(title: str, prompt: str, **kwargs) -> tuple[bool, int]:
    number, accepted = QInputDialog.getInt(
        get(Get.MAIN_WINDOW), title, prompt, **kwargs
    )
    return accepted, number


def ask_for_string(title: str, prompt: str, **kwargs) -> tuple[bool, str]:
    string, accepted = QInputDialog.getText(
        get(Get.MAIN_WINDOW), title, prompt, **kwargs
    )
    return accepted, string


def ask_for_float(title: str, prompt: str, **kwargs) -> tuple[bool, float]:
    number, accepted = QInputDialog.getDouble(
        get(Get.MAIN_WINDOW), title, prompt, **kwargs
    )
    return accepted, number


class YesNoOrCancelMessageBox(QMessageBox):
    def __init__(self, title: str, prompt: str) -> None:
        super().__init__(
            QMessageBox.Icon.Question,
            title,
            prompt,
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            get(Get.MAIN_WINDOW),
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)


def ask_yes_no_or_cancel(title: str, prompt: str) -> tuple[bool, bool]:
    result = YesNoOrCancelMessageBox(title, prompt).exec()

    return (
        result != QMessageBox.StandardButton.Cancel,  # success
        result == QMessageBox.StandardButton.Yes,  # result
    )


class UnknownTimelineKindMessageBox(QMessageBox):
    def __init__(self, title: str, prompt: str) -> None:
        super().__init__(
            QMessageBox.Icon.Warning,
            title,
            prompt,
            QMessageBox.StandardButton.Cancel
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Ignore,
            get(Get.MAIN_WINDOW),
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)


def ask_unknown_timeline_kind_action(kinds: list[str]) -> tuple[bool, bool]:
    kind_list = ", ".join(sorted(set(kinds)))
    title = "Unknown timeline type"
    prompt = (
        f"This file has timeline(s) of a type this version of TiLiA doesn't "
        f"recognize: {kind_list}.\n\n"
        "Discard them permanently or ignore them (keep them in the file, "
        "unopened, in case a newer version can read them later)?"
    )
    result = UnknownTimelineKindMessageBox(title, prompt).exec()

    return (
        result != QMessageBox.StandardButton.Cancel,  # proceed
        result == QMessageBox.StandardButton.Discard,  # delete
    )


class YesOrNoMessageBox(QMessageBox):
    """`default` is the answer Enter gives: Yes unless it is False."""

    def __init__(self, title: str, prompt: str, default: bool = True) -> None:
        super().__init__(
            QMessageBox.Icon.Question,
            title,
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            get(Get.MAIN_WINDOW),
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setDefaultButton(
            QMessageBox.StandardButton.Yes if default else QMessageBox.StandardButton.No
        )


def ask_yes_or_no(title: str, prompt: str, default: bool = True) -> bool:
    """Whether the person answers Yes. `default` is the answer Enter gives, as on
    the command line."""
    box = YesOrNoMessageBox(title, prompt, default)
    return box.exec() == QMessageBox.StandardButton.Yes


class ChoiceMessageBox(QMessageBox):
    """A question whose buttons have words of their own. Enter chooses `default`,
    or the first button if it is None. Escape and closing the question choose the
    button "Cancel", if there is one."""

    def __init__(
        self,
        title: str,
        message: str,
        buttons: Sequence[str],
        default: str | None = None,
    ) -> None:
        super().__init__(
            QMessageBox.Icon.Question,
            title,
            message,
            QMessageBox.StandardButton.NoButton,
            get(Get.MAIN_WINDOW),
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setTextFormat(Qt.TextFormat.PlainText)  # a file's name isn't markup
        for words in buttons:
            role = (
                QMessageBox.ButtonRole.RejectRole
                if words == tilia.errors.CANCEL
                else QMessageBox.ButtonRole.AcceptRole
            )
            button = self.addButton(words, role)
            # Kept apart from its text, to which the system may add a shortcut.
            button.setProperty(_WORDS, words)
            if role == QMessageBox.ButtonRole.RejectRole:
                self.setEscapeButton(button)
            if words == (default if default is not None else buttons[0]):
                self.setDefaultButton(button)


_WORDS = "words"


def ask_for_choice(
    title: str, message: str, buttons: Sequence[str], default: str | None = None
) -> str | None:
    """The words of the button chosen, or None when the question was closed
    without one. Enter chooses `default`, or the first button if it is None."""
    box = ChoiceMessageBox(title, message, buttons, default)
    chosen: list[str] = []

    def on_clicked(button: QAbstractButton) -> None:
        chosen.append(button.property(_WORDS))

    box.buttonClicked.connect(on_clicked)
    box.exec()
    return chosen[0] if chosen else None


def _truncate_error_message(message: str):
    if len(lines := message.split("\n")) > 35:
        message = "\n".join(lines[:35]) + "\n..."
    return message


def display_error(title: str, message: str):
    message = _truncate_error_message(message)
    box = QMessageBox(
        QMessageBox.Icon.Critical,
        title,
        message,
        QMessageBox.StandardButton.Close,
        get(Get.MAIN_WINDOW),
    )
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.exec()
