from __future__ import annotations

import itertools
import math
from bisect import bisect, bisect_left
from collections.abc import Iterator
from contextlib import contextmanager
from enum import Enum
from math import isclose
from typing import Any, cast

import tilia.errors
from tilia.requests import Get, LongOperation, Post, get, long_operation, post
from tilia.settings import settings
from tilia.timelines.base.component.pointlike import crop_pointlike
from tilia.timelines.base.metric_position import MetricInterval, MetricPosition
from tilia.timelines.base.timeline import (
    TC,
    Timeline,
    TimelineComponentManager,
    TimelineFlag,
)
from tilia.timelines.beat.components import Beat
from tilia.timelines.beat.validators import validate_integer_list
from tilia.timelines.component_kinds import ComponentKind


class BeatTLComponentManager(TimelineComponentManager):
    def __init__(self, timeline: BeatTimeline):
        super().__init__(timeline, [ComponentKind.BEAT])
        self.timeline = cast(BeatTimeline, self.timeline)
        self.compute_is_first_in_measure = True
        self.compute_metric_fraction_dict = True

    @contextmanager
    def suppressing_is_first_in_measure(self) -> Iterator[bool]:
        """
        Suppress per-beat measure recomputation for the duration of the block.

        Yields the value the flag had on entry, so a caller can tell whether it
        owns the recomputation or an outer block will do it once at the end.
        Restoring that value rather than a literal True is what keeps nested
        blocks correct; the try/finally keeps a raising body from leaving the
        flag off for the rest of the timeline's life, which would silently stop
        every beat created afterwards from getting any measure data.
        """
        was_computing = self.compute_is_first_in_measure
        self.compute_is_first_in_measure = False
        try:
            yield was_computing
        finally:
            self.compute_is_first_in_measure = was_computing

    @property
    def beat_times(self):
        return {b.time for b in self._components}

    def update_is_first_in_measure_of_subsequent_beats(self, start_index):
        # Set is_first_in_measure directly instead of routing through
        # set_component_data: at N=5000 a middle-insert flips ~N/2 beats,
        # and each set_component_data fires Post.TIMELINE_COMPONENT_SET_DATA_DONE,
        # which the UI translates into a per-beat
        # `update_is_first_in_measure` cascade. Callers of this method
        # already follow up with Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE,
        # which drives a single bulk UI pass — so the per-set posts were
        # pure duplicate work.
        #
        # Direct assignment is safe because:
        # - `is_first_in_measure` isn't in `Beat.SERIALIZABLE`, so the
        #   component hash doesn't depend on it.
        # - `metric_position` doesn't read it, so the metric_fraction
        #   dicts can't go stale.
        # - The undo/redo snapshot doesn't capture it either; it's
        #   recomputed via this same method on restore.
        beats_that_start_measure = self.timeline.beats_that_start_measures_set
        for i, beat in enumerate(self.timeline[start_index:]):
            is_first_in_measure = start_index + i in beats_that_start_measure
            if is_first_in_measure != beat.is_first_in_measure:
                beat.is_first_in_measure = is_first_in_measure

    def create_component(
        self, kind: ComponentKind, timeline, id, *args, **kwargs
    ) -> tuple[bool, TC | None, str]:
        success, beat, reason = super().create_component(
            kind, timeline, id, *args, **kwargs
        )

        if success:
            if self.compute_is_first_in_measure:
                # get_beat_index works before recalculate_measures (just a
                # bisect on times), so we can compute the insertion index
                # first and use it to scope the recalc to beats[K:].
                new_beat_index = self.timeline.get_beat_index(beat)
                self.timeline.recalculate_measures(start_index=new_beat_index)
                beat.is_first_in_measure = self.timeline.is_first_in_measure(beat)
                self.update_is_first_in_measure_of_subsequent_beats(new_beat_index + 1)
                post(
                    Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE,
                    self.timeline.id,
                    new_beat_index,
                )

        return success, beat, reason

    def _validate_component_creation(
        self,
        _: ComponentKind,
        time: float,
        *args,
        **kwargs,
    ):
        return Beat.validate_creation(time, self.beat_times)

    def delete_component(self, component: TC) -> None:
        component_idx = self.timeline.get_beat_index(component)
        super().delete_component(component)
        if self.compute_is_first_in_measure:
            self.update_is_first_in_measure_of_subsequent_beats(component_idx - 1)

    def set_component_data(self, id: int, attr: str, value: Any):
        value, success = super().set_component_data(id, attr, value)
        if success and self.compute_metric_fraction_dict:
            self.timeline.update_metric_fraction_dicts()
        return value, success

    def update_component_order(self, component: TC):
        super().update_component_order(component)
        for component in self:
            self.update_component_is_first_in_measure(component)

    def update_component_is_first_in_measure(self, component):
        component.is_first_in_measure = self.timeline.is_first_in_measure(component)

    def get_beats_in_measure(self, measure_index: int) -> list[Beat] | None:
        if self.timeline is None:
            raise ValueError("self.timeline is None.")

        beats = self.get_components().copy()
        measure_start = self.timeline.beats_that_start_measures[measure_index]
        measure_end = self.timeline.beats_that_start_measures[measure_index + 1]
        return beats[measure_start:measure_end]

    def distribute_beats(self, measure_index: int) -> None:
        if self.timeline is None:
            raise ValueError("self.timeline is None.")

        if measure_index == self.timeline.measure_count - 1:
            tilia.errors.display(tilia.errors.BEAT_DISTRIBUTION_ERROR)
            return

        beats_in_measure = self.get_beats_in_measure(measure_index)

        measure_start_time = beats_in_measure[0].time
        next_measure_start_index = self.timeline.get_beat_index(beats_in_measure[-1])
        measure_end_time = self.get_components()[next_measure_start_index + 1].time
        interval = (measure_end_time - measure_start_time) / len(beats_in_measure)

        for index, beat in enumerate(beats_in_measure):
            self.set_component_data(
                beat.id, "time", measure_start_time + index * interval
            )

    def scale(self, factor: float) -> None:
        # Order, indices, and metric positions are unaffected by uniform
        # positive scaling, so the only stale state is the time-keyed
        # metric_fraction dicts. Skip per-beat side-effects of calling
        # set_component_data and rebuild once.
        for beat in self._components:
            beat.time *= factor
            beat.update_hash()
        self.timeline.update_metric_fraction_dicts()

    def crop(self, length: float) -> None:
        # As in BeatTimeline.delete_components: recompute once, after every
        # beat past the end is gone. Otherwise beats_in_measure, measure_numbers
        # and the metric data keep describing the deleted beats until the next
        # beat edit, and undo records them so.
        with self.suppressing_is_first_in_measure() as was_computing:
            crop_pointlike(self, length)
        if not was_computing:
            return
        self.timeline.recalculate_measures()
        self.update_is_first_in_measure_of_subsequent_beats(0)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.timeline.id, 0)

    def clear(self):
        with self.suppressing_is_first_in_measure():
            for component in self._components.copy():
                self.delete_component(component)
        # As in BeatTimeline.delete_components: the measures of deleted beats go.
        self.timeline.recalculate_measures()

    def deserialize_components(self, serialized_components: dict[int, dict[str]]):
        # Storing these attributes so we can restore them below.
        beats_in_measure = self.timeline.beats_in_measure.copy()
        measure_numbers = self.timeline.measure_numbers.copy()
        measures_to_force_display = self.timeline.measures_to_force_display.copy()

        with self.suppressing_is_first_in_measure():
            # This call will change the attributes above.
            super().deserialize_components(serialized_components)

            # But we restore them here.
            self.timeline.set_data("measure_numbers", measure_numbers)
            self.timeline.set_data("beats_in_measure", beats_in_measure)
            self.timeline.set_data(
                "measures_to_force_display", measures_to_force_display
            )

        self.timeline.recalculate_measures()
        # Files saved by earlier versions can hold duplicate or out-of-range
        # indices.
        self.timeline.measures_to_force_display = [
            i
            for i in dict.fromkeys(self.timeline.measures_to_force_display)
            if 0 <= i < self.timeline.measure_count
        ]
        post(Post.BEAT_TIMELINE_COMPONENTS_DESERIALIZED, self.timeline.id)

    def restore_state(self, prev_state: dict):
        self.timeline.clear_cached_metric_positions()
        with self.suppressing_is_first_in_measure():
            super().restore_state(prev_state)
        self.timeline.recalculate_measures()
        self.update_is_first_in_measure_of_subsequent_beats(0)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.timeline.id, 0)


class BeatTimeline(Timeline):
    SERIALIZABLE = [
        "beat_pattern",
        "measure_numbers",  # order matters, m. ns. need to be restored
        "beats_in_measure",  # before beats in measure
        "measures_to_force_display",
        "height",
        "is_visible",
        "name",
        "ordinal",
    ]

    COMPONENT_MANAGER_CLASS = BeatTLComponentManager
    FLAGS = [TimelineFlag.COMPONENTS_COPYABLE, TimelineFlag.COMPONENTS_IMPORTABLE]

    def __init__(
        self,
        beat_pattern: list[int] = None,
        name: str = "",
        height: int | None = None,
        beats_in_measure: list[int] | None = None,
        measure_numbers: list[int] | None = None,
        measures_to_force_display: list[int] | None = None,
        **kwargs,
    ):
        super().__init__(
            name=name,
            height=height,
            **kwargs,
        )

        self.validators = self.validators | {
            "beat_pattern": validate_integer_list,
            "beats_in_measure": validate_integer_list,
            "measure_numbers": validate_integer_list,
            "measures_to_force_display": validate_integer_list,
        }

        self.beat_pattern = beat_pattern or [4]
        self._beats_in_measure = beats_in_measure or []
        self._measure_numbers = measure_numbers or []
        self.measures_to_force_display = measures_to_force_display or []

    @property
    def default_height(self):
        return settings.get("beat_timeline", "default_height")

    @property
    def display_measure_number_period(self):
        return settings.get("beat_timeline", "display_measure_periodicity")

    @property
    def beats_in_measure(self):
        return self._beats_in_measure

    @beats_in_measure.setter
    def beats_in_measure(self, value):
        self._beats_in_measure = value
        self.recalculate_measures()
        self.component_manager.update_is_first_in_measure_of_subsequent_beats(0)

    @property
    def measure_numbers(self):
        return self._measure_numbers

    @measure_numbers.setter
    def measure_numbers(self, value):
        self._measure_numbers = value
        # The beats' metric positions, and the dicts built from them, hold the
        # numbers. While the lists don't cover the beats yet, as while a state is
        # restored or a file loaded, setting beats_in_measure rebuilds them.
        self.clear_cached_metric_positions()
        if len(value) >= len(self._beats_in_measure) and sum(
            self._beats_in_measure
        ) == len(self):
            self.update_beats_that_start_measures()

    def should_display_measure_number(self, measure_index):
        # this is a cheap workaround to deal with pickup measures
        # we should implement a more robust solution
        display_index = (
            measure_index if 0 not in self.measure_numbers else measure_index - 1
        )
        return (
            measure_index in self.measures_to_force_display
            or display_index % self.display_measure_number_period == 0
        )

    @property
    def measure_count(self):
        return len(self.beats_in_measure)

    @property
    def numbers_of_measures(self) -> list[int]:
        # A hand-edited or buggy file can have more numbers than measures.
        return self.measure_numbers[: self.measure_count]

    def get_time_by_measure(
        self, number: int, fraction: float = 0, is_segment_end: bool = False
    ) -> list[float]:
        """
        Returns the times at `fraction` (0 to 1, counted in beats) of each
        measure numbered `number`: one time per pass through it, in time order.
        Between two beats, the time is interpolated. A fraction that, rounded to
        3 decimals, is a beat's (0.333 of three beats) gives that beat's time.

        Fraction 1 gives the next measure's start if that measure is numbered
        `number + 1`, and no time otherwise. The last beat lasts as long as the
        gap before it, up to the media's end, and the last measure never ends
        before that beat.

        `is_segment_end` should be set to `True` on the end of any segment-like
        components. Fraction 1 then gives where the measure ends, whatever
        follows it, and fraction 0 also gives where each pass of the measure
        numbered just below `number` ends.
        """

        if not self.measure_count:
            raise ValueError("No beats in timeline. Can't get time.")

        if not (0 <= fraction <= 1.0):
            tilia.errors.display(tilia.errors.INVALID_MEASURE_FRACTION, fraction)
            return []

        beats = self.components
        measure_indices = [
            i for i, n in enumerate(self.numbers_of_measures) if n == number
        ]
        times = [
            time
            for i in measure_indices
            if (time := self._get_time_in_measure(beats, i, fraction, is_segment_end))
            is not None
        ]
        if (
            is_segment_end
            and measure_indices
            and round(number + fraction, 3) == round(number, 3)
        ):
            times += self._get_ends_of_measures_before(beats, number)

        times = sorted(times)
        times = [
            time
            for i, time in enumerate(times)
            if i == 0 or not isclose(time, times[i - 1])
        ]

        if not is_segment_end:
            # get_metric_fraction_by_time interpolates between these times.
            # Interpolated end times aren't stored: an end point on a downbeat
            # belongs to the measure before it.
            metric_fraction = round(number + fraction, 3)
            for time in times:
                self.time_to_metric_fraction[time] = metric_fraction
            self.__sort_time_to_metric()
        return times

    def _get_time_in_measure(
        self,
        beats: list[Beat],
        measure_index: int,
        fraction: float,
        is_segment_end: bool,
    ) -> float | None:
        number = self.measure_numbers[measure_index]
        beat_count = self.beats_in_measure[measure_index]
        first = self.beats_that_start_measures[measure_index]

        beat = self._get_beat_at_fraction(number, fraction, beat_count)
        if beat == beat_count:
            if is_segment_end:
                return self._get_measure_end(beats, measure_index)
            next_index = measure_index + 1
            if (
                next_index < self.measure_count
                and self.measure_numbers[next_index] == number + 1
            ):
                return beats[first + beat_count].time
            return None
        if beat is not None:
            return beats[first + beat].time

        position = fraction * beat_count
        k = int(position)  # below beat_count: a fraction this close to 1 is at 1
        start = beats[first + k].time
        if k + 1 < beat_count:
            end = beats[first + k + 1].time
        else:
            end = self._get_measure_end(beats, measure_index)
            if end is None:
                return None
        return start + (position - k) * (end - start)

    @staticmethod
    def _get_beat_at_fraction(
        number: int, fraction: float, beat_count: int
    ) -> int | None:
        """
        The index in its measure of the beat at `fraction`, `beat_count` for
        fraction 1, or None between beats. Compared at 3 decimals, so that 0.333
        is the second of three beats.
        """
        target = round(number + fraction, 3)
        if target == number + 1:
            return beat_count
        for k in range(beat_count):
            if target == round(number + k / beat_count, 3):
                return k
        return None

    def _get_measure_end(self, beats: list[Beat], measure_index: int) -> float | None:
        """
        The next measure's start. The last measure ends where its last beat does:
        that beat lasts as long as the gap before it, and stops at the media's
        end if that comes sooner, but never before the beat itself, so that times
        never run backwards. A timeline with one beat has no gap to measure it by.
        """
        if measure_index + 1 < self.measure_count:
            return beats[self.beats_that_start_measures[measure_index + 1]].time
        if len(beats) < 2:
            return None
        last_beat = beats[-1].time
        end = last_beat + (last_beat - beats[-2].time)
        return max(last_beat, min(end, get(Get.MEDIA_DURATION)))

    def _get_ends_of_measures_before(
        self, beats: list[Beat], number: int
    ) -> list[float]:
        """Where each pass of the measure numbered just below `number` ends."""
        numbers_below = [n for n in self.numbers_of_measures if n < number]
        if not numbers_below:
            return []
        number_before = max(numbers_below)
        return [
            end
            for i, n in enumerate(self.numbers_of_measures)
            if n == number_before
            and (end := self._get_measure_end(beats, i)) is not None
        ]

    @staticmethod
    def _get_nearest_index(times: list[float], time: float) -> int:
        """The index of the time in `times` nearest to `time`, the earlier on ties."""
        idx = bisect(times, time)
        if idx == 0:
            return 0
        if idx == len(times):
            return len(times) - 1
        if abs(time - times[idx - 1]) <= abs(time - times[idx]):
            return idx - 1
        return idx

    def get_nearest_beat_index(self, time: float) -> int | None:
        beats = self.components
        if not beats:
            return None
        return self._get_nearest_index([beat.time for beat in beats], time)

    def get_nearest_beat_end_index(self, time: float) -> int | None:
        """
        The number of beats that end at or before the beat boundary nearest to
        `time`. Boundaries are where beats start plus where the last beat ends,
        so a time at the media's end counts every beat. A last beat at or past
        the media's end has no length, so there is no boundary after it.
        """
        beats = self.components
        if not beats:
            return None
        times = [beat.time for beat in beats]
        last_end = self._get_measure_end(beats, self.measure_count - 1)
        if last_end is None:
            # A lone beat has no gap to measure it by: it lasts to the media's end.
            last_end = max(beats[0].time, get(Get.MEDIA_DURATION))
        if last_end > times[-1]:
            times.append(last_end)
        return self._get_nearest_index(times, time)

    def _get_end_of_last_beat(self) -> tuple[int, int, int]:
        """
        Measure index, index in measure and beat count of that measure for the
        point where the last beat ends.
        """
        measure_index, index_in_measure = self.get_measure_index(len(self) - 1)
        beat_count = self.beats_in_measure[measure_index]
        if measure_index == self.measure_count - 1:
            # An incomplete last measure, e.g. a lone final downbeat, ends
            # inside itself rather than at the next measure.
            beat_count = max(beat_count, self._get_expected_beats_in_last_measure())
        if index_in_measure + 1 < beat_count:
            return measure_index, index_in_measure + 1, beat_count
        return measure_index + 1, 0, beat_count

    def get_end_metric_position(
        self, time: float, start: float
    ) -> MetricPosition | None:
        """
        The metric position at which a segment from `start` to `time` ends:
        where the last beat before it ends, not where the next beat starts. They
        differ when the next beat is a repeat target. A segment ending at a
        repeat sign after measure 16 then ends at 17.1, just as one ending on the
        downbeat of measure 17 does, rather than at the measure the repeat jumps
        back to. A segment too short to reach past the beat boundary nearest
        its start, including one after the last beat, ends where it starts.
        """
        index = self.get_nearest_beat_end_index(time)
        if index is None:
            return None
        beats = self.components
        start_index = self.get_nearest_beat_index(start)
        if index <= self.get_nearest_beat_end_index(start):
            return beats[start_index].metric_position

        previous = beats[index - 1].metric_position
        if index < len(beats):
            position = beats[index].metric_position
            if position.beat > 1 or position.measure > previous.measure:
                return position
        else:
            _, index_in_measure, beat_count = self._get_end_of_last_beat()
            if index_in_measure:
                return MetricPosition(
                    previous.measure, index_in_measure + 1, beat_count
                )
        # The end of a measure not followed by one with a higher number.
        return MetricPosition(previous.measure + 1, 1, previous.measure_beat_count)

    def _get_unfolded_position(self, beat_end_index: int) -> MetricPosition:
        """
        The metric position after `beat_end_index` beats, with measures numbered
        in the order they are played.
        """
        if beat_end_index == len(self):
            measure_index, index_in_measure, beat_count = self._get_end_of_last_beat()
        else:
            measure_index, index_in_measure = self.get_measure_index(beat_end_index)
            beat_count = self.beats_in_measure[measure_index]
        return MetricPosition(measure_index + 1, index_in_measure + 1, beat_count)

    def get_metric_interval(self, start: float, end: float) -> MetricInterval | None:
        """
        The metric length of the segment from `start` to `end`, counted along
        the beat grid as it is played: from the beat nearest `start` to the beat
        boundary nearest `end`. A repeated passage counts once for each pass, so
        the length is never negative, whatever the measure numbers.
        """
        start_index = self.get_nearest_beat_index(start)
        if start_index is None:
            return None
        end_index = self.get_nearest_beat_end_index(end)
        if end_index <= self.get_nearest_beat_end_index(start):
            # Too short to reach past the boundary nearest its start: empty.
            end_index = start_index
        return self._get_unfolded_position(end_index) - self._get_unfolded_position(
            start_index
        )

    def get_metric_fraction_by_time(self, time: float) -> float:
        if mf := self.time_to_metric_fraction.get(time):
            return mf
        times = list(self.time_to_metric_fraction.keys())
        metric_fraction = list(self.time_to_metric_fraction.values())
        idx = bisect(times, time)
        if idx == 0:
            if len(times):
                return metric_fraction[0]
            return 0
        if idx == len(times) or metric_fraction[idx] < metric_fraction[idx - 1]:
            return metric_fraction[idx - 1]
        return (time - times[idx - 1]) / (times[idx] - times[idx - 1]) * (
            metric_fraction[idx] - metric_fraction[idx - 1]
        ) + metric_fraction[idx - 1]

    def is_first_in_measure(self, beat):
        return self.get_beat_index(beat) in self.beats_that_start_measures_set

    def clear_cached_metric_positions(self, start_index: int = 0) -> None:
        # When start_index > 0, only invalidate caches for beats[start_index:].
        # Upstream beats keep their cached positions because they're unaffected
        # by a downstream structural change (e.g. a middle insert at K only
        # shifts beats[K:] in their measures; beats[:K] keep their old measure
        # / beat-in-measure / beat-count).
        if start_index <= 0:
            for beat in self:
                beat.clear_cached_metric_position()
        else:
            for beat in self.components[start_index:]:
                beat.clear_cached_metric_position()

    def recalculate_measures(self, start_index: int = 0) -> None:
        beat_delta = (len(self)) - sum(self.beats_in_measure)
        if beat_delta > 0:
            self.extend_beats_in_measure(beat_delta)
            self.extend_measure_numbers()
        elif beat_delta < 0:
            self.reduce_beats_in_measure(-beat_delta)
            self.reduce_measure_numbers()

        if start_index > 0 and self.beats_in_measure:
            # Adding one beat changes the beat count of the last measure only,
            # and with it the metric position of every beat already in that
            # measure, including those before start_index.
            last_measure_start = len(self) - self.beats_in_measure[-1]
            start_index = min(start_index, last_measure_start)

        self.clear_cached_metric_positions(start_index)
        self.update_beats_that_start_measures(start_index)

    @staticmethod
    def get_extension_from_beat_pattern(
        beat_pattern: list[int],
        amount: int,
        start_index: int = 0,
        beats_on_starting_measure: int = 0,
    ) -> list[int]:
        if amount == 0:
            return []

        if start_index < 0:
            raise ValueError(f"Start index must be a positive value. Got {start_index}")

        beat_pattern_cycle = itertools.cycle(beat_pattern)

        # iterate up to start index
        for _ in range(start_index):
            next(beat_pattern_cycle)

        if beats_on_starting_measure:
            beats = next(beat_pattern_cycle)
            if beats_on_starting_measure < beats:
                diff = beats - beats_on_starting_measure
                extension = [min(diff, amount)]
                remaining_beats = amount - diff
            else:
                # A measure may hold more beats than the beat pattern
                # prescribes for it, as "Set amount in measure" sets an
                # arbitrary amount. There is nothing left to fill in that
                # case, so the extension starts a new measure.
                extension = []
                remaining_beats = amount
        else:
            extension = []
            remaining_beats = amount

        if remaining_beats > 0:
            for beats in beat_pattern_cycle:
                if remaining_beats > beats:
                    remaining_beats -= beats
                    extension.append(beats)
                else:
                    extension.append(remaining_beats)
                    break

        return extension

    def _get_beats_in_measure_extension(self, amount: int):
        if not self.beat_pattern:
            raise ValueError("Beat pattern is empty, can't get measure extension.")

        if self.beats_in_measure:
            beats_on_starting_measure = self.beats_in_measure[-1]
            start_index = (
                self.measure_count % len(self.beat_pattern) - 1
            ) % self.measure_count

            if start_index == -1 and beats_on_starting_measure == self.beat_pattern[-1]:
                beats_on_starting_measure = 0
                start_index = 0
        else:
            beats_on_starting_measure = 0
            start_index = 0

        return self.get_extension_from_beat_pattern(
            self.beat_pattern,
            amount,
            start_index=start_index,
            beats_on_starting_measure=beats_on_starting_measure,
        )

    def _get_expected_beats_in_last_measure(self) -> int:
        """How many beats the beat pattern gives the last measure."""
        if not self.beat_pattern:  # possible in a hand-edited file
            return 0
        return self.beat_pattern[(self.measure_count % len(self.beat_pattern)) - 1]

    def extend_beats_in_measure(self, amount: int) -> None:
        extension = self._get_beats_in_measure_extension(amount)

        if not self._beats_in_measure:
            self._beats_in_measure += extension
            return

        is_last_measure_complete = (
            self._beats_in_measure[-1] >= self._get_expected_beats_in_last_measure()
        )

        if is_last_measure_complete:
            self._beats_in_measure += extension
        else:
            self._beats_in_measure[-1] += extension[0]
            self._beats_in_measure += extension[1:]

    def reduce_beats_in_measure(self, amount: int) -> None:
        remaining_beats = amount
        for beats_in_measure in reversed(self._beats_in_measure):
            if beats_in_measure < remaining_beats:
                self._beats_in_measure.pop(-1)
                remaining_beats -= beats_in_measure
            elif beats_in_measure > remaining_beats:
                self._beats_in_measure[-1] -= remaining_beats
                break
            else:
                self._beats_in_measure.pop(-1)
                break

    def extend_measure_numbers(self):
        extra_measure_count = len(self.beats_in_measure) - len(self.measure_numbers)

        for _ in range(extra_measure_count):
            if not self.measure_numbers:
                self.measure_numbers.append(1)
            else:
                self.measure_numbers.append(self.measure_numbers[-1] + 1)

    def reduce_measure_numbers(self):
        extra_measure_count = len(self.measure_numbers) - len(self.beats_in_measure)
        if not extra_measure_count:
            return
        self._measure_numbers = self._measure_numbers[:-extra_measure_count]
        # measures_to_force_display is not sorted, so every index has to be
        # checked, not just the ones at the end of the list.
        self.measures_to_force_display = [
            i for i in self.measures_to_force_display if i < self.measure_count
        ]

    def update_beats_that_start_measures(self, start_index: int = 0) -> None:
        # noinspection PyAttributeOutsideInit
        self.beats_that_start_measures = [0] + list(
            itertools.accumulate(self.beats_in_measure[:-1])
        )
        self.beats_that_start_measures_set = set(self.beats_that_start_measures)
        self.update_metric_fraction_dicts(start_index)

    def update_metric_fraction_dicts(self, start_index: int = 0) -> None:
        # Two-pointer pass over components: walk btsm in parallel with
        # beat-index enumeration so we never need a bisect per beat. Populate
        # `_cached_metric_position` inline — when start_index == 0 the caches
        # have just been cleared by `recalculate_measures`, and when
        # start_index > 0 only beats[start_index:] were invalidated, so the
        # values we compute here are exactly what `metric_position` would
        # lazily produce.
        #
        # When start_index > 0, we incrementally update the three dicts:
        # upstream beats (0..start_index-1) keep their entries untouched
        # because their metric_position is unchanged. Only entries for
        # beats[start_index:] are removed and re-added with their new
        # positions. This is the load-bearing optimization for end-insert
        # (where start_index == len(components) - 1, so almost no work).
        components = self.components
        if not components:
            self.metric_fraction_to_beat_dict = {}
            self.metric_fraction_to_time = {}
            self.time_to_metric_fraction = {}
            return

        btsm = self.beats_that_start_measures
        measure_numbers = self.measure_numbers
        beats_in_measure = self.beats_in_measure
        btsm_count = len(btsm)

        if start_index <= 0 or not self.metric_fraction_to_beat_dict:
            # Full rebuild.
            metric_fraction_to_beat_dict: dict[float, list[Beat]] = {}
            metric_fraction_to_time: dict[float, list[float]] = {}
            time_to_metric_fraction: dict[float, float] = {}
            loop_start = 0
            measure_index = 0
        else:
            # Incremental: keep upstream entries; remove stale entries for
            # beats[start_index:] (their old metric_fractions are looked up
            # via time_to_metric_fraction, then we filter beat-id-matched
            # entries out of the list-valued dicts).
            metric_fraction_to_beat_dict = self.metric_fraction_to_beat_dict
            metric_fraction_to_time = self.metric_fraction_to_time
            time_to_metric_fraction = self.time_to_metric_fraction

            stale_beats = components[start_index:]
            stale_beat_ids = {id(b) for b in stale_beats}
            stale_fractions: set[float] = set()
            for beat in stale_beats:
                old_fraction = time_to_metric_fraction.pop(beat.time, None)
                if old_fraction is not None:
                    stale_fractions.add(old_fraction)

            for fraction in stale_fractions:
                beat_list = metric_fraction_to_beat_dict[fraction]
                kept = [b for b in beat_list if id(b) not in stale_beat_ids]
                if kept:
                    metric_fraction_to_beat_dict[fraction] = kept
                    metric_fraction_to_time[fraction] = [b.time for b in kept]
                else:
                    del metric_fraction_to_beat_dict[fraction]
                    del metric_fraction_to_time[fraction]

            loop_start = start_index
            measure_index = bisect(btsm, start_index) - 1
            if measure_index < 0:
                measure_index = 0

        next_measure_start = (
            btsm[measure_index + 1] if measure_index + 1 < btsm_count else math.inf
        )

        for beat_index in range(loop_start, len(components)):
            beat = components[beat_index]
            while beat_index >= next_measure_start:
                measure_index += 1
                next_measure_start = (
                    btsm[measure_index + 1]
                    if measure_index + 1 < btsm_count
                    else math.inf
                )

            beat_in_measure = beat_index - btsm[measure_index] + 1
            beat_count_in_measure = beats_in_measure[measure_index]
            measure_number = measure_numbers[measure_index]

            beat._cached_metric_position = MetricPosition(
                measure_number, beat_in_measure, beat_count_in_measure
            )

            metric_fraction = round(
                measure_number + (beat_in_measure - 1) / beat_count_in_measure,
                3,
            )
            if metric_fraction in metric_fraction_to_beat_dict:
                metric_fraction_to_beat_dict[metric_fraction].append(beat)
                metric_fraction_to_time[metric_fraction].append(beat.time)
            else:
                metric_fraction_to_beat_dict[metric_fraction] = [beat]
                metric_fraction_to_time[metric_fraction] = [beat.time]
            time_to_metric_fraction[beat.time] = metric_fraction

        # measure_numbers can be non-monotonic (pickup measures number their
        # entries arbitrarily, e.g. [1, 3, 0, 2, 4, 5]), so dict insertion
        # order does not necessarily match sorted-key order. Reorder before
        # publishing so downstream consumers (which iterate keys via
        # list(...keys()) / bisect) see sorted state.
        self.metric_fraction_to_beat_dict = {
            k: metric_fraction_to_beat_dict[k]
            for k in sorted(metric_fraction_to_beat_dict)
        }
        self.metric_fraction_to_time = {
            k: metric_fraction_to_time[k] for k in sorted(metric_fraction_to_time)
        }
        self.time_to_metric_fraction = {
            k: time_to_metric_fraction[k] for k in sorted(time_to_metric_fraction)
        }

    def __sort_metric_to_beat(self) -> None:
        self.metric_fraction_to_beat_dict = {
            k: self.metric_fraction_to_beat_dict[k]
            for k in sorted(self.metric_fraction_to_beat_dict.keys())
        }

    def __sort_metric_to_time(self) -> None:
        self.metric_fraction_to_time = {
            k: self.metric_fraction_to_time[k]
            for k in sorted(self.metric_fraction_to_time.keys())
        }

    def __sort_time_to_metric(self) -> None:
        self.time_to_metric_fraction = {
            k: self.time_to_metric_fraction[k]
            for k in sorted(self.time_to_metric_fraction.keys())
        }

    def get_measure_index(self, beat_index: int) -> tuple[int, int]:
        btsm = self.beats_that_start_measures
        idx = bisect(btsm, beat_index) - 1
        if idx < 0:
            raise ValueError(f'No beat with index "{beat_index}" at {self}.')
        # Beats past the start of the last measure count on from it.
        return idx, beat_index - btsm[idx]

    def get_beat_index(self, beat: Beat) -> int:
        return bisect_left(
            self.component_manager._components, beat.time, key=lambda b: b.time
        )

    def propagate_measure_number_change(self, start_index: int):
        for j in range(len(self.measure_numbers[start_index + 1 :])):
            propagate_index = j + start_index + 1
            if propagate_index in self.measures_to_force_display:
                break
            else:
                self.measure_numbers[propagate_index] = (
                    self.measure_numbers[propagate_index - 1] + 1
                )

    def set_measure_number(self, measure_index: int, number: int) -> None:
        self.clear_cached_metric_positions()
        self.measure_numbers[measure_index] = number
        self.propagate_measure_number_change(measure_index)
        if not number == 0:
            self.force_display_measure_number(measure_index)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.id, measure_index)
        self.update_metric_fraction_dicts()

    def reset_measure_number(self, measure_index: int) -> None:
        self.clear_cached_metric_positions()
        if measure_index == 0:
            self.measure_numbers[0] = 1
        else:
            self.measure_numbers[measure_index] = (
                self.measure_numbers[measure_index - 1] + 1
            )
        self.propagate_measure_number_change(measure_index)
        self.update_metric_fraction_dicts()

        try:
            self.unforce_display_measure_number(measure_index)
        except ValueError:
            pass

    def force_display_measure_number(self, measure_index: int) -> None:
        self.clear_cached_metric_positions()
        if measure_index not in self.measures_to_force_display:
            self.measures_to_force_display.append(measure_index)

    def unforce_display_measure_number(self, measure_index: int) -> None:
        self.clear_cached_metric_positions()
        self.measures_to_force_display.remove(measure_index)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.id, measure_index)

    def set_beat_amount_in_measure(self, measure_index: int, beat_amount: int) -> None:
        self.clear_cached_metric_positions()
        new_beats_in_measure = self.beats_in_measure.copy()
        new_beats_in_measure[measure_index] = beat_amount
        self.set_data("beats_in_measure", new_beats_in_measure)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.id, measure_index)

    def distribute_beats(self, measure_index: int) -> None:
        self.component_manager.distribute_beats(measure_index)

    def delete_components(self, components: list[TC]) -> None:
        self._validate_delete_components(components)

        component_manager = self.component_manager
        with component_manager.suppressing_is_first_in_measure() as was_computing:
            for component in list(reversed(components)):
                component_manager.delete_component(component)

        if not was_computing:
            # BeatTLComponentManager.restore_state, reached on every undo and
            # redo, suppresses recomputation across a whole delete-then-create
            # pass and recomputes once at the end. Recomputing here would make
            # every beat it re-creates afterwards sweep the whole timeline.
            return

        # Unconditional, including when the timeline is now empty: otherwise it
        # keeps a beats_in_measure / measure_numbers describing beats that no
        # longer exist, and the UI keeps their labels.
        self.recalculate_measures()
        component_manager.update_is_first_in_measure_of_subsequent_beats(0)
        post(Post.BEAT_TIMELINE_MEASURE_NUMBER_CHANGE_DONE, self.id, 0)

    class FillMethod(Enum):
        BY_AMOUNT = 0
        BY_INTERVAL = 1

    @long_operation("Creating beats...")
    def fill_with_beats(self, method: BeatTimeline.FillMethod, value: int | float):
        duration = get(Get.MEDIA_DURATION)
        # only compute at end
        with self.component_manager.suppressing_is_first_in_measure():
            if method == BeatTimeline.FillMethod.BY_AMOUNT:
                total = int(value)
                for i in range(total):
                    self.create_component(ComponentKind.BEAT, i * duration / value)
                    post(Post.LONG_OPERATION, LongOperation.PROGRESS, i + 1, total)
            elif method == BeatTimeline.FillMethod.BY_INTERVAL:
                total = math.floor(duration / value)
                for i in range(total):
                    self.create_component(ComponentKind.BEAT, i * value)
                    post(Post.LONG_OPERATION, LongOperation.PROGRESS, i + 1, total)

        self.recalculate_measures()
        self.component_manager.update_is_first_in_measure_of_subsequent_beats(0)

    def add_measure_zero(self, fraction_of_measure_one: float) -> tuple[bool, str]:
        if self.measure_count < 2:
            return (
                False,
                "Timeline has less than two measures. Cannot estimate measure zero duration.",
            )

        # The first two measures, whatever their numbers: the new measure goes
        # before the first, and is estimated from how long the first lasts.
        first_start, second_start = (
            self[i].time for i in self.beats_that_start_measures[:2]
        )

        measure_zero_duration = (second_start - first_start) * fraction_of_measure_one
        measure_zero_start = first_start - measure_zero_duration
        if measure_zero_start < 0:
            return (
                False,
                "There is not enough available space before the first measure.",
            )

        self.create_component(ComponentKind.BEAT, measure_zero_start)

        self.set_measure_number(0, 0)
        self.set_beat_amount_in_measure(0, 1)

        return True, ""
