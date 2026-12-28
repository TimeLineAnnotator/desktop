from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from math import isclose

import tilia.constants
from tilia.requests import Get, get

_restoring_depth = 0

# Times this close to the media duration count as being at it. Scaling the
# timelines multiplies every time by new_duration / old_duration, and a
# component that ended at the old duration can come out a few ulps past the
# new one (100 * (123.456 / 100) == 123.45600000000002). Components derived
# from it (merged, split, grouped or child units) must still be creatable.
# The tolerance is far below anything audible, so it cannot let a component
# genuinely past the media end through.
_FLOAT_ROUNDING_TOLERANCE = 1e-9


@contextmanager
def restoring_components() -> Iterator[None]:
    """
    Lets components rebuilt from saved or recorded state end up to
    DURATION_JITTER_TOLERANCE past the media duration.

    Opening a file loads its media in "keep" mode (#453): when the player
    reports a slightly shorter duration (YouTube does so asynchronously),
    only the duration is updated and components at the old end are left
    past it. States saved or recorded afterwards contain those components,
    and rebuilding them must neither clamp nor drop them, as a later report
    may bring the original duration back. Components created otherwise are
    still bound by the media duration itself.
    """
    global _restoring_depth
    _restoring_depth += 1
    try:
        yield
    finally:
        _restoring_depth -= 1


def is_past_media_end(time: float) -> bool:
    limit = get(Get.MEDIA_DURATION)
    if _restoring_depth:
        limit += tilia.constants.DURATION_JITTER_TOLERANCE
    return time > limit and not isclose(time, limit, abs_tol=_FLOAT_ROUNDING_TOLERANCE)
