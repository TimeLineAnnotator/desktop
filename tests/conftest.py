import copy
import functools
import io
import logging
import shutil
import sys
from pathlib import Path
from typing import Literal, NamedTuple

import pytest
from colorama import Fore, Style
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import tilia.dirs as dirs_module
import tilia.log as logging_module
import tilia.parsers.score.musicxml as musicxml_module
import tilia.settings as settings_module
import tilia.utils  # noqa: F401
from tests import SETTINGS_DIR, is_in_settings_dir
from tilia.app import App
from tilia.boot import set_qt_logging_rules, setup_logic
from tilia.media.player.base import MediaTimeChangeReason
from tilia.requests import (
    Get,
    Post,
    get,
    listen,
    post,
    stop_listening,
)
from tilia.requests.get import reset as reset_get
from tilia.requests.post import reset as reset_post
from tilia.ui.cli.ui import CLI
from tilia.ui.commands import reset as reset_commands
from tilia.ui.coords import time_x_converter
from tilia.ui.qtui import QtUI, TiliaMainWindow
from tilia.ui.windows import WindowKind

try:
    # icecream is a replacement for print()
    # Not required, but very useful for debugging.
    # Docs: https://github.com/gruns/icecream
    import icecream

    icecream.install()
except ImportError:
    pass

pytest_plugins = [
    "tests.timelines.hierarchy.fixtures",
    "tests.timelines.marker.fixtures",
    "tests.timelines.beat.fixtures",
    "tests.timelines.harmony.fixtures",
    "tests.timelines.slider.fixtures",
    "tests.timelines.audiowave.fixtures",
    "tests.timelines.pdf.fixtures",
    "tests.timelines.score.fixtures",
    "tests.timelines.range.fixtures",
]


class TiliaErrors:
    def __init__(self):
        listen(self, Post.DISPLAY_ERROR, self._on_display_error)
        self.errors = []

    def _on_display_error(self, title, message):
        self.errors.append({"title": title, "message": message})

    def assert_error(self):
        assert self.errors

    def assert_no_error(self):
        assert not self.errors

    def assert_in_error_message(self, string: str):
        assert string in self.errors[0]["message"]

    def assert_in_error_title(self, string: str):
        assert string in self.errors[0]["title"]

    def reset(self):
        self.errors = []
        stop_listening(self, Post.DISPLAY_ERROR)


class TiliaState:
    def __init__(self, tilia: App, player):
        self.app = tilia
        self.player = player
        self.undo_manager = tilia.undo_manager
        self.file_manager = tilia.file_manager

    def reset(self):
        self.app.on_clear()
        # set_duration(..., scale_timelines=...) leaves the mode on the app,
        # and the app is shared by every test in the module.
        self.app.should_scale_timelines = "prompt"
        self.duration = 100

        # Reset the current time at once: a smooth movement started here would
        # take its steps whenever a later test runs the event loop. Setting the
        # time at once also stops a movement of the playback lines that the
        # test left running. A timeline's own movements, such as the slider's
        # trough, stopped when on_clear() deleted the timeline.
        self.player.current_time = 0
        settings = settings_module.settings
        prioritise_performance = settings.get("general", "prioritise_performance")
        settings.set("general", "prioritise_performance", True)
        try:
            post(Post.PLAYER_CURRENT_TIME_CHANGED, 0, MediaTimeChangeReason.PLAYBACK)
        finally:
            settings.set("general", "prioritise_performance", prioritise_performance)

        self.media_path = ""
        self._reset_undo_manager()
        post(Post.REQUEST_CLEAR_UI)
        # Deliver what this test left queued, so it can't reach the next one.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _reset_undo_manager(self):
        self.app.reset_undo_manager()
        self.undo_manager.record(self.app.get_app_state(), "load file")

    @property
    def current_time(self):
        return self.player.current_time

    @current_time.setter
    def current_time(self, value):
        self.player.current_time = value
        post(Post.PLAYER_CURRENT_TIME_CHANGED, value, MediaTimeChangeReason.PLAYBACK)

    @property
    def duration(self):
        return get(Get.MEDIA_DURATION)

    @duration.setter
    def duration(self, value):
        self.app.set_file_media_duration(value)
        # TiliaState pokes app state directly for test setup; it isn't a
        # simulated user action, so it shouldn't make is_file_modified()
        # see an edit (#377).
        self.file_manager.resync_saved_metadata()

    def set_duration(
        self, value, scale_timelines: Literal["yes", "no", "prompt", "keep"] = "prompt"
    ):
        """Use this if you want to pass scale_timelines."""
        self.app.set_file_media_duration(value, scale_timelines)
        self.file_manager.resync_saved_metadata()

    @property
    def media_path(self):
        return get(Get.MEDIA_PATH)

    @media_path.setter
    def media_path(self, value):
        self.player.media_path = value
        post(Post.PLAYER_URL_CHANGED, value)

    @property
    def is_undo_manager_cleared(self):
        return self.undo_manager.is_cleared

    @staticmethod
    def is_window_open(ui, kind: WindowKind):
        return ui.is_window_open(kind)

    @property
    def metadata(self):
        return get(Get.MEDIA_METADATA)


@pytest.fixture(autouse=True)
def release_mouse_buttons(qapplication):
    """Releases the mouse buttons that the test left pressed.

    QTest remembers pressed buttons for the whole process and reports them as
    held in later mouse events, whatever the widget. A graphics view keeps
    sending clicks to the first item clicked while another button is held, so
    a button left pressed would break clicks in later tests.
    """
    yield
    widget = QWidget()
    for button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
        QTest.mouseRelease(widget, button, Qt.KeyboardModifier.NoModifier, QPoint(1, 1))


@pytest.fixture(scope="session", autouse=True)
def qapplication(settings_are_throwaway):
    q_application = QApplication(sys.argv)
    set_qt_logging_rules()  # as boot() does
    yield q_application


@pytest.fixture
def cli():
    _cli = CLI()
    yield _cli
    # CLI() switched this off for the process; tests share one process.
    logging_module.logger.console_shows_displayed_records = True


class LogOutput(NamedTuple):
    console: io.StringIO
    file: Path


@pytest.fixture
def log_output(tmp_path):
    """
    Gives the logger, disabled during tests, its console handler (writing to
    a StringIO here) and a file handler, and yields both outputs.
    """
    logger = logging_module.logger
    logger.disabled = False
    logger.setup_console_log()
    console = io.StringIO()
    logger.console_handler.setStream(console)
    path = tmp_path / "tilia.log"
    file_handler = logging.FileHandler(path, encoding="utf-8")
    logger.addHandler(file_handler)
    yield LogOutput(console, path)
    logger.removeHandler(file_handler)
    file_handler.close()
    logger.removeHandler(logger.console_handler)
    del logger.console_handler
    logger.disabled = True


@pytest.fixture(autouse=True)
def tilia_state(tilia):
    state = TiliaState(tilia, tilia.player)
    yield state
    state.reset()


@pytest.fixture
def tilia_errors():
    errors = TiliaErrors()
    yield errors
    errors.reset()


@pytest.fixture(autouse=True)
def print_errors():
    """
    Prints "errors" that would be displayed by the QtUI.
    Without this we may miss unexpected failure messages,
    since they  do not raise unhandled exceptions.
    """

    def _print_errors(title, message):
        print(Fore.YELLOW)
        print()
        print("############## TILIA ERROR MESSAGE ############## ")
        print(title)
        print(message)
        print("############################## ")
        print()
        print(Style.RESET_ALL)

    listen(print_errors, Post.DISPLAY_ERROR, _print_errors)


@pytest.fixture()
def resources() -> Path:
    return Path(__file__).parent / "resources"


class _UndrawnScore:
    def __init__(self, timeline_id):
        pass

    def to_svg(self, data):
        pass


@pytest.fixture(autouse=True)
def no_score_drawing(request, monkeypatch):
    """Leave imported scores undrawn, except in tests marked `draws_scores`.

    Drawing starts a web engine that loads OSMD from its CDN and finishes long
    after the test that imported the score: it competes for the CPU with the
    other workers and sets the svg data of whatever timeline has that id then.
    """
    if request.node.get_closest_marker("draws_scores"):
        return
    monkeypatch.setattr(musicxml_module, "musicxml_to_svg", _UndrawnScore)


@pytest.fixture(autouse=True)
def autosaves_in_a_folder_of_the_test_s_own(tmp_path_factory, monkeypatch):
    """Write autosaves in an empty folder of the test's own. TiLiA writes one before
    it clears a file with unsaved changes to open another. The user's own folder
    is set only when TiLiA starts; until then the folder is the working directory,
    and making room for an autosave there would delete its oldest files."""
    monkeypatch.setattr(
        dirs_module, "autosaves_path", tmp_path_factory.mktemp("autosaves")
    )


def pytest_unconfigure(config):
    # Write pending settings while Python is still running. Otherwise QSettings
    # writes them when the process exits, after the directory is gone, and
    # creates it again.
    settings_module.settings._settings.sync()
    shutil.rmtree(SETTINGS_DIR, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def settings_are_throwaway():
    """Stop the run if the settings are not in the directory made for it.

    That happens if something imports tilia.settings before tests/__init__.py
    moves QSettings, a pytest -p plugin for example. The store would then be
    the developer's own, and restore_settings_after_test clears it.
    """
    file_name = settings_module.settings._settings.fileName()
    if not is_in_settings_dir(file_name):
        pytest.exit(
            f"The tests' settings are stored in {file_name!r}, not in {SETTINGS_DIR!r}: "
            "something imported tilia.settings before tests/__init__.py moved them "
            "(a -p plugin, say). Stopped before any test could change that store. "
            "Do not import tilia from plugins or conftest files outside tests/.",
            returncode=3,
        )


@pytest.fixture(autouse=True)
def restore_settings_after_test(settings_are_throwaway):
    """Undo any setting a test writes.

    Tests are expected to set the values they depend on explicitly, which only
    works if the next test does not inherit them.
    """
    store = settings_module.settings._settings
    cache_before = copy.deepcopy(settings_module.settings._cache)
    store_before = _read_store(store)
    yield
    settings_module.settings._cache = cache_before
    if _read_store(store) != store_before:
        store.clear()
        for key, value in store_before.items():
            store.setValue(key, value)


def _read_store(store):
    # The whole store, not just the cached settings, so that recent files,
    # window geometry and the user's details are restored too.
    return {key: store.value(key) for key in store.allKeys()}


@pytest.fixture(scope="module")
def use_test_settings(qapplication):
    settings_module.settings.set("general", "prioritise_performance", True)
    yield


@pytest.fixture(scope="module")
def use_test_logger(qapplication):
    # Keep the tests' log records out of Sentry: out of events and
    # breadcrumbs, and out of Sentry Logs.
    sentry_logging = logging_module.sentry_sdk.integrations.logging
    sentry_logging.ignore_logger_for_events(logging_module.logger.name)
    sentry_logging.ignore_logger(logging_module.logger.name)
    yield


@pytest.fixture(scope="module")
def qtui(tilia, cleanup_requests, qapplication, use_test_settings, use_test_logger):
    # Re-register time_x_converter listeners before creating QtUI so that
    # time_x_converter receives PLAYBACK_AREA_SET_WIDTH before qtui's handler
    # fires TIMELINE_WIDTH_SET_DONE (which calls set_width which calls
    # time_x_converter.get_x_by_time). The singleton loses its Post listeners
    # when reset_post() runs at the end of each module; without this, stale
    # coordinate state from the previous module would corrupt coordinate math.
    time_x_converter.__init__()
    mw = TiliaMainWindow()
    qtui_ = QtUI(qapplication, mw)
    time_x_converter.setup()  # sync values now that qtui serves Get.PLAYBACK_AREA_WIDTH
    stop_listening(qtui_, Post.DISPLAY_ERROR)
    yield qtui_


def _teardown_youtube_player(player) -> None:
    from tilia.media.player.youtube import YouTubePlayer

    if not isinstance(player, YouTubePlayer):
        return
    from PySide6.QtCore import QCoreApplication, QEvent

    # Schedule deletion then flush DeferredDelete synchronously so the C++
    # QWebEngineView object is actually destroyed before the worker exits.
    # processEvents() alone does not flush DeferredDelete (Qt requires a full
    # event-loop cycle); sendPostedEvents with DeferredDelete does. Without
    # this QtWebEngineProcess stays alive as an orphan on macOS, preventing
    # the xdist worker from exiting and hanging the CI job.
    player.view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# noinspection PyProtectedMember
@pytest.fixture(scope="module")
def tilia(cleanup_requests):
    tilia_ = setup_logic(autosaver=False)
    tilia_.set_file_media_duration(100)
    tilia_.file_manager.resync_saved_metadata()
    tilia_.reset_undo_manager()
    yield tilia_
    _teardown_youtube_player(tilia_.player)


@pytest.fixture
def tluis(qtui, tls):
    _tluis = qtui.timeline_uis
    yield _tluis
    post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)


@pytest.fixture(scope="module")
def cleanup_requests():
    yield

    reset_get()
    reset_post()
    # Without this, a later module whose tests never instantiate qtui (e.g. a
    # bare backend fixture calling commands.execute()) would silently reuse a
    # command bound to this module's already-torn-down TimelineUIs instance.
    reset_commands()


@pytest.fixture
def tls(tilia):
    _tls = tilia.timelines

    yield _tls
    _tls.clear()  # deletes created timelines


@pytest.fixture
def tlui(
    request,
    marker_tlui,
    harmony_tlui,
    beat_tlui,
    hierarchy_tlui,
    audiowave_tlui,
    score_tlui,
):
    return {
        "marker": marker_tlui,
        "harmony": harmony_tlui,
        "beat": beat_tlui,
        "hierarchy": hierarchy_tlui,
        "audiowave": audiowave_tlui,
        "score": score_tlui,
    }[request.param]


def parametrize_tl(func):
    """Adds a parameter 'tl' to a test that receives the name of a fixture that returns a component.
    To get the timeline from within the test, add the `request` fixture to its arguments and
    run `request.getfixturevalue('tl')`"""

    @pytest.mark.parametrize(
        "tl",
        [
            "audiowave_tl",
            "beat_tl",
            "harmony_tl",
            "hierarchy_tl",
            "marker_tl",
            "pdf_tl",
            "score_tl",
            "slider_tl",
        ],
    )
    @functools.wraps(func)  # Preserve original function metadata
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def parametrize_tlui(func):
    """Adds a parameter 'tlui' to a test that receives the name of a fixture that returns a component.
    To get the timeline ui from within the test, add the `request` fixture to its arguments and
    run `request.getfixturevalue('tlui')`"""

    @pytest.mark.parametrize(
        "tlui",
        [
            "audiowave_tlui",
            "beat_tlui",
            "harmony_tlui",
            "hierarchy_tlui",
            "marker_tlui",
            "pdf_tlui",
            "score_tlui",
            "slider_tlui",
        ],
    )
    @functools.wraps(func)  # Preserve original function metadata
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def parametrize_component(func):
    """Adds a parameter 'comp' to a test that receives the name of a fixture that returns a component.
    To get the component from within the test, add the `request` fixture to its arguments and
    run `request.getfixturevalue('comp')`"""

    @pytest.mark.parametrize(
        "comp", ["amplitudebar", "beat", "harmony", "hierarchy", "marker", "pdf_marker"]
    )
    @functools.wraps(func)  # Preserve original function metadata
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def parametrize_ui_element(func):
    """Adds a parameter 'comp' to a test that receives the name of a fixture that returns a ui element.
    To get the element from within the test, add the `request` fixture to its arguments and
    run `request.getfixturevalue('element')`.
    Tests that use this must also request the `tluis` fixture, or another fixture that requires it.
    """

    @pytest.mark.parametrize(
        "element",
        [
            "amplitudebar_ui",
            "beat_ui",
            "harmony_ui",
            "hierarchy_ui",
            "marker_ui",
            "pdf_marker_ui",
        ],
    )
    @functools.wraps(func)  # Preserve original function metadata
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper
