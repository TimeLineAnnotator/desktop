import re

# What an input for a time accepts while it is typed: the forms
# parse_media_time reads, and the incomplete ones on the way to them.
MEDIA_TIME_PATTERN = r"^\d*(?::\d*(?::\d*)?)?(?:\.\d*)?$"


def format_media_time(audio_time: float | str, decimals: int = 1) -> str:
    # A time before 0 is shown as the same time after 0, with a minus sign.
    sign = "-" if audio_time < 0 else ""
    audio_time = abs(audio_time)
    # Two digits, the point and the fraction.
    seconds_and_fraction = f"{audio_time % 60:.{decimals}f}".zfill(3 + decimals)
    minutes = int(float(audio_time) // 60)
    hours = str(minutes // 60) + ":" if minutes >= 60 else ""
    minutes = str(minutes % 60).zfill(2)
    return f"{sign}{hours}{minutes}:{seconds_and_fraction}"


def format_media_times_apart(time: float, other: float) -> tuple[str, str]:
    """
    Formats two times for a message that compares them, so that unequal
    times never read as equal: with tenths of a second, as format_media_time,
    unless they round to the same tenth (100.04 and 100 both show as
    '01:40.0'), then with as many more decimals as tell them apart, up to
    milliseconds, and past that with the raw seconds as well.
    """
    if time == other:
        return format_media_time(time), format_media_time(other)
    for decimals in (1, 2, 3):
        formatted = format_media_time(time, decimals)
        formatted_other = format_media_time(other, decimals)
        if formatted != formatted_other:
            return formatted, formatted_other
    return f"{formatted} ({time!r} s)", f"{formatted_other} ({other!r} s)"


def parse_media_time(text: str) -> float | None:
    """Parse 'HH:MM:SS.f', 'MM:SS.f', or 'SS.f' to seconds. Returns None on invalid input.

    A time before 0, as format_media_time shows it, is invalid: no input for
    a time takes one, and MEDIA_TIME_PATTERN refuses its minus sign.
    """
    # ASCII, as \d is in the inputs' validators (Qt's QRegularExpression).
    if not re.fullmatch(MEDIA_TIME_PATTERN, text, re.ASCII):
        return None
    parts = text.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        elif len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        else:
            return float(parts[0])
    except ValueError:
        return None
