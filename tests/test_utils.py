import sys
from unittest.mock import patch

import pytest

from tilia.ui import commands
from tilia.utils import open_with_os


@pytest.fixture
def autosaves_dir(tmp_path, monkeypatch):
    path = tmp_path / "auto saves"
    path.mkdir()
    monkeypatch.setattr("tilia.dirs.autosaves_path", path)
    return path


class TestOpenAutosavesFolder:
    @pytest.mark.parametrize(
        "platform, opener",
        [("darwin", "open"), ("linux", "xdg-open")],
    )
    def test_posix_passes_path_without_shell(
        self, tilia, autosaves_dir, monkeypatch, platform, opener
    ):
        # With shell=True and a list, POSIX runs only the first element,
        # so the opener would be called without the path.
        monkeypatch.setattr(sys, "platform", platform)
        with patch("subprocess.Popen") as popen:
            commands.execute("folder.open.autosaves")

        popen.assert_called_once_with([opener, str(autosaves_dir)])

    def test_windows_opens_path_with_space(self, tilia, autosaves_dir, monkeypatch):
        # `start` through the shell read a quoted path as the window title.
        monkeypatch.setattr(sys, "platform", "win32")
        with patch("os.startfile", create=True) as startfile, patch(
            "subprocess.Popen"
        ) as popen:
            commands.execute("folder.open.autosaves")

        startfile.assert_called_once_with(autosaves_dir.resolve())
        popen.assert_not_called()


class TestOpenWithOS:
    def test_unsupported_platform_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "sunos5")
        with patch("subprocess.Popen") as popen, pytest.raises(OSError):
            open_with_os(tmp_path)

        popen.assert_not_called()

    def test_missing_path_raises(self, tmp_path):
        with patch("subprocess.Popen") as popen, pytest.raises(FileNotFoundError):
            open_with_os(tmp_path / "missing")

        popen.assert_not_called()
