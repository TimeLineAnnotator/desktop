import pytest
from PySide6.QtWidgets import QDialogButtonBox

from tilia.requests import Post, listen, post, stop_listening
from tilia.settings import settings
from tilia.ui import commands
from tilia.ui.enums import ScrollType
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


class TestRestoreDefaults:
    @staticmethod
    def restore_defaults(window):
        window.button_box.button(
            QDialogButtonBox.StandardButton.RestoreDefaults
        ).click()

    @staticmethod
    def record_updates(get_value=lambda: None):
        """Records each announced settings update, with get_value() at the time."""
        updates = []

        class Listener:
            pass

        listener = Listener()
        listen(
            listener,
            Post.SETTINGS_UPDATED,
            lambda groups: updates.append((groups, get_value())),
        )
        return listener, updates

    def test_listeners_read_restored_settings(self, settings_window):
        settings_window.settings["range_timeline"]["split_all_rows"].setChecked(True)
        settings_window.apply_fields()
        listener, updates = self.record_updates(
            lambda: settings.get("range_timeline", "split_all_rows")
        )

        self.restore_defaults(settings_window)
        stop_listening(listener, Post.SETTINGS_UPDATED)

        # A boolean, not the "false" it is written as in the defaults.
        assert updates == [(["range_timeline"], False)]

    def test_announces_only_changed_groups(self, settings_window):
        widget = settings_window.settings["range_timeline"]["default_row_height"]
        widget.setValue(widget.value() + 10)
        settings_window.apply_fields()
        listener, updates = self.record_updates()

        self.restore_defaults(settings_window)
        stop_listening(listener, Post.SETTINGS_UPDATED)

        assert [groups for groups, _ in updates] == [["range_timeline"]]

    def test_announces_nothing_without_changes(self, settings_window):
        listener, updates = self.record_updates()

        self.restore_defaults(settings_window)
        stop_listening(listener, Post.SETTINGS_UPDATED)

        assert updates == []

    def test_restores_label_fonts(self, settings_window, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=10, level=1, label="a")
        settings_window.settings["hierarchy_timeline"]["label_bold"].setChecked(True)
        settings_window.apply_fields()
        assert hierarchy_tlui[0].label.font().bold()

        self.restore_defaults(settings_window)

        assert not hierarchy_tlui[0].label.font().bold()
        assert settings.get("hierarchy_timeline", "label_bold") is False
