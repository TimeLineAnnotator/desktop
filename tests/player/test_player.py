import os
import sys
import time
import wave
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from tests.constants import EXAMPLE_MEDIA_PATH
from tests.mock import Serve
from tests.utils import EXAMPLE_VIDEO_FILENAME, load_local_media
from tilia.media.player.qtplayer import QtPlayer
from tilia.requests import Get, Post, get, post
from tilia.ui import commands


@pytest.fixture
def conservative_player_stop(tilia):
    """
    Increases player.SLEEP_AFTER_STOP to 5 seconds if on CI.
    Avoids freezes when setting URL after stop. Workaround for running tests on CI.
    Proper handling of player status changes would be a more robust solution.
    """

    original_sleep_after_stop = tilia.player.SLEEP_AFTER_STOP
    if os.getenv("CI") == "true":
        tilia.player.SLEEP_AFTER_STOP = 5
    yield
    tilia.player.SLEEP_AFTER_STOP = original_sleep_after_stop


def load_example():
    post(Post.APP_MEDIA_LOAD, EXAMPLE_MEDIA_PATH)


class TestSeek:
    @pytest.mark.parametrize(
        "time, expected",
        [(50, 50), (150, 100), (-10, 0)],
        ids=["in_bounds", "past_end", "negative"],
    )
    def test_seek_is_clamped_to_media_bounds(self, tilia_state, time, expected):
        tilia_state.duration = 100
        commands.execute("media.seek", time)
        assert tilia_state.current_time == expected


@pytest.mark.skipif(os.getenv("CI") == "true", reason="Tests are flaky on CI.")
class TestPlayer:
    def test_unload_media(self, tilia):
        load_example()
        post(Post.APP_CLEAR)

    def test_unload_media_after_playing(self, tilia):
        load_example()
        commands.execute("media.toggle_play", False)
        commands.execute("media.toggle_play", True)
        post(Post.APP_CLEAR)

    def test_unload_media_while_playing(self, tilia):
        load_example()
        commands.execute("media.toggle_play", False)
        post(Post.APP_CLEAR)

    @pytest.mark.skip(
        reason=(
            "Passes on its own, but in a parallel full-suite run the "
            "xdist worker died with a Windows heap-corruption error "
            "(0xc0000374) inside the Qt media engine while changing the rate. "
            "Skipped until that is understood."
        )
    )
    def test_change_playback_rate_with_audio_loaded(self, tilia, qtui):
        # Turning the playback-rate spinbox on the player toolbar
        # while audio is loaded must change the player's actual rate.
        load_example()

        qtui.player_toolbar.playback_rate_spinbox.setValue(1.5)

        assert tilia.player.player.playbackRate() == 1.5


class TestStop:
    # Unlike the tests above, these never start playback: they only load
    # media and stop it, so they don't hit the engine timing that makes the
    # rest of this module flaky on CI, and they run there.

    def test_stop_while_paused_resets_to_start(self, tilia):
        # Stopping while paused (i.e. not playing, but not at the
        # start either) must bring the current time back to the start and
        # leave playback stopped.
        load_example()
        tilia.player.current_time = 5.0

        commands.get_qaction("media.stop").trigger()

        assert tilia.player.current_time == 0
        assert not tilia.player.is_playing

    def test_stop_while_stopped_changes_nothing(self, tilia):
        # Stopping while already stopped (current_time == 0, not
        # playing) must be a no-op. Player.stop (tilia/media/player/base.py)
        # early-returns before touching the engine in that case.
        load_example()

        with patch.object(tilia.player, "_engine_stop") as mock_engine_stop:
            commands.get_qaction("media.stop").trigger()

        mock_engine_stop.assert_not_called()
        assert tilia.player.current_time == 0
        assert not tilia.player.is_playing

    def test_a_video_load_while_it_stops(self, tilia, qtui, resources, monkeypatch):
        # Keys reach TiLiA while it waits for the engine to stop. Media of
        # another kind loaded then tears that engine down.
        load_example()
        tilia.player.current_time = 5.0
        uncaught = []  # Exceptions in Qt slots go to sys.excepthook.
        monkeypatch.setattr(sys, "excepthook", lambda *info: uncaught.append(info[1]))
        video = str((resources / EXAMPLE_VIDEO_FILENAME).resolve())

        with while_stopping(lambda: load_local_media(video)):
            commands.get_qaction("media.stop").trigger()

        assert uncaught == []
        assert tilia.player.MEDIA_TYPE == "video"
        assert tilia.player.media_path == video


def process_events_for(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


class TestReplacePlayerWhilePlaying:
    # Loading local video over local audio, or audio over video, replaces the
    # player with one of the other kind. These play real media, muted.

    @pytest.fixture
    def uncaught(self, monkeypatch):
        # Qt hands exceptions raised in its slots (like the play loop's timer)
        # to sys.excepthook, where the app shows its crash dialog and exits.
        # They never reach pytest, so collect them here.
        exceptions = []
        monkeypatch.setattr(sys, "excepthook", lambda *info: exceptions.append(info[1]))
        return exceptions

    @pytest.mark.parametrize(
        "first,second",
        [("audio", "video"), ("video", "audio")],
        ids=["video-over-playing-audio", "audio-over-playing-video"],
    )
    def test_loading_the_other_kind_while_playing(
        self, tilia, qtui, resources, uncaught, first, second
    ):
        paths = {
            "audio": EXAMPLE_MEDIA_PATH,
            "video": str((resources / EXAMPLE_VIDEO_FILENAME).resolve()),
        }
        load_local_media(paths[first])
        tilia.player.audio_output.setMuted(True)
        commands.execute("media.toggle_play", True)
        process_events_for(0.3)

        load_local_media(paths[second])
        process_events_for(0.5)  # several ticks of any play loop left running

        assert uncaught == []
        assert tilia.player.MEDIA_TYPE == second
        assert not tilia.player.is_playing


def write_silence(path: Path, seconds: float) -> None:
    """Writes a silent WAV file `seconds` long at `path`."""
    rate = 8000
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(b"\0\0" * int(rate * seconds))


class TestLoadTheMediaAlreadyLoaded:
    # Qt's player ignores the source it has already, and reports nothing for
    # it, so loading the media already loaded used to fail. These use the real
    # player, on a file of their own.

    @pytest.fixture
    def take(self, tmp_path):
        path = tmp_path / "take1.wav"
        write_silence(path, 2)
        return path

    def test_loads_again_from_the_start(self, tilia, qtui, tilia_errors, take):
        load_local_media(take)
        commands.execute("media.seek", 1.5)
        assert tilia.player.player.position() == 1500

        load_local_media(take)

        tilia_errors.assert_no_error()
        assert tilia.player.is_media_loaded
        assert tilia.player.media_path == str(take)
        assert get(Get.MEDIA_DURATION) == 2
        assert tilia.player.player.position() == 0

        tilia.player.audio_output.setMuted(True)
        commands.execute("media.toggle_play", True)
        process_events_for(0.3)
        commands.execute("media.toggle_play", False)
        assert tilia.player.current_time < 1.5

    def test_reads_the_file_again(self, tilia, qtui, tilia_errors, take):
        # For example, the recording was replaced.
        load_local_media(take)

        write_silence(take, 3)
        load_local_media(take)

        tilia_errors.assert_no_error()
        assert tilia.player.is_media_loaded
        assert get(Get.MEDIA_DURATION) == 3

    def test_loads_after_it_failed(self, tilia, qtui, tilia_errors, take):
        take.write_bytes(b"not audio")
        load_local_media(take)
        tilia_errors.assert_in_error_title("Media load failed")
        tilia_errors.errors.clear()

        write_silence(take, 2)
        load_local_media(take)

        tilia_errors.assert_no_error()
        assert tilia.player.is_media_loaded
        assert get(Get.MEDIA_DURATION) == 2


class TestLoadWait:
    # TiLiA waits until Qt's player says it has loaded the media, or that it
    # can't. Qt loads on a thread of its own, slower on a busy computer.

    def test_a_slow_load_counts_as_loaded(self, tilia, qtui, tilia_errors, tmp_path):
        take1, take2 = tmp_path / "take1.wav", tmp_path / "take2.wav"
        write_silence(take1, 2)
        write_silence(take2, 3)
        load_local_media(take1)  # So that the player is the one for audio.
        player = tilia.player.player
        set_source = player.setSource

        def set_source_late(source):
            # Qt starts loading half a second late, as on a busy computer.
            QTimer.singleShot(500, lambda: set_source(source))

        with patch.object(player, "setSource", set_source_late):
            load_local_media(take2)

        tilia_errors.assert_no_error()
        assert tilia.player.media_path == str(take2)
        assert get(Get.MEDIA_DURATION) == 3

    @pytest.mark.parametrize("content", [b"not audio", None], ids=["bad", "missing"])
    def test_a_bad_file_fails_at_once(
        self, tilia, qtui, tilia_errors, tmp_path, content
    ):
        take = tmp_path / "take1.wav"
        if content is not None:
            take.write_bytes(content)

        start = time.monotonic()
        load_local_media(take)
        waited = time.monotonic() - start

        tilia_errors.assert_in_error_title("Media load failed")
        assert not tilia.player.is_media_loaded
        assert waited < QtPlayer.LOAD_TIMEOUT / 4


def spin(seconds: float) -> None:
    """Runs an event loop for `seconds`, as a dialog on screen does."""
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


def while_loading(path: Path, action):
    """While Qt's player loads `path`, runs `action` inside TiLiA's wait for it,
    as a key pressed while "Loading media..." shows does."""
    set_source = QMediaPlayer.setSource

    def set_source_then_act(player, source):
        set_source(player, source)
        if source == QUrl.fromLocalFile(str(path)):
            QTimer.singleShot(0, action)

    return patch.object(QMediaPlayer, "setSource", set_source_then_act)


def while_stopping(action):
    """The first time Qt's player is stopped, runs `action` inside TiLiA's wait
    for it to stop, as a key pressed then does."""
    stop = QMediaPlayer.stop
    done = []

    def stop_then_act(player):
        stop(player)
        if not done:
            done.append(True)
            QTimer.singleShot(0, action)

    return patch.object(QMediaPlayer, "stop", stop_then_act)


def media_load_steps(tilia) -> int:
    return [step["action"] for step in tilia.undo_manager.stack].count("media load")


# How long the action spends in the dialog it opens, if any: with time, the
# media being loaded finishes loading meanwhile.
IN_THE_DIALOG = pytest.mark.parametrize(
    "in_the_dialog", [0, 0.5], ids=["at once", "after a while"]
)


class TestSomethingElseDuringALoad:
    # Keys reach TiLiA while it waits for Qt to load media, so another load, or
    # a new file, can take the load's place. What took its place wins, and the
    # load it replaced ends without a word.

    @pytest.fixture
    def uncaught(self, monkeypatch):
        # The key's action runs in a Qt slot, whose exceptions go to
        # sys.excepthook (the app's crash dialog), never to pytest.
        exceptions = []
        monkeypatch.setattr(sys, "excepthook", lambda *info: exceptions.append(info[1]))
        return exceptions

    @pytest.fixture
    def takes(self, tilia, qtui, tmp_path) -> tuple[Path, Path]:
        """a.wav, 2 s, and b.wav, 3 s. first.wav, 1 s, is loaded."""
        first, a, b = (tmp_path / name for name in ("first.wav", "a.wav", "b.wav"))
        for path, seconds in ((first, 1), (a, 2), (b, 3)):
            write_silence(path, seconds)
        load_local_media(first)
        return a, b

    @IN_THE_DIALOG
    def test_another_load(self, tilia, tilia_errors, uncaught, takes, in_the_dialog):
        a, b = takes
        steps = media_load_steps(tilia)

        def load_b():
            spin(in_the_dialog)
            load_local_media(b)

        with while_loading(a, load_b):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.media_path == str(b)
        assert tilia.player.player.source() == QUrl.fromLocalFile(str(b))
        assert get(Get.MEDIA_DURATION) == 3
        assert media_load_steps(tilia) == steps + 1

    def test_a_video_load(self, tilia, tilia_errors, uncaught, takes, resources):
        a, _ = takes
        video = str((resources / EXAMPLE_VIDEO_FILENAME).resolve())
        steps = media_load_steps(tilia)

        def load_video():
            spin(0.5)
            load_local_media(video)

        with while_loading(a, load_video):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.MEDIA_TYPE == "video"
        assert tilia.player.player is not None
        assert tilia.player.media_path == video
        assert media_load_steps(tilia) == steps + 1

    @IN_THE_DIALOG
    def test_a_new_file(self, tilia, tilia_errors, uncaught, takes, in_the_dialog):
        a, _ = takes

        def new_file():
            spin(in_the_dialog)
            with Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)):
                commands.execute("file.new")

        with while_loading(a, new_file):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.media_path == ""
        assert not tilia.player.is_media_loaded
        assert tilia.player.player.source().isEmpty()
        assert not tilia.is_file_modified()

    def test_a_new_file_while_audio_replaces_video(
        self, tilia, qtui, tilia_errors, uncaught, tmp_path, resources
    ):
        # The load replaces the video player with one for audio, which is the
        # app's as soon as it exists: the new file clears that one.
        load_local_media((resources / EXAMPLE_VIDEO_FILENAME).resolve())
        commands.execute("media.seek", 5.0)
        a = tmp_path / "a.wav"
        write_silence(a, 2)

        def new_file():
            with Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)):
                commands.execute("file.new")

        with while_loading(a, new_file):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.MEDIA_TYPE == "audio"
        assert tilia.player.media_path == ""
        assert tilia.player.player.source().isEmpty()

    # Before it sets the source, a load stops the player if it isn't stopped,
    # and waits for that too.

    @pytest.fixture(params=["paused", "playing"])
    def played(self, request, tilia, takes) -> tuple[Path, Path]:
        """As `takes`, with first.wav playing, or played a little and paused.
        Either way, a load stops it first."""
        tilia.player.audio_output.setMuted(True)
        commands.execute("media.toggle_play", True)
        spin(0.2)
        if request.param == "paused":
            commands.execute("media.toggle_play", False)
        assert tilia.player.player.playbackState() == (
            QMediaPlayer.PlaybackState.PausedState
            if request.param == "paused"
            else QMediaPlayer.PlaybackState.PlayingState
        )
        return takes

    def test_another_load_while_it_stops(self, tilia, tilia_errors, uncaught, played):
        a, b = played
        steps = media_load_steps(tilia)

        with while_stopping(lambda: load_local_media(b)):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.media_path == str(b)
        assert tilia.player.player.source() == QUrl.fromLocalFile(str(b))
        assert get(Get.MEDIA_DURATION) == 3
        assert media_load_steps(tilia) == steps + 1

    def test_a_video_load_while_it_stops(
        self, tilia, tilia_errors, uncaught, played, resources
    ):
        a, _ = played
        video = str((resources / EXAMPLE_VIDEO_FILENAME).resolve())
        steps = media_load_steps(tilia)

        with while_stopping(lambda: load_local_media(video)):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.MEDIA_TYPE == "video"
        assert tilia.player.media_path == video
        assert media_load_steps(tilia) == steps + 1

    def test_a_new_file_while_it_stops(self, tilia, tilia_errors, uncaught, played):
        a, _ = played

        def new_file():
            with Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)):
                commands.execute("file.new")

        with while_stopping(new_file):
            load_local_media(a)

        assert uncaught == []
        tilia_errors.assert_no_error()
        assert tilia.player.media_path == ""
        assert tilia.player.player.source().isEmpty()
        assert not tilia.is_file_modified()

    def test_no_stop_when_nothing_plays(self, tilia, takes):
        # Stopping waits up to 200 ms for Qt to say it has stopped, which a
        # player that is stopped already never says.
        a, _ = takes
        with patch.object(
            tilia.player, "_engine_stop", wraps=tilia.player._engine_stop
        ) as stop:
            load_local_media(a)

        stop.assert_not_called()
        assert tilia.player.media_path == str(a)


class TestClearWithoutMedia:
    def test_does_not_wait_for_the_engine_to_stop(self, tilia):
        # With nothing loaded the engine is already stopped, so it never
        # reports stopping. Clearing used to wait the whole 200ms timeout for
        # that report, which every test's teardown paid.
        start = time.monotonic()
        post(Post.APP_CLEAR)

        assert time.monotonic() - start < 0.1
