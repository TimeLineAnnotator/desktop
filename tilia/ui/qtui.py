from __future__ import annotations

import functools
import os
import re
import sys
from pathlib import Path

from PySide6 import QtGui
from PySide6.QtCore import (
    QEvent,
    QKeyCombination,
    QObject,
    Qt,
    QThread,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QGraphicsScene,
    QMainWindow,
    QMessageBox,
)

import tilia.constants
import tilia.errors
import tilia.media.constants
import tilia.parsers.csv.beat
import tilia.parsers.csv.harmony
import tilia.parsers.csv.hierarchy
import tilia.parsers.csv.marker
import tilia.parsers.csv.pdf
import tilia.parsers.score.musicxml
import tilia.ui.dialogs.file
import tilia.ui.timelines.constants
import tilia.updates
from tilia.file.media_metadata import MediaMetadata
from tilia.file.open_document import OpenDocument
from tilia.requests import Get, Post, get, listen, post, serve
from tilia.settings import settings
from tilia.ui import commands
from tilia.ui.timelines.collection.collection import TimelineUIs
from tilia.ui.zoom_toolbar import ZoomToolbar
from tilia.utils import get_tilia_class_string

from ..media.player import QtAudioPlayer, QtVideoPlayer, YouTubePlayer
from ..timelines.base.timeline import Timeline
from .dialog_manager import DialogManager
from .dialogs.basic import display_error
from .dialogs.crash import CrashDialog
from .dialogs.resize_rect import ResizeRect
from .long_operation import LongOperationToolbar
from .menubar import TiliaMenuBar
from .menus import (
    TimelinesMenu,
)
from .options_toolbar import OptionsToolbar
from .player import PlayerToolbar
from .timelines.base.timeline import TimelineUI
from .windows.about import About
from .windows.inspect import Inspect
from .windows.kinds import WindowKind
from .windows.manage_timelines import ManageTimelines
from .windows.metadata import MediaMetadataWindow
from .windows.settings import SettingsWindow


class TiliaMainWindow(QMainWindow):
    # Keys caught by keyPressEvent instead of registered as their commands'
    # shortcuts. A shortcut for Delete or Enter would also fire in the score
    # viewer and the inspector, which use those keys themselves; a key reaches
    # keyPressEvent only if the focused widget didn't use it. Ctrl+C, Ctrl+X and
    # Ctrl+V are also registered shortcuts, which run first. The shortcuts sheet
    # (tilia/ui/shortcuts_sheet.py) lists these keys.
    KEY_COMMANDS: list[tuple[QKeyCombination, str]] = [
        (
            QKeyCombination(Qt.KeyboardModifier.ControlModifier, Qt.Key.Key_C),
            "timeline.component.copy",
        ),
        (
            QKeyCombination(Qt.KeyboardModifier.ControlModifier, Qt.Key.Key_X),
            "timeline.component.cut",
        ),
        (
            QKeyCombination(Qt.KeyboardModifier.ControlModifier, Qt.Key.Key_V),
            "timeline.component.paste",
        ),
        (
            QKeyCombination(Qt.KeyboardModifier.NoModifier, Qt.Key.Key_Delete),
            "timeline.component.delete",
        ),
        (
            QKeyCombination(Qt.KeyboardModifier.NoModifier, Qt.Key.Key_Return),
            "timeline.element.inspect",
        ),
        (
            QKeyCombination(Qt.KeyboardModifier.NoModifier, Qt.Key.Key_Enter),
            "timeline.element.inspect",
        ),
    ]

    def __init__(self):
        QIcon.setThemeSearchPaths([(Path(__file__).parent / "icons").as_posix()])
        QIcon.setThemeName(self._tilia_theme_name())
        super().__init__()
        self.setWindowTitle(tilia.constants.APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("tilia"))
        self.setStyleSheet("QMainWindow::separator { height: 0px; width: 0px; }")
        self.setAcceptDrops(True)
        self._drop_filter = FileDropEventFilter()

    def install_drop_filter(self):
        self.installEventFilter(self._drop_filter)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == event.Type.ThemeChange:
            QIcon.setThemeName(self._tilia_theme_name())

        return super().changeEvent(event)

    @staticmethod
    def _tilia_theme_name() -> str:
        # On Linux the platform may not advertise a colour preference,
        # in which case styleHints().colorScheme() returns Unknown and
        # we'd otherwise pick the non-existent "tiliaUnknown" theme,
        # leaving every custom icon blank (#475).
        scheme = QApplication.styleHints().colorScheme()
        return "tiliaDark" if scheme == Qt.ColorScheme.Dark else "tiliaLight"

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event is None:
            return
        for comb, taction in self.KEY_COMMANDS:
            if event.keyCombination() == comb:
                commands.get_qaction(taction).trigger()
        super().keyPressEvent(event)

    def closeEvent(self, event):
        commands.execute("tilia.close")
        event.ignore()

    def on_export(self, save_path: str):
        widget: QGraphicsScene = self.centralWidget().scene()
        success, result = ResizeRect.new_size(
            widget.sceneRect().width(), widget.sceneRect().height()
        )
        if not success:
            return

        # Keep the hover guideline out of the image.
        post(Post.TIMELINE_VIEW_HOVER, None)

        original_zoom = get(Get.CURRENT_ZOOM)
        needs_resize = result != widget.sceneRect().width()
        if needs_resize:
            margins = 2 * get(Get.LEFT_MARGIN_X)
            commands.execute(
                "view.zoom.set", (result - margins) / get(Get.ZOOM_REFERENCE_WIDTH)
            )

        image = QPixmap(widget.sceneRect().size().toSize())
        painter = QPainter(image)
        widget.render(painter)
        image.save(save_path)
        del painter
        del image

        if needs_resize:
            commands.execute("view.zoom.set", original_zoom)


class FileDropEventFilter(QObject):
    """Handles file drag/drop events for the main window."""

    _DRAG_EVENT_TYPES = (
        QEvent.Type.DragEnter,
        QEvent.Type.DragMove,
        QEvent.Type.Drop,
    )

    @staticmethod
    def _is_file_droppable(urls: list[QUrl]):
        if len(urls) != 1 or not urls[0].isLocalFile():
            return False
        ext = Path(urls[0].toLocalFile()).suffix[1:].lower()
        return ext in {tilia.constants.FILE_EXTENSION}.union(
            tilia.media.constants.ALL_SUPPORTED_MEDIA_FORMATS
        )

    @staticmethod
    def _dispatch_dropped_path(path: str) -> None:
        if Path(path).suffix[1:].lower() == tilia.constants.FILE_EXTENSION:
            commands.execute("file.open", path)
        else:
            post(Post.APP_MEDIA_LOAD, path)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() not in self._DRAG_EVENT_TYPES:
            return False
        if not self._is_file_droppable(event.mimeData().urls()):
            return False
        if event.type() == QEvent.Type.Drop:
            path = event.mimeData().urls()[0].toLocalFile()
            self._dispatch_dropped_path(path)
        event.acceptProposedAction()
        return True


class QtUI:
    DEFAULT_WINDOW_TITLE = f"untitled.tla - {tilia.constants.APP_NAME}"

    def __init__(self, q_application: QApplication, mw: TiliaMainWindow):
        self.app = None
        self.q_application = q_application
        self._setup_main_window(mw)
        self._setup_fonts()
        self._setup_sizes()
        self._setup_requests()
        self._setup_commands()
        self._setup_widgets()
        self._setup_dialog_manager()
        self._setup_menus()
        self._setup_windows()
        # Must run after every register() call: parents all QActions to the
        # main window so their shortcuts can fire from context menus, and
        # resolves shared shortcuts (e.g. range + hierarchy both bind "e"
        # and "s") into one application-level QShortcut per chord.
        commands.setup_shortcuts(self.main_window)

        self.is_error = False

    def __str__(self):
        return get_tilia_class_string(self)

    @property
    def timeline_width(self):
        return self.playback_area_width + 2 * self.playback_area_margin

    @property
    def window_title(self):
        return self.main_window.windowTitle()

    @window_title.setter
    def window_title(self, value: str):
        self.main_window.setWindowTitle(value)

    def _setup_sizes(self):
        self.playback_area_width = tilia.ui.timelines.constants.PLAYBACK_AREA_WIDTH
        self.playback_area_margin = tilia.ui.timelines.constants.PLAYBACK_AREA_MARGIN

    def _setup_requests(self):
        LISTENS = {
            (Post.APP_FILE_LOADED, self.on_file_loaded),
            (Post.APP_SETUP_FILE, self.on_file_setup),
            (Post.FILE_SAVED, self.on_file_saved),
            (Post.MEDIA_METADATA_TITLE_UPDATED, self.on_metadata_title_set_done),
            (Post.PLAYBACK_AREA_SET_WIDTH, self.on_timeline_set_width),
            (Post.WINDOW_OPEN, self.on_window_open),
            (Post.WINDOW_CLOSE, self.on_window_close),
            (Post.WINDOW_CLOSE_DONE, self.on_window_close_done),
            (Post.REQUEST_CLEAR_UI, self.on_clear_ui),
            (Post.TIMELINE_TYPE_INSTANCED, self.on_timeline_type_change),
            (Post.TIMELINE_TYPE_NOT_INSTANCED, self.on_timeline_type_change),
            (Post.DISPLAY_ERROR, display_error),
            (Post.UI_EXIT, self.exit),
            (Post.APP_UPDATE_AVAILABLE, self.on_update_available),
        }

        SERVES = {
            (Get.TIMELINE_WIDTH, lambda: self.timeline_width),
            (Get.PLAYBACK_AREA_WIDTH, lambda: self.playback_area_width),
            (Get.LEFT_MARGIN_X, lambda: self.playback_area_margin),
            (
                Get.RIGHT_MARGIN_X,
                lambda: self.playback_area_width + self.playback_area_margin,
            ),
            (Get.IS_BUSY, self.is_busy),
            (Get.WINDOW_CLOSED, self.close_window),
            (Get.WINDOW_GEOMETRY, self.get_window_geometry),
            (Get.WINDOW_STATE, self.get_window_state),
            (Get.PLAYER_CLASS, self.get_player_class),
            (Get.MAIN_WINDOW, lambda: self.main_window),
        }

        for post_, callback in LISTENS:
            listen(self, post_, callback)

        for request, callback in SERVES:
            serve(self, request, callback)

    def _setup_commands(self):
        window_commands = [
            ("window.open.metadata", WindowKind.MEDIA_METADATA, "Metadata", ""),
            # Ctrl+, is the usual key for an application's settings (Cmd+, on
            # macOS). QKeySequence.StandardKey.Preferences has no key on Windows.
            ("window.open.settings", WindowKind.SETTINGS, "&Settings", "Ctrl+,"),
            (
                "window.open.manage_timelines",
                WindowKind.MANAGE_TIMELINES,
                "Manage",
                "",
            ),
            ("window.open.about", WindowKind.ABOUT, "About", ""),
        ]

        for command, kind, text, shortcut in window_commands:
            commands.register(
                command,
                functools.partial(self.on_window_open, kind),
                text,
                shortcut=shortcut,
            )

        commands.register(
            "media.load.local",
            self.on_media_load_local,
            text="&Local...",
            shortcut="Ctrl+Shift+L",
        )

        commands.register(
            "media.load.youtube",
            self.on_media_load_youtube,
            text="&YouTube...",
        )

        commands.register(
            "timeline.element.inspect",
            self.on_timeline_element_inspect,
            text="Inspect",
        )

        commands.register("open_website_help", self.on_open_website_help, "&Help...")

        commands.register(
            "help.check_for_updates",
            lambda: tilia.updates.check_for_updates(silent=False),
            "Check for &Updates...",
        )

        # Not offered on Windows at all - see HelpMenu (tilia/ui/menus.py).
        if sys.platform != "win32":
            commands.register(
                "help.uninstall",
                self.on_uninstall,
                "&Uninstall TiLiA...",
            )

    def _setup_main_window(self, mw: TiliaMainWindow):
        self.main_window = mw
        if os.environ.get("ENVIRONMENT") != "test":
            self.main_window.install_drop_filter()
        self._reset_window_title()

    @staticmethod
    def _setup_fonts():
        fonts_dir = Path(__file__).parent / "fonts"
        fonts = ["MusAnalysis.otf"]
        for font in fonts:
            font_path = str(Path(fonts_dir, font).resolve())
            QFontDatabase.addApplicationFont(font_path)

    def _setup_dialog_manager(self):
        self.dialog_manager = DialogManager()

    def _setup_menus(self):
        self.menu_bar = TiliaMenuBar(self.main_window)
        self._setup_dynamic_menus()

    def _setup_dynamic_menus(self):
        self.kind_to_dynamic_menus = {
            kind: self.menu_bar.get_menu(TimelinesMenu).get_submenu(kind.menu_class)
            for kind in TimelineUI.__subclasses__()
            if kind.menu_class
        }
        self.update_dynamic_menus()

    def _setup_windows(self):
        self._windows: dict[WindowKind, QDialog | QDockWidget | None] = {
            WindowKind.INSPECT: None,
            WindowKind.MEDIA_METADATA: None,
            WindowKind.MANAGE_TIMELINES: None,
            WindowKind.ABOUT: None,
            WindowKind.SETTINGS: None,
        }

    def update_dynamic_menus(self):
        # `kind_to_dynamic_menus` is keyed by UI class, but the running
        # collection knows about backend classes — bridge through
        # `ui_cls.timeline_class` so the comparison is backend-vs-backend.
        instanced_backends = {tlui.timeline_class for tlui in get(Get.TIMELINE_UIS)}
        for ui_cls in TimelineUI.__subclasses__():
            if ui_cls.menu_class is None:
                continue
            if ui_cls.timeline_class in instanced_backends:
                self.show_dynamic_menus(ui_cls)
            else:
                self.hide_dynamic_menus(ui_cls)

    def show_dynamic_menus(self, ui_cls: type[TimelineUI]):
        self.kind_to_dynamic_menus[ui_cls].menuAction().setVisible(True)

    def hide_dynamic_menus(self, ui_cls: type[TimelineUI]):
        self.kind_to_dynamic_menus[ui_cls].menuAction().setVisible(False)

    def on_timeline_type_change(self, _: type[Timeline]):
        self.update_dynamic_menus()

    def on_timeline_set_width(self, value: int) -> None:
        if value < 0:
            raise ValueError(f"Timeline width must be positive. Got {value=}")

        self.playback_area_width = value
        post(Post.TIMELINE_WIDTH_SET_DONE, self.timeline_width)

    def launch(self):
        self.main_window.show()
        tilia.updates.check_for_updates(silent=True)
        return self.q_application.exec()

    def on_update_available(self, manager, update) -> None:
        from tilia.ui.dialogs.update import show_update_dialog

        # Called from a background thread — QTimer.singleShot with a context
        # object schedules the callable in the context's thread (main thread).
        QTimer.singleShot(
            0, self.main_window, lambda: show_update_dialog(manager, update)
        )

    def on_uninstall(self) -> None:
        if "__compiled__" not in globals():
            QMessageBox.information(
                self.main_window,
                "Uninstall TiLiA",
                "Uninstall is only available in the installed app - a source "
                "checkout has nothing registered to remove.",
            )
            return

        if not get(
            Get.FROM_USER_YES_OR_NO,
            "Uninstall TiLiA",
            "Remove TiLiA's file association and app-menu entry?\n\n"
            "Your settings, autosaves, and files are not affected.",
        ):
            return

        from tilia.lifecycle import uninstall

        QMessageBox.information(self.main_window, "Uninstall TiLiA", uninstall())

    def exit(self, code: int, cause: str | None = None):
        # Code = 0 means a successful run, code = 1 means an unhandled exception.
        self.q_application.exit(code)

    def get_window_geometry(self):
        return self.main_window.saveGeometry()

    def get_window_state(self):
        return self.main_window.saveState()

    def _set_window_title(self, title: str) -> None:
        self.window_title = f"{title} - {tilia.constants.APP_NAME}"

    def _reset_window_title(self) -> None:
        self.window_title = self.DEFAULT_WINDOW_TITLE

    def _set_window_title_from_metadata_title(self) -> None:
        title = get(Get.MEDIA_METADATA).get("title")
        if not title or title == MediaMetadata.REQUIRED_FIELDS.get("title"):
            # If there is no title, or title is the default, take title from file name
            title = Path(get(Get.FILE_PATH)).stem

        if not title:
            self._reset_window_title()  # pragma: no cover
        else:
            self._set_window_title(str(title))

    def on_metadata_title_set_done(self, title: str) -> None:
        if title:
            self._set_window_title(title)
        elif path := get(Get.FILE_PATH):
            self._set_window_title(Path(path).stem)
        else:
            self._reset_window_title()

    def on_file_saved(self, path: Path | str) -> None:
        self._set_window_title_from_metadata_title()

    def on_file_setup(self) -> None:
        self._reset_window_title()

    def on_file_loaded(self, file: OpenDocument) -> None:
        geometry, state = settings.get_file_geometry(file.file_path)
        if geometry and state:
            self.main_window.restoreGeometry(geometry)
            self.main_window.restoreState(state)

        # restoreState() also restores toolbar visibility, which may be stale or,
        # for states saved before toolbars had unique object names, belong to a
        # different timeline kind. The loaded timelines are the source of truth.
        self.timeline_uis.update_toolbar_visibility()

        self._set_window_title_from_metadata_title()

    def _setup_widgets(self):
        self.timeline_uis = TimelineUIs(self.main_window)
        self.player_toolbar = PlayerToolbar()
        self.options_toolbar = OptionsToolbar()

        self.main_window.addToolBar(self.player_toolbar)
        self.main_window.addToolBar(self.options_toolbar)

        self._long_op_toolbar = LongOperationToolbar()
        self.main_window.addToolBar(
            Qt.ToolBarArea.BottomToolBarArea, self._long_op_toolbar
        )

        self._zoom_toolbar = ZoomToolbar()
        self.main_window.addToolBar(
            Qt.ToolBarArea.BottomToolBarArea, self._zoom_toolbar
        )

    def on_window_open(self, kind: WindowKind):
        """Open a window of 'kind', if there is no window of that kind open.
        Otherwise, focus window of that kind."""

        kind_to_constructor = {
            WindowKind.INSPECT: self.open_inspect_window,
            WindowKind.MANAGE_TIMELINES: ManageTimelines,
            WindowKind.MEDIA_METADATA: self.open_media_metadata_window,
            WindowKind.ABOUT: self.open_about_window,
            WindowKind.SETTINGS: self.open_settings_window,
        }

        if not self._windows[kind]:
            window = kind_to_constructor[kind]()
        else:
            window = self._windows[kind]

        if window:
            self._windows[kind] = window
            if isinstance(window, QDialog):
                window.activateWindow()
            elif isinstance(window, QDockWidget):
                window.setFocus()
            window.raise_()

    def open_inspect_window(self):
        widget = Inspect(self.main_window)
        self.main_window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, widget)
        return widget

    def open_about_window(self):
        return About(self.main_window)

    @staticmethod
    def open_media_metadata_window():
        return MediaMetadataWindow()

    @staticmethod
    def open_settings_window():
        return SettingsWindow()

    def on_window_close(self, kind: WindowKind):
        if window := self._windows[kind]:
            window.close()
            self.on_window_close_done(kind)  # should post appropriate event instead

    def on_window_close_done(self, kind: WindowKind):
        self._windows[kind] = None

    def close_window(self, kind: WindowKind) -> bool:
        """Closes the window of `kind`, if it is open, and returns whether it is
        closed. It may stay open: the Metadata window, with edits not applied,
        asks first."""
        if window := self._windows[kind]:
            window.close()
        return not self.is_window_open(kind)

    def is_window_open(self, kind: WindowKind):
        return self._windows[kind] is not None

    def is_busy(self) -> bool:
        """Whether TiLiA is in the middle of something: a dialog is on screen,
        a long operation is running, or an event loop runs inside the main one
        (a dialog's, a menu's, or the player's while it waits for media)."""
        return (
            self.is_dialog_open()
            or self._long_op_toolbar.is_running
            or QThread.currentThread().loopLevel() > 1
        )

    def is_dialog_open(self) -> bool:
        """Whether a dialog is on screen. The Metadata window is modal too, but
        it is one of the windows, not a dialog."""
        widget = QApplication.activeModalWidget()
        return widget is not None and widget not in self._windows.values()

    def on_timeline_element_inspect(self):
        if not get(Get.TIMELINE_ELEMENTS_SELECTED):
            return
        self.on_window_open(WindowKind.INSPECT)

    @staticmethod
    def on_media_load_local():
        success, path = get(Get.FROM_USER_MEDIA_PATH)
        if success:
            post(Post.APP_MEDIA_LOAD, path)

    @staticmethod
    def on_media_load_youtube():
        accepted, url = get(
            Get.FROM_USER_STRING, "Load from Youtube", "Enter YouTube URL"
        )
        match = re.match(tilia.constants.YOUTUBE_URL_REGEX, url)
        if not accepted:
            return
        if not match:
            tilia.errors.display(tilia.errors.YOUTUBE_URL_INVALID, url)
            return

        # A link, with its scheme: a text without one is a file's path (FR-033).
        # The pattern's first group is what the text has before the host: a scheme
        # with its "//", "//" alone, or nothing.
        if not match[1]:
            url = f"https://{url}"
        elif match[1] == "//":
            url = f"https:{url}"
        post(Post.APP_MEDIA_LOAD, url)

    def on_clear_ui(self):
        """Closes all UI windows."""
        for window in self._windows.values():
            if window is not None:
                window.close()
        self.main_window.setFocus()
        self._reset_window_title()
        commands.execute("view.zoom.set", 1.0)

    @staticmethod
    def on_open_website_help():
        QDesktopServices.openUrl(QUrl(f"{tilia.constants.WEBSITE_URL}/help"))

    @staticmethod
    def show_crash_dialog(exception_info):
        dialog = CrashDialog(exception_info)
        dialog.exec()

    @staticmethod
    def get_player_class(media_type: str):
        return {
            "video": QtVideoPlayer,
            "audio": QtAudioPlayer,
            "youtube": YouTubePlayer,
        }[media_type]
