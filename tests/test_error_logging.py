"""
Errors TiLiA recovers from (a failed command, undo or file load) show a dialog
with the traceback. The traceback must also reach the log, at a level the
console prints, since the dialog is gone once the user dismisses it.
"""

import functools
from unittest.mock import patch

import pytest

from tests.mock import Serve
from tests.utils import save_tilia_to_tmp_path
from tilia.log import logger
from tilia.requests import Get, Post, post
from tilia.timelines.marker.timeline import MarkerTimeline
from tilia.ui import commands
from tilia.ui.timelines.collection.collection import TimelineSelector
from tilia.ui.timelines.marker import MarkerTimelineUI


class IntentionalError(Exception):
    pass


@pytest.fixture
def logged_errors():
    with patch.object(logger, "error") as error:
        yield error


def logged_messages(logged_errors) -> str:
    return "\n".join(str(call.args[0]) for call in logged_errors.call_args_list)


def fail(*_, **__):
    raise IntentionalError("intentional test failure")


class TestRecoveredErrorsAreLogged:
    def test_command_failed(self, qtui, tilia_errors, logged_errors, monkeypatch):
        # Outside prod, commands.execute re-raises instead of recovering.
        monkeypatch.setenv("ENVIRONMENT", "prod")
        with patch.dict(commands._name_to_callback, {"media.seek": fail}):
            commands.execute("media.seek", 10)

        tilia_errors.assert_in_error_title("Command failed")
        logged = logged_messages(logged_errors)
        assert "Command failed" in logged
        assert "media.seek" in logged
        assert "Traceback (most recent call last)" in logged
        assert "IntentionalError: intentional test failure" in logged

    def test_timeline_command_failed(
        self, tluis, marker_tlui, tilia_errors, logged_errors
    ):
        callback = functools.partial(
            tluis.on_timeline_command,
            MarkerTimeline,
            "on_add",
            TimelineSelector.ALL,
        )
        with (
            patch.object(MarkerTimelineUI, "on_add", fail),
            patch.dict(commands._name_to_callback, {"timeline.marker.add": callback}),
        ):
            commands.execute("timeline.marker.add")

        tilia_errors.assert_in_error_title("Command failed")
        logged = logged_messages(logged_errors)
        assert "Traceback (most recent call last)" in logged
        assert "IntentionalError: intentional test failure" in logged

    def test_undo_failed(self, tilia, qtui, tilia_errors, logged_errors):
        commands.execute("timelines.add.marker", name="test")
        commands.execute("timeline.marker.add")
        commands.execute("media.seek", 10)
        commands.execute("timeline.marker.add")
        restore_state = tilia.timelines.restore_state
        restores = []

        def fail_the_first_time(*args, **kwargs):
            # The undo fails, and the recovery after it, which restores the
            # state before the undo, doesn't. Every state recorded is a whole
            # one: the check at the end of each action reads it.
            restores.append(args)
            if len(restores) == 1:
                fail()
            restore_state(*args, **kwargs)

        with patch.object(tilia.timelines, "restore_state", fail_the_first_time):
            commands.execute("edit.undo")

        tilia_errors.assert_in_error_title("Undo failed")
        logged = logged_messages(logged_errors)
        assert "Undo failed" in logged
        assert "Traceback (most recent call last)" in logged

    def test_file_load_failed(self, tilia, qtui, tilia_errors, logged_errors, tmp_path):
        commands.execute("timelines.add.marker", name="test")
        file_path = save_tilia_to_tmp_path(tmp_path, "test")
        post(Post.APP_CLEAR)

        with patch.object(tilia.timelines, "deserialize_timelines", fail):
            commands.execute("file.open", path=file_path)

        tilia_errors.assert_in_error_title("Load file error")
        logged = logged_messages(logged_errors)
        assert "Load file error" in logged
        assert "IntentionalError: intentional test failure" in logged

    def test_user_errors_are_not_logged(self, qtui, tilia_errors, logged_errors):
        # Errors that carry no traceback are the user's to fix, not bugs.
        with Serve(Get.FROM_USER_STRING, (True, "not a url")):
            commands.execute("media.load.youtube")

        tilia_errors.assert_error()
        logged_errors.assert_not_called()


def test_qt_ui_prints_recovered_error_to_console(
    tilia, qtui, tilia_errors, tmp_path, log_output
):
    # The dialog can't print to the console, so the logger does.
    commands.execute("timelines.add.marker", name="test")
    file_path = save_tilia_to_tmp_path(tmp_path, "test")
    post(Post.APP_CLEAR)

    with patch.object(tilia.timelines, "deserialize_timelines", fail):
        commands.execute("file.open", path=file_path)

    expected = "IntentionalError: intentional test failure"
    assert log_output.console.getvalue().count(expected) == 1
    assert expected in log_output.file.read_text("utf-8")
