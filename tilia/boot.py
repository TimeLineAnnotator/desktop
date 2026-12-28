import argparse
import os
import sys
import traceback
from collections.abc import Callable
from typing import NoReturn

from PySide6.QtCore import (
    QEvent,
    QLoggingCategory,
    QTimer,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtWidgets import QApplication

import tilia.errors
import tilia.utils  # noqa: F401
from tilia.app import App
from tilia.clipboard import Clipboard
from tilia.constants import FILE_EXTENSION
from tilia.dirs import setup_dirs
from tilia.exceptions import NoReplyToRequest
from tilia.file.autosave import AutoSaver
from tilia.file.file_manager import FileManager
from tilia.log import logger
from tilia.media.player import QtAudioPlayer
from tilia.requests import Get, get
from tilia.undo_manager import UndoManager

app = None
ui = None


def handle_exception(type, value, tb):
    if type in (EOFError, KeyboardInterrupt) and ui:
        ui.exit(1, type.__name__)

    exc_message = "".join(traceback.format_exception(type, value, tb))
    if ui:
        ui.show_crash_dialog(exc_message)
    if app:
        logger.file_dump(app.get_app_state())

    logger.critical(exc_message)
    if ui:
        ui.exit(1)


# Qt warnings emitted on every paint while the SVG score viewer is open.
# They are harmless rendering-engine noise but flood the log loudly enough
# to make the app unresponsive (see issue #513).
QT_LOG_NOISE_PATTERNS = (
    "QFont::setPixelSize: Pixel size <= 0",
    "QWindowsFontEngineDirectWrite::addGlyphsToPath: GetGlyphRunOutline failed",
    # Emitted by QtGui's ICC parser when it can't read the description tag of a
    # colour profile - on macOS the display profile is re-parsed for every
    # native window, flooding the log on startup. Purely cosmetic.
    "fromIccProfile: Failed to parse description",
)


# Info-level chatter from Qt's FFmpeg media backend, switched off by default:
# - "qt.multimedia.ffmpeg.mediadataholder": while its info level is enabled,
#   Qt has FFmpeg dump the layout of every media file it opens ("Input #0,
#   mp3, from ...") straight to stderr, bypassing handle_qt_log_message.
# - "qt.multimedia.ffmpeg": logs the FFmpeg version when the first player is
#   created.
# Only the info level is disabled, so warnings and errors still get through.
# The QT_LOGGING_RULES and QT_LOGGING_CONF environment variables take
# precedence over these rules, so the output can still be turned back on.
QT_LOGGING_RULES = "\n".join(
    [
        "qt.multimedia.ffmpeg.info=false",
        "qt.multimedia.ffmpeg.mediadataholder.info=false",
    ]
)


def set_qt_logging_rules() -> None:
    QLoggingCategory.setFilterRules(QT_LOGGING_RULES)


def handle_qt_log_message(type, context, msg):
    f_msg = f"[{type.name}] {context.file}:{context.line} - {msg}"
    if type == QtMsgType.QtFatalMsg:
        raise Exception(f_msg)
    if type == QtMsgType.QtWarningMsg and any(p in msg for p in QT_LOG_NOISE_PATTERNS):
        return
    # Qt's "Ambiguous shortcut overload" is logged at warning level and
    # otherwise disappears silently — surface it to the user so we don't
    # miss new collisions in production. Anything registered via
    # commands.register goes through setup_shortcuts which preempts this
    # warning; if we still see it, something is bypassing that system.
    if "Ambiguous shortcut overload" in msg:
        tilia.errors.display(tilia.errors.AMBIGUOUS_SHORTCUT, msg)
    logger.error(f_msg)


class PendingFileOpen:
    """Holds a file path until a callback is registered to receive it, and
    while TiLiA is busy (see QtUI.is_busy). A path that arrives while another
    waits replaces it.

    Split out from TiliaApplication so it is testable without constructing a
    QApplication (only one may exist per process).
    """

    RETRY_INTERVAL_MS = 100

    def __init__(self):
        self._pending: str | None = None
        self._callback: Callable[[str], None] | None = None
        # Made when first needed: this object exists before the QApplication.
        self._retry: QTimer | None = None

    def handle(self, path: str) -> None:
        self._pending = path
        self._deliver()

    def set_callback(self, callback: Callable[[str], None]) -> None:
        self._callback = callback
        self._deliver()

    def _deliver(self) -> None:
        if self._pending is None or self._callback is None:
            return
        if _is_busy():
            # The event arrives inside what keeps TiLiA busy: a dialog, an
            # operation, an event loop. Opened now, the file would be the one
            # that the rest of it then changes.
            self._retry_later()
            return
        path, self._pending = self._pending, None
        self._callback(path)

    def _retry_later(self) -> None:
        if self._retry is None:
            self._retry = QTimer(singleShot=True, interval=self.RETRY_INTERVAL_MS)
            self._retry.timeout.connect(self._deliver)
        if not self._retry.isActive():
            self._retry.start()


def _is_busy() -> bool:
    try:
        return get(Get.IS_BUSY)
    except NoReplyToRequest:
        return False  # Nothing to wait for, as in the CLI.


class TiliaApplication(QApplication):
    """QApplication that also catches QFileOpenEvent.

    macOS does not put the double-clicked/dropped file's path in argv the way
    Windows and Linux do — LaunchServices sends an ``odoc`` Apple Event, which
    Qt's Cocoa platform plugin turns into a QFileOpenEvent on the application
    object. On a cold launch this event can arrive as soon as the QApplication
    is constructed, before boot() has built the App/UI to hand it to, so it is
    buffered until set_file_open_callback is called. It also waits while
    TiLiA is busy, with a dialog on screen for example, and is handed on once
    TiLiA is idle again.
    """

    def __init__(self, argv):
        self._file_open = PendingFileOpen()
        super().__init__(argv)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.FileOpen:
            self._file_open.handle(event.file())
            return True
        return super().event(event)

    def set_file_open_callback(self, callback: Callable[[str], None]) -> None:
        self._file_open.set_callback(callback)


def boot():
    sys.excepthook = handle_exception

    if "__compiled__" in globals():
        from tilia.lifecycle import init

        init()

    args = setup_parser()
    setup_dirs()
    logger.setup()
    q_application = setup_qt_application()
    global app, ui
    app = setup_logic()
    ui = setup_ui(q_application, args.user_interface)
    q_application.set_file_open_callback(app.on_open)
    logger.debug("INITIALISED")
    if os.environ.get("ENVIRONMENT") == "dev":
        try:
            # icecream is a replacement for print()
            # Not required, but very useful for debugging.
            # Docs: https://github.com/gruns/icecream
            import icecream

            icecream.install()
        except ImportError:
            pass
    # has to be done after ui has been created, so timelines will get displayed
    if args.file:
        app.on_open(args.file)
    app.setup_file()

    ui.launch()


def setup_qt_application() -> TiliaApplication:
    q_application = TiliaApplication(sys.argv)
    set_qt_logging_rules()
    qInstallMessageHandler(handle_qt_log_message)
    return q_application


def setup_parser():
    parser = argparse.ArgumentParser(
        exit_on_error=False, usage="%(prog)s [--user-interface {qt,cli}] [tilia_file]"
    )
    parser.register("type", "tilia file", lambda f: get_initial_file(f, parser.error))
    parser.add_argument("file", type="tilia file", nargs="?", default="")
    parser.add_argument("--user-interface", "-i", choices=["qt", "cli"], default="qt")
    return parser.parse_args()


def setup_logic(autosaver=True):
    file_manager = FileManager()
    clipboard = Clipboard()
    undo_manager = UndoManager()
    player = QtAudioPlayer()

    _app = App(
        file_manager=file_manager,
        clipboard=clipboard,
        undo_manager=undo_manager,
        player=player,
    )

    if autosaver:
        AutoSaver(_app.get_app_state, lambda: _app.file_manager.file.copy_for_writing())

    return _app


def setup_ui(q_application: QApplication, interface: str):
    if interface == "qt":
        from tilia.ui.qtui import QtUI, TiliaMainWindow

        mw = TiliaMainWindow()
        return QtUI(q_application, mw)

    elif interface == "cli":
        from tilia.ui.cli.ui import CLI

        return CLI()


def get_initial_file(file: str, error: Callable[[str], NoReturn]) -> str:
    """
    Checks if a file path was passed as an argument to process.
    If it was, returns its path. Else, returns the empty string.
    """
    f_ext = "." + FILE_EXTENSION
    if not file:
        return file
    if not os.path.isfile(file):
        error(f"{file} is not a valid file.")
    if not file.lower().endswith(f_ext.lower()):
        error(f"{file} is not a {f_ext} file.")
    return file
