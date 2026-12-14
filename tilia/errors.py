from typing import NamedTuple

from tilia.log import DISPLAYED, logger
from tilia.requests import Post, post


class Error(NamedTuple):
    title: str
    message: str


FILE_SAVE_FAILED = Error("Save file", "Error when saving file.\n{}")
MEDIA_METADATA_IMPORT_JSON_FAILED = Error(
    "Import media metadata", "Error when parsing file {}:\n{}"
)
MEDIA_METADATA_IMPORT_FILE_FAILED = Error("Import media metadata", "File {} not found.")
MEDIA_METADATA_SET_DATA_FAILED = Error(
    "Set media metadata",
    "Cannot set media length to '{}'. It must be a positive number.",
)
MEDIA_LENGTH_EMPTY = Error(
    "Set media metadata",
    "Media length is empty. It must be a positive number.",
)
METADATA_FIELD_INVALID = Error(
    "Invalid metadata field",
    "The following fields contain non-alphanumeric characters and will not be added:\n{}",
)
IMPORT_FAILED = Error("Import failed", "Import failed:\n{}")
IMPORT_SUCCESS_ERRORS = Error(
    "Import",
    "Import was successful, but some components may not have been imported.\nThe following errors occurred:\n{}",
)
CREATE_TIMELINE_WITHOUT_MEDIA = Error(
    "Create timeline error", "Cannot create timeline with no media loaded."
)
UNSUPPORTED_MEDIA_FORMAT = Error(
    "Media format not supported",
    "Media file of type '.{}' not supported. Try loading a supported file type.",
)
CHANGE_MEDIA_LENGTH_WITH_MEDIA_LOADED = Error(
    "Change media length",
    "Can't change media length when a media file is loaded.",
)
MEDIA_NOT_FOUND = Error(
    "Media load error", "No media available at '{}'. Try using another path."
)
MEDIA_LOAD_FAILED = Error(
    "Media load failed", "Could not load media at '{}'. Try loading another media."
)
YOUTUBE_URL_INVALID = Error("Invalid YouTube URL", "{} is not a valid URL.")
EXPORT_AUDIO_FAILED = Error("Export Audio", "{}")
ADD_MODE_FAILED = Error("Add key failed", "Adding key failed: {}.")
ADD_HARMONY_FAILED = Error("Add harmony failed", "{}")
ADD_PDF_MARKER_FAILED = Error("Add page marker failed", "Can't add page marker: {}")
INVALID_PDF = Error("PDF timeline error", "Invalid PDF path: '{}'")
AUDIOWAVE_INVALID_FILE = Error(
    "Invalid file type",
    "Cannot show AudioWave on selected file. Hiding AudioWave Timeline...",
)
BEAT_DISTRIBUTION_ERROR = Error(
    "Distribute measure", "Cannot distribute beats on last measure."
)
SET_HEIGHT_NOT_APPLICABLE = Error(
    "Cannot set height",
    "The height of a {} timeline {}.",
)
BEAT_PATTERN_ERROR = Error(
    "Insert beat pattern", "Beat pattern must be one or more numbers."
)
HIERARCHY_CREATE_CHILD_FAILED = Error(
    "Create child hierarchy", "Create child failed: {}"
)
HIERARCHY_CHANGE_LEVEL_FAILED = Error(
    "Change hierarchy level", "Change level failed: {}"
)
HIERARCHY_GROUP_FAILED = Error("Group hierarchies", "Grouping failed: {}")
HIERARCHY_MERGE_FAILED = Error("Merge hierarchies", "Merge failed: {}")
HIERARCHY_SPLIT_FAILED = Error("Split hierarchy", "Split failed: {}")
COMPONENTS_COPY_ERROR = Error("Copy components error", "{}")
COMPONENTS_LOAD_ERROR = Error(
    "Load components error",
    "Some components were not loaded. The following errors occurred:\n{}",
)
COMPONENTS_PASTE_ERROR = Error("Paste components error", "{}")
FILE_NOT_FOUND = Error(
    "File not found", "No such file or directory. '{}' could not be opened."
)
LOOP_DISJUNCT = Error("Loop Selection Error", "Selected Hierarchies are disjunct.")
PLAYER_TOOLBAR_ERROR = Error("Updating Player Toolbar", "{}")
YOUTUBE_PLAYER_ERROR = Error("YouTube Player Error", "{}")
METADATA_FIELD_NOT_FOUND = Error("Metadata field not found", "Field '{}' not found.")

CLI_METADATA_CANT_SET_MEDIA_LENGTH = Error(
    "Cannot set media length",
    "Cannot set media length with 'metadata set'. Use 'metadata set-media-length' instead.",
)
EMPTY_CLI_SCRIPT = Error("Script error", "Cannot run script: file '{}' is empty.")
CLI_CREATE_TIMELINE_WITHOUT_DURATION = Error(
    "Cannot create timeline",
    "No media loaded and no duration set. Load a media file with 'load-media' or set a duration with 'metadata set-media-length'.",
)
CLI_ADD_TIMELINE_ARG_NOT_APPLICABLE = Error(
    "Invalid argument",
    "'{}' is not valid for timeline kind '{}'.",
)
CLI_ADD_TIMELINE_ARG_REQUIRED = Error(
    "Missing argument",
    "'{}' is required for timeline kind '{}'.",
)
OPEN_FILE_NOT_FOUND = Error("File not found", "File '{}' not found.")
OPEN_FILE_INVALID_TLA = Error(
    "Invalid file type", "File '{}' is not a valid .tla file. {}"
)
OPEN_FILE_UNKNOWN_FIELDS = Error(
    "Unrecognized file data",
    "File '{}' contains data this version of TiLiA doesn't use: {}.\n"
    "TiLiA will ignore it, and it will not be kept if the file is saved.",
)
LOAD_FILE_ERROR = Error("Load file error", "File '{}' could not be loaded. \n{}")
UNDO_FAILED = Error(
    "Undo failed",
    "Undo failed. TiLiA encountered an error while undoing the last command.\n{}",
)
COMMAND_FAILED = Error(
    "Command failed",
    "Something went wrong when executing the last command.\nCommand={}\n\n{}",
)
INVALID_RETURN_VALUES_FOR_COMMAND = Error(
    "Invalid return values for command",
    "Invalid return values for command: {}\nValues: {}",
)
SCORE_SVG_CREATE_ERROR = Error("Error creating SVG", "{}")
INVALID_MEASURE_FRACTION = Error(
    "Invalid measure fraction",
    "Measure fraction '{}' is not valid. Using closest valid value.",
)
SCORE_STAFF_ID_ERROR = Error(
    "Error creating score timeline",
    "Duplicate or missing staff numbers. Staff numbers found: {}.\nDeleting timeline.",
)
INVALID_ID = Error(
    "Error parsing id", "'{}' is not parsable as a valid id. Using generated id."
)
RANGE_DRAG_INVALID_HANDLE = Error(
    "Range drag error", "Could not start drag: unrecognized handle item."
)
RANGE_INVALID_ROW_COLOR = Error("Invalid row color", "'{}' is not a valid color.")
AMBIGUOUS_SHORTCUT = Error(
    "Ambiguous keyboard shortcut",
    "Two or more commands are bound to the same key combination. "
    "Qt could not decide which to fire. Please report this:\n\n{}",
)
VELOPACK_UPDATE_FAILED = Error("Update failed", "{}")
GIT_PULL_FAILED = Error("Pull failed", "{}")


def display(error: Error, *args):
    post(Post.DISPLAY_ERROR, error.title, error.message.format(*args))


def display_and_log(error: Error, *args) -> None:
    """
    Like display(), and also logs the message at ERROR level, so it reaches the
    log file and the console (unless the UI prints displayed errors there
    itself, as the CLI does). Use for errors TiLiA recovers from and whose
    message holds a traceback: the dialog is easy to dismiss, the log is not.
    """
    message = error.message.format(*args)
    logger.error(f"{error.title}: {message}", extra={DISPLAYED: True})
    post(Post.DISPLAY_ERROR, error.title, message)
