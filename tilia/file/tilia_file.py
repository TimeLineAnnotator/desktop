from dataclasses import dataclass, field, fields

import tilia.constants
from tilia.file.media_metadata import MediaMetadata


@dataclass
class TiliaFile:
    file_path: str = ""
    media_path: str = ""
    media_metadata: MediaMetadata = field(default_factory=MediaMetadata)
    timelines: dict = field(default_factory=lambda: {})
    timelines_hash: str = ""
    app_name: str = tilia.constants.APP_NAME
    version: str = tilia.constants.VERSION
    # tls not recognised in this version; stored so they can be saved back out without loss.
    unknown_timelines: dict = field(default_factory=dict)
    # tls not recognised in this version; stored temporarily so the app reconises the need to prompt to save the discard.
    deleted_timelines: dict = field(default_factory=dict)


# Fields that only live in memory and are never written to disk. A key on disk
# with one of these names is not ours, so it is treated as unknown.
RUNTIME_ONLY_FIELDS = ("unknown_timelines", "deleted_timelines")


def split_unknown_fields(data: dict) -> tuple[dict, dict]:
    """Splits ``data`` into the keys a ``TiliaFile`` accepts and the rest.

    The rest is not kept: saving the file drops it.
    """
    known_names = {f.name for f in fields(TiliaFile)} - set(RUNTIME_ONLY_FIELDS)
    known = {k: v for k, v in data.items() if k in known_names}
    unknown = {k: v for k, v in data.items() if k not in known_names}
    return known, unknown


def validate_tla_data(data: dict) -> tuple[bool, str]:
    for key in [
        "file_path",
        "media_path",
        "media_metadata",
        "timelines",
        "app_name",
        "version",
    ]:
        if key not in data:
            return False, f"Missing field: {key}"

    if not isinstance(data["timelines"], dict):
        return False, "'timelines' must be a mapping of timeline id to timeline data."

    for tl_id, timeline in data["timelines"].items():
        if not isinstance(timeline, dict):
            return (
                False,
                f"Timeline '{tl_id}' data must be a mapping, got {type(timeline).__name__}.",
            )

    return True, ""
