import functools
from unittest.mock import patch

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from tests.constants import EXAMPLE_MEDIA_DURATION, EXAMPLE_MEDIA_PATH
from tests.mock import Serve, patch_yes_or_no_dialog
from tests.ui.timelines.interact import (
    click_timeline_ui,
    click_timeline_ui_view,
    drag_mouse_in_timeline_view,
    press_key,
)
from tests.utils import save_and_reopen, save_tilia_to_tmp_path, undoable
from tilia.file.common import are_tilia_data_equal
from tilia.media.player.base import MediaTimeChangeReason
from tilia.requests import Get, Post, get, post
from tilia.settings import settings
from tilia.timelines.hierarchy.timeline import HierarchyTimeline
from tilia.timelines.marker.timeline import MarkerTimeline
from tilia.timelines.slider.timeline import SliderTimeline
from tilia.ui import commands
from tilia.ui.coords import time_x_converter
from tilia.ui.dialogs.add_timeline_without_media import AddTimelineWithoutMedia
from tilia.ui.enums import ScrollType
from tilia.ui.timelines.collection.collection import TimelineSelector
from tilia.ui.timelines.constants import (
    MAX_PLAYBACK_WIDTH,
    PLAYBACK_AREA_WIDTH,
    ZOOM_MULTIPLIER,
)
from tilia.ui.timelines.marker import MarkerTimelineUI

ADD_TIMELINE_ACTIONS = [
    "timelines.add.hierarchy",
    "timelines.add.beat",
    "timelines.add.harmony",
    "timelines.add.marker",
    "timelines.add.audiowave",
]


class TestTimelineUICreation:
    @pytest.mark.parametrize("command", ADD_TIMELINE_ACTIONS)
    def test_create(self, command, tluis):
        with (
            Serve(Get.FROM_USER_BEAT_PATTERN, (True, [1])),
            Serve(Get.FROM_USER_STRING, (True, "")),
        ):
            commands.execute(command)
        assert len(tluis) == 1

    def test_beat_creation_uses_pattern_from_user_prompt(self, tluis):
        # Regression: the kind-refactor passed the backend Timeline class to
        # on_timeline_add, so `hasattr(ui_cls, "get_additional_args_for_creation")`
        # was being checked on the backend class instead of the UI class and
        # silently returned False, leaving the beat pattern at its default.
        # Make sure the prompted value actually reaches the timeline.
        prompted_pattern = [3, 2]
        with (
            Serve(Get.FROM_USER_BEAT_PATTERN, (True, prompted_pattern)),
            Serve(Get.FROM_USER_STRING, (True, "")),
        ):
            commands.execute("timelines.add.beat")
        assert tluis[0].timeline.beat_pattern == prompted_pattern

    def test_create_multiple(self, tilia_state, tluis):
        create_actions = [
            "timelines.add.harmony",
            "timelines.add.marker",
            "timelines.add.beat",
            "timelines.add.hierarchy",
            "timelines.add.audiowave",
        ]
        with (
            Serve(Get.FROM_USER_BEAT_PATTERN, (True, [1])),
            Serve(Get.FROM_USER_STRING, (True, "")),
        ):
            for command in create_actions:
                commands.execute(command)
        assert len(tluis) == len(create_actions)

    def test_with_no_media_loaded_set_media_duration(self, tluis, tilia_state):
        tilia_state.duration = 0
        with Serve(
            Get.FROM_USER_ADD_TIMELINE_WITHOUT_MEDIA,
            (True, AddTimelineWithoutMedia.Result.SET_DURATION),
        ):
            with Serve(Get.FROM_USER_FLOAT, (True, 10)):
                commands.execute("timelines.add.marker", name="")
        assert tilia_state.duration == 10
        assert len(tluis) == 1

    def test_with_no_media_loaded_load_media(self, tluis, tilia_state, resources):
        tilia_state.duration = 0
        with Serve(
            Get.FROM_USER_ADD_TIMELINE_WITHOUT_MEDIA,
            (True, AddTimelineWithoutMedia.Result.LOAD_MEDIA),
        ):
            with Serve(Get.FROM_USER_MEDIA_PATH, (True, EXAMPLE_MEDIA_PATH)):
                commands.execute("timelines.add.marker", name="")
        assert tilia_state.duration == EXAMPLE_MEDIA_DURATION
        assert len(tluis) == 1

    def test_with_no_media_loaded_cancel_set_media_duration(self, tluis, tilia_state):
        tilia_state.duration = 0
        with Serve(
            Get.FROM_USER_ADD_TIMELINE_WITHOUT_MEDIA,
            (True, AddTimelineWithoutMedia.Result.SET_DURATION),
        ):
            with Serve(Get.FROM_USER_FLOAT, (False, 10)):
                commands.execute("timelines.add.marker")
        assert tilia_state.duration == 0
        assert len(tluis) == 0

    def test_with_no_media_loaded_cancelload_media(self, tluis, tilia_state, resources):
        tilia_state.duration = 0
        with Serve(
            Get.FROM_USER_ADD_TIMELINE_WITHOUT_MEDIA,
            (True, AddTimelineWithoutMedia.Result.LOAD_MEDIA),
        ):
            with Serve(Get.FROM_USER_MEDIA_PATH, (False, EXAMPLE_MEDIA_PATH)):
                commands.execute("timelines.add.marker")
        assert tilia_state.duration == 0
        assert len(tluis) == 0

    @pytest.mark.parametrize("command", ADD_TIMELINE_ACTIONS)
    def test_user_cancels_creation(self, command, tilia_state, tluis):
        with Serve(Get.FROM_USER_STRING, (False, "")):
            commands.execute(command)
        assert tluis.is_empty

    def test_delete(self, tls, tluis):
        commands.execute("timelines.add.marker", name="")

        tls.delete_timeline(tls[0])  # this should be a command
        assert tls.is_empty

    def test_delete_deletes_its_view(self, tls, tluis):
        commands.execute("timelines.add.marker", name="")
        timeline_ui = tluis.get_timeline_ui(tls[0].id)
        view = timeline_ui.view

        with patch_yes_or_no_dialog(True):
            commands.execute("timeline.delete", timeline_ui)
        # The view is only scheduled for deletion; an event loop would delete
        # it right away, so do that here. Left to the garbage collector, it
        # was freed with its scene at any later time, which corrupted the heap.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        assert not shiboken6.isValid(view)

    def test_delete_first_timeline_undo_redo(self, tls, tluis):
        commands.execute("timelines.add.marker", name="a")
        commands.execute("timelines.add.marker", name="b")

        with undoable():
            commands.execute("timeline.delete", tluis[0], confirm=False)

    def test_delete_middle_timeline_undo_redo(self, tls, tluis):
        for name in ("a", "b", "c", "d"):
            commands.execute("timelines.add.marker", name=name)
        b = tls.get_timeline_by_attr("name", "b")

        with undoable():
            commands.execute(
                "timeline.delete", tluis.get_timeline_ui(b.id), confirm=False
            )

        ordinals = [(tl.get_data("name"), tl.get_data("ordinal")) for tl in sorted(tls)]
        assert ordinals == [("a", 1), ("c", 2), ("d", 3)]

    def test_update_select_order(self, tls, tluis):
        tl1 = tls.create_timeline(HierarchyTimeline, name="test1")

        tl2 = tls.create_timeline(HierarchyTimeline, name="test2")

        tlui1 = tluis.get_timeline_ui(tl1.id)
        tlui2 = tluis.get_timeline_ui(tl2.id)

        assert tluis._select_order[0] == tlui2

        click_timeline_ui(tlui1, 0)

        assert tluis._select_order[0] == tlui1

        click_timeline_ui(tlui2, 0)

        assert tluis._select_order[0] == tlui2


class TestServe:
    def test_serve_timeline_elements_selected_empty_case(self, tluis):
        assert not get(Get.TIMELINE_ELEMENTS_SELECTED)

    def test_serve_timeline_elements_selected_case_false(self, tls, tluis):
        tls.create_timeline(HierarchyTimeline)

        assert not get(Get.TIMELINE_ELEMENTS_SELECTED)

    def test_serve_timeline_elements_selected_case_true(self, tls, tluis):
        tls.create_timeline(HierarchyTimeline)
        tluis[0].select_all_elements()

        assert get(Get.TIMELINE_ELEMENTS_SELECTED)

    def test_serve_timeline_elements_selected_case_false_multiple_timelines(
        self, tls, tluis
    ):
        tls.create_timeline(HierarchyTimeline)
        tls.create_timeline(HierarchyTimeline)
        tls.create_timeline(HierarchyTimeline)

        assert not get(Get.TIMELINE_ELEMENTS_SELECTED)

    def test_serve_timeline_elements_selected_case_true_multiple_tls(self, tls, tluis):
        tls.create_timeline(HierarchyTimeline)
        tls.create_timeline(HierarchyTimeline)
        tls.create_timeline(HierarchyTimeline)
        tluis[2].select_all_elements()

        assert get(Get.TIMELINE_ELEMENTS_SELECTED)


class TestAutoScroll:
    @staticmethod
    def _set_auto_scroll(type: ScrollType):
        settings.set("general", "auto-scroll", type)
        post(Post.SETTINGS_UPDATED, ["general"])

    def test_continuous_is_triggered_when_playing(self, tluis):
        self._set_auto_scroll(ScrollType.CONTINUOUS)
        with patch.object(tluis, "center_on_time") as center_on_time_mock:
            post(Post.PLAYER_CURRENT_TIME_CHANGED, 50, MediaTimeChangeReason.PLAYBACK)
        center_on_time_mock.assert_called()

    @pytest.mark.parametrize("scroll_type", [ScrollType.CONTINUOUS, ScrollType.BY_PAGE])
    def test_is_not_triggered_when_seeking(self, scroll_type, tluis):
        self._set_auto_scroll(scroll_type)
        with patch.object(tluis, "center_on_time") as center_on_time_mock:
            commands.execute("media.seek", 50)
        center_on_time_mock.assert_not_called()

    @pytest.mark.parametrize("scroll_type", [ScrollType.CONTINUOUS, ScrollType.BY_PAGE])
    def test_is_not_triggered_when_scrollbar_is_pressed(self, scroll_type, tluis):
        self._set_auto_scroll(ScrollType.CONTINUOUS)
        with (
            patch.object(tluis.view, "is_hscrollbar_pressed", return_value=True),
            patch.object(tluis, "center_on_time") as center_on_time_mock,
        ):
            post(Post.PLAYER_CURRENT_TIME_CHANGED, 50, MediaTimeChangeReason.PLAYBACK)
        center_on_time_mock.assert_not_called()

    @pytest.mark.parametrize("scroll_type", [ScrollType.CONTINUOUS, ScrollType.BY_PAGE])
    def test_is_not_triggered_when_scroll_type_is_off(self, scroll_type, tluis):
        self._set_auto_scroll(ScrollType.OFF)
        with patch.object(tluis, "center_on_time") as center_on_time_mock:
            post(Post.PLAYER_CURRENT_TIME_CHANGED, 50, MediaTimeChangeReason.PLAYBACK)
        center_on_time_mock.assert_not_called()

    @pytest.mark.parametrize("scroll_type", [ScrollType.CONTINUOUS, ScrollType.BY_PAGE])
    def test_is_not_triggered_when_dragging(self, scroll_type, tluis):
        self._set_auto_scroll(ScrollType.CONTINUOUS)
        post(Post.SLIDER_DRAG_START)
        with patch.object(tluis, "center_on_time") as center_on_time_mock:
            post(Post.PLAYER_CURRENT_TIME_CHANGED, 50, MediaTimeChangeReason.PLAYBACK)
        post(Post.SLIDER_DRAG_END)
        center_on_time_mock.assert_not_called()

    def test_by_page_is_triggered(self, tluis):
        self._set_auto_scroll(ScrollType.BY_PAGE)
        viewport = tluis.view.current_viewport_x
        time_outside = time_x_converter.get_time_by_x(viewport[1] + 100)
        with (
            patch.object(tluis, "center_on_time") as center_on_time_mock,
            patch.object(tluis.view, "move_to_x") as move_to_x_mock,
        ):
            post(
                Post.PLAYER_CURRENT_TIME_CHANGED,
                time_outside,
                MediaTimeChangeReason.PLAYBACK,
            )
        move_to_x_mock.assert_called()
        center_on_time_mock.assert_not_called()

    def test_by_page_is_not_triggered_when_not_over_threshold(self, tluis):
        self._set_auto_scroll(ScrollType.BY_PAGE)
        viewport = tluis.view.current_viewport_x
        x_center = (viewport[0] + viewport[1]) / 2
        time_inside = time_x_converter.get_time_by_x(x_center)
        with patch.object(tluis.view, "move_to_x") as move_to_x_mock:
            post(
                Post.PLAYER_CURRENT_TIME_CHANGED,
                time_inside,
                MediaTimeChangeReason.PLAYBACK,
            )
        move_to_x_mock.assert_not_called()


def test_set_timeline_height_updates_playback_line_height(tls, tluis):
    tls.create_timeline(MarkerTimeline)
    tls.set_timeline_data(tls[0].id, "height", 100)
    assert tluis[0].scene.playback_line.line().dy() == 100


def test_zooming_updates_playback_line_position(tls, tluis):
    tls.create_timeline(MarkerTimeline)
    commands.execute("media.seek", 50)
    commands.execute("view.zoom.in")
    assert tluis[0].scene.playback_line.line().x1() == pytest.approx(
        time_x_converter.get_x_by_time(50)
    )


class TestSeek:
    def test_playback_line_follows_slider_drag_if_media_is_not_playing(
        self, marker_tlui, slider_tlui
    ):
        y = slider_tlui.trough.pos().y()
        click_timeline_ui(slider_tlui, 0, y=y)
        target_x = time_x_converter.get_x_by_time(50)
        drag_mouse_in_timeline_view(target_x, y)
        assert marker_tlui.playback_line.line().x1() == pytest.approx(target_x)

    def test_playback_line_follows_slider_drag_if_media_is_playing(
        self, marker_tlui, slider_tlui, tilia_state
    ):
        y = slider_tlui.trough.pos().y()
        click_timeline_ui(slider_tlui, 0, y=y)
        target_x = time_x_converter.get_x_by_time(60)
        drag_mouse_in_timeline_view(target_x, y)
        assert marker_tlui.playback_line.line().x1() == target_x

    def test_slider_drag_release_seeks_media(
        self, marker_tlui, slider_tlui, tilia_state
    ):
        # Regression: dragging the trough used to post Post.PLAYER_SEEK on
        # release, which had no listeners, so the media position never
        # actually moved (only the visual playback lines did, via
        # SLIDER_DRAG). The fix routes the release through `media.seek`.
        y = slider_tlui.trough.pos().y()
        click_timeline_ui(slider_tlui, 0, y=y)
        target_x = time_x_converter.get_x_by_time(60)
        drag_mouse_in_timeline_view(target_x, y)
        assert tilia_state.current_time == pytest.approx(60)

    def test_slider_click_seeks_media(self, marker_tlui, slider_tlui, tilia_state):
        # Companion to the drag-release regression: the click path used
        # `commands.execute("media.seek", ...)` already and was never
        # broken — pin it so a future refactor can't break both at once.
        # Click the line itself (centre y of the view), not the trough's y.
        line_y = slider_tlui.view.height() / 2
        target_x = time_x_converter.get_x_by_time(40)
        click_timeline_ui(slider_tlui, 40, y=line_y)
        assert tilia_state.current_time == pytest.approx(40)
        assert marker_tlui.playback_line.line().x1() == pytest.approx(target_x)

    @pytest.mark.parametrize(
        "tlui,request_to_serve, add_request",
        [
            ("marker", None, "timeline.marker.add"),
            (
                "harmony",
                (
                    Get.FROM_USER_MODE_PARAMS,
                    (True, {"step": 0, "accidental": 0, "type": "major"}),
                ),
                "timeline.harmony.add_mode",
            ),
            (
                "harmony",
                (
                    Get.FROM_USER_HARMONY_PARAMS,
                    (True, {"step": 0, "accidental": 0, "quality": "major"}),
                ),
                "timeline.harmony.add_harmony",
            ),
            ("beat", None, "timeline.beat.add"),
        ],
        indirect=["tlui"],
    )
    def test_add_component_while_media_is_playing_and_slider_is_being_dragged(
        self,
        tlui,
        request_to_serve,
        add_request,
        slider_tlui,
        tilia_state,
    ):
        y = slider_tlui.trough.pos().y()
        click_timeline_ui(slider_tlui, 0, y=y)
        drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(50), y)
        if request_to_serve:
            with Serve(*request_to_serve):
                commands.execute(add_request)
        else:
            commands.execute(add_request)
        assert tlui[0].get_data("time") == pytest.approx(50)

    def test_split_via_shortcut_while_dragging_slider_splits_at_drag_time(
        self, hierarchy_tlui, slider_tlui, tilia_state, tluis
    ):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=0, end=100, level=1)

        y = slider_tlui.trough.pos().y()
        click_timeline_ui(slider_tlui, 0, y=y)
        target_x = time_x_converter.get_x_by_time(30)
        drag_mouse_in_timeline_view(target_x, y, release=False)

        press_key("s")

        assert len(hierarchy_tlui) == 2
        ordered = sorted(hierarchy_tlui, key=lambda h: h.get_data("start"))
        assert ordered[0].get_data("end") == pytest.approx(30)
        assert ordered[1].get_data("start") == pytest.approx(30)

        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)
        # Splitting posts Post.LOOP_IGNORE_COMPONENT unconditionally (see
        # HierarchyTimeline.component_manager.split), which adds the
        # replaced unit's id to TimelineUIs.loop_delete_ignore. That set is
        # only ever pruned from inside on_hierarchy_merge_split, and only
        # when a loop is active at split time -- so a split with no loop
        # active (as here) leaves a stale id in a set that lives on the
        # module-scoped TimelineUIs instance (tests/conftest.py's `qtui`
        # fixture) for the rest of this test module. Because per-test
        # id generators restart from the same values (App.on_clear via the
        # `tilia_state` fixture), a later test's loop bookkeeping can find
        # that id already present and misbehave. Clear it explicitly so
        # this test doesn't leak state into whatever runs after it in the
        # same module.
        tluis.loop_delete_ignore.clear()


class TestLoop:
    def test_loop_with_none_selected(self, tilia_state):
        tilia_state.duration = 100
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (0, 100)

    @pytest.fixture(autouse=True)
    def _tlui(self, hierarchy_tlui):
        self.tlui = hierarchy_tlui

    def test_loop_with_hierarchy(self, tilia_state):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

    def test_loop_hierarchy_move_start_end(self):
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        hrc = self.tlui.timeline[0]
        hui = self.tlui[0]
        self.tlui.select_element(hui)
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

        hrc.start = 0
        assert hrc.start == 0
        post(
            Post.TIMELINE_COMPONENT_SET_DATA_DONE,
            hui.timeline_ui.id,
            hui.id,
            "start",
            0,
        )
        assert get(Get.LOOP_TIME) == (0, 50)

    def test_loop_hierarchy_delete_all_cancels(self):
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        hui = self.tlui[0]
        self.tlui.select_element(hui)
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

        commands.execute("timeline.component.delete")
        assert get(Get.LOOP_TIME) == (0, 0)

    def test_loop_hierarchy_neighbouring_passes(self):
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        commands.execute("timeline.hierarchy.add", start=20, end=30, level=1)
        self.tlui.select_element(self.tlui[0])
        self.tlui.select_element(self.tlui[1])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 30)

    def test_loop_hierarchy_disjunct_fails(self):
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        commands.execute("timeline.hierarchy.add", start=25, end=30, level=1)
        self.tlui.select_element(self.tlui[0])
        self.tlui.select_element(self.tlui[1])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (0, 0)

    def test_loop_hierarchy_delete_end_continues(self):
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        commands.execute("timeline.hierarchy.add", start=50, end=100, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 100)

        self.tlui.deselect_all_elements()
        self.tlui.select_element(self.tlui[0])
        commands.execute("timeline.component.delete")
        assert get(Get.LOOP_TIME) == (50, 100)

    def test_loop_hierarchy_delete_middle_cancels(self):
        commands.execute("timeline.hierarchy.add", start=0, end=10, level=1)
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        commands.execute("timeline.hierarchy.add", start=50, end=100, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (0, 100)

        self.tlui.deselect_all_elements()
        self.tlui.select_element(self.tlui[1])
        commands.execute("timeline.component.delete")
        assert get(Get.LOOP_TIME) == (0, 0)

    def test_loop_hierarchy_merge_split(self):
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 20)

        with Serve(Get.MEDIA_CURRENT_TIME, 15):
            commands.execute("timeline.hierarchy.split")
        assert get(Get.LOOP_TIME) == (10, 20)

        self.tlui.deselect_all_elements()
        self.tlui.select_all_elements()
        commands.execute("timeline.hierarchy.merge")
        assert get(Get.LOOP_TIME) == (10, 20)

    def test_loop_undo_manager_cancels(self):
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 20)

        commands.execute("edit.undo")
        assert get(Get.LOOP_TIME) == (0, 0)

    def test_player_cancel_loop_clears_full_state(self, tluis, tilia_state):
        # Regression test for #438: PLAYER_CANCEL_LOOP (posted by
        # app.load_media after a successful media swap, among other
        # paths) used to leave loop_elements populated and the player
        # still in is_looping=True, so playback would keep seeking
        # back over the new media.
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 20)
        assert tluis.loop_elements
        assert tilia_state.player.is_looping

        post(Post.PLAYER_CANCEL_LOOP)

        assert get(Get.LOOP_TIME) == (0, 0)
        assert not tluis.loop_elements
        assert not tilia_state.player.is_looping

    def test_group_keeps_loop(self):
        # Grouping a looped hierarchy must not affect the loop.
        # HierarchyTimeline.group (tilia/timelines/hierarchy/timeline.py)
        # only creates a new, higher-level wrapping component -- it never
        # deletes/recreates the grouped units, so the looped element (and
        # therefore the loop) is untouched.
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 20)

        commands.execute("timeline.hierarchy.group")
        assert get(Get.LOOP_TIME) == (10, 20)

    def test_loading_new_media_cancels_loop(self, tilia_state, tluis, resources):
        # Loading new media while a loop is active must cancel the loop.
        post(Post.APP_MEDIA_LOAD, EXAMPLE_MEDIA_PATH, scale_timelines="yes")
        commands.execute("timeline.hierarchy.add", start=1, end=5, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (1, 5)

        post(
            Post.APP_MEDIA_LOAD,
            str((resources / "example.wav").resolve()),
            scale_timelines="yes",
        )

        assert get(Get.LOOP_TIME) == (0, 0)
        assert not tluis.loop_elements
        assert not tilia_state.player.is_looping

    def test_loop_new_hierarchy_after_media_load_cancelled_loop(
        self, tilia_state, tluis, resources
    ):
        # Once a loop has been cancelled by loading new media, selecting a
        # (new) hierarchy and looping again must loop that hierarchy.
        post(Post.APP_MEDIA_LOAD, EXAMPLE_MEDIA_PATH, scale_timelines="yes")
        commands.execute("timeline.hierarchy.add", start=1, end=5, level=1)
        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (1, 5)

        post(
            Post.APP_MEDIA_LOAD,
            str((resources / "example.wav").resolve()),
            scale_timelines="yes",
        )

        commands.execute("timeline.hierarchy.add", start=6, end=8, level=1)
        self.tlui.deselect_all_elements()
        self.tlui.select_element(self.tlui[1])
        post(Post.PLAYER_TOGGLE_LOOP, True)

        assert get(Get.LOOP_TIME) == (6, 8)

    def test_loop_redo_of_invalidating_change_cancels(self):
        # Sibling of test_loop_undo_manager_cancels above -- redoing a
        # change that invalidates the active loop must
        # cancel it too, just like undoing one does. Delete the looped
        # hierarchy, undo the delete (bringing it back), re-loop over it,
        # then redo the delete so the hierarchy vanishes again.
        commands.execute("timeline.hierarchy.add", start=10, end=20, level=1)
        self.tlui.select_all_elements()
        commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        self.tlui.select_all_elements()
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 20)

        commands.execute("edit.redo")
        assert get(Get.LOOP_TIME) == (0, 0)

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "SliderTimelineUI.set_width (tilia/ui/timelines/slider/"
            "timeline.py:124-127) overrides TimelineUI.set_width without"
            " repositioning scene.loop_box the way the base implementation"
            " (tilia/ui/timelines/base/timeline.py:248-252) does, so only the"
            " slider timeline's loop shading is left behind on zoom."
        ),
    )
    def test_zoom_updates_slider_loop_shading(self, tilia_state, slider_tlui):
        # Manual QA found that zooming with the mouse wheel (Ctrl+wheel
        # goes through the same commands.execute("view.zoom.in"/"out") as the
        # toolbar -- see TimelineUIsView.wheelEvent) while a loop is active
        # does not move the slider timeline's loop-shading box.
        # TimelineUI.set_width (ui/timelines/base/timeline.py) repositions
        # scene.loop_box after a width change, but SliderTimelineUI.set_width
        # (ui/timelines/slider/timeline.py) overrides set_width without doing
        # the same, so only the slider timeline's loop shading is left behind
        # at its pre-zoom position.
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

        commands.execute("view.zoom.in")

        loop_box_rect = slider_tlui.scene.loop_box.rect()
        assert loop_box_rect.left() == pytest.approx(time_x_converter.get_x_by_time(10))
        assert loop_box_rect.right() == pytest.approx(
            time_x_converter.get_x_by_time(50)
        )

    def test_add_pre_start_while_looped_extends_loop_region(self, tilia_state):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

        commands.execute("timeline.hierarchy.add_pre_start", length=5)

        assert get(Get.LOOP_TIME) == (5, 50)

    def test_add_post_end_while_looped_extends_loop_region(self, tilia_state):
        tilia_state.duration = 100
        commands.execute("timeline.hierarchy.add", start=10, end=50, level=1)
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 50)

        commands.execute("timeline.hierarchy.add_post_end", length=20)

        assert get(Get.LOOP_TIME) == (10, 70)

    def test_loop_hierarchy_with_pre_start_includes_it(self, tilia_state):
        tilia_state.duration = 100
        commands.execute(
            "timeline.hierarchy.add", start=10, end=50, level=1, pre_start=5
        )
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (5, 50)

    def test_loop_hierarchy_with_post_end_includes_it(self, tilia_state):
        tilia_state.duration = 100
        commands.execute(
            "timeline.hierarchy.add", start=10, end=50, level=1, post_end=70
        )
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (10, 70)

    def test_loop_hierarchy_with_pre_start_and_post_end_includes_both(
        self, tilia_state
    ):
        tilia_state.duration = 100
        commands.execute(
            "timeline.hierarchy.add",
            start=10,
            end=50,
            level=1,
            pre_start=5,
            post_end=70,
        )
        self.tlui.select_element(self.tlui[0])
        post(Post.PLAYER_TOGGLE_LOOP, True)
        assert get(Get.LOOP_TIME) == (5, 70)


class TestClearAllTimelines:
    def test_none(self, tilia, tluis):
        commands.execute("timelines.clear_all")
        assert tluis.is_empty

    def test_non_clearable_timeline(self, tilia, tls, tluis):
        tls.create_timeline(SliderTimeline)
        commands.execute("timelines.clear_all")

    def test_timelines_are_empty(self, tilia, tls, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timelines.add.harmony", name="")
        commands.execute("timelines.clear_all")

    def test_not_clearable_and_empty_timeline(self, tilia, tls, tluis):
        tls.create_timeline(SliderTimeline)
        commands.execute("timelines.add.marker", name="")
        commands.execute("timelines.clear_all")

    def test_user_cancels(self, tilia, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timeline.marker.add")
        assert not tluis[0].is_empty
        with patch_yes_or_no_dialog(False):
            commands.execute("timelines.clear_all")

        assert not tluis[0].is_empty

    def test_one(self, tilia, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timeline.marker.add")
        assert not tluis[0].is_empty
        with patch_yes_or_no_dialog(True):
            commands.execute("timelines.clear_all")

        assert tluis[0].is_empty

    def test_multiple(self, tilia, tluis):
        commands.execute("timelines.add.marker", name="")
        commands.execute("timeline.marker.add")

        commands.execute("timelines.add.marker", name="")
        commands.execute("timeline.marker.add")

        with patch_yes_or_no_dialog(True):
            commands.execute("timelines.clear_all")

        assert all(tl.is_empty for tl in tluis[0])


class TestSelectionBoxes:
    @staticmethod
    def _start_selection_box(marker_tlui):
        click_timeline_ui(marker_tlui, 50)
        drag_mouse_in_timeline_view(
            time_x_converter.get_x_by_time(60),
            marker_tlui.get_data("height") / 2,
            release=False,
        )

    @staticmethod
    def _press_next_to_marker(marker_ui) -> tuple[float, float]:
        """Presses on empty space just left of `marker_ui`'s body."""
        body_rect = marker_ui.body.sceneBoundingRect()
        center = marker_ui.timeline_ui.view.mapFromScene(body_rect.center())
        x = center.x() - body_rect.width()
        y = center.y()
        view = marker_ui.timeline_ui.view
        click_timeline_ui_view(view, "left", x, y, view.itemAt(int(x), int(y)))
        return x, y

    def test_move_shorter_than_drag_distance_does_not_select(
        self, marker_tlui, tilia_state
    ):
        tilia_state.duration = 100
        commands.execute("media.seek", 50)
        commands.execute("timeline.marker.add")
        x, y = self._press_next_to_marker(marker_tlui[0])

        # Reaches into the marker's body, but stays within the drag distance.
        dx = marker_tlui[0].body.sceneBoundingRect().width() * 3 / 4
        assert dx + 2 < QApplication.startDragDistance()
        drag_mouse_in_timeline_view(x + dx, y + 2)

        assert not marker_tlui.selected_elements

    def test_move_past_drag_distance_selects(self, marker_tlui, tilia_state):
        tilia_state.duration = 100
        commands.execute("media.seek", 50)
        commands.execute("timeline.marker.add")
        x, y = self._press_next_to_marker(marker_tlui[0])

        drag_mouse_in_timeline_view(x + QApplication.startDragDistance() + 5, y + 2)

        assert marker_tlui[0] in marker_tlui.selected_elements

    def test_box_starts_at_press_position(self, marker_tlui, tilia_state):
        # The box is created once the mouse passed the drag distance, but it
        # still spans from where the button was pressed.
        tilia_state.duration = 100
        commands.execute("media.seek", 50)
        commands.execute("timeline.marker.add")
        x, y = self._press_next_to_marker(marker_tlui[0])

        drag_mouse_in_timeline_view(x, y + 1, release=False)
        drag_mouse_in_timeline_view(x + QApplication.startDragDistance() + 5, y + 2)

        assert marker_tlui[0] in marker_tlui.selected_elements

    def test_reopening_file_during_press_does_not_crash(
        self, tluis, marker_tlui, tilia_state, tmp_path
    ):
        # Reopening deletes the timeline scenes. The collection used to keep the
        # selection box, and the next clear_selection_boxes(), here the one on
        # release, raised "Internal C++ object (SelectionBoxQt) already deleted".
        tilia_state.duration = 100
        commands.execute("timeline.marker.add")
        self._start_selection_box(marker_tlui)
        assert tluis.selection_boxes

        save_and_reopen(tmp_path)

        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)

    def test_deleting_timeline_during_press_does_not_crash(
        self, tluis, marker_tlui, tilia_state
    ):
        tilia_state.duration = 100
        commands.execute("timeline.marker.add")
        self._start_selection_box(marker_tlui)
        assert tluis.selection_boxes

        with patch_yes_or_no_dialog(True):
            commands.execute("timeline.delete", marker_tlui)
        # The scene is only scheduled for deletion; an event loop would delete
        # it right away, so do that here.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)

    def test_deleting_timeline_before_box_starts_does_not_crash(
        self, tluis, marker_tlui, tilia_state
    ):
        tilia_state.duration = 100
        click_timeline_ui(marker_tlui, 50)

        with patch_yes_or_no_dialog(True):
            commands.execute("timeline.delete", marker_tlui)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        drag_mouse_in_timeline_view(time_x_converter.get_x_by_time(60), 0)

        assert not tluis.selection_boxes


class TestZoom:
    def test_zoom_in_multiplies_by_factor(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 1.0)
        commands.execute("view.zoom.in")
        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.0 * ZOOM_MULTIPLIER)

    def test_zoom_out_divides_by_factor(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 1.0)
        commands.execute("view.zoom.out")
        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.0 / ZOOM_MULTIPLIER)

    def test_zoom_in_rejected_at_physical_max(self, tilia_state, tluis):
        tilia_state.duration = 100
        zoom_ref = get(Get.ZOOM_REFERENCE_WIDTH)
        # largest ratio whose next step would exceed MAX_PLAYBACK_WIDTH
        at_limit = MAX_PLAYBACK_WIDTH / zoom_ref / ZOOM_MULTIPLIER
        commands.execute("view.zoom.set", at_limit)
        commands.execute("view.zoom.in")
        assert get(Get.CURRENT_ZOOM) == pytest.approx(at_limit)

    def test_zoom_out_rejected_at_physical_min(self, tilia_state, tluis):
        tilia_state.duration = 100
        zoom_ref = get(Get.ZOOM_REFERENCE_WIDTH)
        # ratio where new_width=1 (passes); next step gives new_width<1 (rejected)
        at_limit = 1 / zoom_ref
        commands.execute("view.zoom.set", at_limit)
        commands.execute("view.zoom.out")
        assert get(Get.CURRENT_ZOOM) == pytest.approx(at_limit)

    def test_zoom_set_changes_playback_area_width(self, tilia_state, tluis):
        tilia_state.duration = 100
        zoom_ref = get(Get.ZOOM_REFERENCE_WIDTH)
        commands.execute("view.zoom.set", 2.0)
        assert get(Get.PLAYBACK_AREA_WIDTH) == pytest.approx(zoom_ref * 2.0)

    def test_zoom_without_media_uses_default_reference(self, tilia_state, tluis):
        tilia_state.duration = 0
        commands.execute("view.zoom.set", 2.0)
        assert get(Get.PLAYBACK_AREA_WIDTH) == pytest.approx(PLAYBACK_AREA_WIDTH * 2.0)

    def test_zoom_resets_to_one_on_clear(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 3.0)
        post(Post.APP_CLEAR)
        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.0)

    def test_zoom_preserved_when_duration_changes(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 2.0)
        post(Post.PLAYER_DURATION_AVAILABLE, 200)
        assert get(Get.CURRENT_ZOOM) == pytest.approx(2.0)

    def test_zoom_saved_and_restored_on_file_open(self, tilia_state, tluis, tmp_path):
        duration = 123
        tilia_state.duration = duration
        commands.execute("view.zoom.set", 1.5)
        original_width = get(Get.PLAYBACK_AREA_WIDTH)
        file_path = save_tilia_to_tmp_path(tmp_path)
        assert settings.get_file_zoom(file_path) == pytest.approx(1.5)
        save_and_reopen(tmp_path)
        # save_and_reopen opens the .tla file but doesn't load media, so
        # PLAYER_DURATION_AVAILABLE never fires; post it manually to trigger
        # _on_duration_available and apply the restored zoom to the timeline width
        post(Post.PLAYER_DURATION_AVAILABLE, duration)
        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.5)
        assert get(Get.PLAYBACK_AREA_WIDTH) == pytest.approx(original_width)


class TestZoomWheel:
    """Zooming in/out with the mouse wheel (Ctrl + wheel over
    the timeline view), as opposed to the view.zoom.in/out commands tested
    above, which TestZoom exercises directly."""

    @staticmethod
    def _send_ctrl_wheel(view, angle_delta_y: int):
        event = QWheelEvent(
            QPointF(0, 0),
            QPointF(0, 0),
            QPoint(0, 0),
            QPoint(0, angle_delta_y),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        view.wheelEvent(event)

    def test_ctrl_wheel_up_zooms_in(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 1.0)

        self._send_ctrl_wheel(tluis.view, 120)

        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.0 * ZOOM_MULTIPLIER)

    def test_ctrl_wheel_down_zooms_out(self, tilia_state, tluis):
        tilia_state.duration = 100
        commands.execute("view.zoom.set", 1.0)

        self._send_ctrl_wheel(tluis.view, -120)

        assert get(Get.CURRENT_ZOOM) == pytest.approx(1.0 / ZOOM_MULTIPLIER)


def test_timeline_command_fails(tilia, qtui, tluis, marker_tlui, tilia_errors):
    healthy_state = tilia.get_app_state()

    def add_and_fail():
        # It's important that we let the operation happen
        # so a marker is actually created before the exception is raised.
        # In this way, there is actually a change in a app state
        # that will need to be reverted.
        marker_tlui.on_add()
        raise Exception

    MarkerTimelineUI.add_and_fail = add_and_fail

    callback = functools.partial(
        tluis.on_timeline_command,
        MarkerTimeline,
        "add_and_fail",
        TimelineSelector.ALL,
    )
    # register the add_and_fail as a callback for the timeline.marker.add command
    commands.register("timeline.marker.add", callback)

    commands.execute("timeline.marker.add")

    assert are_tilia_data_equal(tilia.get_app_state(), healthy_state)
