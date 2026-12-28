"""Clearing a beat timeline leaves no measures behind, as deleting its beats
doesn't."""

from tests.mock import Serve
from tests.ui.timelines.beat.interact import set_measure_number
from tests.utils import undoable
from tilia.requests import Get
from tilia.ui import commands


def _clear(tlui):
    with Serve(Get.FROM_USER_YES_OR_NO, True):
        commands.execute("timeline.clear", tlui)


def test_clear_leaves_no_measures(beat_tlui):
    timeline = beat_tlui.timeline
    for time in range(5):
        commands.execute("timeline.beat.add", time=time)
    set_measure_number(beat_tlui, 0, 5)
    assert timeline.measure_numbers == [5, 6]

    _clear(beat_tlui)

    assert timeline.beats_in_measure == []
    assert timeline.measure_numbers == []
    assert timeline.measures_to_force_display == []


def test_a_beat_added_after_clear_is_in_measure_one(beat_tlui):
    for time in range(5):
        commands.execute("timeline.beat.add", time=time)
    set_measure_number(beat_tlui, 0, 5)
    _clear(beat_tlui)

    commands.execute("timeline.beat.add", time=0)

    assert beat_tlui.timeline[0].metric_position.measure == 1


def test_redo_clear_gives_the_state_recorded(beat_tlui):
    # Measures that follow the beat pattern, as undoing the deletion of beats
    # restores those of another kind wrongly (see TimeLineAnnotator/desktop#889).
    for time in range(5):
        commands.execute("timeline.beat.add", time=time)

    with undoable():
        _clear(beat_tlui)
