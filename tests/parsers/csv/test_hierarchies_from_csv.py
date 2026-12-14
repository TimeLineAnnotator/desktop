import os
from pathlib import Path
from unittest.mock import mock_open, patch

import pytest

from tests.parsers.csv.common import assert_in_errors
from tilia.parsers.csv.hierarchy import (
    import_by_measure,
    import_by_time,
)


def test_hierarchies_by_time_from_csv(hierarchy_tlui):
    os.chdir(Path(Path(__file__).absolute().parents[1]))

    data = "start,end,level,label\n0,1,1,first\n1,2,2,second\n2,3,3,third"

    with patch("builtins.open", mock_open(read_data=data)):
        import_by_time(
            hierarchy_tlui.timeline,
            Path("parsers", "test_markers_by_time_from_csv.csv").resolve(),
        )

    hierarchies = sorted(hierarchy_tlui.timeline)

    assert hierarchies[0].start == 0
    assert hierarchies[0].end == 1
    assert hierarchies[0].level == 1
    assert hierarchies[0].label == "first"

    assert hierarchies[1].start == 1
    assert hierarchies[1].end == 2
    assert hierarchies[1].level == 2
    assert hierarchies[1].label == "second"

    assert hierarchies[2].start == 2
    assert hierarchies[2].end == 3
    assert hierarchies[2].level == 3
    assert hierarchies[2].label == "third"


def test_hierarchies_by_measure_from_csv(beat_tlui, hierarchy_tlui):
    beat_tl = beat_tlui.timeline
    hierarchy_tl = hierarchy_tlui.timeline
    beat_tl.beat_pattern = [1]
    beat_tlui.create_beat(time=1)
    beat_tlui.create_beat(time=2)
    beat_tlui.create_beat(time=3)
    beat_tlui.create_beat(time=4)

    beat_tl.recalculate_measures()

    os.chdir(Path(Path(__file__).absolute().parents[1]))

    data = "start,end,level,label\n1,2,1,a\n2,3,2,b\n3,4,3,c"

    with patch("builtins.open", mock_open(read_data=data)):
        import_by_measure(
            hierarchy_tl,
            beat_tl,
            Path(),
        )

    hierarchies = sorted(hierarchy_tl)

    assert hierarchies[0].start == 1
    assert hierarchies[0].end == 2
    assert hierarchies[0].level == 1
    assert hierarchies[0].label == "a"

    assert hierarchies[1].start == 2
    assert hierarchies[1].end == 3
    assert hierarchies[1].level == 2
    assert hierarchies[1].label == "b"

    assert hierarchies[2].start == 3
    assert hierarchies[2].end == 4
    assert hierarchies[2].level == 3
    assert hierarchies[2].label == "c"


def test_hierarchies_by_measure_from_csv_outputs_error_if_bad_start_value(
    hierarchy_tlui, beat_tlui
):
    data = "start,end,level\nnonsense, 1, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense" in errors[0]


def test_hierarchies_by_measure_from_csv_outputs_error_if_bad_end_value(
    hierarchy_tlui, beat_tlui
):
    data = "start,end,level\n1, nonsense, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense" in errors[0]


def test_hierarchies_by_measure_from_csv_outputs_error_if_bad_level_value(
    hierarchy_tlui, beat_tlui
):
    data = "start,end,level\n1, 1, nonsense"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense" in errors[0]


def test_hierarchies_by_measure_from_csv_outputs_error_if_bad_start_fraction_value(
    hierarchy_tlui, beat_tlui
):
    beat_tl = beat_tlui.timeline
    hierarchy_tl = hierarchy_tlui.timeline
    beat_tl.beat_pattern = [1]
    beat_tlui.create_beat(time=1)
    beat_tlui.create_beat(time=2)

    data = "start,start_fraction,end,level\n1,nonsense, 2, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense" in errors[0]

    assert sorted(hierarchy_tl)[0].start == 1


def test_hierarchies_by_measure_from_csv_outputs_error_if_bad_end_fraction_value(
    hierarchy_tlui, beat_tlui
):
    beat_tl = beat_tlui.timeline
    hierarchy_tl = hierarchy_tlui.timeline
    beat_tl.beat_pattern = [1]
    beat_tlui.create_beat(time=1)
    beat_tlui.create_beat(time=2)

    data = "start,end,end_fraction,level\n1, 2, nonsense, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense" in errors[0]

    assert sorted(hierarchy_tl)[0].start == 1


def test_hierarchies_by_measure_from_csv_outputs_error_if_no_measure_found(
    hierarchy_tlui, beat_tlui
):
    beat_tl = beat_tlui.timeline
    beat_tl.beat_pattern = [1]
    beat_tlui.create_beat(time=1)
    beat_tlui.create_beat(time=2)

    data = "start,end,level\n3, 4, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "No measure with number" in errors[0]

    data = "start,end,level\n1, 5, 1"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "No measure with number" in errors[0]


def test_hierarchies_by_measure_from_csv_bad_optional_attrs_values(
    hierarchy_tlui, beat_tlui
):
    beat_tl = beat_tlui.timeline
    beat_tl.beat_pattern = [1]
    beat_tlui.create_beat(time=1)
    beat_tlui.create_beat(time=2)

    data = "start,end,level,pre_start,post_end,\n1,2,1,nonsense1,nonsense2"
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(
            hierarchy_tlui.timeline, beat_tlui.timeline, Path()
        )

    assert "nonsense1" in errors[0]
    assert "nonsense2" in errors[1]


def test_component_creation_fail_reason_gets_into_errors(
    hierarchy_tl, beat_tlui, tilia_state
):

    tilia_state.duration = 100
    data = "start,end,level\n101,1,1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_time(
            hierarchy_tl,
            Path(),
        )

    assert_in_errors("01:41.0", errors)


def test_end_just_past_the_media_end_is_told_apart_from_it(
    hierarchy_tl, beat_tlui, tilia_state
):
    # Both round to '01:40.0'.
    tilia_state.set_duration(100, scale_timelines="no")
    data = "start,end,level\n0,100.04,1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_time(hierarchy_tl, Path())

    assert errors == ["End time '01:40.04' is bigger than media time '01:40.00'"]


def _four_beats_two_to_a_measure(beat_tlui, tilia_state):
    tilia_state.set_duration(4, scale_timelines="no")
    beat_tl = beat_tlui.timeline
    beat_tl.beat_pattern = [2]
    for t in (1, 2, 3, 4):
        beat_tlui.create_beat(time=t)
    beat_tl.recalculate_measures()
    return beat_tl


@pytest.mark.timeout(10)
def test_hierarchy_by_measure_with_start_equal_to_end_is_reported(
    beat_tlui, hierarchy_tlui, tilia_state
):
    # A last measure ends on the media's end, so this row starts and ends at 4.
    beat_tl = _four_beats_two_to_a_measure(beat_tlui, tilia_state)
    data = "start,end,start_fraction,end_fraction,level\n2,2,0.75,1,1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert len(hierarchy_tlui.timeline) == 0
    assert len(errors) == 1
    assert "should be bigger than start time" in errors[0]


@pytest.mark.timeout(10)
def test_hierarchy_by_measure_with_start_after_end_is_not_reported(
    beat_tlui, hierarchy_tlui, tilia_state
):
    beat_tl = _four_beats_two_to_a_measure(beat_tlui, tilia_state)
    data = "start,end,level\n2,1,1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert len(hierarchy_tlui.timeline) == 0
    assert errors == []


@pytest.mark.timeout(10)
def test_hierarchy_by_measure_rows_around_a_start_equal_to_end_are_imported(
    beat_tlui, hierarchy_tlui, tilia_state
):
    beat_tl = _four_beats_two_to_a_measure(beat_tlui, tilia_state)
    data = "start,end,start_fraction,end_fraction,level\n1,2,0,0,1\n2,2,0.75,1,1\n2,2,0,0.5,2"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert len(errors) == 1
    assert sorted((h.start, h.end) for h in hierarchy_tlui.timeline) == [
        (1, 3),
        (3, 4),
    ]


@pytest.mark.timeout(10)
def test_hierarchy_by_measure_repeated_measure_with_several_passes(
    beat_tlui, hierarchy_tlui, tilia_state
):
    tilia_state.set_duration(8, scale_timelines="no")
    beat_tl = beat_tlui.timeline
    beat_tl.beat_pattern = [2]
    for t in range(1, 7):
        beat_tlui.create_beat(time=t)
    beat_tl.recalculate_measures()
    beat_tl.set_data("measure_numbers", [1, 2, 1])
    data = "start,end,level\n1,2,1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert errors == []
    assert sorted((h.start, h.end) for h in hierarchy_tlui.timeline) == [
        (1, 3),
        (5, 7),
    ]


def _measures_numbered(beat_tlui, tilia_state, numbers):
    # Two beats to a measure, a beat every second from 1 s.
    tilia_state.set_duration(2 * len(numbers), scale_timelines="no")
    beat_tl = beat_tlui.timeline
    beat_tl.beat_pattern = [2]
    for t in range(1, 2 * len(numbers) + 1):
        beat_tlui.create_beat(time=t)
    beat_tl.recalculate_measures()
    beat_tl.set_data("measure_numbers", numbers)
    return beat_tl


@pytest.mark.timeout(10)
@pytest.mark.parametrize(
    "numbers, row, expected_errors, expected",
    [
        # An end at the start's time is passed over for the next end.
        ([1, 2, 3, 4, 1, 2, 5], "3,2,0,1", 0, [(5, 13)]),
        ([1, 2, 1, 2, 3], "2,1,0,1", 0, [(3, 7)]),
        ([1, 2, 3, 2, 4], "3,3,0,0", 0, [(5, 9)]),
        # Several starts and several ends.
        ([1, 2, 1, 2], "1,2,0,1", 0, [(1, 5), (5, 8)]),
        # No end remains: the row has no length.
        ([1, 2, 3, 4], "4,4,0.75,1", 1, []),
        ([1, 2, 3, 4], "4,4,0,0", 1, []),
        # A start after every end.
        ([1, 2, 3], "3,1,0,0", 0, []),
        ([1, 2, 1, 2], "2,1,0,0", 0, [(3, 5)]),
    ],
)
def test_hierarchy_by_measure_passes_over_an_end_at_the_start(
    beat_tlui, hierarchy_tlui, tilia_state, numbers, row, expected_errors, expected
):
    beat_tl = _measures_numbered(beat_tlui, tilia_state, numbers)
    data = f"start,end,start_fraction,end_fraction,level\n{row},1"

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert len(errors) == expected_errors
    assert sorted((h.start, h.end) for h in hierarchy_tlui.timeline) == expected


@pytest.mark.timeout(10)
def test_hierarchy_by_measure_rows_around_a_row_with_no_length(
    beat_tlui, hierarchy_tlui, tilia_state
):
    beat_tl = _measures_numbered(beat_tlui, tilia_state, [1, 2, 3, 2, 4])
    data = (
        "start,end,start_fraction,end_fraction,level\n"
        "1,2,0,0,1\n3,3,0,0,1\n4,4,0,0,2\n3,2,0,1,3"
    )

    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = import_by_measure(hierarchy_tlui.timeline, beat_tl, Path())

    assert success
    assert len(errors) == 1
    assert sorted((h.start, h.end) for h in hierarchy_tlui.timeline) == [
        (1, 3),
        (5, 9),
        (5, 9),
    ]
