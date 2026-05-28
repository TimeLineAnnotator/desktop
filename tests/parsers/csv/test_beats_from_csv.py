from contextlib import suppress
from pathlib import Path
from unittest.mock import mock_open, patch

import pytest

from tests.parsers.csv.common import assert_in_errors
from tests.utils import import_from_csv, undoable
from tilia.parsers.csv.beat import beats_from_csv
from tilia.settings import settings
from tilia.timelines.base.metric_position import MetricPosition
from tilia.ui import commands
from tilia.ui.format import format_media_time


def _import_with_patch(tl, data):
    with patch("builtins.open", mock_open(read_data=data)):
        success, errors = beats_from_csv(
            tl,
            Path(),
        )
    return success, errors


def test_by_time(beat_tl):
    data = "time\n5\n10\n15\n20"

    _import_with_patch(beat_tl, data)
    beat_tl.beat_pattern = [2]

    assert beat_tl[0].time == 5
    assert beat_tl[1].time == 10
    assert beat_tl[2].time == 15
    assert beat_tl[3].time == 20


def test_component_creation_fail_reason_gets_into_errors(beat_tl, tilia_state):
    tilia_state.duration = 100
    data = "time\n101"

    success, errors = _import_with_patch(beat_tl, data)

    assert_in_errors(format_media_time(101), errors)


def test_with_measure_number(beat_tl):
    data = "time,measure\n5,1\n10,\n15,\n20,\n25,\n30,8"
    _import_with_patch(beat_tl, data)

    assert beat_tl[3].metric_position == MetricPosition(1, 4, 1)
    assert beat_tl[4].metric_position == MetricPosition(8, 1, 1)


def test_with_measure_number_non_monotonic(beat_tl):
    data = "time,measure\n1,1\n2,10\n3,2\n4,11\n5,"
    beat_tl.beat_pattern = [1]

    _import_with_patch(beat_tl, data)

    assert beat_tl[0].metric_position == MetricPosition(1, 1, 1)
    assert beat_tl[1].metric_position == MetricPosition(10, 1, 1)
    assert beat_tl[2].metric_position == MetricPosition(2, 1, 1)
    assert beat_tl[3].metric_position == MetricPosition(11, 1, 1)
    assert beat_tl[4].metric_position == MetricPosition(12, 1, 1)


def test_with_is_first_in_measure(beat_tl):
    data = "time,is_first_in_measure\n0,True\n5,\n10,\n15,\n20,\n25,True\n30,\n35,True"

    _import_with_patch(beat_tl, data)

    assert beat_tl[4].metric_position == MetricPosition(1, 5, 1)
    assert beat_tl[5].metric_position == MetricPosition(2, 1, 1)
    assert beat_tl[6].metric_position == MetricPosition(2, 2, 1)
    assert beat_tl[7].metric_position == MetricPosition(3, 1, 1)


def test_with_measure_numbers_in_rows_with_is_first_in_measure_false(beat_tl):
    data = "time,is_first_in_measure,measure\n0,True,1\n2,False,8"

    _import_with_patch(beat_tl, data)

    assert beat_tl[0].metric_position == MetricPosition(1, 1, 1)
    assert beat_tl[1].metric_position == MetricPosition(1, 2, 1)


def test_with_measure_number_and_is_first_in_csv(beat_tl):
    data = "time,is_first_in_measure,measure\n0,,\n5,,\n10,,\n15,,\n20,True,\n25,True,10\n30,,\n35,True,"

    _import_with_patch(beat_tl, data)

    assert beat_tl[3].metric_position == MetricPosition(1, 4, 1)
    assert beat_tl[4].metric_position == MetricPosition(2, 1, 1)
    assert beat_tl[5].metric_position == MetricPosition(10, 1, 1)
    assert beat_tl[6].metric_position == MetricPosition(10, 2, 1)
    assert beat_tl[7].metric_position == MetricPosition(11, 1, 1)


def test_with_optional_params_not_sorted(beat_tl):
    data = "time,is_first_in_measure,measure\n0,,\n10,,\n5,,\n15,True,"

    success, errors = _import_with_patch(beat_tl, data)

    assert_in_errors("sorted", errors)


def test_with_empty_is_first_in_measure(beat_tl):
    data = "time,is_first_in_measure\n0,\n5,\n10,\n15,\n20,\n25,\n30,\n35,"

    _import_with_patch(beat_tl, data)

    assert beat_tl.beats_in_measure == [8]


def test_with_invalid_is_first_in_measure(beat_tl):
    data = "time,is_first_in_measure\n0,\n5,\n10,\n15,\n20,not_valid\n25,True\n30,\n35,"

    _import_with_patch(beat_tl, data)

    assert beat_tl.beats_in_measure == [5, 3]


def test_measure_number_on_every_beat_is_forced_once(beat_tlui):
    settings.set("beat_timeline", "display_measure_periodicity", 4)
    beat_tlui.timeline.beat_pattern = [4]
    rows = [f"{time},{1 if time < 4 else 2}" for time in range(8)]
    _import_with_patch(beat_tlui.timeline, "\n".join(["time,measure", *rows]))
    assert beat_tlui[4].label.isVisible()

    beat_tlui.select_element(beat_tlui[4])
    commands.execute("timeline.beat.reset_measure_number")

    # A measure forced once per beat would need a reset per beat.
    assert not beat_tlui[4].label.isVisible()


def test_with_is_first_in_measure_in_first_column(beat_tlui):
    data = "is_first_in_measure,time\nTrue,0\n,5\nTrue,10\n,15\n,20"

    with undoable():
        import_from_csv("beat", "time", data)

    assert beat_tlui.timeline.beats_in_measure == [2, 3]


def test_with_measure_in_first_column(beat_tlui):
    beat_tlui.timeline.beat_pattern = [1]
    data = "measure,time\n1,0\n5,5\n,10"

    with undoable():
        import_from_csv("beat", "time", data)

    assert beat_tlui.timeline[1].metric_position == MetricPosition(5, 1, 1)
    assert beat_tlui.timeline[2].metric_position == MetricPosition(6, 1, 1)


class TestInvalidCells:
    @pytest.mark.parametrize("time", ["", "abc"])
    def test_invalid_time_is_reported_and_other_rows_imported(self, beat_tlui, time):
        with undoable():
            success, errors = import_from_csv(
                "beat", "time", f"time,note\n1,a\n{time},b\n2,c"
            )

        assert success
        assert errors == [f"row 3 | '{time}' is not a valid time"]
        assert [beat.time for beat in beat_tlui.timeline] == [1, 2]

    @pytest.mark.parametrize("time", ["", "abc"])
    def test_invalid_time_with_measure_column(self, beat_tlui, time):
        beat_tlui.timeline.beat_pattern = [1]

        with undoable():
            success, errors = import_from_csv(
                "beat", "time", f"time,measure\n1,1\n{time},5\n2,\n3,7"
            )

        assert success
        assert errors == [f"row 3 | '{time}' is not a valid time"]
        assert [beat.metric_position for beat in beat_tlui.timeline] == [
            MetricPosition(1, 1, 1),
            MetricPosition(2, 1, 1),
            MetricPosition(7, 1, 1),
        ]

    @pytest.mark.parametrize("time", ["", "abc"])
    def test_invalid_time_with_is_first_in_measure_column(self, beat_tlui, time):
        with undoable():
            success, errors = import_from_csv(
                "beat",
                "time",
                f"time,is_first_in_measure\n1,True\n2,\n{time},True\n3,\n4,True",
            )

        assert success
        assert errors == [f"row 4 | '{time}' is not a valid time"]
        assert beat_tlui.timeline.beats_in_measure == [3, 1]

    def test_invalid_measure_is_reported_and_beat_imported(self, beat_tlui):
        beat_tlui.timeline.beat_pattern = [1]

        with undoable():
            success, errors = import_from_csv(
                "beat", "time", "time,measure\n1,1\n2,abc\n3,"
            )

        assert success
        assert errors == ["row 3 | 'abc' is not a valid measure"]
        assert [beat.metric_position for beat in beat_tlui.timeline] == [
            MetricPosition(1, 1, 1),
            MetricPosition(2, 1, 1),
            MetricPosition(3, 1, 1),
        ]

    def test_missing_time_cell_is_reported(self, beat_tlui):
        with undoable():
            success, errors = import_from_csv(
                "beat", "time", "measure,time\n1,1\n2\n3,3"
            )

        assert success
        assert errors == ["row 3 | '' is not a valid time"]
        assert [beat.time for beat in beat_tlui.timeline] == [1, 3]

    def test_blank_rows_are_skipped_silently(self, beat_tlui):
        with undoable():
            success, errors = import_from_csv(
                "beat", "time", "time,measure\n1,1\n,\n2,\n,\n"
            )

        assert success
        assert errors == []
        assert [beat.time for beat in beat_tlui.timeline] == [1, 2]


class TestNoValidRows:
    @pytest.mark.timeout(10)
    @pytest.mark.parametrize(
        "data",
        [
            "time,measure\nabc,1\n,2",
            "time,is_first_in_measure\nabc,True",
            "time\nabc",
            "time,measure",
            "time",
        ],
        ids=[
            "invalid-measure",
            "invalid-first",
            "invalid-time-only",
            "header-measure",
            "header-time-only",
        ],
    )
    def test_import_fails_and_timeline_stays_usable(self, beat_tlui, data):
        commands.execute("media.seek", 1)
        commands.execute("timeline.beat.add")
        pattern_before = beat_tlui.timeline.beat_pattern

        with undoable():
            success, errors = import_from_csv("beat", "time", data)

        assert not success
        assert_in_errors("No beats to import", errors)
        assert beat_tlui.timeline.beat_pattern == pattern_before
        assert len(beat_tlui) == 1

        commands.execute("media.seek", 2)
        commands.execute("timeline.beat.add")
        assert len(beat_tlui) == 2


def test_failed_import_leaves_timeline_usable(beat_tlui):
    # An infinite time makes the import raise. What matters here is the state
    # of the beats imported before it.
    with suppress(Exception):
        import_from_csv("beat", "time", "time\n1\n2\n3\n4\n5\ninf")

    assert beat_tlui.timeline.beats_in_measure == [4, 1]
    assert [
        (
            beat.metric_position.measure,
            beat.metric_position.beat,
            beat.is_first_in_measure,
        )
        for beat in beat_tlui.timeline
    ] == [(1, 1, True), (1, 2, False), (1, 3, False), (1, 4, False), (2, 1, True)]


# Guards against the import going quadratic again: when it recalculated
# measures for every row, 1000 beats took about 50 s.
@pytest.mark.timeout(10)
def test_import_many_beats_from_csv(beat_tlui, tilia_state):
    tilia_state.set_duration(1000, scale_timelines="no")
    data = "time\n" + "\n".join(str(i) for i in range(1000))

    with undoable():
        success, errors = import_from_csv("beat", "time", data)

    assert success
    assert errors == []
    assert len(beat_tlui) == 1000
