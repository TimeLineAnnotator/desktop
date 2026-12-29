from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QTimer

import tilia.errors
from tilia.filenames import (
    MAX_FILENAME_BYTES,
    UNSAFE_FILENAME_CHARACTERS,
    cut_to_length,
    utf8_length,
)
from tilia.log import logger
from tilia.media import exporter
from tilia.requests import (
    Get,
    Post,
    get,
    listen,
    post,
    serve,
    stop_listening_to_all,
    stop_serving_all,
)
from tilia.ui import commands
from tilia.ui.player import PlayerStatus
from tilia.utils import get_tilia_class_string


class MediaTimeChangeReason(Enum):
    PLAYBACK = auto()
    SEEK = auto()
    LOAD = auto()


class Player(ABC):
    UPDATE_INTERVAL = 100
    E = UPDATE_INTERVAL / 500
    MEDIA_TYPE = None

    def __init__(self):
        super().__init__()

        self._setup_requests()
        self._setup_commands()
        self.is_media_loaded = False
        self.duration = 0.0
        self.playback_start = 0.0
        self.playback_end = 0.0
        self.current_time = 0.0
        self.media_path = ""
        self.is_playing = False
        self.is_looping = False
        self.loop_start = 0
        self.loop_end = 0
        # Counts loads, clearings of the media and the player's teardown. Keys
        # reach TiLiA while it waits for the engine, so another of these can
        # come in while one waits: see stop() and load_media().
        self._media_changes = 0
        self.qtimer = QTimer()
        self.qtimer.timeout.connect(self._play_loop)

    def __str__(self):
        return get_tilia_class_string(self)

    def _setup_commands(self):
        commands.register(
            "media.stop", self.stop, text="Stop", icon="MediaPlaybackStop"
        )
        commands.register("media.toggle_play", self.toggle_play)
        commands.register("media.seek", self.on_seek)
        commands.register("media.volume.change", self.on_volume_change)
        commands.register("media.volume.mute", self.on_volume_mute)
        commands.register("media.playback_rate.try", self.on_playback_rate_try)
        commands.register("media.export_audio", self.on_export_audio)
        commands.register("media.export_audio.many", self.on_export_audio_many)

    def _setup_requests(self):
        LISTENS = {
            (Post.PLAYER_CURRENT_LOOP_CHANGED, self.on_loop_changed),
        }

        SERVES = {
            (Get.MEDIA_CURRENT_TIME, lambda: self.current_time),
            (Get.MEDIA_PATH, lambda: self.media_path),
            (Get.MEDIA_TYPE, lambda: self.MEDIA_TYPE),
        }

        for post_, callback in LISTENS:
            listen(self, post_, callback)

        for request, callback in SERVES:
            serve(self, request, callback)

    @property
    def playback_length(self):
        return self.playback_end - self.playback_start

    def load_media(
        self,
        path: str | Path,
        start: float = 0.0,
        end: float = 0.0,
        initial_duration: float = False,
    ) -> bool | None:
        """True if the media loaded, False if it didn't (the error is shown), and
        None if another load, or clearing the media, replaced this one while
        the engine stopped or loaded: what replaced it reports for itself."""
        # Initial_duration is only used by YouTube player
        self._media_changes += 1
        media_changes = self._media_changes
        if self.is_playing:
            self.stop()
            if self._media_changes != media_changes:
                return None

        success = self._engine_load_media(path)
        if success is None:
            return None
        if not success:
            tilia.errors.display(tilia.errors.MEDIA_LOAD_FAILED, path)
            return False
        self.on_media_load_done(path, start, end)
        return True

    def on_media_load_done(self, path, start, end):
        self.media_path = str(path)
        self.playback_start = start

        post(
            Post.PLAYER_URL_CHANGED,
            self.media_path,
        )

        post(Post.PLAYER_CURRENT_TIME_CHANGED, 0.0, MediaTimeChangeReason.LOAD)

        self.is_media_loaded = True

    def on_media_duration_available(
        self, duration: float, is_late: bool = False
    ) -> None:
        # is_late: this is the engine's answer, arriving after load_media
        # returned and recorded its undo state.
        self.playback_end = self.duration = duration
        post(Post.PLAYER_DURATION_AVAILABLE, duration, is_late=is_late)

    def setup_playback_start_and_end(self, start, end):
        self.playback_start = start
        self.playback_end = end or self.duration

        start or self._engine_seek(start)

    def unload_media(self):
        self._media_changes += 1
        self._engine_unload_media()
        self.is_media_loaded = False
        self.duration = 0.0
        self.current_time = 0.0
        self.media_path = ""
        self.is_playing = False
        self.is_looping = False
        post(Post.PLAYER_CANCEL_LOOP)
        post(Post.PLAYER_UPDATE_CONTROLS, PlayerStatus.NO_MEDIA)

    def toggle_play(self, toggle_is_playing: bool):
        if toggle_is_playing:
            if self.is_looping:
                self.on_seek(self.loop_start)
            self._engine_play()
            self.is_playing = True
            self.start_play_loop()

        else:
            self._engine_pause()
            self.stop_play_loop()
            self.is_playing = False

    def stop(self):
        """Stops music playback and resets slider position"""
        if not self.is_playing and self.current_time == 0.0:
            return

        media_changes = self._media_changes
        self._engine_stop()
        self.stop_play_loop()
        self.is_playing = False
        if self._media_changes != media_changes:
            # Keys reach TiLiA while the engine stops: a load, clearing the
            # media, or media of another kind came in meanwhile. It has seen to
            # the player, and may have torn the engine down.
            return

        if self.is_looping:
            self.is_looping = False
            post(Post.PLAYER_CANCEL_LOOP)

        self._engine_seek(self.playback_start)
        self.current_time = self.playback_start

        post(Post.PLAYER_STOPPED)
        post(
            Post.PLAYER_CURRENT_TIME_CHANGED,
            self.current_time,
            MediaTimeChangeReason.PLAYBACK,
        )

    def on_loop_changed(self, start_time, end_time):
        self.is_looping = start_time != end_time
        if end_time == get(Get.MEDIA_DURATION):
            if start_time != 0:
                end_time -= self.E
            else:
                self._engine_loop(True)

        self.loop_start = start_time
        self.loop_end = end_time

    def on_volume_change(self, volume: int) -> None:
        self._engine_set_volume(volume)

    def on_volume_mute(self, is_muted: bool) -> None:
        self._engine_set_mute(is_muted)

    def on_playback_rate_try(self, playback_rate: float) -> None:
        self._engine_try_playback_rate(playback_rate)

    def on_seek(self, time: float, seek_if_playing: bool = True) -> None:
        if not seek_if_playing and self.is_playing:
            return

        # Components rebuilt from saved or recorded state may sit slightly
        # past the media end (see tilia.timelines.base.media_bounds), and
        # clicking one seeks to its time.
        time = min(max(time, 0.0), get(Get.MEDIA_DURATION))

        if self.is_media_loaded:
            self.check_seek_outside_loop(time)

            self._engine_seek(time)

        self.current_time = time

        post(
            Post.PLAYER_CURRENT_TIME_CHANGED,
            self.current_time,
            MediaTimeChangeReason.SEEK,
        )

    def _can_export_audio(self) -> bool:
        """Whether the loaded media can be exported from. If not, says why,
        before the user is asked where to export to."""
        if not self.media_path:
            reason = "No audio file is loaded."
        elif self.MEDIA_TYPE != "audio":
            reason = "Can only export from audio files."
        elif source_error := exporter.source_error(self.media_path):
            reason = f"Could not read {self.media_path}: {source_error}"
        else:
            return True
        tilia.errors.display(tilia.errors.EXPORT_AUDIO_FAILED, reason)
        return False

    @staticmethod
    def _get_export_audio_filename(segment_name: str) -> str:
        return f"{get(Get.MEDIA_TITLE)}_{segment_name}"

    def on_export_audio(self, segment_name: str, start_time: float, end_time: float):
        if not self._can_export_audio():
            return

        success, path = get(
            Get.FROM_USER_SAVE_PATH,
            title="Export audio",
            initial_filename=self._get_export_audio_filename(segment_name),
            filter="WAV file (*.wav)",
        )

        if not success:
            return

        exporter.export_audio(
            source_path=get(Get.MEDIA_PATH),
            destination_path=path,
            start_time=start_time,
            end_time=end_time,
        )

    # Kept free in a name's byte budget for the " (N)" that tells clashing
    # names apart and for the extension.
    EXPORT_AUDIO_SUFFIX_ROOM = utf8_length(" (9999).wav")

    def on_export_audio_many(self, segments: list[tuple[str, float, float]]) -> None:
        """Exports each (name, start, end) segment to its own WAV file in a
        folder the user chooses once. Characters a file name can't hold become
        "_", and a name too long for a file name is cut to fit. Names that
        would clash, with each other or with a file already in the folder, get
        a " (2)", " (3)", ... suffix. A segment that fails to export doesn't
        stop the others; the failed ones are reported together at the end.
        """
        if not self._can_export_audio():
            return

        success, directory = get(Get.FROM_USER_DIRECTORY, title="Export audio")
        if not success or not directory:
            return

        directory = Path(directory)
        used_names: set[str] = set()
        failed: list[str] = []
        for segment_name, start_time, end_time in segments:
            stem = cut_to_length(
                UNSAFE_FILENAME_CHARACTERS.sub(
                    "_", self._get_export_audio_filename(segment_name)
                ),
                MAX_FILENAME_BYTES - self.EXPORT_AUDIO_SUFFIX_ROOM,
            )
            filename = f"{stem}.wav"
            suffix = 2
            while filename.lower() in used_names or (directory / filename).exists():
                filename = f"{stem} ({suffix}).wav"
                suffix += 1
            used_names.add(filename.lower())

            try:
                exporter.export_audio(
                    source_path=get(Get.MEDIA_PATH),
                    destination_path=directory / filename,
                    start_time=start_time,
                    end_time=end_time,
                )
            except Exception as e:
                logger.error(f"Exporting audio for {segment_name!r} failed: {e!r}")
                failed.append(f"{segment_name}: {e}")

        if failed:
            tilia.errors.display(
                tilia.errors.EXPORT_AUDIO_FAILED,
                f"Could not export {len(failed)} of {len(segments)} units:\n"
                + "\n".join(failed),
            )

    def start_play_loop(self):
        self.qtimer.start(self.UPDATE_INTERVAL)

    def stop_play_loop(self):
        self.qtimer.stop()

    def _play_loop(self) -> None:
        self.current_time = self._engine_get_current_time() - self.playback_start
        if self.check_not_loop_back(self.current_time):
            post(
                Post.PLAYER_CURRENT_TIME_CHANGED,
                self.current_time,
                MediaTimeChangeReason.PLAYBACK,
            )

            if self.current_time >= self.playback_length:
                self.stop()

    def check_seek_outside_loop(self, time):
        if self.is_looping and any(
            [time > self.loop_end + self.E, time < self.loop_start - self.E]
        ):
            self.is_looping = False
            post(Post.PLAYER_CANCEL_LOOP)

    def check_not_loop_back(self, time) -> bool:
        if self.is_looping and time >= self.loop_end:
            self.on_seek(self.loop_start)
            return False

        return True

    def clear(self):
        self.unload_media()

    def destroy(self):
        # A player is destroyed when media of another kind replaces its own,
        # possibly while it's playing. Stop it first: otherwise its play loop
        # keeps polling an engine that _engine_exit() has already torn down.
        self._media_changes += 1
        self.stop()
        stop_listening_to_all(self)
        stop_serving_all(self)
        self._engine_exit()

    def restore_state(self, media_path: str):
        if self.media_path == media_path:
            return
        else:
            self.unload_media()
            self.load_media(media_path)

    @abstractmethod
    def _engine_pause(self) -> None:
        ...

    @abstractmethod
    def _engine_unpause(self) -> None:
        ...

    @abstractmethod
    def _engine_get_current_time(self) -> float:
        ...

    @abstractmethod
    def _engine_stop(self):
        ...

    @abstractmethod
    def _engine_seek(self, time: float) -> None:
        ...

    @abstractmethod
    def _engine_unload_media(self) -> None:
        ...

    @abstractmethod
    def _engine_load_media(self, media_path: str) -> bool | None:
        """True if the media loaded, False if it didn't, None if it was
        replaced while it loaded (see load_media)."""
        ...

    @abstractmethod
    def _engine_play(self) -> None:
        ...

    @abstractmethod
    def _engine_get_media_duration(self) -> float:
        ...

    @abstractmethod
    def _engine_exit(self) -> float:
        ...

    @abstractmethod
    def _engine_set_volume(self, volume: int) -> None:
        ...

    @abstractmethod
    def _engine_set_mute(self, is_muted: bool) -> None:
        ...

    @abstractmethod
    def _engine_try_playback_rate(self, playback_rate: float) -> None:
        ...

    @abstractmethod
    def _engine_set_playback_rate(self, playback_rate: float) -> None:
        ...

    @abstractmethod
    def _engine_loop(self, is_looping: bool) -> None:
        ...

    def __repr__(self):
        return f"{type(self)}-{id(self)}"
