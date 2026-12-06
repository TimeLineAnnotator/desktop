"""Undo and redo give a beat timeline back the measures they recorded.

A state's attributes are restored before its components, and the beat timeline
fits its measure lists to the beats it has when they are set. The lists are set
again once the beats are back, and as copies, since the timeline changes them
in place and the undo stack must keep them as recorded.
"""

import copy

from tests.ui.timelines.beat.interact import set_measure_number
from tests.utils import undoable
from tilia.requests import Post, post
from tilia.ui import commands


class TestMeasuresFollowTheRestoredBeats:
    def test_undo_deleting_the_last_beat_keeps_its_measure_number(self, beat_tlui):
        for time in range(5):
            commands.execute("timeline.beat.add", time=time)
        set_measure_number(beat_tlui, 4, 10)
        assert beat_tlui.timeline.measure_numbers == [1, 10]

        beat_tlui.select_element(beat_tlui[4])
        with undoable():
            commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        assert beat_tlui.timeline.measure_numbers == [1, 10]

    def test_undo_deleting_a_beat_keeps_a_measure_shorter_than_the_pattern(
        self, beat_tlui, tls
    ):
        timeline = beat_tlui.timeline
        timeline.beat_pattern = [1]
        for time in range(6):
            commands.execute("timeline.beat.add", time=time)
        tls.set_timeline_data(timeline.id, "beat_pattern", [4])
        beat_tlui.deselect_all_elements()
        post(Post.APP_STATE_RECORD, "beat pattern")

        beat_tlui.select_element(beat_tlui[1])
        with undoable():
            commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        assert timeline.beats_in_measure == [1, 1, 1, 1, 1, 1]

    def test_undo_deleting_all_beats_keeps_a_measure_length_set_by_hand(
        self, beat_tlui
    ):
        timeline = beat_tlui.timeline
        for time in range(6):
            commands.execute("timeline.beat.add", time=time)
        timeline.set_beat_amount_in_measure(0, 2)
        post(Post.APP_STATE_RECORD, "set beat amount")
        assert timeline.beats_in_measure == [2, 4]

        beat_tlui.select_all_elements()
        with undoable():
            commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        assert timeline.beats_in_measure == [2, 4]


class TestTheUndoStackKeepsItsStates:
    def test_undo_leaves_the_state_it_restores_as_recorded(
        self, beat_tlui, tilia_state
    ):
        recorded = tilia_state.undo_manager.stack[-1]["state"]
        as_recorded = copy.deepcopy(recorded)

        commands.execute("timeline.beat.add", time=0)
        commands.execute("edit.undo")

        assert recorded == as_recorded

    def test_an_edit_after_an_undo_leaves_the_restored_state_as_recorded(
        self, beat_tlui, tls
    ):
        timeline = beat_tlui.timeline
        commands.execute("timeline.beat.add", time=0)
        commands.execute("edit.undo")
        tls.set_timeline_data(timeline.id, "beat_pattern", [3])
        post(Post.APP_STATE_RECORD, "beat pattern")
        commands.execute("edit.undo")

        assert timeline.measure_numbers == []

    def test_undo_after_edits_that_follow_a_redo(self, beat_tlui, tilia_errors):
        beat_tlui.timeline.beat_pattern = [1]
        for time in [0, 1]:
            commands.execute("timeline.beat.add", time=time)
        commands.execute("edit.undo")
        commands.execute("edit.redo")
        # Each beat adds a measure; the state the redo restored must not get it.
        for time in [2, 3]:
            commands.execute("timeline.beat.add", time=time)
        commands.execute("edit.undo")
        commands.execute("edit.undo")

        tilia_errors.assert_no_error()
        assert beat_tlui.timeline.beats_in_measure == [1, 1]
        assert beat_tlui.timeline.measure_numbers == [1, 2]


def _shown_label(tlui, index):
    label = tlui[index].label
    return label.toPlainText() if label.isVisible() else ""


class TestPositionsFollowTheRestoredNumbers:
    def test_undo_deleting_the_last_beat_gives_it_its_number(self, beat_tlui):
        timeline = beat_tlui.timeline
        for time in range(5):
            commands.execute("timeline.beat.add", time=time)
        set_measure_number(beat_tlui, 4, 10)

        beat_tlui.select_element(beat_tlui[4])
        commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        assert timeline[4].metric_position.measure == 10
        assert timeline.get_metric_fraction_by_time(4) == 10
        assert _shown_label(beat_tlui, 4) == "10"
        assert timeline.get_export_data()["components"][4]["measure"] == 10

    def test_undo_deleting_all_beats_gives_them_their_numbers(self, beat_tlui):
        timeline = beat_tlui.timeline
        for time in range(12):
            commands.execute("timeline.beat.add", time=time)
        set_measure_number(beat_tlui, 4, 10)  # measures 1, 10 and 11

        beat_tlui.select_all_elements()
        commands.execute("timeline.component.delete")
        commands.execute("edit.undo")

        assert [timeline[i].metric_position.measure for i in (0, 4, 8)] == [1, 10, 11]
        assert _shown_label(beat_tlui, 4) == "10"

    def test_undo_and_redo_setting_a_measure_number(self, beat_tlui):
        timeline = beat_tlui.timeline
        for time in range(8):
            commands.execute("timeline.beat.add", time=time)
        set_measure_number(beat_tlui, 4, 10)

        commands.execute("edit.undo")

        assert timeline[4].metric_position.measure == 2
        assert timeline.get_metric_fraction_by_time(4) == 2

        commands.execute("edit.redo")

        assert timeline[4].metric_position.measure == 10
        assert _shown_label(beat_tlui, 4) == "10"
