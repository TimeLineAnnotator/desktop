"""The media's length, and YouTube links (FR-033–FR-035; user story 4, scenarios 4–6;
SC-006).

A YouTube player reports the media's length once its page has loaded, often a little
off the stored one. Within `DURATION_JITTER_TOLERANCE` of it, the file keeps its own,
so that opening and saving changes nothing; beyond it, TiLiA asks to scale or crop, as
before, and stores the new one. A file without a length takes the one reported. The
players here are stand-ins: they load nothing, and report what a test tells them.
"""

from __future__ import annotations

import json
from pathlib import Path
from time import monotonic
from typing import NamedTuple
from unittest.mock import patch

import numpy as np
import pytest
import soundfile
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

import tilia.errors
from tests.mock import PatchPost, Serve, ServeSequence
from tests.utils import load_youtube_media
from tilia.constants import DURATION_JITTER_TOLERANCE
from tilia.file import autosave
from tilia.media.player.base import Player
from tilia.requests import Get, Post, get, listen, post, stop_listening
from tilia.settings import settings
from tilia.timelines.audiowave.timeline import AudioWaveTimeline
from tilia.timelines.component_kinds import ComponentKind
from tilia.timelines.marker.timeline import MarkerTimeline
from tilia.ui import commands
from tilia.ui.coords import time_x_converter
from tilia.ui.dialogs import problems
from tilia.ui.dialogs.basic import display_error
from tilia.ui.format import format_media_time
from tilia.ui.strings import SCALE_TIMELINE_PROMPT
from tilia.ui.timelines.marker.timeline import MarkerTimelineUI
from tilia_core import tla

FILES = Path(__file__).parents[2] / "packages" / "tilia-core" / "tests" / "tla"
EVERY_KIND = FILES / "golden" / "every-kind.tla"
LINK = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
# every-kind.tla's: a hierarchy and a range end there, and markers are at 16 s, so
# that a crop to a shorter length would change them.
STORED = 17.5


class _Player(Player):
    """A player that loads nothing. `report` is the player reporting a length."""

    def report(self, length: float) -> None:
        self.on_media_duration_available(length)

    def _engine_load_media(self, media_path: str) -> bool:
        return True

    def _engine_get_media_duration(self) -> float:
        return self.duration

    def _engine_get_current_time(self) -> float:
        return self.current_time

    def _engine_pause(self) -> None:
        pass

    def _engine_unpause(self) -> None:
        pass

    def _engine_stop(self) -> None:
        pass

    def _engine_seek(self, time: float) -> None:
        pass

    def _engine_unload_media(self) -> None:
        pass

    def _engine_play(self) -> None:
        pass

    def _engine_exit(self) -> None:
        pass

    def _engine_set_volume(self, volume: int) -> None:
        pass

    def _engine_set_mute(self, is_muted: bool) -> None:
        pass

    def _engine_try_playback_rate(self, playback_rate: float) -> None:
        pass

    def _engine_set_playback_rate(self, playback_rate: float) -> None:
        pass

    def _engine_loop(self, is_looping: bool) -> None:
        pass


class _YouTube(_Player):
    """TiLiA's YouTube player: it reports the length the file gives it at once, then,
    once its page has loaded, its own (`report`). Offline, it reports no other."""

    MEDIA_TYPE = "youtube"

    def load_media(
        self,
        path: str | Path,
        start: float = 0.0,
        end: float = 0.0,
        initial_duration: float = 0.0,
    ) -> bool:
        success = super().load_media(path, start, end)
        if initial_duration:
            self.report(initial_duration)
        return success


class _Audio(_Player):
    """TiLiA's audio player: it reports the length of a file as it loads it."""

    MEDIA_TYPE = "audio"
    LENGTH = 20.0

    def _engine_load_media(self, media_path: str) -> bool:
        self.report(self.LENGTH)
        return True


@pytest.fixture
def youtube(qtui, tilia, tls):
    """The stand-in for TiLiA's YouTube player, for the media TiLiA loads."""
    with Serve(Get.PLAYER_CLASS, _YouTube):
        yield


@pytest.fixture
def audio(qtui, tilia, tls):
    """The stand-in for TiLiA's audio player, as the app's player now: TiLiA changes
    its player only for media of another kind, and the one it has may be its own."""
    with Serve(Get.PLAYER_CLASS, _Audio):
        if not isinstance(tilia.player, _Audio):
            # As TiLiA changes its player: the new one first, then the old one goes.
            player = _Audio()
            tilia.player.destroy()
            tilia.player = player
        yield


@pytest.fixture(autouse=True)
def started(qtui):
    """TiLiA's window, shown, as it is once TiLiA has started: what TiLiA asks once a
    file is open waits for it to show (TestAFileNamedAsTiliaStarts)."""
    qtui.main_window.show()
    yield
    qtui.main_window.hide()


def a_file(folder: Path, media_path: str = LINK, length: float | None = STORED) -> Path:
    """WP3's file of every kind, with this media, a link or an absolute path, as the
    core writes it into `folder`."""
    doc = tla.read(EVERY_KIND)
    doc.media_path = media_path
    doc.media_length = length
    path = folder / "file.tla"
    tla.write(path, doc)
    return path


def a_local_file(folder: Path, length: float | None) -> Path:
    """The same, with a local file as its media, beside it."""
    media = folder / "media.mp3"
    media.write_bytes(b"")
    return a_file(folder, str(media), length)


def open_file(path: Path) -> bool:
    """Opens `path`, as the File menu does, declining to look for media or a PDF
    that isn't there, and closing the warnings it opens with."""
    with (
        Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
        Serve(Get.FROM_USER_RETRY_MEDIA_PATH, False),
        Serve(Get.FROM_USER_RETRY_PDF_PATH, False),
        Serve(Get.FROM_USER_SHOW_PROBLEMS, None),
    ):
        return commands.execute("file.open", path)


def save() -> bool:
    return commands.execute("file.save")


def report(tilia, length: float) -> Serve:
    """The player reports `length`. Returns the question to scale, answered yes."""
    with Serve(Get.FROM_USER_YES_OR_NO, True) as question:
        tilia.player.report(length)
    return question


class TestALengthWithinTheTolerance:
    """User story 4, scenario 4; SC-006."""

    @pytest.mark.parametrize(
        "off", [0.003, -0.003, 1.9, -1.9], ids=["3 ms", "-3 ms", "1.9 s", "-1.9 s"]
    )
    def test_keeps_the_stored_one_and_saving_changes_nothing(
        self, youtube, tilia, tmp_path, off
    ):
        path = a_file(tmp_path)
        before = path.read_bytes()
        assert open_file(path)

        question = report(tilia, STORED + off)

        assert not question.called
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before

    def test_two_on_either_side_of_the_stored_one_ask_nothing(
        self, youtube, tilia, tmp_path
    ):
        # Each is compared with the length the file stores, not with the one
        # reported before it, 3.8 s away.
        path = a_file(tmp_path)
        before = path.read_bytes()
        assert open_file(path)
        report(tilia, STORED + 1.9)

        question = report(tilia, STORED - 1.9)

        assert not question.called
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before

    def test_a_shorter_one_crops_nothing(self, youtube, tilia, tmp_path):
        assert open_file(a_file(tmp_path))
        timelines = tilia.get_timelines_state()[0]

        report(tilia, STORED - 1.9)

        assert tilia.get_timelines_state()[0] == timelines

    def test_the_metadata_window_shows_the_one_reported(self, youtube, tilia, tmp_path):
        # It reads the player's (FR-035).
        assert open_file(a_file(tmp_path))

        report(tilia, STORED + 1.9)

        assert get(Get.MEDIA_DURATION) == STORED + 1.9

    def test_offline_no_report_keeps_the_stored_one(self, youtube, tilia, tmp_path):
        path = a_file(tmp_path)
        before = path.read_bytes()

        assert open_file(path)

        assert get(Get.MEDIA_DURATION) == STORED
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before

    def test_is_the_tolerance_tilia_s_constant_gives(self):
        assert DURATION_JITTER_TOLERANCE == 2.0


class TestALengthBeyondTheTolerance:
    """User story 4, scenario 5."""

    @pytest.mark.parametrize("off", [2.5, -2.5], ids=["2.5 s", "-2.5 s"])
    def test_asks_and_stores_the_new_one(self, youtube, tilia, tmp_path, off):
        path = a_file(tmp_path)
        assert open_file(path)

        question = report(tilia, STORED + off)

        assert question.called
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == STORED + off


class _Recorder(Serve):
    """Serves `request` with `return_value`, noting `name` in `log` each time, after
    doing `action`: what happens while a dialog is open."""

    def __init__(self, request: Get, return_value, log: list[str], name: str, action):
        super().__init__(request, return_value)
        self.log = log
        self.name = name
        self.action = action

    def _callback(self, *_, **__):
        self.log.append(self.name)
        if self.action is not None:
            self.action()
        return super()._callback()


def with_a_warning(path: Path) -> None:
    """Puts two of the markers of the file at `path` at 0 s, which breaks a rule, so
    that the file opens with a warning. A scale leaves them there, unchanged, so the
    file keeps the problem it came with."""
    content = json.loads(path.read_bytes())
    markers = next(
        timeline
        for timeline in content["timelines"].values()
        if timeline["kind"] == "Marker"
    )
    for marker in list(markers["components"].values())[:2]:
        marker["time"] = 0.0
    path.write_text(json.dumps(content), encoding="utf-8")


def open_noting(path: Path, log: list[str], while_warnings_shown=None) -> bool:
    """Opens `path`, noting in `log` the warnings and each question, answered yes,
    and doing `while_warnings_shown` while the warnings are."""
    with (
        Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
        Serve(Get.FROM_USER_RETRY_PDF_PATH, False),
        _Recorder(
            Get.FROM_USER_SHOW_PROBLEMS, None, log, "warnings", while_warnings_shown
        ),
        _Recorder(Get.FROM_USER_YES_OR_NO, True, log, "question", None),
    ):
        return commands.execute("file.open", path)


def drawn(tluis) -> list[tuple]:
    """Each item that can be seen of each element of the timelines, as it is drawn:
    what it is, and where."""
    return [
        (
            type(element).__name__,
            type(item).__name__,
            item.sceneBoundingRect().getRect(),
        )
        for tlui in tluis
        for element in tlui
        for item in element.child_items()
        if item.isVisible()
    ]


def drawn_markers(tluis) -> list[tuple[float, float]]:
    """Where each marker is drawn, and the time it has."""
    return [
        (element.body.sceneBoundingRect().center().x(), element.get_data("time"))
        for tlui in tluis
        if isinstance(tlui, MarkerTimelineUI)
        for element in tlui
    ]


def marker_labels(path: Path) -> list[str]:
    """The labels of the markers the file at `path` stores."""
    return [
        component.attrs.get("label", "")
        for timeline in tla.read(path).timelines.values()
        if timeline.kind == "marker"
        for component in timeline.components.values()
    ]


def marker_times(path: Path) -> list[float]:
    """The times of the markers the file at `path` stores."""
    return sorted(
        component.attrs["time"]
        for timeline in tla.read(path).timelines.values()
        if timeline.kind == "marker"
        for component in timeline.components.values()
    )


class TestALocalFilesLengthAsItOpens:
    """A local file's media reports its length while the file loads, before its
    timelines are built. Once the file is open, TiLiA handles that report as a later
    one (FR-034; TimeLineAnnotator/project-management#629, point 1, a)."""

    @pytest.mark.parametrize(
        "reported, answers, kept",
        [
            (20.0, [True], "scaled"),
            (20.0, [False], "as they are"),
            (15.0, [True], "scaled"),
            (15.0, [False, True], "cropped"),
            (15.0, [False, False], "scaled"),
        ],
        ids=[
            "longer, scale",
            "longer, don't scale",
            "shorter, scale",
            "shorter, crop",
            "shorter, neither: scale",
        ],
    )
    def test_beyond_the_tolerance_asks_and_takes_the_new_one(
        self, audio, tilia, tmp_path, monkeypatch, reported, answers, kept
    ):
        monkeypatch.setattr(_Audio, "LENGTH", reported)
        path = a_local_file(tmp_path, length=STORED)
        times = marker_times(path)
        questions = ServeSequence(Get.FROM_USER_YES_OR_NO, answers)

        with questions:
            assert open_file(path)

        assert questions.return_count == len(answers)
        assert get(Get.MEDIA_DURATION) == reported
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == reported
        expected = {
            "scaled": [time * reported / STORED for time in times],
            "as they are": times,
            "cropped": [time for time in times if time <= reported],
        }[kept]
        assert marker_times(path) == pytest.approx(expected)

    @pytest.mark.parametrize(
        "reported, answers",
        [(20.0, [True]), (15.0, [False, True])],
        ids=["scale", "crop"],
    )
    def test_undo_doesn_t_go_back_past_the_answer(
        self, audio, tilia, tls, tmp_path, monkeypatch, reported, answers
    ):
        # The answer is part of the file as opened: undo starts after it
        # (TimeLineAnnotator/project-management#642, a).
        monkeypatch.setattr(_Audio, "LENGTH", reported)
        path = a_local_file(tmp_path, length=STORED)
        questions = ServeSequence(Get.FROM_USER_YES_OR_NO, answers)
        with questions:
            assert open_file(path)
        assert questions.return_count == len(answers)
        answered = tilia.get_timelines_state()[0]
        markers = tls.get_timelines_by_type(MarkerTimeline)[0]
        first = min(markers, key=lambda marker: marker.get_data("time"))
        markers.set_component_data(first.id, "label", "edited")
        post(Post.APP_STATE_RECORD, "test")

        with Serve(Get.FROM_USER_YES_OR_NO, False) as question:
            commands.execute("edit.undo")
            commands.execute("edit.undo")

        assert not question.called
        assert tilia.get_timelines_state()[0] == answered
        assert get(Get.MEDIA_DURATION) == reported
        assert save()
        assert tla.read(path).media_length == reported
        assert "edited" not in marker_labels(path)

        commands.execute("edit.redo")

        assert save()
        assert tla.read(path).media_length == reported
        assert "edited" in marker_labels(path)

    @pytest.mark.parametrize(
        "reported, answers",
        [(20.0, [True]), (15.0, [False, True])],
        ids=["scale", "crop"],
    )
    def test_undo_right_after_the_answer_does_nothing(
        self, audio, tilia, tluis, tmp_path, monkeypatch, reported, answers
    ):
        # As in a file just opened, the history holds the one state it starts from
        # (TimeLineAnnotator/project-management#642, a).
        monkeypatch.setattr(_Audio, "LENGTH", reported)
        with ServeSequence(Get.FROM_USER_YES_OR_NO, answers):
            assert open_file(a_local_file(tmp_path, length=STORED))
        assert tilia.undo_manager.is_cleared
        answered = tilia.get_timelines_state()[0]
        as_drawn = drawn(tluis)

        with Serve(Get.FROM_USER_YES_OR_NO, True) as question:
            commands.execute("edit.undo")
            commands.execute("edit.redo")

        assert not question.called
        assert tilia.get_timelines_state()[0] == answered
        assert drawn(tluis) == as_drawn
        assert get(Get.MEDIA_DURATION) == reported
        assert tilia.is_file_modified()

    def test_the_document_follows_the_answer_at_once(
        self, audio, tilia, tmp_path, monkeypatch
    ):
        # An autosave before any action writes the timelines as answered.
        monkeypatch.setattr(_Audio, "LENGTH", 20.0)
        path = a_local_file(tmp_path, length=STORED)
        times = marker_times(path)
        with Serve(Get.FROM_USER_YES_OR_NO, True):
            assert open_file(path)
        (tmp_path / "autosaves").mkdir()
        autosaved = tmp_path / "autosaves" / "autosave.tla"

        with (
            patch.object(autosave, "get_autosave_path", return_value=autosaved),
            patch.object(autosave, "make_room_for_new_autosave"),
        ):
            autosave.autosave(tilia.file_manager.file.copy_for_writing())

        assert tla.read(autosaved).media_length == 20.0
        assert marker_times(autosaved) == pytest.approx(
            [time * 20.0 / STORED for time in times]
        )

    @pytest.mark.parametrize(
        "reported, answers",
        [
            (20.0, [True]),
            (20.0, [False]),
            (15.0, [True]),
            (15.0, [False, True]),
            (15.0, [False, False]),
        ],
        ids=[
            "longer, scale",
            "longer, don't scale",
            "shorter, scale",
            "shorter, crop",
            "shorter, neither: scale",
        ],
    )
    def test_everything_is_drawn_where_the_answer_puts_it(
        self, audio, tluis, tmp_path, monkeypatch, reported, answers
    ):
        monkeypatch.setattr(_Audio, "LENGTH", reported)
        questions = ServeSequence(Get.FROM_USER_YES_OR_NO, answers)
        with questions:
            assert open_file(a_local_file(tmp_path, length=STORED))
        assert questions.return_count == len(answers)

        as_opened = drawn(tluis)

        # Where a zoom, which draws everything again, puts it.
        for tlui in tluis:
            tluis.update_timeline_times(tlui)
        assert as_opened == drawn(tluis)
        for x, time in drawn_markers(tluis):
            assert x == pytest.approx(time_x_converter.get_x_by_time(time), abs=1)

    def test_within_the_tolerance_asks_nothing(self, audio, tilia, tmp_path):
        path = a_local_file(tmp_path, length=_Audio.LENGTH + 1.9)
        before = path.read_bytes()

        with Serve(Get.FROM_USER_YES_OR_NO, True) as question:
            assert open_file(path)

        assert not question.called
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before

    def test_asks_after_the_file_s_warnings(self, audio, tilia, tmp_path):
        path = a_local_file(tmp_path, length=STORED)
        with_a_warning(path)
        shown: list[str] = []

        assert open_noting(path, shown)

        assert shown == ["warnings", "question"]

    def test_a_report_handled_while_the_warnings_are_shown_isn_t_handled_again(
        self, audio, tilia, tmp_path
    ):
        # The warnings dialog runs an event loop. Here the player reports the stored
        # length then: it is the latest, and confirms the stored one.
        path = a_local_file(tmp_path, length=STORED)
        with_a_warning(path)
        times = marker_times(path)
        shown: list[str] = []

        assert open_noting(path, shown, lambda: tilia.player.report(STORED))

        assert shown == ["warnings"]
        assert get(Get.MEDIA_DURATION) == STORED
        assert not tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == STORED
        assert marker_times(path) == times

    def test_a_youtube_report_while_the_warnings_are_shown_is_handled_once(
        self, youtube, tilia, tmp_path
    ):
        path = a_file(tmp_path)
        with_a_warning(path)
        times = marker_times(path)
        new = STORED + 2.5
        shown: list[str] = []

        assert open_noting(path, shown, lambda: tilia.player.report(new))

        assert shown == ["warnings", "question"]
        assert save()
        assert tla.read(path).media_length == new
        assert marker_times(path) == pytest.approx(
            [time * new / STORED for time in times]
        )

    def test_undo_doesn_t_go_back_past_an_answer_given_while_the_warnings_are_shown(
        self, youtube, tilia, tls, tmp_path
    ):
        # The answer is given as the file opens, too
        # (TimeLineAnnotator/project-management#642, a).
        path = a_file(tmp_path)
        with_a_warning(path)
        times = marker_times(path)
        new = STORED + 2.5
        shown: list[str] = []
        assert open_noting(path, shown, lambda: tilia.player.report(new))
        assert shown == ["warnings", "question"]
        answered = tilia.get_timelines_state()[0]
        markers = tls.get_timelines_by_type(MarkerTimeline)[0]
        last = max(markers, key=lambda marker: marker.get_data("time"))
        markers.set_component_data(last.id, "label", "edited")
        post(Post.APP_STATE_RECORD, "test")

        with Serve(Get.FROM_USER_YES_OR_NO, False) as question:
            commands.execute("edit.undo")
            commands.execute("edit.undo")

        assert not question.called
        assert tilia.get_timelines_state()[0] == answered
        assert get(Get.MEDIA_DURATION) == new
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == new
        assert marker_times(path) == pytest.approx(
            [time * new / STORED for time in times]
        )
        assert "edited" not in marker_labels(path)

    def test_a_youtube_report_as_the_file_loads_is_handled_as_a_local_one(
        self, youtube, tilia, tmp_path, monkeypatch
    ):
        # As the command line's YouTube player reports: as it loads the media.
        new = STORED + 2.5

        def load_media(player, path, start=0.0, end=0.0, initial_duration=0.0):
            success = _Player.load_media(player, path, start, end)
            player.report(new)
            return success

        monkeypatch.setattr(_YouTube, "load_media", load_media)
        path = a_file(tmp_path)
        times = marker_times(path)
        shown: list[str] = []

        assert open_noting(path, shown)

        assert shown == ["question"]
        assert save()
        assert tla.read(path).media_length == new
        assert marker_times(path) == pytest.approx(
            [time * new / STORED for time in times]
        )

    def test_a_youtube_report_during_a_dialog_as_the_file_loads_asks_once(
        self, youtube, tilia, tmp_path
    ):
        # every-kind.tla's PDF isn't there: TiLiA asks, as the file loads, whether to
        # look for it, and the page reports then. What the file then stores is
        # TimeLineAnnotator/project-management#652's.
        path = a_file(tmp_path)
        shown: list[str] = []

        with (
            Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
            Serve(Get.FROM_USER_SHOW_PROBLEMS, None),
            _Recorder(
                Get.FROM_USER_RETRY_PDF_PATH,
                False,
                shown,
                "pdf",
                lambda: tilia.player.report(STORED + 2.5),
            ),
            _Recorder(Get.FROM_USER_YES_OR_NO, True, shown, "question", None),
        ):
            assert commands.execute("file.open", path)

        assert shown.count("question") == 1

    def test_media_picked_within_the_tolerance_keeps_the_stored_length(
        self, audio, tilia, tmp_path
    ):
        # The file's media isn't there and no place is remembered: the person picks
        # a file, whose player reports 1 s more than the file stores. It is the
        # file's media found elsewhere, which changes nothing (FR-032, FR-034).
        picked = tmp_path / "picked.mp3"
        picked.write_bytes(b"")
        path = a_file(tmp_path, str(tmp_path / "missing.mp3"), _Audio.LENGTH - 1.0)
        before = path.read_bytes()
        shown: list[str] = []

        with (
            Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
            Serve(Get.FROM_USER_RETRY_PDF_PATH, False),
            Serve(Get.FROM_USER_SHOW_PROBLEMS, None),
            Serve(Get.FROM_USER_RETRY_MEDIA_PATH, True),
            Serve(Get.FROM_USER_MEDIA_PATH, (True, str(picked))),
            _Recorder(Get.FROM_USER_YES_OR_NO, True, shown, "question", None),
        ):
            assert commands.execute("file.open", path)

        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert shown == []
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before


class Shown(NamedTuple):
    """A dialog as it showed: which it is, its text, whether TiLiA's window had shown,
    and which other dialogs were shown with it."""

    dialog: str
    text: str
    over_window: bool
    with_others: list[str]


def which(dialog: QWidget) -> str:
    """Which dialog it is: "warnings", "error", "question", or its title. macOS shows
    a question without its title."""
    if isinstance(dialog, problems.ProblemsDialog):
        return "warnings"
    if isinstance(dialog, QMessageBox):
        if dialog.icon() == QMessageBox.Icon.Critical:
            return "error"
        return "question"
    return dialog.windowTitle()


def dialogs_up(but: QWidget | None = None) -> list[str]:
    """Which dialogs are shown, but `but`."""
    return [
        which(widget)
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, QDialog) and widget.isVisible() and widget is not but
    ]


class _Person:
    """Someone at TiLiA. From the event loop, closes each dialog TiLiA shows `hold_ms`
    after it shows, answering a question yes, or as `answer`, given its text, says
    (True for yes), and does `on_show`, if given, with each as it shows. Notes each as
    it shows (`seen`)."""

    def __init__(
        self, window: QWidget, hold_ms: int = 0, on_show=None, answer=None
    ) -> None:
        self.window = window
        self.hold_ms = hold_ms
        self.on_show = on_show
        self.answer = answer or (lambda text: True)
        self.seen: list[Shown] = []
        self._shown_at: list[tuple[QWidget, float]] = []
        self._timer = QTimer()
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._look)

    def __enter__(self) -> _Person:
        self._timer.start()
        return self

    def __exit__(self, *_) -> None:
        # A dialog still to come is closed too.
        self.wait_for(len(self.seen))
        self._timer.stop()

    def wait_for(self, count: int, timeout_s: float = 3.0) -> None:
        """Lets TiLiA's event loop run until `count` dialogs have shown and none is
        up, for `timeout_s` at most, then a little longer, for any that would come
        after."""
        deadline = monotonic() + timeout_s
        while monotonic() < deadline and not (
            len(self.seen) >= count and QApplication.activeModalWidget() is None
        ):
            QTest.qWait(10)
        QTest.qWait(100)

    def _look(self) -> None:
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            return
        now = monotonic()
        shown_at = next((at for seen, at in self._shown_at if seen is dialog), None)
        if shown_at is None:
            self._shown_at.append((dialog, now))
            self.seen.append(self._as_shown(dialog))
            if self.on_show is not None:
                # From the event loop: what is done may show a dialog too.
                QTimer.singleShot(0, lambda: self.on_show(dialog))
        elif now - shown_at >= self.hold_ms / 1000:
            button = None
            if isinstance(dialog, QMessageBox):
                button = dialog.button(
                    QMessageBox.StandardButton.Yes
                    if self.answer(dialog.text())
                    else QMessageBox.StandardButton.No
                )
            if button is not None:
                button.click()
            else:
                dialog.close()

    def _as_shown(self, dialog: QWidget) -> Shown:
        if isinstance(dialog, QMessageBox):
            text = dialog.text()
        elif isinstance(dialog, problems.ProblemsDialog):
            text = dialog.message.text()
        else:
            text = ""
        return Shown(which(dialog), text, self.window.isVisible(), dialogs_up(dialog))


def open_as_tilia_starts(tilia, *paths: Path) -> None:
    """As TiLiA starts (`boot`): the files named open before its window shows."""
    for path in paths:
        assert tilia.on_open(str(path))
    tilia.setup_file()


def scale_question(stored: float, reported: float) -> str:
    return SCALE_TIMELINE_PROMPT.format(
        format_media_time(stored), format_media_time(reported)
    )


CROP_QUESTION = (
    "New media is smaller, so components may get deleted or cropped. "
    "Are you sure you don't want to scale existing timelines?"
)


def in_folder(folder: Path, name: str) -> Path:
    (folder / name).mkdir()
    return folder / name


def edit_then_undo_twice(tls) -> None:
    """Edits the last marker's label, then undoes twice: the edit, then whatever came
    before it, if undo can go back that far."""
    markers = tls.get_timelines_by_type(MarkerTimeline)[0]
    last = max(markers, key=lambda marker: marker.get_data("time"))
    markers.set_component_data(last.id, "label", "edited")
    post(Post.APP_STATE_RECORD, "test")
    commands.execute("edit.undo")
    commands.execute("edit.undo")


class TestAFileNamedAsTiliaStarts:
    """A file named when TiLiA starts, on the command line, by a double-click or by
    macOS as it launches TiLiA, opens before TiLiA's window shows. Its warnings wait
    for the window; what TiLiA asks about the length its media reported as it loaded
    comes after them, over the window, once (FR-034). The dialogs here are TiLiA's
    own: the person closes them."""

    @pytest.fixture(autouse=True)
    def started(self, qtui):
        """TiLiA's window, not shown yet: each test shows it, as TiLiA's start does.
        every-kind.tla's PDF isn't there, and TiLiA isn't told to look for it."""
        window = qtui.main_window
        window.hide()
        with (
            Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
            Serve(Get.FROM_USER_RETRY_PDF_PATH, False),
        ):
            yield
        window.hide()
        # What a test left waiting for the window waits no more.
        for waiting in window.findChildren(problems._OnceShown):
            window.removeEventFilter(waiting)
            waiting.deleteLater()

    def test_asks_after_the_warnings_over_the_window(
        self, audio, tilia, qtui, tls, tmp_path
    ):
        # The warnings stay a while, and the window shows again later: the question
        # comes once, after them. Its answer is part of the file as opened: undo
        # doesn't go back past it (TimeLineAnnotator/project-management#642, a).
        path = a_local_file(tmp_path, length=STORED)
        with_a_warning(path)
        times = marker_times(path)
        window = qtui.main_window

        with _Person(window, hold_ms=200) as person:
            open_as_tilia_starts(tilia, path)
            QTest.qWait(50)
            assert person.seen == []
            window.show()
            person.wait_for(2)
            window.hide()
            window.show()
            answered = tilia.get_timelines_state()[0]
            edit_then_undo_twice(tls)
            person.wait_for(2)

        assert [
            (seen.dialog, seen.over_window, seen.with_others) for seen in person.seen
        ] == [
            ("warnings", True, []),
            ("question", True, []),
        ]
        assert person.seen[1].text == scale_question(STORED, _Audio.LENGTH)
        assert tilia.get_timelines_state()[0] == answered
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH
        assert marker_times(path) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )
        assert "edited" not in marker_labels(path)

    def test_without_warnings_asks_once_the_window_shows(
        self, audio, tilia, qtui, tmp_path
    ):
        path = a_local_file(tmp_path, length=STORED)
        window = qtui.main_window

        with _Person(window) as person:
            open_as_tilia_starts(tilia, path)
            QTest.qWait(50)
            assert person.seen == []
            window.show()
            person.wait_for(1)

        assert person.seen == [
            Shown("question", scale_question(STORED, _Audio.LENGTH), True, [])
        ]

    def test_a_youtube_report_while_the_warnings_are_shown_is_part_of_the_opening(
        self, youtube, tilia, qtui, tls, tmp_path
    ):
        # The page loads once TiLiA's event loop runs, and may report while the
        # warnings are shown: TiLiA asks then, and that answer, too, is part of the
        # file as opened.
        path = a_file(tmp_path)
        with_a_warning(path)
        times = marker_times(path)
        new = STORED + 2.5
        window = qtui.main_window

        def page_reports(dialog):
            if isinstance(dialog, problems.ProblemsDialog):
                tilia.player.report(new)

        with _Person(window, hold_ms=100, on_show=page_reports) as person:
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(2)
            answered = tilia.get_timelines_state()[0]
            edit_then_undo_twice(tls)
            person.wait_for(2)

        assert [(seen.dialog, seen.with_others) for seen in person.seen] == [
            ("warnings", []),
            ("question", ["warnings"]),
        ]
        assert tilia.get_timelines_state()[0] == answered
        assert save()
        assert tla.read(path).media_length == new
        assert marker_times(path) == pytest.approx(
            [time * new / STORED for time in times]
        )
        assert "edited" not in marker_labels(path)

    def test_two_files_ask_about_the_one_open(self, audio, tilia, qtui, tmp_path):
        # macOS opens two at once as it launches TiLiA. The second replaces the first,
        # whose warnings still show (TimeLineAnnotator/project-management#612, 2 a).
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window

        with _Person(window) as person:
            open_as_tilia_starts(tilia, first, second)
            window.show()
            person.wait_for(2)

        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            ("warnings", person.seen[0].text),
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert save()
        assert tla.read(second).media_length == _Audio.LENGTH
        assert marker_times(second) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )

    def test_a_file_the_system_opens_while_the_warnings_are_shown(
        self, audio, tilia, qtui, tmp_path
    ):
        # As macOS opens a file double-clicked in the Finder: at once, even while a
        # dialog is up.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        opened = []

        def system_opens(dialog):
            # Once: what the second file shows comes before this returns.
            if isinstance(dialog, problems.ProblemsDialog) and not opened:
                opened.append(None)
                opened[0] = tilia.on_open(str(second))

        with _Person(window, hold_ms=100, on_show=system_opens) as person:
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(2)

        assert opened == [True]
        assert [(seen.dialog, seen.text, seen.with_others) for seen in person.seen] == [
            ("warnings", person.seen[0].text, []),
            (
                "question",
                scale_question(STORED, _Audio.LENGTH),
                ["warnings"],
            ),
        ]
        assert save()
        assert tla.read(second).media_length == _Audio.LENGTH
        assert marker_times(second) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )

    def test_a_file_the_system_opens_while_the_question_is_up(
        self, audio, tilia, qtui, tls, tmp_path, monkeypatch
    ):
        # The answer to the first file's question, given once the second is open, is
        # the first's: it changes nothing. The second's media is 22 s, the first's
        # 20 s.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        opened = []

        def system_opens(dialog):
            # Once: the second file's question comes before this returns.
            if isinstance(dialog, QMessageBox) and not opened:
                opened.append(None)
                monkeypatch.setattr(_Audio, "LENGTH", 22.0)
                opened[0] = tilia.on_open(str(second))

        with _Person(window, hold_ms=100, on_show=system_opens) as person:
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(2)
            answered = tilia.get_timelines_state()[0]
            edit_then_undo_twice(tls)
            person.wait_for(2)

        assert opened == [True]
        assert [(seen.text, seen.with_others) for seen in person.seen] == [
            (scale_question(25.0, 20.0), []),
            (scale_question(STORED, 22.0), ["question"]),
        ]
        assert get(Get.MEDIA_DURATION) == 22.0
        assert tilia.get_timelines_state()[0] == answered
        assert save()
        assert tla.read(second).media_length == 22.0
        assert marker_times(second) == pytest.approx(
            [time * 22.0 / STORED for time in times]
        )
        assert "edited" not in marker_labels(second)

    def test_a_file_the_system_opens_while_the_question_is_up_then_no(
        self, audio, tilia, qtui, tmp_path, monkeypatch
    ):
        # The first file's media (20 s) is shorter than its stored 25 s: No to its
        # question would ask to crop. Given once the second is open, it asks nothing
        # more about the first.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        first_question = scale_question(25.0, 20.0)
        opened = []

        def system_opens(dialog):
            if isinstance(dialog, QMessageBox) and not opened:
                opened.append(None)
                monkeypatch.setattr(_Audio, "LENGTH", 22.0)
                opened[0] = tilia.on_open(str(second))

        with _Person(
            window,
            hold_ms=100,
            on_show=system_opens,
            answer=lambda text: text != first_question,
        ) as person:
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(2)

        assert opened == [True]
        assert [seen.text for seen in person.seen] == [
            first_question,
            scale_question(STORED, 22.0),
        ]
        assert get(Get.MEDIA_DURATION) == 22.0
        assert save()
        assert tla.read(second).media_length == 22.0
        assert marker_times(second) == pytest.approx(
            [time * 22.0 / STORED for time in times]
        )

    def test_a_file_the_system_opens_while_the_question_to_crop_is_up(
        self, audio, tilia, qtui, tmp_path, monkeypatch
    ):
        # No to the first file's question to scale, then the system opens the second
        # while TiLiA asks to crop the first: yes to crop, given once the second is
        # open, crops nothing of it.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        first_question = scale_question(25.0, 20.0)
        opened = []

        def system_opens(dialog):
            if (
                isinstance(dialog, QMessageBox)
                and dialog.text() == CROP_QUESTION
                and not opened
            ):
                opened.append(None)
                monkeypatch.setattr(_Audio, "LENGTH", 22.0)
                opened[0] = tilia.on_open(str(second))

        with _Person(
            window,
            hold_ms=100,
            on_show=system_opens,
            answer=lambda text: text != first_question,
        ) as person:
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(3)

        assert opened == [True]
        assert [seen.text for seen in person.seen] == [
            first_question,
            CROP_QUESTION,
            scale_question(STORED, 22.0),
        ]
        assert get(Get.MEDIA_DURATION) == 22.0
        assert save()
        assert tla.read(second).media_length == 22.0
        assert marker_times(second) == pytest.approx(
            [time * 22.0 / STORED for time in times]
        )

    def test_a_file_the_system_opens_that_fails_to_load_while_the_warnings_are_up(
        self, audio, tilia, qtui, tmp_path, monkeypatch
    ):
        # The second fails part way, and the first is given back: its question still
        # comes, once its warnings are closed.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        window = qtui.main_window
        build = tilia.timelines.deserialize_timelines
        opened = []

        def fails_for_the_second(*args, **kwargs):
            if "second" in str(tilia.cur_file_path):
                raise RuntimeError("fails part way")
            return build(*args, **kwargs)

        def system_opens(dialog):
            if isinstance(dialog, problems.ProblemsDialog) and not opened:
                opened.append(None)
                monkeypatch.setattr(
                    tilia.timelines, "deserialize_timelines", fails_for_the_second
                )
                opened[0] = tilia.on_open(str(second))
                monkeypatch.setattr(tilia.timelines, "deserialize_timelines", build)

        with _Person(window, hold_ms=100, on_show=system_opens) as person:
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(2)

        assert opened == [False]
        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            ("warnings", person.seen[0].text),
            ("question", scale_question(25.0, _Audio.LENGTH)),
        ]

    def test_a_file_cleared_before_the_window_shows_leaves_what_comes_next_alone(
        self, audio, tilia, qtui, tls, tmp_path, monkeypatch
    ):
        # As the tests' own reset clears TiLiA before each test (a person can't clear
        # a file before the window shows): what was to be asked about the file
        # cleared doesn't come once the window shows, nor starts the undo history
        # again.
        path = a_local_file(tmp_path, length=25.0)
        window = qtui.main_window

        with _Person(window) as person:
            open_as_tilia_starts(tilia, path)
            tilia.on_clear()
            tilia.set_file_media_duration(20.0)
            markers = tls.create_timeline(MarkerTimeline)
            markers.create_component(ComponentKind.MARKER, 4.0)
            post(Post.APP_STATE_RECORD, "a marker")
            # TiLiA settles whether to scale, without asking: counted, as answers are.
            monkeypatch.setattr(tilia, "should_scale_timelines", "yes")
            tilia.set_file_media_duration(15.0)
            [marker] = list(markers)
            markers.set_component_data(marker.id, "label", "edited")
            post(Post.APP_STATE_RECORD, "an edit")
            window.show()
            person.wait_for(0)
            commands.execute("edit.undo")

        assert person.seen == []
        [marker] = list(tls.get_timelines_by_type(MarkerTimeline)[0])
        assert marker.get_data("label") == ""

    def test_closing_tilia_while_the_warnings_are_shown_asks_nothing(
        self, audio, tilia, qtui, tmp_path
    ):
        path = a_local_file(tmp_path, length=STORED)
        with_a_warning(path)
        window = qtui.main_window
        exits = []

        def closes(dialog):
            if isinstance(dialog, problems.ProblemsDialog):
                with PatchPost("tilia.app", Post.UI_EXIT) as exit_:
                    commands.execute("tilia.close")
                exits.extend(exit_.call_args_list)

        with _Person(window, hold_ms=100, on_show=closes) as person:
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(1)

        assert len(exits) == 1
        assert [seen.dialog for seen in person.seen] == ["warnings"]


def a_file_without_its_media(folder: Path, length: float | None = STORED) -> Path:
    """WP3's file of every kind, whose media, a local file, isn't there, and whose
    place TiLiA doesn't remember."""
    return a_file(folder, str(folder / "missing.mp3"), length)


def media_to_pick(folder: Path) -> Path:
    """Media the person can pick when TiLiA asks them to look for it."""
    media = folder / "picked.mp3"
    media.write_bytes(b"")
    return media


def readable_media(folder: Path) -> Path:
    """Media the person can pick, which TiLiA can draw an audio wave of."""
    media = folder / "picked.wav"
    soundfile.write(str(media), np.sin(np.linspace(0, 400, 8000)), 8000)
    return media


def stored_media_path(path: Path) -> str:
    return json.loads(path.read_bytes())["media"]["path"]


def audio_wave_shown(path: Path) -> bool:
    """Whether the file at `path` has its audio wave shown."""
    content = json.loads(path.read_bytes())
    wave = next(
        timeline
        for timeline in content["timelines"].values()
        if timeline["kind"] == "AudioWave"
    )
    # Shown unless it says otherwise.
    return wave.get("is_visible", True)


def with_the_audio_wave_shown(path: Path) -> None:
    """every-kind.tla has its audio wave hidden: shows it in the file at `path`."""
    content = json.loads(path.read_bytes())
    for timeline in content["timelines"].values():
        if timeline["kind"] == "AudioWave":
            timeline["is_visible"] = True
    path.write_text(json.dumps(content), encoding="utf-8")


MEDIA_NOT_FOUND = tilia.errors.MEDIA_NOT_FOUND.message.format("missing.mp3")
MEDIA_NOT_FOUND_TITLE = tilia.errors.MEDIA_NOT_FOUND.title
# What TiLiA says as every-kind.tla loads: its PDF isn't there either.
PDF_NOT_FOUND_TITLE = tilia.errors.INVALID_PDF.title
LOOK_FOR_IT = "Would you like to load another media file?"
# What TiLiA shows about media that isn't found, before the file dialog, and the
# dialog itself, as `_MediaFileDialog` notes it.
LOOKED_FOR = [
    ("error", MEDIA_NOT_FOUND),
    ("question", LOOK_FOR_IT),
    ("file dialog", ""),
]


class _MediaFileDialog(Serve):
    """The file dialog in which the person looks for the media, a stand-in, as TiLiA
    shows the system's own: noted in `person.seen` as it would show, it gives
    `picked`, or is cancelled when that is None. `while_up`, if given, is done while
    it is up."""

    def __init__(self, person: _Person, picked: Path | None, while_up=None) -> None:
        super().__init__(
            Get.FROM_USER_MEDIA_PATH,
            (False, None) if picked is None else (True, str(picked)),
        )
        self.person = person
        self.while_up = while_up

    def _callback(self, *args, **kwargs):
        self.person.seen.append(
            Shown("file dialog", "", self.person.window.isVisible(), dialogs_up())
        )
        if self.while_up is not None:
            self.while_up()
        return super()._callback(*args, **kwargs)


class _Errors:
    """Notes the title of each error TiLiA shows (`titles`), and shows its error that
    media isn't found in its own dialog, as the app does: the tests' interface shows
    no error. Only that one is shown: every-kind.tla's PDF isn't there either, and
    TiLiA says so as the file loads, before its window shows."""

    def __init__(self) -> None:
        self.titles: list[str] = []

    def __enter__(self) -> _Errors:
        def display(title: str, message: str) -> None:
            self.titles.append(title)
            if title == tilia.errors.MEDIA_NOT_FOUND.title:
                display_error(title, message)

        listen(self, Post.DISPLAY_ERROR, display)
        return self

    def __exit__(self, *_) -> None:
        stop_listening(self, Post.DISPLAY_ERROR)


class TestAFileWhoseMediaIsntFoundNamedAsTiliaStarts:
    """A file named when TiLiA starts opens before TiLiA's window shows. Where its
    media isn't found, TiLiA says so and asks the person to look for it once the window
    has shown, over it, before the file's warnings and before what it asks about the
    length of the media picked (TimeLineAnnotator/project-management#708, 2 b). Until
    then the file is open without its media. The dialogs are TiLiA's own, but the file
    dialog, the system's, which a stand-in replaces: the person closes them."""

    @pytest.fixture(autouse=True)
    def started(self, qtui):
        """TiLiA's window, not shown yet: each test shows it, as TiLiA's start does.
        every-kind.tla's PDF isn't there, and TiLiA isn't told to look for it. The
        errors TiLiA shows."""
        window = qtui.main_window
        window.hide()
        with (
            Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, False)),
            Serve(Get.FROM_USER_RETRY_PDF_PATH, False),
            _Errors() as errors,
        ):
            yield errors
        window.hide()
        # What a test left waiting for the window waits no more.
        for waiting in window.findChildren(problems._OnceShown):
            window.removeEventFilter(waiting)
            waiting.deleteLater()

    def test_asks_first_then_the_warnings_then_about_the_length(
        self, audio, tilia, qtui, tls, tmp_path, started
    ):
        # The person looks for the media and picks media of 20 s, for a file that
        # stores 17.5 s: once the warnings are shown, TiLiA asks to scale. The answer
        # is part of the file as opened (TimeLineAnnotator/project-management#642, a).
        path = a_file_without_its_media(tmp_path)
        with_a_warning(path)
        stored = stored_media_path(path)
        times = marker_times(path)
        picked = media_to_pick(tmp_path)
        window = qtui.main_window

        with (
            _Person(window, hold_ms=100) as person,
            _MediaFileDialog(person, picked),
        ):
            open_as_tilia_starts(tilia, path)
            QTest.qWait(50)
            assert person.seen == []
            window.show()
            person.wait_for(5)
            answered = tilia.get_timelines_state()[0]
            edit_then_undo_twice(tls)
            person.wait_for(5)

        assert [
            (seen.dialog, seen.over_window, seen.with_others) for seen in person.seen
        ] == [
            ("error", True, []),
            ("question", True, []),
            ("file dialog", True, []),
            ("warnings", True, []),
            ("question", True, []),
        ]
        assert [(seen.dialog, seen.text) for seen in person.seen[:3]] == LOOKED_FOR
        assert person.seen[4].text == scale_question(STORED, _Audio.LENGTH)
        # Its PDF isn't there either: TiLiA said so as the file loaded.
        assert started.titles == [PDF_NOT_FOUND_TITLE, MEDIA_NOT_FOUND_TITLE]
        assert Path(get(Get.MEDIA_PATH)) == picked
        # TiLiA remembers where the media is, and the file keeps its path (FR-032).
        document_id = tla.read(path).document_id
        assert Path(settings.get_media_place(document_id, stored)) == picked
        assert tilia.get_timelines_state()[0] == answered
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH
        assert marker_times(path) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )
        assert "edited" not in marker_labels(path)
        assert stored_media_path(path) == stored

    def test_without_warnings_asks_once_the_window_shows(
        self, audio, tilia, qtui, tmp_path
    ):
        path = a_file_without_its_media(tmp_path)
        picked = media_to_pick(tmp_path)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, picked):
            open_as_tilia_starts(tilia, path)
            QTest.qWait(50)
            assert person.seen == []
            window.show()
            person.wait_for(4)

        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            *LOOKED_FOR,
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert all(seen.over_window for seen in person.seen)

    @pytest.mark.parametrize("answer", ["no", "cancelled"])
    def test_without_media_picked_the_file_stays_open_without_it(
        self, audio, tilia, qtui, tmp_path, answer
    ):
        # No to looking for it, or the file dialog cancelled: then the warnings, and
        # the file as it opened, without media, at the length it stores.
        path = a_file_without_its_media(tmp_path)
        with_a_warning(path)
        stored = stored_media_path(path)
        window = qtui.main_window

        with (
            _Person(window, answer=lambda text: answer != "no") as person,
            _MediaFileDialog(person, None),
        ):
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(4 if answer == "cancelled" else 3)

        looked_for = LOOKED_FOR if answer == "cancelled" else LOOKED_FOR[:2]
        assert [seen.dialog for seen in person.seen] == [
            *(dialog for dialog, _ in looked_for),
            "warnings",
        ]
        assert get(Get.MEDIA_PATH) == ""
        assert get(Get.MEDIA_DURATION) == STORED
        assert not tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == STORED
        assert stored_media_path(path) == stored

    def test_media_picked_within_the_tolerance_changes_nothing(
        self, audio, tilia, qtui, tls, tmp_path, monkeypatch
    ):
        # It is the file's media found elsewhere: no question, and the file is as it
        # was (FR-032, FR-034). Undo after an edit keeps it.
        monkeypatch.setattr(_Audio, "LENGTH", STORED + 1.0)
        path = a_file_without_its_media(tmp_path)
        before = path.read_bytes()
        picked = media_to_pick(tmp_path)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, picked):
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(3)
            length = get(Get.MEDIA_DURATION)
            opened = tilia.get_timelines_state()[0]
            edit_then_undo_twice(tls)
            person.wait_for(3)

        assert [(seen.dialog, seen.text) for seen in person.seen] == LOOKED_FOR
        assert length == STORED + 1.0
        assert Path(get(Get.MEDIA_PATH)) == picked
        assert tilia.get_timelines_state()[0] == opened
        assert not tilia.is_file_modified()
        document_id = tla.read(path).document_id
        assert Path(settings.get_media_place(document_id, "missing.mp3")) == picked
        assert save()
        assert path.read_bytes() == before

    def test_a_file_without_a_length_takes_the_media_s(
        self, audio, tilia, qtui, tmp_path
    ):
        # With no question: there is no length to scale from (FR-034). A change a
        # save stores (FR-003).
        path = a_file_without_its_media(tmp_path, length=None)
        picked = media_to_pick(tmp_path)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, picked):
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(3)

        assert [(seen.dialog, seen.text) for seen in person.seen] == LOOKED_FOR
        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH
        assert stored_media_path(path) == "missing.mp3"

    def test_a_file_opened_once_the_window_has_shown_asks_as_it_loads(
        self, audio, tilia, qtui, tmp_path
    ):
        # From the File menu: as before, while the file loads, before it is open.
        path = a_file_without_its_media(tmp_path)
        with_a_warning(path)
        picked = media_to_pick(tmp_path)
        window = qtui.main_window
        window.show()
        open_then = []

        def note_the_file_open(dialog):
            open_then.append(tilia.file_manager.file.file_path)

        with (
            _Person(window, on_show=note_the_file_open) as person,
            _MediaFileDialog(person, picked),
        ):
            assert commands.execute("file.open", path)
            person.wait_for(5)

        assert [seen.dialog for seen in person.seen] == [
            "error",
            "question",
            "file dialog",
            "warnings",
            "question",
        ]
        # The blank file, while the file loads; the file, once open.
        assert open_then[:2] == ["", ""]
        assert open_then[2:] == [str(path.resolve())] * 2

    def test_two_files_ask_nothing_about_the_first_s_media(
        self, audio, tilia, qtui, tmp_path
    ):
        # macOS opens two at once as it launches TiLiA. The second replaces the first,
        # whose warnings still show (TimeLineAnnotator/project-management#612, 2 a).
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, None):
            open_as_tilia_starts(tilia, first, second)
            window.show()
            person.wait_for(2)

        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            ("warnings", person.seen[0].text),
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert get(Get.MEDIA_PATH) == (second.parent / "media.mp3").as_posix()

    def test_two_files_the_second_s_media_not_found(self, audio, tilia, qtui, tmp_path):
        # The first's warnings, then what TiLiA asks about the second, in order.
        first = a_local_file(in_folder(tmp_path, "first"), length=25.0)
        with_a_warning(first)
        second = a_file_without_its_media(in_folder(tmp_path, "second"))
        picked = media_to_pick(tmp_path)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, picked):
            open_as_tilia_starts(tilia, first, second)
            window.show()
            person.wait_for(5)

        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            ("warnings", person.seen[0].text),
            *LOOKED_FOR,
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert Path(get(Get.MEDIA_PATH)) == picked

    def test_a_file_the_system_opens_while_tilia_asks_to_look(
        self, audio, tilia, qtui, tmp_path
    ):
        # As macOS opens a file double-clicked in the Finder, even while a dialog is
        # up. Yes, given once the second is open, is about the first: TiLiA asks
        # nothing more about it, and loads nothing into the second. Nor does it show
        # the first's warnings: as for any file opened once the window has shown,
        # opening another doesn't show them.
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        opened = []

        def system_opens(dialog):
            if which(dialog) == "question" and not opened:
                opened.append(None)
                opened[0] = tilia.on_open(str(second))

        with (
            _Person(window, hold_ms=100, on_show=system_opens) as person,
            _MediaFileDialog(person, media_to_pick(tmp_path)),
        ):
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(3)

        assert opened == [True]
        assert [(seen.dialog, seen.text, seen.with_others) for seen in person.seen] == [
            ("error", MEDIA_NOT_FOUND, []),
            ("question", LOOK_FOR_IT, []),
            ("question", scale_question(STORED, _Audio.LENGTH), ["question"]),
        ]
        assert get(Get.MEDIA_PATH) == (second.parent / "media.mp3").as_posix()
        assert save()
        assert tla.read(second).media_length == _Audio.LENGTH
        assert marker_times(second) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )

    def test_a_file_the_system_opens_while_the_file_dialog_is_up(
        self, audio, tilia, qtui, tmp_path
    ):
        # The media picked once the second is open is the first's: TiLiA loads
        # nothing into the second, and remembers nothing. The first's warnings don't
        # show.
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        with_a_warning(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        stored = stored_media_path(first)
        window = qtui.main_window
        opened = []

        def system_opens():
            opened.append(tilia.on_open(str(second)))

        with (
            _Person(window) as person,
            _MediaFileDialog(person, media_to_pick(tmp_path), system_opens),
        ):
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(4)

        assert opened == [True]
        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            *LOOKED_FOR,
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert get(Get.MEDIA_PATH) == (second.parent / "media.mp3").as_posix()
        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        document_id = tla.read(first).document_id
        assert settings.get_media_place(document_id, stored) is None

    @pytest.mark.parametrize(
        "shown, media",
        [(False, "readable"), (True, "unreadable")],
        ids=["hidden, media it can read", "shown, media it can't read"],
    )
    def test_the_audio_wave_stays_as_the_file_has_it(
        self, audio, tilia, qtui, tls, tmp_path, monkeypatch, started, shown, media
    ):
        # As from the File menu, where the audio wave is built once the media has
        # loaded: shown or hidden as the file has it, with bars if it can read the
        # media, and nothing said if it can't. Not as media the person loads: that
        # shows it, or hides it, saying why.
        monkeypatch.setattr(_Audio, "LENGTH", STORED + 1.0)
        path = a_file_without_its_media(tmp_path)
        if shown:
            with_the_audio_wave_shown(path)
        picked = (
            readable_media(tmp_path) if media == "readable" else media_to_pick(tmp_path)
        )
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, picked):
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(3)

        assert [(seen.dialog, seen.text) for seen in person.seen] == LOOKED_FOR
        assert Path(get(Get.MEDIA_PATH)) == picked
        wave = tls.get_timelines_by_type(AudioWaveTimeline)[0]
        assert wave.get_data("is_visible") is shown
        assert (len(wave) > 0) is (media == "readable")
        assert started.titles == [PDF_NOT_FOUND_TITLE, MEDIA_NOT_FOUND_TITLE]
        assert not tilia.is_file_modified()
        assert save()
        assert audio_wave_shown(path) is shown

    def test_media_picked_within_the_tolerance_isn_t_a_change_while_the_warnings_show(
        self, audio, tilia, qtui, tmp_path, monkeypatch
    ):
        # Its length is handled once the warnings are shown, as from the File menu:
        # until then, the file is as it opened. So a file the system opens while
        # they are shown doesn't ask to save it, and nothing changes it.
        monkeypatch.setattr(_Audio, "LENGTH", STORED + 1.0)
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        with_a_warning(first)
        before = first.read_bytes()
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED + 1.0)
        window = qtui.main_window
        modified_then = []
        asked = []

        def system_opens(dialog):
            if which(dialog) == "warnings" and not asked:
                modified_then.append(tilia.is_file_modified())
                with Serve(Get.FROM_USER_SHOULD_SAVE_CHANGES, (True, True)) as ask:
                    assert tilia.on_open(str(second))
                asked.append(ask.called)

        with (
            _Person(window, hold_ms=100, on_show=system_opens) as person,
            _MediaFileDialog(person, media_to_pick(tmp_path)),
        ):
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(4)

        assert [seen.dialog for seen in person.seen] == [
            *(dialog for dialog, _ in LOOKED_FOR),
            "warnings",
        ]
        assert modified_then == [False]
        assert asked == [False]
        assert first.read_bytes() == before
        assert Path(tilia.file_manager.file.file_path).parent.name == "second"

    def test_a_file_the_system_opens_as_the_media_picked_starts_to_load(
        self, audio, tilia, qtui, tmp_path
    ):
        # Opened as TiLiA shows that the media loads, by the events it lets run: as
        # macOS opens a file double-clicked in the Finder as the file dialog closes.
        # The second is open as from the File menu, with its own media and its
        # question to scale, and nothing of the first's.
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        with_a_warning(first)
        stored = stored_media_path(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        times = marker_times(second)
        window = qtui.main_window
        opened = []

        def system_opens_as_it_closes():
            QTimer.singleShot(0, lambda: opened.append(tilia.on_open(str(second))))

        with (
            _Person(window) as person,
            _MediaFileDialog(
                person, media_to_pick(tmp_path), system_opens_as_it_closes
            ),
        ):
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(4)

        assert opened == [True]
        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            *LOOKED_FOR,
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert Path(tilia.file_manager.file.file_path).parent.name == "second"
        assert get(Get.MEDIA_PATH) == (second.parent / "media.mp3").as_posix()
        document_id = tla.read(first).document_id
        assert settings.get_media_place(document_id, stored) is None
        assert save()
        assert stored_media_path(second) == "media.mp3"
        assert tla.read(second).media_length == _Audio.LENGTH
        assert marker_times(second) == pytest.approx(
            [time * _Audio.LENGTH / STORED for time in times]
        )

    def test_a_file_the_system_opens_while_the_player_loads_the_media_picked(
        self, audio, tilia, qtui, tmp_path, monkeypatch
    ):
        # TiLiA's audio player lets events run while it waits for the media's length,
        # so a file the system opens then opens inside the load. Its question to
        # scale is asked as from the File menu, and TiLiA remembers nothing of the
        # first's media. The player itself then holds the first's media, as from the
        # File menu: TimeLineAnnotator/project-management#724.
        load = _Audio._engine_load_media

        def waits(player, media_path):
            QTest.qWait(50)
            return load(player, media_path)

        monkeypatch.setattr(_Audio, "_engine_load_media", waits)
        first = a_file_without_its_media(in_folder(tmp_path, "first"))
        stored = stored_media_path(first)
        second = a_local_file(in_folder(tmp_path, "second"), length=STORED)
        window = qtui.main_window
        opened = []

        def system_opens_as_the_player_loads():
            QTimer.singleShot(20, lambda: opened.append(tilia.on_open(str(second))))

        with (
            _Person(window) as person,
            _MediaFileDialog(
                person, media_to_pick(tmp_path), system_opens_as_the_player_loads
            ),
        ):
            open_as_tilia_starts(tilia, first)
            window.show()
            person.wait_for(4)

        assert opened == [True]
        assert [(seen.dialog, seen.text) for seen in person.seen] == [
            *LOOKED_FOR,
            ("question", scale_question(STORED, _Audio.LENGTH)),
        ]
        assert Path(tilia.file_manager.file.file_path).parent.name == "second"
        document_id = tla.read(first).document_id
        assert settings.get_media_place(document_id, stored) is None

    def test_a_file_cleared_before_the_window_shows_says_nothing_once_it_does(
        self, audio, tilia, qtui, tmp_path
    ):
        # As the tests' own reset clears TiLiA before each test (a person can't clear
        # a file before the window shows): nothing about the file cleared comes once
        # the window shows, its warnings neither.
        path = a_file_without_its_media(tmp_path)
        with_a_warning(path)
        window = qtui.main_window

        with _Person(window) as person, _MediaFileDialog(person, None):
            open_as_tilia_starts(tilia, path)
            tilia.on_clear()
            window.show()
            person.wait_for(0)

        assert person.seen == []

    def test_closing_tilia_while_it_says_the_media_isn_t_found_asks_nothing(
        self, audio, tilia, qtui, tmp_path
    ):
        path = a_file_without_its_media(tmp_path)
        with_a_warning(path)
        window = qtui.main_window
        exits = []

        def closes(dialog):
            if which(dialog) == "error":
                with PatchPost("tilia.app", Post.UI_EXIT) as exit_:
                    commands.execute("tilia.close")
                exits.extend(exit_.call_args_list)

        with (
            _Person(window, hold_ms=100, on_show=closes) as person,
            _MediaFileDialog(person, None),
        ):
            open_as_tilia_starts(tilia, path)
            window.show()
            person.wait_for(1)

        assert len(exits) == 1
        assert [seen.dialog for seen in person.seen] == ["error"]


class TestAFileWithoutALength:
    """FR-034: it takes the length reported, without a question, as a change that a
    save stores: nothing TiLiA does on opening changes the document (FR-003)."""

    def test_takes_the_one_its_youtube_player_reports(self, youtube, tilia, tmp_path):
        path = a_file(tmp_path, length=None)
        assert open_file(path)

        question = report(tilia, STORED)

        assert not question.called
        assert get(Get.MEDIA_DURATION) == STORED
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == STORED

    def test_one_reported_within_the_tolerance_of_none(self, youtube, tilia, tmp_path):
        # Media shorter than the tolerance: no stored length is near it.
        path = a_file(tmp_path, length=None)
        assert open_file(path)

        report(tilia, 1.5)

        assert save()
        assert tla.read(path).media_length == 1.5

    def test_a_second_report_within_the_tolerance_is_still_a_change(
        self, youtube, tilia, tmp_path
    ):
        # The length taken isn't on disk: the file has none to keep yet.
        path = a_file(tmp_path, length=None)
        assert open_file(path)
        report(tilia, STORED)

        question = report(tilia, STORED + 0.003)

        assert not question.called
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == STORED + 0.003

    def test_once_saved_the_length_taken_is_the_stored_one(
        self, youtube, tilia, tmp_path
    ):
        path = a_file(tmp_path, length=None)
        assert open_file(path)
        report(tilia, STORED)
        assert save()
        before = path.read_bytes()

        question = report(tilia, STORED + 0.003)

        assert not question.called
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before

    def test_an_edit_and_its_undo_leave_it_a_change(self, audio, tilia, tls, tmp_path):
        # The undo gives the player the length again, which isn't on disk.
        path = a_local_file(tmp_path, length=None)
        assert open_file(path)
        marker_timeline = next(
            timeline
            for timeline in tilia.file_manager.file.document.timelines.values()
            if timeline.kind == "marker"
        )
        tls.get_timeline(marker_timeline.id).set_component_data(
            next(iter(marker_timeline.components)), "label", "edited"
        )
        post(Post.APP_STATE_RECORD, "test")

        commands.execute("edit.undo")

        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH

    @pytest.mark.parametrize(
        "media_path", ["", "missing.mp3"], ids=["none", "declined"]
    )
    def test_loading_the_same_media_again_after_an_undo(
        self, audio, tilia, tmp_path, media_path
    ):
        # A file without media, or whose media isn't looked for, and without a length.
        # TiLiA holds no length after the undo, and takes the media's with no question,
        # where scaling from no length divided by zero.
        path = a_file(tmp_path, str(tmp_path / media_path) if media_path else "", None)
        take1 = tmp_path / "take1.mp3"
        take1.write_bytes(b"")
        times = marker_times(path)
        assert open_file(path)
        with Serve(Get.FROM_USER_YES_OR_NO, True):
            post(Post.APP_MEDIA_LOAD, str(take1))
            commands.execute("edit.undo")

        with Serve(Get.FROM_USER_YES_OR_NO, True) as question:
            post(Post.APP_MEDIA_LOAD, str(take1))

        assert not question.called
        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH
        assert marker_times(path) == times

    @pytest.mark.parametrize(
        "media_path", ["", "missing.mp3"], ids=["none", "declined"]
    )
    def test_loading_the_same_media_again_after_an_undo_with_a_length_stored(
        self, audio, tilia, tmp_path, media_path
    ):
        # The same in a file that stores a length: nothing divides by zero, whatever
        # is answered.
        path = a_file(tmp_path, str(tmp_path / media_path) if media_path else "")
        take1 = tmp_path / "take1.mp3"
        take1.write_bytes(b"")
        assert open_file(path)
        with Serve(Get.FROM_USER_YES_OR_NO, True):
            post(Post.APP_MEDIA_LOAD, str(take1))
            commands.execute("edit.undo")
            post(Post.APP_MEDIA_LOAD, str(take1))

        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH

    def test_takes_the_one_reported_as_its_media_loads(self, audio, tilia, tmp_path):
        # A local file's player reports while the file opens.
        path = a_local_file(tmp_path, length=None)

        with Serve(Get.FROM_USER_YES_OR_NO, True) as question:
            assert open_file(path)

        assert get(Get.MEDIA_PATH).endswith("/media.mp3")
        assert not question.called
        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert tilia.is_file_modified()
        assert save()
        assert tla.read(path).media_length == _Audio.LENGTH

    def test_a_file_with_a_length_keeps_it_as_its_media_loads(
        self, audio, tilia, tmp_path
    ):
        path = a_local_file(tmp_path, length=_Audio.LENGTH + 0.003)
        before = path.read_bytes()

        assert open_file(path)

        assert get(Get.MEDIA_DURATION) == _Audio.LENGTH
        assert not tilia.is_file_modified()
        assert save()
        assert path.read_bytes() == before


class TestTheYouTubeDialog:
    """User story 4, scenario 6 (FR-033): a link is stored with its scheme."""

    @pytest.mark.parametrize(
        "typed, stored",
        [
            (
                "youtube.com/watch?v=dQw4w9WgXcQ",
                "https://youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            (
                "www.youtube.com/watch?v=dQw4w9WgXcQ",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            ("youtu.be/dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"),
            (
                "//www.youtube.com/watch?v=dQw4w9WgXcQ",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            (
                "https://youtube.com/watch?v=dQw4w9WgXcQ",
                "https://youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            (
                "http://youtube.com/watch?v=dQw4w9WgXcQ",
                "http://youtube.com/watch?v=dQw4w9WgXcQ",
            ),
        ],
        ids=["no scheme", "www", "youtu.be", "two slashes", "https", "http"],
    )
    def test_stores_what_is_typed_with_a_scheme(
        self, youtube, tilia, tmp_path, typed, stored
    ):
        load_youtube_media(typed)
        report(tilia, 212.0)

        # What TiLiA plays and shows, and what the file stores.
        assert get(Get.MEDIA_PATH) == stored
        path = tmp_path / "file.tla"
        assert commands.execute("file.save_as", str(path))
        assert json.loads(path.read_bytes())["media"]["path"] == stored
        assert tla.media(path, tla.read(path)).kind == "youtube"

    def test_a_link_is_never_a_file_named_like_it(
        self, youtube, tilia, tmp_path, monkeypatch
    ):
        # The command line's load-media would take the file (#380); the dialog
        # takes links only.
        (tmp_path / "youtu.be").mkdir()
        (tmp_path / "youtu.be" / "dQw4w9WgXcQ").write_bytes(b"")
        monkeypatch.chdir(tmp_path)

        load_youtube_media("youtu.be/dQw4w9WgXcQ")
        report(tilia, 212.0)

        path = tmp_path / "file.tla"
        assert commands.execute("file.save_as", str(path))
        stored = json.loads(path.read_bytes())["media"]["path"]
        assert stored == "https://youtu.be/dQw4w9WgXcQ"
