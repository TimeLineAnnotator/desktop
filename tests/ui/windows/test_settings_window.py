import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialogButtonBox

from tests.ui.timelines.interact import press_key
from tilia.requests import Post, listen, post, stop_listening_to_all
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


def click_apply(window):
    window.button_box.button(QDialogButtonBox.StandardButton.Apply).click()


class TestApply:
    def test_apply_keeps_scroll_position(self, settings_window):
        scroll_bar = settings_window.scroll_area.verticalScrollBar()
        assert scroll_bar.maximum() > 0, "the settings list should need scrolling"
        scroll_bar.setValue(scroll_bar.maximum() // 2)
        scrolled_to = scroll_bar.value()

        widget = settings_window.settings["range_timeline"]["default_row_height"]
        widget.setValue(widget.value() + 10)
        click_apply(settings_window)

        assert settings_window.scroll_area.verticalScrollBar().value() == scrolled_to

    def test_apply_keeps_the_edited_widget(self, settings_window):
        widget = settings_window.settings["range_timeline"]["default_row_height"]
        widget.setValue(widget.value() + 10)
        click_apply(settings_window)

        assert (
            settings_window.settings["range_timeline"]["default_row_height"] is widget
        )

    def test_reverting_an_applied_setting_applies_again(self, settings_window):
        original = settings.get("range_timeline", "default_row_height")
        widget = settings_window.settings["range_timeline"]["default_row_height"]

        widget.setValue(original + 10)
        click_apply(settings_window)
        widget.setValue(original)
        click_apply(settings_window)

        assert settings.get("range_timeline", "default_row_height") == original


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


def click_restore_defaults(window):
    window.button_box.button(QDialogButtonBox.StandardButton.RestoreDefaults).click()


class TestRestoreDefaults:
    def test_restores_settings_and_widgets(self, settings_window, range_tlui):
        default = settings.get("range_timeline", "default_row_height")
        widget = settings_window.settings["range_timeline"]["default_row_height"]
        widget.setValue(default + 10)
        click_apply(settings_window)

        click_restore_defaults(settings_window)

        assert settings.get("range_timeline", "default_row_height") == default
        assert range_tlui.default_row_height == default
        widget = settings_window.settings["range_timeline"]["default_row_height"]
        assert widget.value() == default

    def test_listeners_are_told_after_the_settings_are_restored(self, settings_window):
        # Booleans have "true" or "false" as defaults, and are read as bools.
        settings.set("range_timeline", "split_all_rows", True)
        told = []

        class Listener:
            pass

        listener = Listener()
        listen(
            listener,
            Post.SETTINGS_UPDATED,
            lambda groups: told.append(
                (groups, settings.get("range_timeline", "split_all_rows"))
            ),
        )

        click_restore_defaults(settings_window)
        stop_listening_to_all(listener)

        assert told == [(["range_timeline"], False)]


class TestSettingChangedOutsideTheWindow:
    def test_apply_keeps_it(self, settings_window):
        # As the options toolbar does while the window is open.
        settings.set("general", "auto-scroll", ScrollType.BY_PAGE)
        widget = settings_window.settings["range_timeline"]["default_row_height"]
        widget.setValue(widget.value() + 10)

        click_apply(settings_window)

        assert settings.get("general", "auto-scroll") is ScrollType.BY_PAGE
