from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest
import soundfile
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QInputDialog

import tilia.errors
from tests.mock import patch_file_dialog, patch_yes_or_no_dialog
from tests.ui.timelines.hierarchy.interact import (
    click_hierarchy_ui,
    get_hierarchy_item_center,
)
from tests.ui.timelines.interact import (
    click_timeline_ui_element_body,
    drag_mouse_in_timeline_view,
    press_key,
)
from tests.utils import (
    EXAMPLE_VIDEO_FILENAME,
    get_command_names,
    load_local_media,
    undoable,
)
from tilia.filenames import MAX_FILENAME_BYTES
from tilia.media import exporter
from tilia.requests import Get, Post, get, post
from tilia.settings import settings
from tilia.timelines.hierarchy.components import Hierarchy
from tilia.ui import commands
from tilia.ui.coords import time_x_converter
from tilia.ui.timelines.hierarchy import HierarchyUI
from tilia.ui.timelines.hierarchy.context_menu import HierarchyContextMenu


@pytest.fixture
def tlui(hierarchy_tlui):
    return hierarchy_tlui


def get_hierarchy(tlui, start: float, level: int) -> Hierarchy:
    """Look a hierarchy up by its data, for setups that aren't in sorted order."""
    return next(c for c in tlui.timeline if c.start == start and c.level == level)


def set_dummy_copy_attributes(hierarchy: Hierarchy) -> None:
    for attr in HierarchyUI.DEFAULT_COPY_ATTRIBUTES.values:
        if attr == "color":
            hierarchy.set_data(attr, "#FFFFFF")
        else:
            hierarchy.set_data(attr, f"test {attr} - {id(hierarchy)}")


def assert_are_copies(hierarchy1: Hierarchy, hierarchy2: Hierarchy):
    for attr in HierarchyUI.DEFAULT_COPY_ATTRIBUTES.values:
        assert getattr(hierarchy1, attr) == getattr(hierarchy2, attr)


def assert_is_copy_data_of(copy_data: dict, hierarchy_ui: HierarchyUI):
    for attr, value in copy_data.items():
        assert hierarchy_ui.get_data(attr) == value

    if children := hierarchy_ui.get_data("children"):
        for index, child in enumerate(children):
            assert_is_copy_data_of(child, copy_data["children"][index])


class TestActions:
    def test_increase_level(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=3, end=4, level=1)

        tlui.select_element(tlui[0])
        commands.execute("timeline.hierarchy.increase_level")

        assert tlui[2].get_data("level") == 2
        assert tlui[2].get_data("start") == 0
        assert tlui[2].get_data("end") == 1
        assert tlui[0].get_data("level") == 1
        assert tlui[1].get_data("level") == 1

    def test_increase_level_multiple_hierarchies(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=3, end=4, level=1)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])
        tlui.select_element(tlui[2])
        commands.execute("timeline.hierarchy.increase_level")

        assert tlui[0].get_data("level") == 2
        assert tlui[1].get_data("level") == 2
        assert tlui[2].get_data("level") == 2

    def test_decrease_level(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=2)
        commands.execute("timeline.hierarchy.add", start=3, end=4, level=2)

        tlui.select_element(tlui[0])
        commands.execute("timeline.hierarchy.decrease_level")

        assert tlui[0].get_data("level") == 1
        assert tlui[1].get_data("level") == 2
        assert tlui[2].get_data("level") == 2

    def test_decrease_level_multiple_hierarchies(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=2)
        commands.execute("timeline.hierarchy.add", start=3, end=4, level=2)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])
        tlui.select_element(tlui[2])
        commands.execute("timeline.hierarchy.decrease_level")

        assert tlui[0].get_data("level") == 1
        assert tlui[1].get_data("level") == 1
        assert tlui[2].get_data("level") == 1

    def test_decrease_level_with_child_at_previous_level_fails(
        self, tlui, tilia_errors
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        parent = tlui[0]
        tlui.select_element(parent)
        commands.execute("timeline.hierarchy.create_child")

        commands.execute("timeline.hierarchy.decrease_level")

        assert parent.get_data("level") == 2
        tilia_errors.assert_error()
        tilia_errors.assert_in_error_message("overlap")

    def test_increase_level_via_keypress(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        tlui.select_element(tlui[0])
        post(Post.TIMELINE_KEY_PRESS_CTRL_UP)
        assert tlui[0].get_data("level") == 2

    def test_decrease_level_via_keypress(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        tlui.select_element(tlui[0])
        post(Post.TIMELINE_KEY_PRESS_CTRL_DOWN)
        assert tlui[0].get_data("level") == 1

    def test_set_color(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        tlui.select_element(tlui[0])

        commands.execute("timeline.component.set_color", color=QColor("#000"))

        assert tlui[0].get_data("color") == "#000000"

    def test_reset_color(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        tlui.select_element(tlui[0])

        commands.execute("timeline.component.set_color", color=QColor("#000"))

        commands.execute("timeline.component.reset_color")

        assert tlui[0].get_data("color") is None

    def test_add_pre_start(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0.1, end=1, level=1)
        tlui.select_element(tlui[0])

        commands.execute("timeline.hierarchy.add_pre_start", length=0.1)

        assert tlui[0].get_data("pre_start") != tlui[0].get_data("start")
        assert tlui[0].pre_start_handle

    def test_add_post_end(self, tlui, tilia_state):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        tlui.select_element(tlui[0])

        commands.execute("timeline.hierarchy.add_post_end", length=0.1)

        assert tlui[0].get_data("post_end") != tlui[0].get_data("end")
        assert tlui[0].post_end_handle

    def test_whisker_vline_has_resize_cursor(self, tlui):
        # CursorMixIn sets the cursor directly on the item (via
        # QGraphicsItem.setCursor) instead of push/pop-ing a global
        # override cursor on hover — Qt applies/restores it automatically,
        # so there's no more manual hover/hide bookkeeping to regression
        # test here (see tilia/ui/timelines/cursors.py).
        commands.execute("timeline.hierarchy.add", start=0.1, end=1, level=1)
        tlui.select_element(tlui[0])
        commands.execute("timeline.hierarchy.add_pre_start", length=0.1)
        vline = tlui[0].pre_start_handle.vertical_line
        assert vline.cursor().shape() == Qt.CursorShape.SizeHorCursor

    def test_split(self, tlui, tilia_state):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        assert len(tlui) == 1
        commands.execute("media.seek", 0.5)
        commands.execute("timeline.hierarchy.split")

        assert len(tlui) == 2

    def test_merge(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])

        commands.execute("timeline.hierarchy.merge")

        assert len(tlui) == 1

    def test_group(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])

        commands.execute("timeline.hierarchy.group")

        assert len(tlui) == 3

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "ComponentManager.group (tilia/timelines/hierarchy/timeline.py"
            ":236-241) creates the grouping unit with only start/end/level, so"
            " Hierarchy.__init__ (tilia/timelines/hierarchy/components.py:83-84)"
            " defaults pre_start/post_end to that start/end instead of the"
            " outermost pre_start/post_end of the grouped units."
        ),
    )
    def test_group_inherits_outermost_pre_start_and_post_end(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=1, end=2, level=1, pre_start=0.5
        )
        commands.execute(
            "timeline.hierarchy.add", start=2, end=3, level=1, post_end=3.5
        )
        unit_a, unit_b = tlui[0], tlui[1]

        tlui.select_element(unit_a)
        tlui.select_element(unit_b)
        commands.execute("timeline.hierarchy.group")

        assert len(tlui) == 3
        grouping_unit = next(e for e in tlui if e not in (unit_a, unit_b))
        assert grouping_unit.get_data("level") == 2
        assert grouping_unit.get_data("pre_start") == pytest.approx(0.5)
        assert grouping_unit.get_data("post_end") == pytest.approx(3.5)

    def test_group_no_units_selected_does_nothing(self, tlui, tilia_errors):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        commands.execute("timeline.hierarchy.group")

        assert len(tlui) == 1
        tilia_errors.assert_no_error()

    def test_delete_elements(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        tlui.select_element(tlui[0])

        commands.execute("timeline.component.delete")

        assert len(tlui) == 0

    def test_create_hierarchy_below(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        tlui.select_element(tlui[0])

        commands.execute("timeline.hierarchy.create_child")

        assert len(tlui) == 2


class TestAfterScalingMediaLength:
    # 100 * (123.456 / 100) == 123.45600000000002: scaling leaves the unit
    # that ended at the old media end a few ulps past the new one.
    NEW_LENGTH = 123.456

    @pytest.fixture
    def scaled_units(self, tlui, tilia_state):
        tilia_state.set_duration(100, scale_timelines="no")
        commands.execute("timeline.hierarchy.add", start=0, end=30, level=2)
        commands.execute("timeline.hierarchy.add", start=30, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=70, end=100, level=2)
        tilia_state.set_duration(self.NEW_LENGTH, scale_timelines="yes")
        # In the app, the media load that changes the length records a state.
        post(Post.APP_STATE_RECORD, "scale timelines")
        # Guard: the setup only exercises the bug while scaling overshoots.
        assert tlui[2].get_data("end") > self.NEW_LENGTH

    def test_merge(self, tlui, scaled_units, tilia_errors):
        for element in list(tlui):
            tlui.select_element(element)

        with undoable():
            commands.execute("timeline.hierarchy.merge")

        tilia_errors.assert_no_error()
        assert len(tlui) == 1
        assert tlui[0].get_data("start") == 0
        assert tlui[0].get_data("end") == pytest.approx(self.NEW_LENGTH)

    def test_split(self, tlui, scaled_units, tilia_errors):
        with undoable():
            commands.execute("timeline.hierarchy.split", time=100)

        tilia_errors.assert_no_error()
        assert len(tlui) == 4
        assert tlui[3].get_data("start") == 100
        assert tlui[3].get_data("end") == pytest.approx(self.NEW_LENGTH)

    def test_group(self, tlui, scaled_units, tilia_errors):
        for element in list(tlui):
            tlui.select_element(element)

        with undoable():
            commands.execute("timeline.hierarchy.group")

        tilia_errors.assert_no_error()
        assert len(tlui) == 4
        grouping_unit = get_hierarchy(tlui, 0, 3)
        assert grouping_unit.get_data("end") == pytest.approx(self.NEW_LENGTH)

    def test_create_child(self, tlui, scaled_units, tilia_errors):
        tlui.select_element(tlui[2])

        with undoable():
            commands.execute("timeline.hierarchy.create_child")

        tilia_errors.assert_no_error()
        assert len(tlui) == 4
        child = next(c for c in tlui.timeline if c.level == 1)
        assert child.get_data("end") == pytest.approx(self.NEW_LENGTH)


class TestFailedMergeSplitKeepUnits:
    @staticmethod
    def fail_unit_creation(call_number: int = 1):
        """Makes only the call_number-th unit creation fail validation."""
        validate_creation = Hierarchy.validate_creation
        calls = 0

        def validate(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == call_number:
                return False, "forced failure"
            return validate_creation(*args, **kwargs)

        return patch.object(Hierarchy, "validate_creation", side_effect=validate)

    def test_failed_merge_keeps_units(self, tlui, tilia_errors):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1, label="a")
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1, label="b")
        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])
        state_before = get(Get.APP_STATE)

        with self.fail_unit_creation():
            commands.execute("timeline.hierarchy.merge")

        tilia_errors.assert_error()
        tilia_errors.assert_in_error_message("forced failure")
        assert get(Get.APP_STATE) == state_before
        assert len(tlui) == 2

    @pytest.mark.parametrize("failing_half", [1, 2], ids=["left", "right"])
    def test_failed_split_keeps_unit(self, tlui, tilia_errors, failing_half):
        commands.execute("timeline.hierarchy.add", start=0, end=2, level=1, label="a")
        state_before = get(Get.APP_STATE)

        with self.fail_unit_creation(failing_half):
            commands.execute("timeline.hierarchy.split", time=1)

        tilia_errors.assert_error()
        assert get(Get.APP_STATE) == state_before
        assert len(tlui) == 1


class TestAddFrameValidation:
    """Pre-start / post-end add is offered only when a frame fits (issue #495).

    Pre-start extends left of ``start`` (toward 0); post-end extends right of
    ``end`` (toward the media duration). When there isn't room for at least the
    minimum length, the context menu must not offer the add.
    """

    PRE_START = "timeline.hierarchy.add_pre_start"
    POST_END = "timeline.hierarchy.add_post_end"

    # Context-menu presence.

    def test_pre_start_in_menu_when_room_before_start(self, tlui):
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        menu = HierarchyContextMenu(tlui[0])
        assert self.PRE_START in get_command_names(menu)

    def test_pre_start_not_in_menu_when_start_at_zero(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        menu = HierarchyContextMenu(tlui[0])
        assert self.PRE_START not in get_command_names(menu)

    def test_post_end_in_menu_when_room_after_end(self, tlui, tilia_state):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=0, end=50, level=1)
        menu = HierarchyContextMenu(tlui[0])
        assert self.POST_END in get_command_names(menu)

    def test_post_end_not_in_menu_when_end_at_duration(self, tlui, tilia_state):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=0, end=100, level=1)
        menu = HierarchyContextMenu(tlui[0])
        assert self.POST_END not in get_command_names(menu)

    # Too little room for a valid frame: the menu must not offer the add.

    def test_pre_start_not_in_menu_when_room_below_min_length(self, tlui):
        commands.execute(
            "timeline.hierarchy.add",
            start=HierarchyUI.MIN_FRAME_LENGTH / 2,
            end=1,
            level=1,
        )
        menu = HierarchyContextMenu(tlui[0])
        assert self.PRE_START not in get_command_names(menu)

    def test_post_end_not_in_menu_when_room_below_min_length(self, tlui, tilia_state):
        tilia_state.duration = 100
        commands.execute(
            "timeline.hierarchy.add",
            start=0,
            end=tilia_state.duration - HierarchyUI.MIN_FRAME_LENGTH / 2,
            level=1,
        )
        menu = HierarchyContextMenu(tlui[0])
        assert self.POST_END not in get_command_names(menu)


class TestCut:
    # Hierarchy paste only applies attributes to a selected hierarchy, so a
    # cut hierarchy could not be pasted back. Cut is not offered for them.

    def test_context_menu_has_no_cut(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        menu = HierarchyContextMenu(tlui[0])
        assert "timeline.component.cut" not in get_command_names(menu)

    def test_shortcut_does_nothing(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        click_timeline_ui_element_body(tlui[0])

        press_key("x", modifier=Qt.KeyboardModifier.ControlModifier)

        assert len(tlui) == 1


class TestCopyPaste:
    def test_copy_multiple_shows_error_and_keeps_clipboard(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=0.5, level=1, label="copied"
        )
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=1)
        tlui.select_element(tlui[0])
        commands.execute("timeline.component.copy")
        clipboard_before = deepcopy(get(Get.CLIPBOARD_CONTENTS))

        tlui.select_element(tlui[1])
        with patch("tilia.errors.display") as display:
            commands.execute("timeline.component.copy")

        display.assert_called_once()
        assert display.call_args.args[0] == tilia.errors.COMPONENTS_COPY_ERROR
        assert "more than one hierarchy" in display.call_args.args[1]
        assert get(Get.CLIPBOARD_CONTENTS) == clipboard_before

        tlui.deselect_element(tlui[0])
        commands.execute("timeline.component.paste")
        assert tlui[1].get_data("label") == "copied"

    def test_paste(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=1, level=1, label="paste test"
        )
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        tlui.select_element(tlui[0])
        commands.execute("timeline.component.copy")
        tlui.deselect_element(tlui[0])

        tlui.select_element(tlui[1])
        commands.execute("timeline.component.paste")

        assert tlui[1].get_data("label") == "paste test"

    def test_paste_without_children_into_selected_elements(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=0.5, level=1, color="#000000"
        )
        set_dummy_copy_attributes(tlui[0])
        tlui.select_element(tlui[0])
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()

        commands.execute(
            "timeline.hierarchy.add", start=0.5, end=1, level=1, color="#000000"
        )
        hrc1, hrc2 = tlui.timeline[0], tlui.timeline[1]  # order will change with paste

        tlui.select_element(tlui[1])
        commands.execute("timeline.component.paste")

        assert_are_copies(hrc1, hrc2)

    def test_paste_with_children_into_selected_elements_without_rescaling(
        self, tlui, tilia_state
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=0.5, level=1)
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=2)

        # order will change with paste
        hrc1 = tlui.timeline[0]
        hrc2 = tlui.timeline[1]
        _ = tlui.timeline[2]
        hrc4 = tlui.timeline[3]

        set_dummy_copy_attributes(hrc1)
        set_dummy_copy_attributes(hrc2)

        tlui.select_element(tlui[2])
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()

        tlui.select_element(tlui[3])
        commands.execute("timeline.component.paste_complete")

        assert len(tlui.elements) == 6
        assert len(hrc4.children) == 2

        copied_children_1, copied_children_2 = sorted(hrc4.children)

        assert copied_children_1.parent == hrc4
        assert copied_children_1.start == 1.0
        assert copied_children_1.end == 1.5

        assert copied_children_2.parent == hrc4
        assert copied_children_2.start == 1.5
        assert copied_children_2.end == 2.0

        assert_are_copies(copied_children_1, hrc1)
        assert_are_copies(copied_children_2, hrc2)

    def test_paste_with_children_into_selected_elements_with_rescaling(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=0.5, level=1)
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=1, end=1.5, level=2)

        # order will change with paste
        hrc1 = tlui.timeline[0]
        hrc2 = tlui.timeline[1]
        _ = tlui.timeline[2]
        hrc4 = tlui.timeline[3]

        set_dummy_copy_attributes(hrc1)
        set_dummy_copy_attributes(hrc2)

        tlui.select_element(tlui[2])
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()

        tlui.select_element(tlui[3])
        commands.execute("timeline.component.paste_complete")

        copied_children_1, copied_children_2 = sorted(hrc4.children)

        assert copied_children_1.parent == hrc4
        assert copied_children_1.start == 1.0
        assert copied_children_1.end == 1.25

        assert copied_children_2.parent == hrc4
        assert copied_children_2.start == 1.25
        assert copied_children_2.end == 1.5

    def test_paste_into_hierarchy_that_has_grandchildren(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=0.5, level=1
        )  # grandchild
        commands.execute(
            "timeline.hierarchy.add", start=0.5, end=1, level=1
        )  # grandchild
        commands.execute(
            "timeline.hierarchy.add", start=1, end=1.5, level=1
        )  # grandchild
        commands.execute(
            "timeline.hierarchy.add", start=1.5, end=2, level=1
        )  # grandchild
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)  # child
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=2)  # child
        commands.execute(
            "timeline.hierarchy.add", start=0, end=2, level=3
        )  # grandparent
        destination = tlui.timeline[6]

        commands.execute("timeline.hierarchy.add", start=2, end=2.25, level=2)  # child
        commands.execute(
            "timeline.hierarchy.add", start=2.25, end=2.5, level=2
        )  # child
        commands.execute(
            "timeline.hierarchy.add", start=2.5, end=2.75, level=2
        )  # child
        commands.execute("timeline.hierarchy.add", start=2.75, end=3, level=2)  # child
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=3)  # parent
        source = tlui.timeline[11]

        tlui.select_element(tlui.get_element(source.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(destination.id))
        commands.execute("timeline.component.paste_complete")

        assert len(destination.children) == 4
        for i, child in enumerate(sorted(destination.children)):
            assert child.parent == destination
            assert child.start == i * 0.5
            assert child.end == (i + 1) * 0.5

    def test_paste_from_hierarchy_with_grandchildren(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=0.5, level=1)
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=0.5, level=2)
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=3)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=3)
        hrc6 = tlui.timeline[5]

        set_dummy_copy_attributes(tlui.timeline[0])
        set_dummy_copy_attributes(tlui.timeline[1])

        tlui.select_element(tlui[4])
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()

        tlui.select_element(tlui[5])
        commands.execute("timeline.component.paste_complete")

        copied_children_1, copied_children_2 = sorted(hrc6.children)

        assert len(copied_children_1.children) == 1
        assert copied_children_1.children[0].start == 1
        assert copied_children_1.children[0].end == 1.5

        assert len(copied_children_2.children) == 1
        assert copied_children_2.children[0].start == 1.5
        assert copied_children_2.children[0].end == 2.0

    def test_paste_with_children_into_different_level_fails(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=0.5, level=1)
        commands.execute("timeline.hierarchy.add", start=0.5, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        commands.execute("timeline.hierarchy.add", start=1, end=1.5, level=3)

        tlui.select_element(tlui[2])
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()

        tlui.select_element(tlui[1])
        component_state1 = tlui.timeline.components
        commands.execute("timeline.component.paste_complete")
        component_state2 = tlui.timeline.components

        assert component_state1 == component_state2

    def test_paste_complete_reports_child_creation_failure(self, tlui):
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=1)
        commands.execute("timeline.hierarchy.add", start=45, end=70, level=1)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=2)
        root = get_hierarchy(tlui, 40, 2)
        target = get_hierarchy(tlui, 0, 2)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))

        with (
            patch.object(
                tlui.timeline, "create_component", return_value=(None, "no room")
            ),
            patch("tilia.errors.display") as display,
        ):
            commands.execute("timeline.component.paste_complete")

        display.assert_called_once()
        assert display.call_args.args[0] == tilia.errors.COMPONENTS_PASTE_ERROR
        assert "no room" in display.call_args.args[1]
        assert not target.children

    def test_paste_complete_reports_no_error_when_children_are_created(self, tlui):
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=1)
        commands.execute("timeline.hierarchy.add", start=45, end=70, level=1)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=2)
        root = get_hierarchy(tlui, 40, 2)
        target = get_hierarchy(tlui, 0, 2)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))

        with patch("tilia.errors.display") as display:
            commands.execute("timeline.component.paste_complete")

        display.assert_not_called()
        assert len(target.children) == 2

    def test_paste_complete_reports_failures_from_every_level(self, tlui):
        # A child that fails is skipped along with its own subtree, while its
        # siblings and their subtrees are still pasted. The reasons from every
        # level are reported together, in one dialog.
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute(
            "timeline.hierarchy.add", start=0, end=2, level=2, label="fails: A"
        )
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)
        commands.execute(
            "timeline.hierarchy.add", start=3, end=4, level=1, label="fails: B"
        )
        commands.execute("timeline.hierarchy.add", start=2, end=4, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=4, level=3)
        commands.execute("timeline.hierarchy.add", start=10, end=14, level=3)
        root = get_hierarchy(tlui, 0, 3)
        target = get_hierarchy(tlui, 10, 3)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))

        create_component = tlui.timeline.create_component
        fail_reasons = {"fails: A": "reason A", "fails: B": "reason B"}

        def fail_labelled_children(*args, **kwargs):
            if kwargs["label"] in fail_reasons:
                return None, fail_reasons[kwargs["label"]]
            return create_component(*args, **kwargs)

        with (
            patch.object(
                tlui.timeline, "create_component", side_effect=fail_labelled_children
            ),
            patch("tilia.errors.display") as display,
        ):
            commands.execute("timeline.component.paste_complete")

        displayed = [call.args[0] for call in display.call_args_list]
        assert tilia.errors.COMMAND_FAILED not in displayed
        assert displayed == [tilia.errors.COMPONENTS_PASTE_ERROR]
        assert "reason A" in display.call_args.args[1]
        assert "reason B" in display.call_args.args[1]

        # [0, 4] maps onto [10, 14] by a shift of 10
        (second_child,) = target.children
        assert (second_child.start, second_child.end) == (12, 14)
        (other_grandchild,) = second_child.children
        assert (other_grandchild.start, other_grandchild.end) == (12, 13)

    def test_paste_complete_keeps_shared_boundaries_exact(self, tlui):
        # Siblings sharing a boundary in the source must still share it exactly
        # after being rescaled into the target. Scaling each component
        # independently would leave the two a few ulps apart, which later
        # operations read as an overlap.
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=3)
        commands.execute("timeline.hierarchy.add", start=45, end=70, level=3)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=4)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=4)
        root = get_hierarchy(tlui, 40, 4)
        target = get_hierarchy(tlui, 0, 4)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))
        commands.execute("timeline.component.paste_complete")

        left, right = sorted(target.children)

        assert left.end == right.start
        # the subtree must also line up exactly with the target it was pasted into
        assert left.start == target.start
        assert right.end == target.end

    def test_paste_complete_anchors_subtree_end_to_target_end(self, tlui):
        # Scaling the subtree's end arithmetically gives 30 * (7.8 / 30), which
        # is 7.800000000000001 in floats, so the end must be mapped onto the
        # target's end directly.
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=1)
        commands.execute("timeline.hierarchy.add", start=45, end=70, level=1)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=7.8, level=2)
        root = get_hierarchy(tlui, 40, 2)
        target = get_hierarchy(tlui, 0, 2)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))
        commands.execute("timeline.component.paste_complete")

        _, right = sorted(target.children)

        assert right.end == target.end

    def test_paste_complete_keeps_grandchild_boundaries_exact(self, tlui):
        # Nesting compounds any per-component error, since each level would
        # re-derive its scale factor from the already-rounded bounds of the
        # level above. One map for the whole subtree avoids that.
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=1)
        commands.execute("timeline.hierarchy.add", start=45, end=52.5, level=1)
        commands.execute("timeline.hierarchy.add", start=40, end=52.5, level=2)
        commands.execute("timeline.hierarchy.add", start=52.5, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=3)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=3)
        root = get_hierarchy(tlui, 40, 3)
        target = get_hierarchy(tlui, 0, 3)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))
        commands.execute("timeline.component.paste_complete")

        left_child, right_child = sorted(target.children)
        grandchild_1, grandchild_2 = sorted(left_child.children)

        assert grandchild_1.end == grandchild_2.start
        # grandchildren must align exactly with their parent's bounds, and the
        # children with each other
        assert grandchild_1.start == left_child.start
        assert grandchild_2.end == left_child.end == right_child.start

    def test_paste_complete_into_same_timespan_is_exact(self, tlui):
        # An identity rescale must not perturb any boundary.
        commands.execute("timeline.hierarchy.add", start=40, end=45.55, level=1)
        commands.execute("timeline.hierarchy.add", start=45.55, end=70, level=1)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=70, end=100, level=2)
        root = get_hierarchy(tlui, 40, 2)
        target = get_hierarchy(tlui, 70, 2)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))
        commands.execute("timeline.component.paste_complete")

        left, right = sorted(target.children)

        assert left.start == 70
        assert left.end == right.start == 75.55
        assert right.end == 100

    def test_group_split_child_of_pasted_hierarchy(self, tlui):
        # End-to-end guard over a whole editing flow that runs on rescaled
        # boundaries: paste a subtree into a shorter target, then create a
        # child inside one of the pasted units, lower its level, split it and
        # group the halves. Every step compares boundaries the paste produced,
        # so any drift between a pasted unit and its neighbour surfaces here as
        # a spurious overlap.
        # Source subtree lives at [40, 70]; the two level-3 children share the
        # boundary 45, pasted into the shorter target [0, 23.4].
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=3)
        # the right child is left childless, so it is the one that gets split
        commands.execute("timeline.hierarchy.add", start=45, end=70, level=3)
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=4)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=4)
        root = get_hierarchy(tlui, 40, 4)
        target = get_hierarchy(tlui, 0, 4)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))
        commands.execute("timeline.component.paste_complete")

        # the pasted right child. Components with end <= 30 are the pasted
        # target subtree; the source subtree lives at >= 40.
        pasted_right_child = max(
            (c for c in tlui.timeline if c.level == 3 and c.end <= 30),
            key=lambda c: c.start,
        )

        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(pasted_right_child.id))
        commands.execute("timeline.hierarchy.create_child")  # -> level 2 child

        child = max(c for c in tlui.timeline if c.level == 2 and c.end <= 30)
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(child.id))
        commands.execute("timeline.hierarchy.decrease_level")  # level 2 -> 1

        commands.execute(
            "timeline.hierarchy.split",
            time=(pasted_right_child.start + pasted_right_child.end) / 2,
        )

        halves = sorted(
            (c for c in tlui.timeline if c.level == 1 and c.end <= 30),
            key=lambda c: c.start,
        )
        assert len(halves) == 2
        tlui.deselect_all_elements()
        for half in halves:
            tlui.select_element(tlui.get_element(half.id))
        commands.execute("timeline.hierarchy.group")

        grouped = [c for c in tlui.timeline if c.level == 2 and c.end <= 30]
        assert len(grouped) == 1
        assert halves[0].parent == halves[1].parent == grouped[0]


class TestCreateHierarchy:
    def test_create_single(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        assert len(tlui.elements) == 1

    def test_create_multiple(self, tlui):
        # Side by side: hierarchies that cross are refused.
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)
        assert len(tlui.elements) == 3

    def test_add_command_creates_component(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        assert len(tlui.elements) == 1
        component = tlui.timeline[0]
        assert component.start == 0
        assert component.end == 1
        assert component.level == 2

    def test_add_command_passes_kwargs(self, tlui):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=1, level=1, label="my label"
        )

        component = tlui.timeline[0]
        assert component.get_data("label") == "my label"


class TestUndoRedo:
    def test_split(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.split", time=0.5)

        commands.execute("edit.undo")
        assert len(tlui) == 1

        commands.execute("edit.redo")
        assert len(tlui) == 2

    def test_merge(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.merge")

        commands.execute("edit.undo")
        assert len(tlui) == 2

        commands.execute("edit.redo")
        assert len(tlui) == 1

    def test_increase_level(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        tlui.select_element(tlui[0])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.increase_level")

        commands.execute("edit.undo")
        assert tlui.elements[0].get_data("level") == 1

        commands.execute("edit.redo")
        assert tlui.elements[0].get_data("level") == 2

    def test_decrease_level(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        tlui.select_element(tlui[0])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.decrease_level")

        commands.execute("edit.undo")
        assert tlui.elements[0].get_data("level") == 2

        commands.execute("edit.redo")
        assert tlui.elements[0].get_data("level") == 1

    def test_group(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.group")

        commands.execute("edit.undo")
        assert len(tlui) == 2

        commands.execute("edit.redo")
        assert len(tlui) == 3

    def test_delete(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        tlui.select_element(tlui[0])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.component.delete")

        commands.execute("edit.undo")
        assert len(tlui) == 1

        commands.execute("edit.redo")
        assert len(tlui) == 0

    def test_delete_parent_and_child(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        tlui.select_element(tlui[0])
        tlui.select_element(tlui[1])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.component.delete")

        commands.execute("edit.undo")
        assert len(tlui) == 2

        commands.execute("edit.redo")
        assert len(tlui) == 0

    def test_create_unit_below(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        tlui.select_element(tlui[0])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.create_child")

        commands.execute("edit.undo")
        assert len(tlui) == 1

        commands.execute("edit.redo")
        assert len(tlui) == 2

    def test_paste(self, tlui, tluis):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=1, level=1, label="paste test"
        )
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)
        post(Post.APP_STATE_RECORD, "test state")

        tlui.select_element(tlui[0])
        commands.execute("timeline.component.copy")
        tlui.deselect_element(tlui[0])

        tlui.select_element(tlui[1])
        commands.execute("timeline.component.paste")

        assert tlui[1].get_data("label") == "paste test"

        commands.execute("edit.undo")
        assert tlui[1].get_data("label") == ""

        commands.execute("edit.redo")
        assert tlui[1].get_data("label") == "paste test"

    def test_paste_with_children(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=2, level=2)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=2)

        # Must record state explicitly, as we have not executed any command
        post(Post.APP_STATE_RECORD, "test state")

        tlui.select_element(tlui[2])
        commands.execute("timeline.component.copy")
        tlui.deselect_element(tlui[2])

        tlui.select_element(tlui[3])

        commands.execute("timeline.component.paste_complete")

        commands.execute("edit.undo")
        assert len(tlui) == 4

        commands.execute("edit.redo")
        assert len(tlui) == 6

    def test_paste_with_children_when_a_child_fails(self, tlui):
        # A paste-complete that skips a child it couldn't create has still
        # changed the timeline, so one undo must restore the state before the
        # paste and redo must bring the partial paste back.
        commands.execute("timeline.hierarchy.add", start=40, end=45, level=1)
        commands.execute(
            "timeline.hierarchy.add", start=45, end=70, level=1, label="fails"
        )
        commands.execute("timeline.hierarchy.add", start=40, end=70, level=2)
        commands.execute("timeline.hierarchy.add", start=0, end=23.4, level=2)
        root = get_hierarchy(tlui, 40, 2)
        target = get_hierarchy(tlui, 0, 2)

        tlui.select_element(tlui.get_element(root.id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        tlui.select_element(tlui.get_element(target.id))

        create_component = tlui.timeline.create_component

        def fail_labelled_child(*args, **kwargs):
            if kwargs["label"] == "fails":
                return None, "no room"
            return create_component(*args, **kwargs)

        with undoable():
            with (
                patch.object(
                    tlui.timeline, "create_component", side_effect=fail_labelled_child
                ),
                patch("tilia.errors.display") as display,
            ):
                commands.execute("timeline.component.paste_complete")

            display.assert_called_once()
            assert len(target.children) == 1

    def test_paste_complete_with_empty_clipboard_keeps_redo_history(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("edit.undo")
        post(Post.TIMELINE_ELEMENT_COPY_DONE, {"components": {}, "timeline_type": None})

        commands.execute("timeline.component.paste_complete")

        commands.execute("edit.redo")
        assert len(tlui) == 2

    @pytest.mark.parametrize(
        "refusal, reason",
        [
            pytest.param("nothing selected", None, id="nothing selected"),
            pytest.param(
                "more than one copied",
                "Cannot paste more than one Hierarchy",
                id="more than one copied",
            ),
            pytest.param(
                "different level",
                "Cannot paste complete into different level",
                id="different level",
            ),
        ],
    )
    def test_refused_paste_complete_keeps_redo_history(self, tlui, refusal, reason):
        # A paste-complete refused before it has changed anything must not be
        # recorded, or the empty undo step would discard the redo history.
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=2, level=2)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=2)
        commands.execute("edit.undo")

        tlui.select_element(tlui.get_element(get_hierarchy(tlui, 0, 1).id))
        commands.execute("timeline.component.copy")
        if refusal == "more than one copied":
            # A hierarchy timeline refuses to copy two hierarchies, but the
            # clipboard can still hold two components from another timeline.
            contents = get(Get.CLIPBOARD_CONTENTS)
            post(
                Post.TIMELINE_ELEMENT_COPY_DONE,
                {**contents, "components": contents["components"] * 2},
            )
        tlui.deselect_all_elements()
        if refusal != "nothing selected":
            tlui.select_element(tlui.get_element(get_hierarchy(tlui, 0, 2).id))

        with patch("tilia.errors.display") as display:
            commands.execute("timeline.component.paste_complete")

        if reason is None:
            display.assert_not_called()
        else:
            display.assert_called_once()
            error, message = display.call_args.args
            assert error == tilia.errors.COMPONENTS_PASTE_ERROR
            assert reason in message
        assert len(tlui) == 3

        commands.execute("edit.redo")
        assert len(tlui) == 4

    @pytest.mark.parametrize("other_level", [1, 3])
    def test_paste_complete_refused_by_one_target_changes_no_target(
        self, tlui, other_level
    ):
        # A refused paste is not recorded, so it must not have changed the
        # targets selected with the one on another level. The selection is
        # sorted by level, so a target on level 3 is pasted into last.
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=0, end=2, level=2)
        commands.execute("timeline.hierarchy.add", start=2, end=4, level=2)
        commands.execute("timeline.hierarchy.add", start=5, end=6, level=other_level)

        tlui.select_element(tlui.get_element(get_hierarchy(tlui, 0, 2).id))
        commands.execute("timeline.component.copy")
        tlui.deselect_all_elements()
        same_level = tlui.get_element(get_hierarchy(tlui, 2, 2).id)
        tlui.select_element(same_level)
        tlui.select_element(tlui.get_element(get_hierarchy(tlui, 5, other_level).id))

        with patch("tilia.errors.display") as display:
            commands.execute("timeline.component.paste_complete")

        display.assert_called_once()
        assert "different level" in display.call_args.args[1]
        assert not same_level.get_data("children")
        assert len(tlui) == 4


class TestCreateChild:
    def test_create_child(self, tlui, tluis):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

        tlui.select_element(tlui[0])

        post(Post.APP_STATE_RECORD, "test state")

        commands.execute("timeline.hierarchy.create_child")

        commands.execute("edit.undo")
        assert len(tlui) == 1

        commands.execute("edit.redo")
        assert len(tlui) == 2

    def test_at_lowest_level_user_declines_new_level(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

        tlui.select_element(tlui[0])

        settings.set("hierarchy_timeline", "prompt_create_level_below", True)
        with patch_yes_or_no_dialog(False):
            commands.execute("timeline.hierarchy.create_child")

        assert len(tlui) == 1
        assert tlui[0].get_data("level") == 1

    class TestUserAcceptsNewLevel:
        def test_single_hierarchy(self, tlui):
            commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

            tlui.select_element(tlui[0])

            settings.set("hierarchy_timeline", "prompt_create_level_below", True)
            with patch_yes_or_no_dialog(True):
                commands.execute("timeline.hierarchy.create_child")

            assert len(tlui) == 2
            assert tlui[0].get_data("level") == 1
            assert tlui[1].get_data("level") == 2

        def test_with_parent(self, tlui):
            commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
            commands.execute("timeline.hierarchy.add", start=0, end=1, level=2)

            tlui.select_element(tlui[0])

            settings.set("hierarchy_timeline", "prompt_create_level_below", True)
            with patch_yes_or_no_dialog(True):
                commands.execute("timeline.hierarchy.create_child")

            assert len(tlui) == 3
            assert tlui[0].get_data("level") == 1
            assert tlui[1].get_data("level") == 2
            assert tlui[2].get_data("level") == 3

        def test_with_siblings(self, tlui):
            commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
            commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
            commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)

            tlui.select_element(tlui[0])

            settings.set("hierarchy_timeline", "prompt_create_level_below", True)
            with patch_yes_or_no_dialog(True):
                commands.execute("timeline.hierarchy.create_child")

            assert len(tlui) == 4
            assert tlui[0].get_data("level") == 1
            assert tlui[1].get_data("level") == 2
            assert tlui[2].get_data("level") == 2
            assert tlui[3].get_data("level") == 2

        def test_prompt_create_level_below_is_false(self, tlui):
            commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)

            tlui.select_element(tlui[0])

            settings.set("hierarchy_timeline", "prompt_create_level_below", False)
            commands.execute("timeline.hierarchy.create_child")

            assert len(tlui) == 2


class TestSetHeight:
    # Through the dialog, whose minimum is the height the levels need.
    def test_set_height(self, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        with patch.object(QInputDialog, "getInt", return_value=(200, True)):
            commands.execute("timeline.set_height", hierarchy_tlui)
        assert hierarchy_tlui.get_data("height") == 200

    def test_set_height_of_empty_timeline(self, hierarchy_tlui):
        assert len(hierarchy_tlui) == 0
        with patch.object(QInputDialog, "getInt", return_value=(200, True)):
            commands.execute("timeline.set_height", hierarchy_tlui)
        assert hierarchy_tlui.get_data("height") == 200


class TestClear:
    def test_initial_hierarchy_doesnt_trigger_confirmation(self, tlui, tilia_state):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=tilia_state.duration, level=1
        )

        commands.execute("timeline.clear", tlui)

        assert tlui.is_empty

    def test_initial_hierarchy_with_edited_label_triggers_confirmation(
        self, tlui, tilia_state
    ):
        commands.execute(
            "timeline.hierarchy.add",
            start=0,
            end=tilia_state.duration,
            level=1,
            label="I WAS EDITED",
        )

        with patch_yes_or_no_dialog(False):
            commands.execute("timeline.clear", tlui)

        # we must test explictly for len, to ensure the component was not deleted
        assert len(tlui) == 1

    def test_not_empty(self, tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)

        with patch_yes_or_no_dialog(True):
            commands.execute("timeline.clear", tlui)

        assert tlui.is_empty


class TestExportAudio:
    @staticmethod
    def load_media(path: Path):
        # The (empty) hierarchy timeline exists before the media, so loading
        # the shorter media asks to scale the timelines (no), then to confirm
        # cropping them (yes).
        with patch_yes_or_no_dialog([False, True]):
            load_local_media(path.resolve())

    @pytest.fixture
    def audio(self, resources):
        self.load_media(resources / "example.wav")

    @staticmethod
    def export_selected(tlui, success: bool, path: Path):
        with patch_file_dialog(success, [str(path)]) as exec_mock:
            commands.execute("timeline.hierarchy.export_audio")
        return exec_mock.call_count

    @staticmethod
    def expected_name(element: HierarchyUI) -> str:
        return f"{get(Get.MEDIA_TITLE)}_{element.full_name}"

    @staticmethod
    def assert_duration(path: Path, duration: float):
        assert soundfile.info(path).duration == pytest.approx(duration, abs=0.01)

    def test_single_unit_asks_for_file(self, tlui, audio, tmp_path):
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1)
        tlui.select_element(tlui[0])

        dialog_count = self.export_selected(tlui, True, tmp_path / "out.wav")

        assert dialog_count == 1
        assert [p.name for p in tmp_path.iterdir()] == ["out.wav"]
        self.assert_duration(tmp_path / "out.wav", 2)

    def test_several_units_ask_for_folder_once(self, tlui, audio, tmp_path):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1, label="A")
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1, label="B")
        commands.execute("timeline.hierarchy.add", start=3, end=6, level=1, label="C")
        for element in tlui:
            tlui.select_element(element)

        names = [self.expected_name(element) + ".wav" for element in tlui]

        dialog_count = self.export_selected(tlui, True, tmp_path)

        assert dialog_count == 1
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(names)
        for name, duration in zip(names, [1, 2, 3], strict=True):
            self.assert_duration(tmp_path / name, duration)

    def test_units_with_same_name_get_numbered(self, tlui, audio, tmp_path):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1)
        commands.execute("timeline.hierarchy.add", start=3, end=6, level=1)
        for element in tlui:
            tlui.select_element(element)

        name = self.expected_name(tlui[0])

        self.export_selected(tlui, True, tmp_path)

        self.assert_duration(tmp_path / f"{name}.wav", 1)
        self.assert_duration(tmp_path / f"{name} (2).wav", 2)
        self.assert_duration(tmp_path / f"{name} (3).wav", 3)

    def test_existing_file_in_folder_is_not_overwritten(self, tlui, audio, tmp_path):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1, label="A")
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1, label="B")
        for element in tlui:
            tlui.select_element(element)
        existing = tmp_path / f"{self.expected_name(tlui[0])}.wav"
        existing.write_bytes(b"keep me")

        self.export_selected(tlui, True, tmp_path)

        assert existing.read_bytes() == b"keep me"
        self.assert_duration(tmp_path / f"{existing.stem} (2).wav", 1)

    def test_unsafe_characters_in_name_are_replaced(self, tlui, audio, tmp_path):
        commands.execute(
            "timeline.hierarchy.add", start=0, end=1, level=1, label="A/B: C?"
        )
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1, label="D")
        for element in tlui:
            tlui.select_element(element)

        name = self.expected_name(tlui[0]).replace("/", "_").replace(":", "_")
        name = name.replace("?", "_")

        self.export_selected(tlui, True, tmp_path)

        self.assert_duration(tmp_path / f"{name}.wav", 1)

    def test_cancelling_folder_dialog_exports_nothing(self, tlui, audio, tmp_path):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1)
        for element in tlui:
            tlui.select_element(element)

        dialog_count = self.export_selected(tlui, False, tmp_path)

        assert dialog_count == 1
        assert list(tmp_path.iterdir()) == []

    def test_overlong_names_are_cut_to_fit(self, tlui, audio, tmp_path):
        # Two labels that differ only past the cut end up with the same name.
        long_label = "x" * 300
        commands.execute(
            "timeline.hierarchy.add", start=0, end=1, level=1, label=long_label + "a"
        )
        commands.execute(
            "timeline.hierarchy.add", start=1, end=3, level=1, label=long_label + "b"
        )
        for element in tlui:
            tlui.select_element(element)

        dialog_count = self.export_selected(tlui, True, tmp_path)

        assert dialog_count == 1
        paths = sorted(tmp_path.iterdir(), key=lambda p: len(p.name))
        assert len(paths) == 2
        assert all(len(p.name.encode("utf-8")) <= MAX_FILENAME_BYTES for p in paths)
        assert paths[1].name == paths[0].stem + " (2).wav"
        self.assert_duration(paths[0], 1)
        self.assert_duration(paths[1], 2)

    def test_failed_unit_does_not_stop_the_others(
        self, tlui, audio, tilia_errors, tmp_path
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1, label="A")
        commands.execute("timeline.hierarchy.add", start=1, end=3, level=1, label="B")
        commands.execute("timeline.hierarchy.add", start=3, end=6, level=1, label="C")
        for element in tlui:
            tlui.select_element(element)
        names = [self.expected_name(element) for element in tlui]
        export_audio = exporter.export_audio

        def fail_on_b(**kwargs):
            if kwargs["destination_path"].stem == names[1]:
                raise OSError("disk full")
            export_audio(**kwargs)

        with patch.object(exporter, "export_audio", side_effect=fail_on_b):
            self.export_selected(tlui, True, tmp_path)

        self.assert_duration(tmp_path / f"{names[0]}.wav", 1)
        self.assert_duration(tmp_path / f"{names[2]}.wav", 3)
        assert not (tmp_path / f"{names[1]}.wav").exists()
        assert len(tilia_errors.errors) == 1
        tilia_errors.assert_in_error_message(tlui[1].full_name)
        tilia_errors.assert_in_error_message("disk full")
        assert tlui[0].full_name not in tilia_errors.errors[0]["message"]

    def test_non_audio_media_shows_error_once(
        self, tlui, resources, tilia_errors, tmp_path
    ):
        self.load_media(resources / EXAMPLE_VIDEO_FILENAME)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)
        for element in tlui:
            tlui.select_element(element)

        dialog_count = self.export_selected(tlui, True, tmp_path)

        assert dialog_count == 0
        assert len(tilia_errors.errors) == 1
        tilia_errors.assert_in_error_message("audio")
        assert list(tmp_path.iterdir()) == []

    def test_no_media_shows_error_once_without_dialog(
        self, tlui, tilia_errors, tmp_path
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)
        for element in tlui:
            tlui.select_element(element)

        dialog_count = self.export_selected(tlui, True, tmp_path)

        assert dialog_count == 0
        assert len(tilia_errors.errors) == 1
        tilia_errors.assert_in_error_message("No audio file is loaded")
        assert list(tmp_path.iterdir()) == []

    def test_unreadable_source_shows_error_once_without_dialog(
        self, tlui, resources, tilia_errors, tmp_path
    ):
        source = tmp_path / "source" / "example.wav"
        source.parent.mkdir()
        source.write_bytes((resources / "example.wav").read_bytes())
        self.load_media(source)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        commands.execute("timeline.hierarchy.add", start=1, end=2, level=1)
        commands.execute("timeline.hierarchy.add", start=2, end=3, level=1)
        for element in tlui:
            tlui.select_element(element)
        source.write_bytes(b"not audio")
        export_folder = tmp_path / "export"
        export_folder.mkdir()

        dialog_count = self.export_selected(tlui, True, export_folder)

        assert dialog_count == 0
        assert len(tilia_errors.errors) == 1
        tilia_errors.assert_in_error_message("Could not read")
        assert list(export_folder.iterdir()) == []


def add_two_levels(duration: float) -> None:
    """Two units on level 1, two on level 2, and one on level 3 above them."""
    half = duration / 2
    for level in (1, 2):
        commands.execute("timeline.hierarchy.add", start=0, end=half, level=level)
        commands.execute(
            "timeline.hierarchy.add", start=half, end=duration, level=level
        )
    commands.execute("timeline.hierarchy.add", start=0, end=duration, level=3)


class TestSelectionBox:
    def test_jitter_after_ctrl_click_keeps_unit_deselected(self, tlui, tilia_state):
        add_two_levels(tilia_state.duration)
        unit = tlui.get_element(get_hierarchy(tlui, tilia_state.duration / 2, 1).id)
        click_hierarchy_ui(unit)
        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)
        click_hierarchy_ui(unit, modifier="ctrl")
        assert not tlui.selected_elements

        x, y = get_hierarchy_item_center(unit)
        drag_mouse_in_timeline_view(x + 1, y)

        assert not tlui.selected_elements

    @pytest.mark.parametrize("handle", ["start_handle", "end_handle"])
    def test_dragging_child_handle_selects_nothing(self, tlui, tilia_state, handle):
        add_two_levels(tilia_state.duration)
        child = tlui.get_element(get_hierarchy(tlui, 0, 2).id)
        handle_item = getattr(child, handle)
        click_hierarchy_ui(child, handle_item)
        _, y = get_hierarchy_item_center(child, handle_item)

        # Down and across, over the level 1 units below.
        target_x = time_x_converter.get_x_by_time(tilia_state.duration * 0.4)
        drag_mouse_in_timeline_view(target_x, y + 20)

        assert not tlui.selected_elements
