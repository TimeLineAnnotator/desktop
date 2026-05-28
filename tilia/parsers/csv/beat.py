from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tilia.parsers.csv.base import (
    TiliaCSVReader,
    get_column_not_found_error_message,
    get_params_indices,
)
from tilia.requests import Post, post
from tilia.timelines.beat.timeline import BeatTimeline
from tilia.timelines.component_kinds import ComponentKind


@dataclass
class _BeatRow:
    time: float
    is_first_in_measure: bool
    measure: int | None


def _get_cell(row: list[str], index: int | None) -> str:
    """Returns the cell at `index`, or "" if the column is absent or the row is short."""
    if index is None or index >= len(row):
        return ""
    return row[index]


def _read_rows(
    numbered_rows: Iterable[tuple[int, list[str]]],
    params_to_indices: dict[str, int],
    errors: list[str],
) -> list[_BeatRow]:
    """
    Parses every row of the CSV, given with its line number in the file.
    Rows with a time that isn't a number are left out and reported in
    `errors`; a measure that isn't a number is reported and ignored, but its
    beat is kept. Rows with no values at all are skipped silently.
    """
    rows = []
    for line_number, row in numbered_rows:
        if not any(cell.strip() for cell in row):
            continue

        time_value = _get_cell(row, params_to_indices["time"])
        try:
            time = float(time_value)
        except ValueError:
            errors.append(f"row {line_number} | '{time_value}' is not a valid time")
            continue

        is_first_in_measure = (
            _get_cell(row, params_to_indices.get("is_first_in_measure")).lower()
            == "true"
        )

        measure = None
        measure_value = _get_cell(row, params_to_indices.get("measure"))
        if measure_value != "":
            try:
                measure = int(measure_value)
            except ValueError:
                errors.append(
                    f"row {line_number} | '{measure_value}' is not a valid measure"
                )

        rows.append(_BeatRow(time, is_first_in_measure, measure))

    return rows


def _set_measures(
    timeline: BeatTimeline, rows: list[_BeatRow], is_reading_beats: bool
) -> None:
    if is_reading_beats:
        timeline.beat_pattern = []
    else:
        beats_per_measure = timeline.beat_pattern
        current_bpm_index = 0

    current_beat = 0
    current_measure = 1
    beats_in_measure = []
    measure_numbers = []
    measures_to_force_display = []

    for row in rows:
        if (row.is_first_in_measure and current_beat != 0) or (
            not is_reading_beats
            and current_beat >= beats_per_measure[current_bpm_index]
        ):
            beats_in_measure.append(current_beat)
            measure_numbers.append(current_measure)
            current_beat = 1
            current_measure += 1

            if not is_reading_beats:
                current_bpm_index = (current_bpm_index + 1) % len(beats_per_measure)

        else:
            current_beat += 1

        # measure numbers are considered if is_first_in_measure is true
        # or if is_first_in_measure is not present
        if row.measure is not None and (
            not is_reading_beats or row.is_first_in_measure
        ):
            current_measure = row.measure
            # Every beat of a measure may carry its number.
            if len(measure_numbers) not in measures_to_force_display:
                measures_to_force_display.append(len(measure_numbers))

    beats_in_measure.append(current_beat)
    measure_numbers.append(current_measure)
    timeline.set_data("beat_pattern", beats_in_measure)
    timeline.set_data("measure_numbers", measure_numbers)
    timeline.set_data("measures_to_force_display", measures_to_force_display)


def beats_from_csv(
    timeline: BeatTimeline,
    path: Path,
    file_kwargs: dict[str, Any] | None = None,
    reader_kwargs: dict[str, Any] | None = None,
) -> tuple[bool, list[str]]:
    """
    Create beat in a timeline from times extracted from a csv file.
    Assumes the first row of the file will contain headers.
    At least 'time' should be present.
    'measure' and 'is_first_in_measure' are optional.
    Returns a boolean indicating if the process was successful and
    an array with descriptions of any errors during the process.

    Please ensure 'time' column is sorted (ascending) before input.
    """

    errors = []
    params = ["is_first_in_measure", "measure", "time"]
    optional_params = ["is_first_in_measure", "measure"]

    with TiliaCSVReader(path, file_kwargs, reader_kwargs) as reader:
        params_to_indices = get_params_indices(params, next(reader))

        if "time" not in params_to_indices:
            return False, [get_column_not_found_error_message("time")]

        rows = _read_rows(
            ((reader.line_num, row) for row in reader), params_to_indices, errors
        )

    if not rows:
        # An empty beat pattern would leave the timeline unable to add beats.
        errors.append("No beats to import: no row has a valid time.")
        return False, errors

    if any(param in params_to_indices for param in optional_params):
        times = [row.time for row in rows]
        if times != sorted(times):
            errors.append(
                "Time is not sorted in ascending order. Please sort before importing."
            )
            return False, errors

        _set_measures(
            timeline, rows, is_reading_beats="is_first_in_measure" in params_to_indices
        )

    # Recalculating measures per beat makes the import quadratic in the number
    # of beats, so suppress it and recalculate once at the end, even if a row
    # raises: the beats already created are unusable without measures.
    component_manager = timeline.component_manager
    try:
        with component_manager.suppressing_is_first_in_measure():
            for row in rows:
                component, fail_reason = timeline.create_component(
                    ComponentKind.BEAT, time=row.time
                )
                if not component:
                    errors.append(fail_reason)
    finally:
        timeline.recalculate_measures()
        component_manager.update_is_first_in_measure_of_subsequent_beats(0)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, timeline.id, 0)

    return True, errors
