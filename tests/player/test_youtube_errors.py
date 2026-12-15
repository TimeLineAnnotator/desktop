from unittest.mock import patch

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWebEngineCore import QWebEngineFrame

from tests.mock import PatchPost, Serve
from tests.utils import load_youtube_media
from tilia.media.player import youtube
from tilia.requests import Get, Post


@pytest.fixture
def youtube_player(tilia, qtui):
    load_youtube_media()
    return tilia.player


class Frame:
    """Stands in for the YouTube player's frame, answering with `code`."""

    def __init__(self, code=None, answers=True):
        self.code = code
        self.answers = answers

    def runJavaScript(self, _script, callback):
        if self.answers:
            callback(self.code)


def display_html5_error(player, frames):
    with patch.object(QWebEngineFrame, "children", return_value=frames):
        player.display_html5_error()


def shown_message(error) -> str:
    return error.call_args.args[2]


class TestHTML5Error:
    def test_no_decodable_format_says_so_and_offers_no_refresh(self, youtube_player):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False) as refresh_prompt,
        ):
            display_html5_error(youtube_player, [Frame(youtube.NO_DECODABLE_FORMAT)])

        assert youtube.NO_DECODABLE_FORMAT_MESSAGE in shown_message(error)
        assert not refresh_prompt.called

    @pytest.mark.parametrize(
        "code",
        [None, "fmt.noneavailable", "fmt.decode", "drm.unavailable", "net.badstatus"],
    )
    def test_any_other_cause_keeps_youtubes_message_and_the_refresh(
        self, youtube_player, code
    ):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False) as refresh_prompt,
        ):
            display_html5_error(youtube_player, [Frame(code)])

        assert youtube.HTML5_ERROR_MESSAGE in shown_message(error)
        assert refresh_prompt.called

    def test_code_from_any_frame_is_used(self, youtube_player):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False),
        ):
            display_html5_error(
                youtube_player, [Frame(None), Frame(youtube.NO_DECODABLE_FORMAT)]
            )

        assert youtube.NO_DECODABLE_FORMAT_MESSAGE in shown_message(error)

    def test_without_frames_youtubes_message_is_shown(self, youtube_player):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False),
        ):
            display_html5_error(youtube_player, [])

        assert youtube.HTML5_ERROR_MESSAGE in shown_message(error)

    def test_silent_frame_still_shows_youtubes_message_once(self, youtube_player):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False),
            patch.object(youtube, "READ_ERROR_CODE_TIMEOUT_MS", 10),
        ):
            display_html5_error(youtube_player, [Frame(answers=False)])
            error.assert_not_called()
            QTest.qWait(100)

        error.assert_called_once()
        assert youtube.HTML5_ERROR_MESSAGE in shown_message(error)

    def test_message_is_shown_once_when_the_timeout_follows_an_answer(
        self, youtube_player
    ):
        with (
            PatchPost("tilia.errors", Post.DISPLAY_ERROR) as error,
            Serve(Get.FROM_USER_YES_OR_NO, False),
            patch.object(youtube, "READ_ERROR_CODE_TIMEOUT_MS", 10),
        ):
            display_html5_error(youtube_player, [Frame(youtube.NO_DECODABLE_FORMAT)])
            QTest.qWait(100)

        error.assert_called_once()
