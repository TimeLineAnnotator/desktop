from __future__ import annotations

from math import isclose

from tilia.requests import Get, get

# Times this close to the media duration count as being at it. Scaling the
# timelines multiplies every time by new_duration / old_duration, and a
# component that ended at the old duration can come out a few ulps past the
# new one (100 * (123.456 / 100) == 123.45600000000002). Components derived
# from it (merged, split, grouped or child units) must still be creatable.
# The tolerance is far below anything audible, so it cannot let a component
# genuinely past the media end through.
_FLOAT_ROUNDING_TOLERANCE = 1e-9


def is_past_media_end(time: float) -> bool:
    limit = get(Get.MEDIA_DURATION)
    return time > limit and not isclose(time, limit, abs_tol=_FLOAT_ROUNDING_TOLERANCE)
