"""The hover guideline: a vertical line across every timeline at the mouse's
x, toggled with View → Show hover guideline. Mouse events are sent to the
timeline views themselves, so TimelineView's handlers run."""

from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QDialogButtonBox

from tests.ui.timelines.interact import (
    hover_timeline_view,
    leave_timeline_view,
    press_timeline_view,
    release_timeline_view,
)
from tests.utils import get_command_names, get_main_window_menu
from tilia.requests import Post, post
from tilia.settings import settings
from tilia.ui import commands
from tilia.ui.coords import time_x_converter
from tilia.ui.timelines.hierarchy.context_menu import HierarchyContextMenu
from tilia.ui.windows import WindowKind

COMMAND = "view.toggle_hover_guideline"
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton


@pytest.fixture(autouse=True)
def guideline_on():
    commands.execute(COMMAND, True)


def click(view, x, y, button=LEFT):
    press_timeline_view(view, x, y, button)
    release_timeline_view(view, x, y, button)


def pixel(tlui, x, y) -> QColor:
    return tlui.view.grab().toImage().pixelColor(x, y)


class TestCommand:
    def test_is_in_view_menu(self, qtui):
        assert COMMAND in get_command_names(get_main_window_menu(qtui, "View"))

    def test_menu_action_is_checked_when_on(self, qtui):
        assert commands.get_qaction(COMMAND).isChecked()

    def test_toggles(self, qtui):
        commands.execute(COMMAND)

        assert settings.get("general", "show_hover_guideline") is False
        assert not commands.get_qaction(COMMAND).isChecked()

        commands.execute(COMMAND)

        assert settings.get("general", "show_hover_guideline") is True
        assert commands.get_qaction(COMMAND).isChecked()

    @pytest.mark.parametrize("show", [True, False])
    def test_sets_value_given(self, qtui, show):
        commands.execute(COMMAND, show)
        commands.execute(COMMAND, show)

        assert settings.get("general", "show_hover_guideline") is show
        assert commands.get_qaction(COMMAND).isChecked() is show

    def test_triggering_menu_action(self, qtui):
        action = commands.get_qaction(COMMAND)

        action.trigger()

        assert settings.get("general", "show_hover_guideline") is False
        assert not action.isChecked()

        action.trigger()

        assert settings.get("general", "show_hover_guideline") is True
        assert action.isChecked()

    def test_turning_off_hides_shown_line(self, marker_tlui):
        hover_timeline_view(marker_tlui.view, 100)
        assert marker_tlui.view.hover_x == 100

        commands.execute(COMMAND, False)

        assert marker_tlui.view.hover_x is None

    def test_change_from_settings_window_updates_menu_and_line(self, marker_tlui):
        hover_timeline_view(marker_tlui.view, 100)

        # What the settings window does on save.
        settings.set("general", "show_hover_guideline", False)
        post(Post.SETTINGS_UPDATED, ["general"])

        assert not commands.get_qaction(COMMAND).isChecked()
        assert marker_tlui.view.hover_x is None

    def test_restoring_default_settings_turns_it_on(self, qtui, marker_tlui):
        commands.execute(COMMAND, False)
        commands.execute("window.open.settings")
        window = qtui._windows[WindowKind.SETTINGS]

        window.button_box.button(
            QDialogButtonBox.StandardButton.RestoreDefaults
        ).click()
        window.close()

        assert commands.get_qaction(COMMAND).isChecked()
        hover_timeline_view(marker_tlui.view, 100)
        assert marker_tlui.view.hover_x == 100


class TestHover:
    def test_line_follows_mouse_on_every_timeline(self, marker_tlui, hierarchy_tlui):
        hover_timeline_view(marker_tlui.view, 100)

        for tlui in (marker_tlui, hierarchy_tlui):
            assert tlui.view.hover_x == 100

        hover_timeline_view(hierarchy_tlui.view, 150, 20)

        for tlui in (marker_tlui, hierarchy_tlui):
            assert tlui.view.hover_x == 150

    def test_line_is_drawn_across_timeline_height(self, hierarchy_tlui):
        x = 300
        bottom = hierarchy_tlui.view.height() - 1
        before = [pixel(hierarchy_tlui, x, y) for y in (0, bottom)]

        hover_timeline_view(hierarchy_tlui.view, x)

        after = [pixel(hierarchy_tlui, x, y) for y in (0, bottom)]
        assert after[0] != before[0]
        assert after[1] != before[1]
        # One pixel wide.
        assert pixel(hierarchy_tlui, x + 1, 0) == before[0]

    def test_line_is_erased_when_it_moves(self, hierarchy_tlui):
        background = pixel(hierarchy_tlui, 300, 0)

        hover_timeline_view(hierarchy_tlui.view, 300)
        hover_timeline_view(hierarchy_tlui.view, 400)

        assert pixel(hierarchy_tlui, 300, 0) == background
        assert pixel(hierarchy_tlui, 400, 0) != background

    def test_hidden_before_hovering(self, marker_tlui):
        assert marker_tlui.view.hover_x is None

    def test_leaving_hides_line(self, marker_tlui, hierarchy_tlui):
        hover_timeline_view(marker_tlui.view, 100)

        leave_timeline_view(marker_tlui.view)

        assert marker_tlui.view.hover_x is None
        assert hierarchy_tlui.view.hover_x is None

    def test_not_shown_when_off(self, marker_tlui):
        commands.execute(COMMAND, False)

        hover_timeline_view(marker_tlui.view, 100)

        assert marker_tlui.view.hover_x is None

    def test_shown_again_when_turned_back_on(self, marker_tlui):
        commands.execute(COMMAND, False)
        hover_timeline_view(marker_tlui.view, 100)

        commands.execute(COMMAND, True)
        hover_timeline_view(marker_tlui.view, 120)

        assert marker_tlui.view.hover_x == 120


class TestDrag:
    def test_line_follows_dragged_marker(self, marker_tlui, hierarchy_tlui):
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        marker = marker_tlui[0]
        x = time_x_converter.get_x_by_time(10)
        y = marker.body.sceneBoundingRect().center().y()
        x_to = int(time_x_converter.get_x_by_time(20))

        press_timeline_view(marker_tlui.view, x, y)
        hover_timeline_view(marker_tlui.view, x_to, y, buttons=LEFT)
        release_timeline_view(marker_tlui.view, x_to, y)

        assert marker.get_data("time") == pytest.approx(20, abs=0.5)
        for tlui in (marker_tlui, hierarchy_tlui):
            assert tlui.view.hover_x == x_to

    def test_hovering_does_not_drag(self, marker_tlui):
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        marker = marker_tlui[0]
        x = time_x_converter.get_x_by_time(10)
        y = marker.body.sceneBoundingRect().center().y()

        # The press arms the marker's drag; a move with no button held is
        # a hover, even if the release never arrived.
        press_timeline_view(marker_tlui.view, x, y)
        hover_timeline_view(marker_tlui.view, time_x_converter.get_x_by_time(20), y)

        assert marker.get_data("time") == 10
        release_timeline_view(marker_tlui.view, x, y)

    def test_hovering_does_not_start_selection_box(self, marker_tlui, tluis):
        press_timeline_view(marker_tlui.view, 100, 5)
        hover_timeline_view(marker_tlui.view, 200, 20)

        assert not tluis.selection_boxes
        release_timeline_view(marker_tlui.view, 100, 5)


class TestClicksUnderLine:
    @pytest.fixture
    def unit(self, hierarchy_tlui):
        # A level-2 body, whose label is centered on it: click away from
        # the label.
        commands.execute("timeline.hierarchy.add", start=0, end=10, level=2)
        unit = hierarchy_tlui[0]
        rect = unit.body.sceneBoundingRect()
        x = int(rect.left() + rect.width() / 4)
        y = int(rect.center().y())
        hover_timeline_view(hierarchy_tlui.view, x, y)
        assert hierarchy_tlui.view.hover_x == x
        return unit, x, y

    def test_left_click_selects_element(self, hierarchy_tlui, unit):
        unit, x, y = unit

        click(hierarchy_tlui.view, x, y)

        assert hierarchy_tlui.selected_elements == [unit]

    def test_right_click_opens_element_menu(self, hierarchy_tlui, unit):
        unit, x, y = unit

        with patch.object(HierarchyContextMenu, "exec") as exec_mock:
            click(hierarchy_tlui.view, x, y, RIGHT)

        exec_mock.assert_called_once()

    def test_click_on_empty_space_deselects(self, marker_tlui):
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        marker = marker_tlui[0]
        marker_y = marker.body.sceneBoundingRect().center().y()
        click(marker_tlui.view, time_x_converter.get_x_by_time(10), marker_y)
        assert marker_tlui.selected_elements == [marker]
        x = time_x_converter.get_x_by_time(50)
        hover_timeline_view(marker_tlui.view, x, 5)

        click(marker_tlui.view, x, 5)

        assert marker_tlui.selected_elements == []
