import weakref
from enum import Enum, auto
from typing import Any, Callable

from tilia.exceptions import NoCallbackAttached, NoReplyToRequest


class Get(Enum):
    APP_STATE = auto()
    TIMELINE_ELEMENTS_SELECTED = auto()
    CLIPBOARD_CONTENTS = auto()
    FIRST_TIMELINE_UI_IN_SELECT_ORDER = auto()
    FILE_PATH = auto()
    FROM_USER_ADD_TIMELINE_WITHOUT_MEDIA = auto()
    FROM_USER_BEAT_PATTERN = auto()
    FROM_USER_BEAT_TIMELINE_FILL_METHOD = auto()
    # A title, a message and the words of its buttons, and, as `default`, the words of
    # the one Enter chooses where there is one (the first if None); replies with the
    # words of the one chosen, or None when none was.
    FROM_USER_CHOICE = auto()
    FROM_USER_COLOR = auto()
    FROM_USER_EXPORT_PATH = auto()
    FROM_USER_FILE_PATH = auto()
    FROM_USER_FLOAT = auto()
    FROM_USER_HARMONY_PARAMS = auto()
    FROM_USER_INT = auto()
    FROM_USER_MEDIA_PATH = auto()
    FROM_USER_PDF_PATH = auto()
    FROM_USER_RETRY_MEDIA_PATH = auto()
    FROM_USER_RETRY_PDF_PATH = auto()
    FROM_USER_MODE_PARAMS = auto()
    FROM_USER_SAVE_PATH = auto()
    FROM_USER_SAVE_PATH_TILIA = auto()
    FROM_USER_SHOULD_SAVE_CHANGES = auto()
    # A file's name and the lines of the warnings it opened with; replies None.
    FROM_USER_SHOW_PROBLEMS = auto()
    FROM_USER_STRING = auto()
    FROM_USER_TILIA_FILE_PATH = auto()
    FROM_USER_UNKNOWN_TIMELINE_KIND_ACTION = auto()
    FROM_USER_YES_OR_NO = auto()
    ID = auto()
    IS_FILE_MODIFIED = auto()
    LEFT_MARGIN_X = auto()
    LOOP_TIME = auto()
    MAIN_WINDOW = auto()
    MEDIA_CURRENT_TIME = auto()
    MEDIA_DURATION = auto()
    # Whether the media loading is that found for the file open, which opened without
    # it as TiLiA started: what the file has stays as the file has it.
    MEDIA_FOUND_LOADS = auto()
    MEDIA_METADATA = auto()
    MEDIA_METADATA_REQUIRED_FIELDS = auto()
    MEDIA_PATH = auto()
    MEDIA_TITLE = auto()
    MEDIA_TYPE = auto()
    METRIC_POSITION = auto()
    PLAYBACK_AREA_WIDTH = auto()
    PLAYER_CLASS = auto()
    RIGHT_MARGIN_X = auto()
    SELECTED_TIME = auto()
    SCORE_VIEWER = auto()
    TIMELINE = auto()
    TIMELINES = auto()
    TIMELINE_BY_ATTR = auto()
    TIMELINES_BY_ATTR = auto()
    TIMELINE_COLLECTION = auto()
    TIMELINE_ORDINAL_FOR_NEW = auto()
    TIMELINE_UI = auto()
    TIMELINE_UIS = auto()
    TIMELINE_UI_BY_ATTR = auto()
    TIMELINE_UI_ELEMENT = auto()
    TIMELINE_WIDTH = auto()
    VERIFIED_PATH = auto()
    # A function to call once TiLiA's window has shown, after the dialogs waiting for
    # it to show; replies True, or False, without calling it, if the window has shown.
    WHEN_WINDOW_SHOWN = auto()
    # Whether TiLiA's window has shown: a file named when TiLiA starts opens before.
    WINDOW_SHOWN = auto()
    WINDOW_GEOMETRY = auto()
    WINDOW_STATE = auto()
    CURRENT_ZOOM = auto()
    ZOOM_REFERENCE_WIDTH = auto()


_requests_to_callbacks: weakref.WeakKeyDictionary[
    Get, Callable
] = weakref.WeakKeyDictionary()
_servers_to_requests: weakref.WeakKeyDictionary[
    Any, set[Get]
] = weakref.WeakKeyDictionary()


def get(request: Get, *args, **kwargs) -> Any:
    """
    Calls the callback specified by the replier when attaching to the request.
    Raises a NoReplyToRequest() if no callback is attached.
    """

    try:
        return _requests_to_callbacks[request](*args, **kwargs)
    except KeyError as e:
        raise NoReplyToRequest(f"{request} has no repliers attached.") from e
    except Exception as exc:
        raise Exception(
            f"Exception when processing {request} with {args=}, {kwargs=}"
        ) from exc


def serve(replier: Any, request: Get, callback: Callable) -> None:
    """
    Attaches a callback to a request.
    """

    # If a different server already owns this request, remove it from that
    # server's tracking set so stop_serving_all(old_server) won't later pop
    # the new server's callback.
    old_replier, _ = server(request)
    if old_replier is not None and old_replier is not replier:
        _servers_to_requests[old_replier].discard(request)
        if not _servers_to_requests[old_replier]:
            _servers_to_requests.pop(old_replier)

    _requests_to_callbacks[request] = callback
    if replier not in _servers_to_requests.keys():
        _servers_to_requests[replier] = set()

    _servers_to_requests[replier].add(request)


def server(request: Get) -> tuple[Any | None, Callable | None]:
    for replier, request_set in _servers_to_requests.items():
        if request in request_set:
            return replier, _requests_to_callbacks[request]

    return None, None


def stop_serving(replier: Any, request: Get) -> None:
    """
    Detaches a callback from a request.
    """
    try:
        _requests_to_callbacks.pop(request)
    except KeyError as e:
        raise NoCallbackAttached() from e

    _servers_to_requests[replier].remove(request)
    if not _servers_to_requests[replier]:
        _servers_to_requests.pop(replier)


def stop_serving_all(replier: Any) -> None:
    if replier not in _servers_to_requests:
        return

    for request in _servers_to_requests[replier].copy():
        stop_serving(replier, request)


def reset() -> None:
    _requests_to_callbacks.clear()
    _servers_to_requests.clear()
