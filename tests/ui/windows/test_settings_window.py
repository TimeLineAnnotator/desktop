import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from tests.ui.timelines.interact import press_key
from tilia.requests import Post, post
from tilia.settings import settings
from tilia.ui import commands, shortcuts_sheet
from tilia.ui.enums import ScrollType
from tilia.ui.shortcuts_sheet import Shortcut
from tilia.ui.windows import WindowKind


@pytest.fixture
def settings_window(qtui):
    post(Post.WINDOW_OPEN, WindowKind.SETTINGS)
    window = qtui._windows[WindowKind.SETTINGS]
    yield window
    window.close()


def test_changing_and_applying_a_setting_takes_effect(settings_window, range_tlui):
    original = range_tlui.default_row_height
    new_height = original + 30

    widget = settings_window.settings["range_timeline"]["default_row_height"]
    widget.setValue(new_height)
    settings_window.apply_fields()

    # the setting itself was updated...
    assert settings.get("range_timeline", "default_row_height") == new_height
    # ...and applying it took effect on an already-open timeline.
    assert range_tlui.default_row_height == new_height


def test_auto_scroll_is_chosen_from_its_options(settings_window):
    widget = settings_window.settings["general"]["auto-scroll"]
    widget.setCurrentText("Continuous")
    settings_window.apply_fields()

    assert settings.get("general", "auto-scroll") is ScrollType.CONTINUOUS


class TestShortcut:
    def test_settings_action_has_preferences_shortcut(self, qtui):
        action = commands.get_qaction("window.open.settings")
        assert action.shortcut() == QKeySequence("Ctrl+,")
        assert commands.get_shortcuts()["Ctrl+,"] == ["window.open.settings"]

    def test_pressing_shortcut_opens_settings(self, qtui):
        press_key(",", modifier=Qt.KeyboardModifier.ControlModifier)

        try:
            assert qtui.is_window_open(WindowKind.SETTINGS)
        finally:
            post(Post.WINDOW_CLOSE, WindowKind.SETTINGS)

    def test_shortcut_is_on_the_shortcuts_sheet(self, qtui):
        global_shortcuts = next(
            group for group in shortcuts_sheet.collect(qtui) if group.title == "Global"
        )
        assert (
            Shortcut("Ctrl+,", "Settings", "Edit → Settings", "window.open.settings")
            in global_shortcuts.shortcuts
        )
