from __future__ import annotations

from PySide6.QtCore import QEventLoop, QTimer, QUrl, SignalInstance
from PySide6.QtMultimedia import (
    QAudio,
    QAudioDevice,
    QAudioOutput,
    QMediaDevices,
    QMediaPlayer,
)

from tilia.requests import Post, post
from tilia.ui.player import PlayerStatus

from .base import Player


def wait_for_signal(signal: SignalInstance, value):
    """
    Many Qt functions run on threads, and this wrapper makes sure that after starting a process, the right signal is emitted before continuing the TiLiA process.
    See _engine_stop of QtPlayer for an example implementation.

    :param signal: The signal to watch.
    :type signal: SignalInstance
    :param value: The "right" output value that signal should emit before continuing. (eg. on stopping player, playbackStateChanged emits StoppedState when player has been successfully stopped. Only then can we continue the rest of the update process.)
    """

    def signal_wrapper(func):
        timer = QTimer(singleShot=True, interval=200)
        loop = QEventLoop()
        success = False

        def value_checker(signal_value):
            if signal_value == value:
                nonlocal success
                success = True
                loop.quit()

        def check_signal(*args, **kwargs):
            nonlocal success
            if not func(*args, **kwargs):
                return False
            signal.connect(value_checker)
            timer.timeout.connect(loop.quit)
            timer.start()
            loop.exec()
            return timer.isActive() and success

        return check_signal

    return signal_wrapper


def wait_for_media_load(
    player: QMediaPlayer, source: QUrl, timeout: float
) -> bool | None:
    """Gives `player` `source`, and waits until the player has loaded it (True)
    or says it can't (False), or until `timeout` seconds have passed (False).
    Qt loads on a thread of its own, which takes longer on a busy computer.

    Keys reach TiLiA while it waits, so another load, or clearing the media, can
    give the player another source meanwhile. Then this load has been replaced,
    and None is returned: what replaced it reports for itself."""
    loop = QEventLoop()
    timer = QTimer(singleShot=True, interval=int(timeout * 1000))
    timer.timeout.connect(loop.quit)
    loaded: bool | None = None
    replaced = False

    def settle(value: bool) -> None:
        nonlocal loaded
        if loaded is None:
            loaded = value
        loop.quit()

    def on_source(new_source: QUrl) -> None:
        nonlocal replaced
        if new_source != source:
            replaced = True
            loop.quit()

    def on_status(status: QMediaPlayer.MediaStatus) -> None:
        if player.source() != source:
            return
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            settle(True)
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            settle(False)

    def on_error(error: QMediaPlayer.Error, _message: str) -> None:
        if player.source() == source and error != QMediaPlayer.Error.NoError:
            settle(False)

    player.sourceChanged.connect(on_source)
    player.mediaStatusChanged.connect(on_status)
    player.errorOccurred.connect(on_error)
    try:
        player.setSource(source)
        if loaded is None and not replaced:
            timer.start()
            loop.exec()
    finally:
        timer.stop()
        player.sourceChanged.disconnect(on_source)
        player.mediaStatusChanged.disconnect(on_status)
        player.errorOccurred.disconnect(on_error)
    return None if replaced else bool(loaded)


class QtPlayer(Player):
    MEDIA_TYPE = ""
    # How long to wait for Qt to load media, in seconds. Qt says at once when
    # it can't load a file; only a load that hangs waits this long.
    LOAD_TIMEOUT = 30

    def __init__(self):
        super().__init__()
        self.audio_output = QAudioOutput()
        self.audio_output.setDevice(QAudioDevice())
        self.media_devices = QMediaDevices()
        self.media_devices.audioOutputsChanged.connect(self.on_audio_outputs_changed)
        self._init_player()

    def _init_player(self):
        self.player = QMediaPlayer()
        self.player.setAudioOutput(self.audio_output)

    def on_media_load_done(self, path, start, end):
        super().on_media_load_done(path, start, end)
        post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.PLAYER_ENABLED)

    def on_audio_outputs_changed(self) -> None:
        """
        Connected to QMediaDevices.audioOutputsChanged.
        Sets the audio output to the default output device.
        """
        self.audio_output.setDevice(QAudioDevice())

    def _engine_load_media(self, media_path: str) -> bool | None:
        if self.player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            # A stopped player has nothing to stop: _engine_stop() would wait
            # out its whole timeout for a StoppedState signal that never comes.
            media_changes = self._media_changes
            self._engine_stop()  # Must be _engine_stop() instead of player.stop() to avoid freeze.
            if self._media_changes != media_changes:
                # Keys reach TiLiA while it waits for the player to stop:
                # another load, clearing the media, or media of another kind
                # took this load's place, and may have torn this player down.
                return None

        source = QUrl.fromLocalFile(media_path)
        if self.player.source() == source:
            # Qt ignores a source it has already and reports nothing, so the
            # wait below would fail. Cleared first, the media loads again as
            # any other does, from the file as it is now.
            self.player.setSource(QUrl())

        success = wait_for_media_load(self.player, source, self.LOAD_TIMEOUT)
        if success is None or self.player is None:
            # Replaced while it loaded, by another load or by clearing the
            # media, which may have torn this player down.
            return None
        if success:
            # Divides by 1000 as durations is expected to be in miliseconds
            self.on_media_duration_available(self.player.duration() / 1000)
        return success

    def _engine_get_current_time(self):
        return self.player.position() / 1000

    def _engine_seek(self, time: float) -> None:
        self.player.setPosition(int(time * 1000))

    def _engine_play(self) -> None:
        self.player.play()

    def _engine_pause(self) -> None:
        self.player.pause()

    def _engine_unpause(self) -> None:
        self.player.play()

    def _engine_stop(self):
        @wait_for_signal(
            self.player.playbackStateChanged, QMediaPlayer.PlaybackState.StoppedState
        )
        def stop():
            self.player.stop()
            return True

        return stop()

    def _engine_unload_media(self):
        if self.player.source().isEmpty():
            # Nothing loaded, so nothing to stop: _engine_stop() would wait out
            # its whole timeout for a StoppedState signal that never comes.
            return
        self._engine_stop()  # Must be _engine_stop() instead of player.stop() to avoid freeze.
        self.player.setSource(QUrl())

    def _engine_get_media_duration(self) -> float:
        return self.player.duration() / 1000

    def _engine_exit(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            self.player = None
        post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.NO_MEDIA)

    def _engine_set_volume(self, volume: int) -> None:
        log_volume = QAudio.convertVolume(
            volume / 100.0,
            QAudio.VolumeScale.LinearVolumeScale,
            QAudio.VolumeScale.LogarithmicVolumeScale,
        )
        self.audio_output.setVolume(log_volume)

    def _engine_set_mute(self, is_muted: bool) -> None:
        self.audio_output.setMuted(is_muted)

    def _engine_try_playback_rate(self, playback_rate: float) -> None:
        self.player.setPlaybackRate(playback_rate)

    def _engine_set_playback_rate(self, playback_rate: float) -> None:
        pass

    def _engine_loop(self, is_looping: bool) -> None:
        self.player.setLoops(
            QMediaPlayer.Loops.Infinite if is_looping else QMediaPlayer.Loops.Once
        )
