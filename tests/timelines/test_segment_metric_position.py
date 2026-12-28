"""
Metric positions and lengths of segment-like components (hierarchies are the
example), especially over a beat grid in which a repeat has been unfolded and
measure numbers therefore go back.
"""

import json

import pytest

from tests.ui.timelines.beat.interact import set_measure_number
from tilia.ui import commands


@pytest.fixture
def repeat_grid(beat_tlui):
    """
    One beat per second in 4/4, measures numbered 1 2 3 4 | 1 2 3 4 | 5 6:
    measures 1-4 are repeated. The repeat sign is at 16s, the second ending
    of measure 4 at 32s, and the last beat (39s) ends at 40s.
    """
    for time in range(40):
        commands.execute("timeline.beat.add", time=time)
    set_measure_number(beat_tlui, 16, 1)
    set_measure_number(beat_tlui, 32, 5)
    assert beat_tlui.timeline.measure_numbers == [1, 2, 3, 4, 1, 2, 3, 4, 5, 6]
    return beat_tlui


@pytest.fixture
def plain_grid(beat_tlui):
    """One beat per second in 4/4 over 6 measures, numbered 1-6."""
    for time in range(24):
        commands.execute("timeline.beat.add", time=time)
    return beat_tlui


def _metric(hierarchy_ui):
    get_data = hierarchy_ui.get_data
    return (
        (get_data("start_measure"), get_data("start_beat")),
        (get_data("end_measure"), get_data("end_beat")),
        get_data("length_in_measures"),
    )


class TestEndingAtARepeatSign:
    def test_section_ends_after_the_last_measure_before_the_sign(
        self, repeat_grid, hierarchy_tlui
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=16, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (5, 1), (4, 0))

    def test_unit_of_one_measure_before_the_sign_is_one_measure_long(
        self, repeat_grid, hierarchy_tlui
    ):
        commands.execute("timeline.hierarchy.add", start=12, end=16, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((4, 1), (5, 1), (1, 0))

    def test_unit_starting_at_the_sign_starts_at_the_repeat_target(
        self, repeat_grid, hierarchy_tlui
    ):
        commands.execute("timeline.hierarchy.add", start=16, end=20, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (2, 1), (1, 0))

    def test_end_between_beats_just_before_the_sign(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=12, end=15.6, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((4, 1), (5, 1), (1, 0))

    def test_post_end_resolves_like_end(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=16, level=1)
        hierarchy = hierarchy_tlui[0]
        assert hierarchy.get_data("post_end_measure") == 5
        assert hierarchy.get_data("post_end_beat") == 1


class TestShorterThanABeat:
    @pytest.mark.parametrize("start, end", [(16, 16.4), (16.2, 16.4), (15.8, 16.3)])
    def test_segment_on_a_repeat_target_ends_where_it_starts(
        self, repeat_grid, hierarchy_tlui, start, end
    ):
        commands.execute("timeline.hierarchy.add", start=start, end=end, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (1, 1), (0, 0))

    @pytest.mark.parametrize("start, end", [(23.9, 24.1), (50, 60)])
    def test_segment_at_or_after_the_end_of_the_last_beat(
        self, plain_grid, hierarchy_tlui, start, end
    ):
        commands.execute("timeline.hierarchy.add", start=start, end=end, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((6, 4), (6, 4), (0, 0))

    def test_segment_after_a_lone_beat(self, beat_tlui, hierarchy_tlui):
        commands.execute("timeline.beat.add", time=5)
        commands.execute("timeline.hierarchy.add", start=60, end=90, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (1, 1), (0, 0))


class TestSpanningARepeat:
    def test_length_counts_both_passes(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=32, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (5, 1), (8, 0))

    def test_unit_from_a_measure_to_its_repetition_is_not_empty(
        self, repeat_grid, hierarchy_tlui
    ):
        commands.execute("timeline.hierarchy.add", start=8, end=24, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((3, 1), (3, 1), (4, 0))

    def test_length_is_never_negative(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=13, end=22, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((4, 2), (2, 3), (2, 1))


class TestEndingAtTheLastBeat:
    def test_unit_ending_where_the_last_beat_ends(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=32, end=40, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((5, 1), (7, 1), (2, 0))

    def test_unit_ending_at_the_media_end(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=32, end=100, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((5, 1), (7, 1), (2, 0))

    def test_unit_ending_on_the_last_beat(self, repeat_grid, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=32, end=39, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((5, 1), (6, 4), (1, 3))

    def test_unit_ending_on_a_last_beat_at_the_media_end(
        self, beat_tlui, tilia_state, hierarchy_tlui
    ):
        tilia_state.set_duration(7, scale_timelines="no")
        for time in range(8):
            commands.execute("timeline.beat.add", time=time)
        commands.execute("timeline.hierarchy.add", start=0, end=7, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (2, 4), (1, 3))

    def test_unit_cropped_to_a_new_media_end(
        self, plain_grid, hierarchy_tlui, tilia_state
    ):
        commands.execute("timeline.hierarchy.add", start=8, end=20, level=1)
        hierarchy = hierarchy_tlui[0]
        # Crop: beats 0-10 remain, the last one ending at 10.5.
        tilia_state.set_duration(10.5, scale_timelines="no")
        assert _metric(hierarchy) == ((3, 1), (3, 4), (0, 3))


class TestIncompleteLastMeasure:
    """A last measure with fewer beats than the beat pattern ends inside itself."""

    @pytest.mark.parametrize(
        "start, expected",
        [
            (0, ((1, 1), (17, 2), (16, 1))),
            (60, ((16, 1), (17, 2), (1, 1))),
        ],
    )
    def test_lone_final_downbeat(self, beat_tlui, hierarchy_tlui, start, expected):
        for time in range(65):  # 16 measures of 4/4, then a lone downbeat
            commands.execute("timeline.beat.add", time=time)
        commands.execute("timeline.hierarchy.add", start=start, end=100, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == expected

    def test_lone_beat_lasts_to_the_media_end(self, beat_tlui, hierarchy_tlui):
        # A single beat has no gap to measure it by, so it lasts to the media end.
        commands.execute("timeline.beat.add", time=5)
        commands.execute("timeline.hierarchy.add", start=0, end=90, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (1, 2), (0, 1))

    def test_last_measure_one_beat_short(self, beat_tlui, hierarchy_tlui):
        for time in range(7):
            commands.execute("timeline.beat.add", time=time)
        commands.execute("timeline.hierarchy.add", start=4, end=100, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((2, 1), (2, 4), (0, 3))

    def test_empty_beat_pattern(self, beat_tlui, hierarchy_tlui):
        # Only a hand-edited file can have one.
        for time in range(7):
            commands.execute("timeline.beat.add", time=time)
        beat_tlui.timeline.beat_pattern = []
        commands.execute("timeline.hierarchy.add", start=4, end=100, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((2, 1), (3, 1), (1, 0))


class TestEndingBetweenBeats:
    @pytest.mark.parametrize(
        "end, expected_end, expected_length",
        [
            (5.4, (2, 2), (1, 1)),
            (5.5, (2, 2), (1, 1)),  # ties go to the earlier beat, as for starts
            (5.6, (2, 3), (1, 2)),
            (7.9, (3, 1), (2, 0)),
        ],
    )
    def test_end_resolves_to_the_nearest_beat_boundary(
        self, plain_grid, hierarchy_tlui, end, expected_end, expected_length
    ):
        commands.execute("timeline.hierarchy.add", start=0, end=end, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), expected_end, expected_length)


class TestWithoutRepeats:
    """The values for grids without repeats are as they were."""

    @pytest.mark.parametrize(
        "start, end, expected",
        [
            (0, 4, ((1, 1), (2, 1), (1, 0))),
            (0, 8, ((1, 1), (3, 1), (2, 0))),
            (2, 13, ((1, 3), (4, 2), (2, 3))),
            (5, 6, ((2, 2), (2, 3), (0, 1))),
        ],
    )
    def test_metric_values(self, plain_grid, hierarchy_tlui, start, end, expected):
        commands.execute("timeline.hierarchy.add", start=start, end=end, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == expected


class TestMeasureNumbers:
    def test_end_of_a_measure_followed_by_a_higher_number(
        self, plain_grid, hierarchy_tlui
    ):
        set_measure_number(plain_grid, 8, 10)
        commands.execute("timeline.hierarchy.add", start=0, end=8, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (10, 1), (2, 0))

    def test_end_of_a_measure_followed_by_the_same_number(
        self, plain_grid, hierarchy_tlui
    ):
        set_measure_number(plain_grid, 8, 2)
        assert plain_grid.timeline.measure_numbers[:4] == [1, 2, 2, 3]
        commands.execute("timeline.hierarchy.add", start=4, end=8, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((2, 1), (3, 1), (1, 0))

    def test_end_before_the_first_beat(self, beat_tlui, hierarchy_tlui):
        for time in range(4, 12):
            commands.execute("timeline.beat.add", time=time)
        commands.execute("timeline.hierarchy.add", start=0, end=1, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((1, 1), (1, 1), (0, 0))


class TestWithoutBeatTimeline:
    def test_metric_values_are_none(self, hierarchy_tlui):
        commands.execute("timeline.hierarchy.add", start=0, end=10, level=1)
        hierarchy = hierarchy_tlui[0]
        assert _metric(hierarchy) == ((None, None), (None, None), None)


def test_json_export_at_a_repeat_sign(repeat_grid, hierarchy_tlui, tmp_path):
    commands.execute("timeline.hierarchy.add", start=12, end=16, level=1)
    commands.execute("timeline.hierarchy.add", start=0, end=32, level=2)
    path = tmp_path / "export.json"

    commands.execute("file.export.json", path)

    data = json.loads(path.read_text(encoding="utf-8"))
    hierarchy_data = next(tl for tl in data["timelines"] if tl["kind"] == "Hierarchy")
    exported = sorted(
        (
            c["start"],
            c["end"],
            c["start_measure"],
            c["end_measure"],
            c["length_in_measures"],
        )
        for c in hierarchy_data["components"]
    )
    assert exported == [
        (0, 32, 1, 5, [8, 0]),
        (12, 16, 4, 5, [1, 0]),
    ]
