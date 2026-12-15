import json
import logging
import re
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QTimer, QUrl, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEngineFullScreenRequest,
    QWebEngineSettings,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView

import tilia.constants
import tilia.errors
from tilia.media.player import Player
from tilia.media.player.base import MediaTimeChangeReason
from tilia.requests import Get, Post, get, post
from tilia.ui.player import PlayerStatus, PlayerToolbarElement
from tilia.ui.windows.view_window import ViewWindow

logger = logging.getLogger(__name__)

# YouTube's player reports many of its own errors as the IFrame API's error 5:
# missing formats, failed decoding, live streams, protected content and any
# error it has no code for. The IFrame API does not say which; the player's
# own code does, read from its frame.
READ_YOUTUBE_ERROR_CODE = """(() => {
  try {
    const stats = document.getElementById("movie_player").getVideoStats();
    return JSON.parse(stats.debug_error).errorCode;
  } catch (e) {
    return null;
  }
})()"""

# The player's code for "offered no format I can decode". The Qt WebEngine
# bundled with PySide6 decodes VP9, AV1 and Opus but not H.264 or AAC, and
# YouTube offers some videos only as H.264 video or AAC audio. A reload is
# offered the same formats, so no refresh is offered for it.
NO_DECODABLE_FORMAT = "html5.missingapi"
NO_DECODABLE_FORMAT_MESSAGE = (
    "This video cannot be played in TiLiA: YouTube offers it only in formats"
    " TiLiA's player cannot decode (H.264 video or AAC audio). Try a more recent"
    " upload of the same recording on YouTube, which may be offered in formats"
    " TiLiA can play, or load a copy of the recording from your computer"
    " (File > Load media > Local...)."
)
HTML5_ERROR_MESSAGE = (
    "The requested content cannot be played in an HTML5 player or another error"
    " related to the HTML5 player has occurred."
)
# If the player's frame doesn't answer, the message is shown without its code.
READ_ERROR_CODE_TIMEOUT_MS = 2000


class PlayerTracker(QObject):
    def __init__(
        self,
        page,
        on_duration_available,
        set_current_time,
        set_is_playing,
        set_playback_rate,
        display_error,
        get_video_id,
        display_recoverable_error,
        display_html5_error,
    ):
        super().__init__()
        self.on_duration_available = on_duration_available
        self.set_current_time = set_current_time
        self.page = page
        self.set_is_playing = set_is_playing
        self.set_playback_rate = set_playback_rate
        self.player_toolbar_enabled = False
        self.display_error = display_error
        self.get_video_id = get_video_id
        self.display_recoverable_error = display_recoverable_error
        self.display_html5_error = display_html5_error

    @Slot("float")
    def on_new_time(self, time):
        self.set_current_time(time)

    @Slot("int")
    def on_player_state_change(self, state):
        if state == self.State.UNSTARTED.value:
            post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.WAITING_FOR_YOUTUBE)
            # Capture which video this query is for -- by the time the JS
            # round-trip resolves, a different video may already be loaded
            # (e.g. the user opened another YouTube-backed file), and a
            # stale duration must not be attributed to it.
            requested_video_id = self.get_video_id()
            self.page.runJavaScript(
                "getDuration()",
                lambda duration: self.on_duration_available(
                    duration, requested_video_id
                ),
            )
            self.player_toolbar_enabled = False
        elif state == self.State.PLAYING.value:
            if not self.player_toolbar_enabled:
                post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.PLAYER_ENABLED)
                self.player_toolbar_enabled = True
            self.set_is_playing(True)
        else:
            self.set_is_playing(False)

    @Slot("float")
    def on_set_playback_rate(self, playback_rate: float):
        self.set_playback_rate(playback_rate)

    @Slot(str)
    def on_error(self, message: str) -> None:
        self.display_error(message)

    @Slot(str)
    def on_recoverable_error(self, message: str) -> None:
        self.display_recoverable_error(message)

    @Slot()
    def on_html5_error(self) -> None:
        self.display_html5_error()

    @Slot(str)
    def _print(self, message: str) -> None:
        logger.debug(message)

    class State(Enum):
        UNSTARTED = -1
        ENDED = 0
        PLAYING = 1
        PAUSED = 2
        BUFFERING = 3
        VIDEO_CUED = 5


class UrlRequestInterceptor(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        name = QByteArray("Referer".encode())
        value = QByteArray("https://tilia-app.com/".encode())
        info.setHttpHeader(name, value)


class YouTubePlayer(Player):
    MEDIA_TYPE = "youtube"
    PATH_TO_HTML = Path(__file__).parent / "youtube.html"

    def __init__(self):
        super().__init__()
        self.video_id = None
        self._setup_web_engine()
        self._setup_web_channel()

    def _setup_web_engine(self):
        self.view = QWebEngineWindow()
        self.request_interceptor = UrlRequestInterceptor()
        self.is_web_page_loaded = False
        self.view.loadFinished.connect(self._on_web_page_load_finished)
        self.view.load(QUrl.fromLocalFile(self.PATH_TO_HTML.resolve().__str__()))

    def _setup_web_channel(self):
        self.channel = QWebChannel()
        self.shared_object = PlayerTracker(
            self.view.page(),
            self.on_media_duration_available,
            self.set_current_time,
            self.set_is_playing,
            self._engine_set_playback_rate,
            self.display_error,
            lambda: self.video_id,
            self.display_recoverable_error,
            self.display_html5_error,
        )
        self.channel.registerObject("backend", self.shared_object)
        self.view.page().setWebChannel(self.channel)
        self.view.page().setUrlRequestInterceptor(self.request_interceptor)

    def load_media(
        self,
        path: str | Path,
        start: float = 0.0,
        end: float = 0.0,
        initial_duration: float = 0.0,
    ):
        """
        Returns True if media loading has *started* successfully, False otherwise.
        Loading is asynchronous, and self.on_media_load_done will be called
         when it is completed.
        If initial_duration is provided, it will be available when returning.
        """
        if not self.view.isVisible():
            self.view.show()

        success = super().load_media(path, start, end)

        if initial_duration:
            # This ensures duration is available
            # after opening a file, as self.on_media_duration_available
            # will not be called immediately by the engine.
            self.on_media_duration_available(initial_duration)

        return success

    def on_media_load_done(self, path, start, end):
        self.media_path = str(path)
        self.playback_start = start

        post(
            Post.PLAYER_URL_CHANGED,
            self.media_path,
        )

        post(Post.PLAYER_CURRENT_TIME_CHANGED, 0.0, MediaTimeChangeReason.LOAD)

        self.is_media_loaded = True

    def on_media_duration_available(self, duration, requested_video_id=None):
        # requested_video_id is the video this query was issued for; if a
        # different video has loaded by the time the JS round-trip resolves
        # (e.g. the user opened another YouTube-backed file), this result
        # is stale and must not be applied.
        if requested_video_id is not None and requested_video_id != self.video_id:
            return
        if duration == self.duration:
            return
        if not duration:
            return self.retry_get_duration(requested_video_id)

        # Only the engine's answer carries a video id. load_media's
        # initial_duration doesn't, and may not be the real length.
        super().on_media_duration_available(
            duration, is_late=requested_video_id is not None
        )

    def set_current_time(self, time):
        self.check_seek_outside_loop(time)
        if self.check_not_loop_back(time):
            self.current_time = time
            post(
                Post.PLAYER_CURRENT_TIME_CHANGED,
                time,
                MediaTimeChangeReason.PLAYBACK,
            )

    def retry_get_duration(self, requested_video_id=None):
        QTimer.singleShot(
            500,
            self.view,
            lambda: self._engine_get_media_duration(requested_video_id),
        )

    def display_error(self, message: str):
        tilia.errors.display(
            tilia.errors.YOUTUBE_PLAYER_ERROR, message + f"\nVideo ID: {self.video_id}"
        )

    def display_recoverable_error(self, message: str):
        self.display_error(message)
        if get(
            Get.FROM_USER_YES_OR_NO,
            "YouTube Player Error",
            "Would you like to try and refresh the page?",
        ):
            self.view.reload()

    def display_html5_error(self):
        """Shows YouTube's error 5, worded by the player's own error code."""
        frames = self.view.page().mainFrame().children()
        codes = []
        is_shown = False

        def show(code):
            nonlocal is_shown
            if not is_shown:
                is_shown = True
                self.on_html5_error_code(code)

        def collect(code):
            codes.append(code)
            if code == NO_DECODABLE_FORMAT or len(codes) == len(frames):
                show(next((c for c in codes if c), None))

        if not frames:
            return show(None)
        for frame in frames:
            frame.runJavaScript(READ_YOUTUBE_ERROR_CODE, collect)
        QTimer.singleShot(READ_ERROR_CODE_TIMEOUT_MS, self.view, lambda: show(None))

    def on_html5_error_code(self, code: str | None):
        if code == NO_DECODABLE_FORMAT:
            self.display_error(NO_DECODABLE_FORMAT_MESSAGE)
        else:
            self.display_recoverable_error(HTML5_ERROR_MESSAGE)

    @staticmethod
    def get_id_from_url(url):
        return re.match(tilia.constants.YOUTUBE_URL_REGEX, url)[6]

    def set_is_playing(self, value):
        self.is_playing = value
        post(Post.PLAYER_UI_UPDATE, PlayerToolbarElement.TOGGLE_PLAY_PAUSE, value)

    def _on_web_page_load_finished(self):
        self.is_web_page_loaded = True

    def _engine_load_media(self, media_path: str) -> bool:
        self.video_id = self.get_id_from_url(media_path)

        def load_video():
            # As a JSON string, as the score converter passes its score.
            self.view.page().runJavaScript(f"loadVideo({json.dumps(self.video_id)})")

        if self.is_web_page_loaded:
            load_video()
        else:
            self.view.loadFinished.connect(load_video)

        return True

    def _play_loop(self) -> None:
        pass

    def _engine_seek(self, time: float) -> None:
        if not self.is_media_loaded:
            return

        self.view.page().runJavaScript(f"seekTo({time})")

    def _engine_play(self) -> None:
        self.view.page().runJavaScript("play()")

    def _engine_pause(self):
        self.view.page().runJavaScript("pause()")

    def _engine_unpause(self):
        self.view.page().runJavaScript("play()")

    def _engine_stop(self):
        self.view.page().runJavaScript("pause()")
        self._engine_seek(0)

    def _engine_unload_media(self):
        if self.is_web_page_loaded:
            self.view.page().runJavaScript("stop()")
        self.view.hide()
        self.video_id = None
        self.shared_object.player_toolbar_enabled = False

    def _engine_get_media_duration(self, requested_video_id=None):
        self.view.page().runJavaScript(
            "getDuration()",
            lambda duration: self.on_media_duration_available(
                duration, requested_video_id
            ),
        )

    def _engine_exit(self):
        self.view.deleteLater()
        post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.NO_MEDIA)

    def _engine_get_current_time(self) -> float:
        return self.current_time

    def _engine_set_volume(self, volume: int) -> None:
        self.view.page().runJavaScript(f"setVolume({volume})")

    def _engine_set_mute(self, is_muted: bool) -> None:
        if is_muted:
            self.view.page().runJavaScript("mute()")
        else:
            self.view.page().runJavaScript("unMute()")

    def _engine_try_playback_rate(self, playback_rate: float) -> None:
        self.view.page().runJavaScript(f"tryPlaybackRate({playback_rate})")

    def _engine_set_playback_rate(self, playback_rate: float) -> None:
        post(
            Post.PLAYER_UI_UPDATE, PlayerToolbarElement.SPINBOX_PLAYBACK, playback_rate
        )

    def _engine_loop(self, is_looping: bool) -> None:
        self.view.page().runJavaScript(f"setLoop({1 if is_looping else 0})")


class QWebEngineWindow(ViewWindow, QWebEngineView):
    def __init__(self):
        super().__init__("TiLiA Player", menu_title="YouTube Player")
        self.page().fullScreenRequested.connect(self._toggle_full_screen)
        self.settings().setAttribute(
            QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True
        )
        self.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )
        self.settings().setAttribute(
            QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False
        )
        self.resize(800, 600)

    def _toggle_full_screen(self, request: QWebEngineFullScreenRequest) -> None:
        request.accept()
        self.showFullScreen() if request.toggleOn() else self.showNormal()
