import time

from PySide6.QtCore import QCoreApplication

from tests.mock import patch_yes_or_no_dialog
from tests.utils import load_youtube_media


def wait_until(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        QCoreApplication.processEvents()
        time.sleep(0.01)
    return True


def run_js(page, script: str):
    result = []
    page.runJavaScript(script, 0, result.append)
    assert wait_until(lambda: result), f"No result for {script!r}."
    return result[0]


def test_page_defines_what_the_player_calls(tilia, qtui):
    # The page's script is a separate file (youtube.js). If it is missing,
    # every runJavaScript call the player makes fails without a trace.
    # loadFinished waits for YouTube's own scripts, so it can take seconds;
    # `backend` is set as soon as the script has run and the web channel is up.
    # Offline, fetching YouTube's iframe API fails and the player offers to
    # reload the page; the patch declines.
    with patch_yes_or_no_dialog(False):
        load_youtube_media()
        page = tilia.player.view.page()
        assert wait_until(
            lambda: run_js(page, "typeof backend") == "object"
        ), "The page's script never connected to the player."
        assert run_js(page, "typeof loadVideo") == "function"
