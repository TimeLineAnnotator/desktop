"""Helpers for turning arbitrary text (titles, labels) into file names that
are valid, and the same, on every system."""

import re

# The characters Windows refuses in a file name, and control characters. The
# list is the same on every system, so that a title gives the same name on all.
UNSAFE_FILENAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
# The most bytes a name TiLiA makes takes in UTF-8, counted the same way on
# every system. Linux allows a name 255 bytes, and Windows, unless long paths
# are on, a whole path 259 characters; no character takes fewer bytes in UTF-8
# than units in UTF-16. 150 fits both, with room for a folder's path of
# moderate length and for a temporary name a few characters longer.
MAX_FILENAME_BYTES = 150


def utf8_length(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def cut_to_length(text: str, length: int) -> str:
    """`text` if it takes `length` bytes or fewer in UTF-8. Otherwise, as many
    of its characters as fit, each whole, and without the dots and spaces the
    cut leaves at its end."""
    used = 0
    for index, character in enumerate(text):
        used += utf8_length(character)
        if used > length:
            return text[:index].rstrip(". ")
    return text
