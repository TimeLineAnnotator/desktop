from __future__ import annotations

import os
import re
from pathlib import Path

import tilia.constants


def normalize_media_path(path: str) -> str:
    """Returns `path` as it is written to a file: POSIX if it is a local path,
    unchanged if it is a YouTube URL."""
    if path and not re.match(tilia.constants.YOUTUBE_URL_REGEX, path):
        return Path(path).as_posix()
    return path


def are_tilia_data_equal(data1: dict, data2: dict) -> bool:
    """Returns True if data1 is equivalent to data2, False otherwise."""
    for attr in ["media_metadata", "media_path", "timelines_hash"]:
        if data1[attr] != data2[attr]:
            return False
    component_hashes_1 = {
        tl_data["components_hash"] for tl_data in data1["timelines"].values()
    }
    component_hashes_2 = {
        tl_data["components_hash"] for tl_data in data2["timelines"].values()
    }
    if component_hashes_1 != component_hashes_2:
        return False

    return True


def validate_save_path(path: Path) -> tuple[bool, str]:
    """Whether a file can be saved at `path`, and if not, the first reason why.
    The checks stop at the first that fails: a folder that doesn't exist, or a
    read-only file, can't be written to either."""
    if not path.parent.exists():
        return False, f"Parent directory {path.parent} does not exist."
    if path.parent.is_file():
        return False, f"Parent directory {path.parent} is a file."
    if not os.access(path.parent, os.W_OK):
        return False, f"Parent directory {path.parent} is not writable."

    return True, ""
