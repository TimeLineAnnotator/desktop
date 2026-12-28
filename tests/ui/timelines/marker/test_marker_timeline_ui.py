from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QInputDialog

from tests.mock import patch_ask_for_string_dialog, patch_yes_or_no_dialog
from tests.ui.test_qtui import get_toolbars_of_class
from tests.ui.timelines.beat.interact import click_beat_ui
from tests.ui.timelines.interact import (
    click_timeline_ui,
    drag_mouse_in_timeline_view,
    press_key,
    type_string,
)
from tests.ui.timelines.marker.interact import click_marker_ui, get_marker_ui_center
from tests.utils import (
    get_command_action,
    get_command_names,
    get_main_window_menu,
    get_submenu,
    undoable,
)
from tilia.requests import Post, post
from tilia.ui import commands
from tilia.ui.commands import get_qaction
from tilia.ui.coords import time_x_converter
from tilia.ui.timelines.marker import MarkerTimelineToolbar
from tilia.ui.timelines.marker.context_menu import (
    MarkerContextMenu,
    MarkerTimelineUIContextMenu,
)
from tilia.ui.windows import WindowKind


class TestCreateDelete:
    def test_create_at_selected_time(self, marker_tlui, tluis):
        commands.execute("media.seek", 11)
        commands.execute("timeline.marker.add")

        assert len(marker_tlui) == 1
        assert marker_tlui[0].get_data("time") == 11

    def test_create_at_same_time_fails(self, marker_tlui):
        commands.execute("timeline.marker.add")
        commands.execute("timeline.marker.add")

        assert len(marker_tlui) == 1

    def test_delete(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])

        with undoable():
            commands.execute("timeline.component.delete")
            assert len(marker_tlui) == 0

    def test_delete_multiple(self, marker_tlui):
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        click_marker_ui(marker_tlui[1], modifier="ctrl")

        with undoable():
            commands.execute("timeline.component.delete")
            assert len(marker_tlui) == 0

    def test_delete_with_key(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])

        with undoable():
            press_key("Delete")
            assert len(marker_tlui) == 0


class TestSetResetColor:
    TEST_COLOR = "#000000"

    def set_color_on_all_markers(self, marker_tlui):
        """Assumes there is a single marker on timeline"""
        marker_tlui.select_all_elements()
        commands.execute("timeline.component.set_color", color=QColor(self.TEST_COLOR))

    def test_set_color(self, marker_tlui):
        commands.execute("timeline.marker.add")
        with undoable():
            self.set_color_on_all_markers(marker_tlui)
            assert marker_tlui[0].get_data("color") == self.TEST_COLOR

    def test_set_color_multiple_markers(self, marker_tlui):
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        with undoable():
            self.set_color_on_all_markers(marker_tlui)
            for marker in marker_tlui:
                assert marker.get_data("color") == self.TEST_COLOR

    def test_reset_color(self, marker_tlui):
        commands.execute("timeline.marker.add")
        self.set_color_on_all_markers(marker_tlui)

        with undoable():
            commands.execute("timeline.component.reset_color")
            assert marker_tlui[0].get_data("color") is None

    def test_reset_color_multiple_markers(self, marker_tlui):
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        self.set_color_on_all_markers(marker_tlui)

        with undoable():
            commands.execute("timeline.component.reset_color")
            for marker in marker_tlui:
                assert marker.get_data("color") is None

    def test_cancel_color_dialog(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])
        with patch.object(QColorDialog, "getColor", return_value=QColor("invalid")):
            commands.execute("timeline.component.set_color")

        assert marker_tlui[0].get_data("color") is None


class TestCopyPaste:
    def test_shortcut(self, marker_tlui):
        marker_tlui.create_marker(0)
        click_marker_ui(marker_tlui[0])
        press_key("c", modifier=Qt.KeyboardModifier.ControlModifier)
        click_timeline_ui(marker_tlui, 50)

        commands.execute("media.seek", 10)
        press_key("v", modifier=Qt.KeyboardModifier.ControlModifier)

        assert len(marker_tlui) == 2

    def test_paste_single_into_timeline(self, marker_tlui):
        marker_tlui.create_marker(0, label="copy me")
        # Must record explicitly, as there is no command to set a component's label
        post(Post.APP_STATE_RECORD, "set marker label")

        click_marker_ui(marker_tlui[0])
        commands.execute("timeline.component.copy")

        commands.execute("media.seek", 10)
        click_timeline_ui(marker_tlui, 50)

        with undoable():
            commands.execute("timeline.component.paste")

        assert len(marker_tlui) == 2
        assert marker_tlui[1].get_data("time") == 10
        assert marker_tlui[1].get_data("label") == "copy me"

    def test_paste_single_into_selected_element(self, marker_tlui):
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter")
        type_string("copy me")
        commands.execute("timeline.component.copy")
        click_marker_ui(marker_tlui[1])

        with undoable():
            commands.execute("timeline.component.paste")

            assert len(marker_tlui) == 2
            assert marker_tlui[1].get_data("label") == "copy me"

    def test_paste_multiple_into_timeline(self, marker_tlui):
        for time, label in [(0, "first"), (10, "second"), (20, "third")]:
            commands.execute("media.seek", time)
            commands.execute("timeline.marker.add")
            click_marker_ui(marker_tlui[-1])
            commands.execute("timeline.element.inspect")
            type_string(label)

        click_marker_ui(marker_tlui[0])
        click_marker_ui(marker_tlui[1], modifier="ctrl")
        click_marker_ui(marker_tlui[2], modifier="ctrl")
        commands.execute("timeline.component.copy")

        click_timeline_ui(marker_tlui, 100)  # deselect markers
        commands.execute("media.seek", 50)

        with undoable():
            commands.execute("timeline.component.paste")

        assert len(marker_tlui) == 6
        for index, time, label in [
            (3, 50, "first"),
            [4, 60, "second"],
            [5, 70, "third"],
        ]:
            assert marker_tlui[index].get_data("time") == time
            assert marker_tlui[index].get_data("label") == label

    def test_paste_multiple_into_selected_element(self, marker_tlui):
        for time, label in [(0, "first"), (10, "second"), (20, "third")]:
            commands.execute("media.seek", time)
            commands.execute("timeline.marker.add")
            click_marker_ui(marker_tlui[-1])
            commands.execute("timeline.element.inspect")
            type_string(label)

        click_marker_ui(marker_tlui[0])
        click_marker_ui(marker_tlui[1], modifier="ctrl")
        click_marker_ui(marker_tlui[2], modifier="ctrl")
        commands.execute("timeline.component.copy")

        click_marker_ui(marker_tlui[2])

        with undoable():
            commands.execute("timeline.component.paste")

        assert len(marker_tlui) == 5
        for index, time, label in [
            (2, 20, "first"),
            [3, 30, "second"],
            [4, 40, "third"],
        ]:
            assert marker_tlui[index].get_data("time") == time
            assert marker_tlui[index].get_data("label") == label


class TestCut:
    def test_cut(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])

        with undoable():
            commands.execute("timeline.component.cut")

        assert len(marker_tlui) == 0

    def test_shortcut(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])

        press_key("x", modifier=Qt.KeyboardModifier.ControlModifier)

        assert len(marker_tlui) == 0

    def test_cut_then_paste(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])
        press_key("Enter")
        type_string("cut me")
        commands.execute("timeline.component.cut")

        commands.execute("media.seek", 10)
        commands.execute("timeline.component.paste")

        assert len(marker_tlui) == 1
        assert marker_tlui[0].get_data("time") == 10
        assert marker_tlui[0].get_data("label") == "cut me"

    def test_cut_multiple(self, marker_tlui):
        for time in [0, 10, 20]:
            commands.execute("media.seek", time)
            commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        click_marker_ui(marker_tlui[2], modifier="ctrl")

        with undoable():
            commands.execute("timeline.component.cut")

        assert len(marker_tlui) == 1
        assert marker_tlui[0].get_data("time") == 10

    def test_cut_with_nothing_selected_does_nothing(self, marker_tlui):
        commands.execute("timeline.marker.add")

        commands.execute("timeline.component.cut")

        assert len(marker_tlui) == 1

    def test_cut_across_timelines_deletes_nothing(
        self, marker_tlui, beat_tlui, tilia_errors
    ):
        commands.execute("timeline.marker.add")
        commands.execute("timeline.beat.add", time=0)
        click_marker_ui(marker_tlui[0])
        click_beat_ui(beat_tlui[0], modifier="ctrl")

        commands.execute("timeline.component.cut")

        tilia_errors.assert_in_error_message("more than one timeline")
        assert len(marker_tlui) == 1
        assert len(beat_tlui) == 1

    def test_cut_via_context_menu(self, marker_tlui):
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])

        context_menu = marker_tlui[0].CONTEXT_MENU_CLASS(marker_tlui[0])
        get_command_action(context_menu, "timeline.component.cut").trigger()

        assert len(marker_tlui) == 0


class TestSelect:
    def test_select(self, marker_tlui, tluis):
        marker_tlui.create_marker(10)
        click_marker_ui(marker_tlui[0])

        assert marker_tlui[0] in marker_tlui.selected_elements

    def test_deselect(self, marker_tlui, tluis):
        marker_tlui.create_marker(10)
        click_marker_ui(marker_tlui[0])
        click_timeline_ui(marker_tlui, 0)

        assert len(marker_tlui.selected_elements) == 0

    def test_box_selection(self, marker_tlui, tluis):
        marker_tlui.create_marker(10)
        marker_tlui.create_marker(20)
        marker_tlui.create_marker(30)

        click_timeline_ui(marker_tlui, 5, button="left")

        drag_mouse_in_timeline_view(*get_marker_ui_center(marker_tlui[1]))

        assert len(marker_tlui.selected_elements) == 2
        assert marker_tlui[0] in marker_tlui.selected_elements
        assert marker_tlui[1] in marker_tlui.selected_elements

    def test_box_deselection(self, marker_tlui, tluis):
        marker_tlui.create_marker(10)
        marker_tlui.create_marker(20)
        marker_tlui.create_marker(30)

        click_timeline_ui(marker_tlui, 5, button="left")

        drag_mouse_in_timeline_view(
            *get_marker_ui_center(marker_tlui[2]), release=False
        )
        drag_mouse_in_timeline_view(0, 0)

        assert not marker_tlui.selected_elements


class TestDrag:
    def test_drag(self, marker_tlui, tluis, tilia_state):
        tilia_state.duration = 100
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        with undoable():
            drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(20), 0)
            assert marker_tlui[0].get_data("time") == 20

    def test_drag_beyond_start(self, marker_tlui, tluis, tilia_state):
        tilia_state.duration = 100
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        with undoable():
            drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(0) - 200, 0)
            assert marker_tlui[0].get_data("time") == 0

    def test_drag_beyond_end(self, marker_tlui, tluis, tilia_state):
        tilia_state.duration = 100
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        with undoable():
            drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(100) + 200, 0)
            assert marker_tlui[0].get_data("time") == 100

    def test_drag_does_not_select_markers_passed_over(
        self, marker_tlui, tluis, tilia_state
    ):
        tilia_state.duration = 100
        for time in (10, 20):
            commands.execute("media.seek", time)
            commands.execute("timeline.marker.add")
        dragged, passed_over = marker_tlui[0], marker_tlui[1]

        click_marker_ui(dragged)
        # Over the other marker, not dropped there: two markers can't share a
        # time, which the check at the end of the drag would refuse (FR-062).
        drag_mouse_in_timeline_view(*get_marker_ui_center(passed_over), release=False)
        drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(30), 0)

        assert marker_tlui.selected_elements == [dragged]

    def test_delete_mid_drag_does_not_leak_listener(
        self, marker_tlui, tluis, tilia_state
    ):
        # Regression test for #515: clicking a marker arms a DragManager
        # listener that was only torn down on mouse-release. Deleting the
        # marker before release left a stale listener that crashed the
        # next drag with a KeyError.
        tilia_state.duration = 100
        tilia_state.current_time = 10
        commands.execute("timeline.marker.add")
        click_marker_ui(marker_tlui[0])
        assert marker_tlui[0].drag_manager is not None  # arm precondition

        # Without the fix, this dispatches into the deleted element's
        # DragManager and raises KeyError on set_data("time", ...).
        post(
            Post.TIMELINE_VIEW_LEFT_BUTTON_DRAG,
            int(time_x_converter.get_x_by_time(20)),
            0,
        )
        commands.execute("timeline.component.delete")

        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)

        assert marker_tlui.is_empty


class TestElementContextMenu:
    def test_is_shown_on_right_click(self, marker_tlui, tluis):
        marker_tlui.create_marker(0)

        with patch.object(MarkerContextMenu, "exec") as mock:
            click_marker_ui(marker_tlui[0], button="right")

        mock.assert_called_once()

    def test_has_the_right_options(self, marker_tlui, tluis):
        marker_tlui.create_marker(0)

        context_menu = marker_tlui[0].CONTEXT_MENU_CLASS((marker_tlui[0]))

        expected = (
            "timeline.element.inspect",
            "timeline.component.delete",
            "timeline.component.reset_color",
            "timeline.component.set_color",
            "timeline.component.copy",
            "timeline.component.cut",
            "timeline.component.paste",
        )

        for command in expected:
            assert get_qaction(command) in context_menu.actions()


class TestTimelineUIContextMenu:
    @staticmethod
    def get_context_menu(tluis, tl_index=0):
        return tluis[tl_index].CONTEXT_MENU_CLASS(tluis[tl_index], 0, 0)

    def test_is_shown_on_right_click(self, tluis, marker_tlui):
        with patch.object(MarkerTimelineUIContextMenu, "exec") as mock:
            click_timeline_ui(marker_tlui, 50, button="right")

        mock.assert_called_once()

    def test_has_no_height_set_action(self, marker_tlui, tluis):
        context_menu = self.get_context_menu(tluis)

        assert get_qaction("timeline.set_height") not in context_menu.actions()

    def test_has_no_move_down_action_when_last(self, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timelines.add.marker", name="")

        context_menu = self.get_context_menu(tluis, 1)

        action_commands = get_command_names(context_menu)
        assert "timeline.move_up" in action_commands
        assert "timeline.move_down" not in action_commands

    def test_has_no_move_up_action_when_first(self, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timelines.add.marker", name="")

        context_menu = self.get_context_menu(tluis)

        action_commands = get_command_names(context_menu)
        assert "timeline.move_up" not in action_commands
        assert "timeline.move_down" in action_commands

    def test_has_the_right_actions(self, marker_tlui, tluis):
        context_menu = self.get_context_menu(tluis)

        # As each context menu creates its own QActions,
        # we can't get them with commands.get_action().
        # Instead, we see if their "text" property is as expected.
        expected = ("Delete", "Clear")

        for name in expected:
            assert name in [a.text() for a in context_menu.actions()]

    def test_set_name_via_context_menu(self, marker_tlui, tluis):
        context_menu = self.get_context_menu(tluis)
        marker_tlui.get_data("name")
        set_name_action = get_command_action(context_menu, "timeline.set_name")

        with patch_ask_for_string_dialog(True, "new name"):
            with undoable():
                set_name_action.trigger()
        assert marker_tlui.get_data("name") == "new name"

    def test_move_up_via_context_menu(self, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timelines.add.marker", name="Move me up")

        context_menu = self.get_context_menu(tluis, 1)
        move_up_action = get_command_action(context_menu, "timeline.move_up")
        with undoable():
            move_up_action.trigger()

        assert tluis[0].get_data("name") == "Move me up"

    def test_move_down_via_context_menu(self, tluis):
        commands.execute("timelines.add.marker", name="Move me down")
        commands.execute("timelines.add.marker", name="")

        context_menu = self.get_context_menu(tluis)
        move_down_action = get_command_action(context_menu, "timeline.move_down")

        with undoable():
            move_down_action.trigger()

        assert tluis[1].get_data("name") == "Move me down"

    def test_redo_after_move_preserves_visual_order(self, tluis):
        # Manual QA found redo does not preserve order -- undoable() already
        # checks that Get.APP_STATE (backend ordinals) matches after
        # undo+redo, but that wouldn't catch the timeline *views* being left
        # at their pre-redo screen position. Check the actual view Y
        # coordinates, which is what a manual tester would see.
        commands.execute("timelines.add.marker", name="A")
        commands.execute("timelines.add.marker", name="B")
        commands.execute("timelines.add.marker", name="C")
        tlui_a, tlui_b, tlui_c = tluis[0], tluis[1], tluis[2]

        context_menu = self.get_context_menu(tluis, 0)
        move_down_action = get_command_action(context_menu, "timeline.move_down")

        with undoable():
            move_down_action.trigger()

        # undoable() leaves the app in the post-move state (having just
        # redone it): B, A, C from top to bottom.
        assert tlui_b.view.y() < tlui_a.view.y() < tlui_c.view.y()

    def test_delete_via_context_menu(self, marker_tlui, tluis):
        context_menu = self.get_context_menu(tluis)
        delete_action = get_command_action(context_menu, "timeline.delete")
        with patch_yes_or_no_dialog(True):
            with undoable():
                delete_action.trigger()

        assert tluis.is_empty

    def test_clear_via_context_menu(self, marker_tlui, tluis):
        commands.execute("timeline.marker.add")
        commands.execute("timeline.marker.add", time=1)
        commands.execute("timeline.marker.add", time=2)
        # post(Post.APP_STATE_RECORD, "test setup")

        context_menu = self.get_context_menu(tluis)
        delete_action = get_command_action(context_menu, "timeline.clear")
        with patch_yes_or_no_dialog(True):
            with undoable():
                delete_action.trigger()

        assert marker_tlui.is_empty

    def test_clear_action_is_disabled_when_timeline_is_empty(self, marker_tlui, tluis):
        # #435: clearing an empty timeline is a no-op; the menu action
        # should be disabled to make that clear to the user.
        context_menu = self.get_context_menu(tluis)
        clear_action = get_command_action(context_menu, "timeline.clear")

        assert not clear_action.isEnabled()

    def test_clear_action_is_enabled_when_timeline_has_components(
        self, marker_tlui, tluis
    ):
        commands.execute("timeline.marker.add")

        context_menu = self.get_context_menu(tluis)
        clear_action = get_command_action(context_menu, "timeline.clear")

        assert clear_action.isEnabled()

    def test_duplicate_via_context_menu(self, marker_tlui, tluis):
        commands.execute("timeline.marker.add", time=1)

        context_menu = self.get_context_menu(tluis)
        duplicate_action = get_command_action(context_menu, "timeline.duplicate")
        with undoable():
            duplicate_action.trigger()

        assert len(tluis) == 2
        assert tluis[1].get_data("name") == marker_tlui.get_data("name") + "_copy"
        assert len(tluis[1].timeline) == 1


class TestInspect:
    def test_open_inspect_menu(self, marker_tlui, tluis, qtui):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter")

        assert qtui.is_window_open(WindowKind.INSPECT)

    def test_open_inspect_menu_with_return(self, marker_tlui, tluis, qtui):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Return")

        assert qtui.is_window_open(WindowKind.INSPECT)

    def test_close_inspect_menu_with_enter(self, marker_tlui, tluis, qtui):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter")
        press_key("Enter")

        assert not qtui.is_window_open(WindowKind.INSPECT)

    def test_close_inspect_menu_with_return(self, marker_tlui, tluis, qtui):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Return")
        press_key("Return")

        assert not qtui.is_window_open(WindowKind.INSPECT)

    def test_keypad_enter_doesnt_open_inspect_menu(self, marker_tlui, tluis, qtui):
        # A keyboard's keypad Enter comes with KeypadModifier, which the main
        # window's Enter entry doesn't match.
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter", Qt.KeyboardModifier.KeypadModifier)

        assert not qtui.is_window_open(WindowKind.INSPECT)

    def test_close_inspect_menu_with_escape(self, marker_tlui, tluis, qtui):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter")
        press_key("Escape")

        assert not qtui.is_window_open(WindowKind.INSPECT)

    def test_enter_with_no_selection_is_noop(self, marker_tlui, tluis, qtui):
        # click on an empty part of the timeline to give it focus without
        # selecting anything, then press Enter: nothing should happen.
        click_timeline_ui(marker_tlui, 50)
        press_key("Enter")

        assert not qtui.is_window_open(WindowKind.INSPECT)

    def test_set_label(self, qtui, marker_tlui, tluis):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        press_key("Enter")
        with undoable():
            type_string("hello tilia")
            assert marker_tlui[0].get_data("label") == "hello tilia"

    def test_set_label_to_empty_string(self, marker_tlui, tluis):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        press_key("Enter")
        type_string("hello tilia")
        press_key("Escape")
        press_key("Enter")
        with undoable():
            press_key("Backspace")
            assert marker_tlui[0].get_data("label") == ""

    def test_set_comments(self, marker_tlui, tluis):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        press_key("Enter")
        press_key("Tab")
        with undoable():
            type_string("some comments")
            assert marker_tlui[0].get_data("comments") == "some comments"

    def test_set_comments_to_empty_string(self, marker_tlui, tluis):
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])

        press_key("Enter")
        press_key("Tab")
        type_string("some comments")
        press_key("Escape")
        press_key("Enter")
        press_key("Tab")
        press_key("A", modifier=Qt.KeyboardModifier.ControlModifier)
        with undoable():
            press_key("Backspace")

        assert marker_tlui[0].get_data("comments") == ""

    def test_set_comments_to_empty_string_is_undoable(self, marker_tlui, tluis):
        """Clearing the Comments field to an empty string must be
        undoable/redoable like any other inspector edit -- it shouldn't be
        special-cased (e.g. skipped from state recording) just because the
        resulting value is falsy."""
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        press_key("Enter")
        press_key("Tab")
        type_string("some comments")
        press_key("Escape")

        press_key("Enter")
        press_key("Tab")
        press_key("A", modifier=Qt.KeyboardModifier.ControlModifier)
        with undoable():
            press_key("Backspace")
            assert marker_tlui[0].get_data("comments") == ""

        assert marker_tlui[0].get_data("comments") == ""

    def test_set_attribute_with_multiple_selected(
        self, marker_tlui, tluis, tilia_state
    ):
        tilia_state.current_time = 0
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")

        click_marker_ui(marker_tlui[0])
        click_marker_ui(marker_tlui[1], modifier="ctrl")

        assert marker_tlui[0].is_selected()
        assert marker_tlui[1].is_selected()

        press_key("Enter")
        type_string("new label")
        assert marker_tlui[0].get_data("label") == ""
        assert marker_tlui[1].get_data("label") == "new label"


class TestSetTimelineName:
    def test_set(self, tluis):
        commands.execute("timelines.add.marker", name="initial name")

        with undoable():
            with patch.object(QInputDialog, "getText", return_value=("new name", True)):
                commands.execute("timeline.set_name", tluis[0])

        assert tluis[0].get_data("name") == "new name"

    def test_set_to_empty_string(self, tluis):
        commands.execute("timelines.add.marker", name="initial name")

        with undoable():
            with patch.object(QInputDialog, "getText", return_value=("", True)):
                commands.execute("timeline.set_name", tluis[0])

        assert tluis[0].get_data("name") == ""


class TestToolbar:
    def test_is_created_when_timeline_is_created(self, tluis, qtui, marker_tlui):
        assert get_toolbars_of_class(qtui, MarkerTimelineToolbar)

    def test_right_actions_are_shown(self, tluis, qtui, marker_tlui):
        expected_actions = [
            "timeline.marker.add",
        ]
        toolbar = get_toolbars_of_class(qtui, MarkerTimelineToolbar)[0]
        for command in expected_actions:
            assert get_qaction(command) in toolbar.actions()


class TestMoveInTimelineOrder:
    def test_move_up(self, tluis):
        for name in ["1", "2", "3"]:
            commands.execute("timelines.add.marker", name=name)

        context_menu = tluis[1].CONTEXT_MENU_CLASS(tluis[1], 0, 0)
        action = get_command_action(context_menu, "timeline.move_up")
        with undoable():
            action.trigger()
        assert [tlui.get_data("name") for tlui in tluis.get_timeline_uis()] == [
            "2",
            "1",
            "3",
        ]

    def test_move_down(self, tluis):
        for name in ["1", "2", "3"]:
            commands.execute("timelines.add.marker", name=name)

        context_menu = tluis[1].CONTEXT_MENU_CLASS(tluis[1], 0, 0)
        action = get_command_action(context_menu, "timeline.move_down")
        assert action
        with undoable():
            action.trigger()
        assert [tlui.get_data("name") for tlui in tluis.get_timeline_uis()] == [
            "1",
            "3",
            "2",
        ]


def test_timeline_menu_has_right_actions(tluis, qtui, marker_tlui, tilia_state):
    expected_actions = ["timelines.import.marker"]
    menu = get_main_window_menu(qtui, "Timelines")
    marker_submenu = get_submenu(menu, "Marker")
    assert marker_submenu

    for a in expected_actions:
        assert get_qaction(a) in marker_submenu.actions()


def test_clear(tluis, qtui, marker_tlui):
    for i in range(10):
        commands.execute("media.seek", i)
        commands.execute("timeline.marker.add")

    with patch_yes_or_no_dialog(True):
        commands.execute("timeline.clear", marker_tlui)

    assert len(marker_tlui) == 0


def test_delete(tluis, qtui, marker_tlui):
    with patch_yes_or_no_dialog(True):
        commands.execute("timeline.delete", marker_tlui)

    assert tluis.is_empty
