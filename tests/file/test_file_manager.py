import json
import sys
from pathlib import WindowsPath
from random import randint
from unittest.mock import mock_open, patch

import pytest

from tests.constants import EXAMPLE_MEDIA_PATH
from tests.mock import (
    PatchPost,
    Serve,
    patch_file_dialog,
    patch_yes_no_or_cancel_mb,
    patch_yes_or_no_dialog,
)
from tests.utils import load_local_media, save_tilia_to_tmp_path
from tilia.file.file_manager import FileManager
from tilia.file.media_metadata import MediaMetadata
from tilia.file.open_document import OpenDocument
from tilia.requests import Get, Post, get, post
from tilia.timelines.marker.timeline import MarkerTimeline
from tilia.ui import commands


def get_empty_save_params():
    return {
        k: v
        for k, v in OpenDocument().__dict__.items()
        if k in FileManager.FILE_ATTRIBUTES_TO_CHECK_FOR_MODIFICATION
    } | {"timelines_hash": ""}


class Tests:
    def test_save(self, tls, marker_tlui, tmp_path):
        marker_tlui.create_marker(0)
        tmp_file_path = (tmp_path / "test_save.tla").resolve().__str__()
        with patch_file_dialog(True, [tmp_file_path]):
            commands.execute("file.save_as")
        marker_tlui.create_marker(1)
        commands.execute("file.save")

        with patch_yes_or_no_dialog(True):
            commands.execute("timelines.clear_all")
        assert marker_tlui.is_empty
        with (
            patch_file_dialog(True, [tmp_file_path]),
            patch_yes_no_or_cancel_mb(False),  # do not save changes
        ):
            commands.execute("file.open")
        # Below the slider TiLiA shows first: the file stores none (FR-007).
        assert len(tls.get_timeline(marker_tlui.id)) == 2


class TestFileManager:
    def test_metadata_edit_fields(self, tilia):
        num_required_fields = len(
            tilia.file_manager.file.media_metadata.REQUIRED_FIELDS
        )
        original = list(tilia.file_manager.file.media_metadata)
        idx = randint(
            num_required_fields, len(original) - 1
        )  # insert at some random index after the required fields
        fields = list(tilia.file_manager.file.media_metadata)
        fields.insert(idx, "newfield")
        post(Post.METADATA_UPDATE_FIELDS, fields)
        assert list(tilia.file_manager.file.media_metadata)[idx] == "newfield"

        fields.pop(idx)
        post(Post.METADATA_UPDATE_FIELDS, fields)
        assert list(tilia.file_manager.file.media_metadata)[idx] != "newfield"
        assert list(tilia.file_manager.file.media_metadata) == original

    def test_metadata_not_duplicated_required_fields(self, tilia):
        original = list(tilia.file_manager.file.media_metadata)
        duplicate = list(tilia.file_manager.file.media_metadata) + ["title"]
        post(Post.METADATA_UPDATE_FIELDS, duplicate)
        assert list(tilia.file_manager.file.media_metadata) == original

    def test_metadata_delete_fields(self, tilia):
        empty_list = []
        post(Post.METADATA_UPDATE_FIELDS, empty_list)
        assert list(tilia.file_manager.file.media_metadata) == list(
            tilia.file_manager.file.media_metadata.REQUIRED_FIELDS
        )

    def test_metadata_title_stays_on_top(self, tilia):
        not_so_empty_list = ["newfield"]
        post(Post.METADATA_UPDATE_FIELDS, not_so_empty_list)
        assert list(tilia.file_manager.file.media_metadata)[0] == "title"

    def test_metadata_set_field(self, tilia):
        post(Post.MEDIA_METADATA_FIELD_SET, "title", "new title")
        assert tilia.file_manager.file.media_metadata["title"] == "new title"

    def test_is_file_modified_empty_file(self, tilia):
        assert not tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_is_file_modified_not_modified_after_update(self, tilia):
        params = get_empty_save_params()
        params["media_metadata"]["title"] = "New Title"
        tilia.file_manager.update_file(params)
        assert not tilia.file_manager.is_file_modified(params)

    def test_is_file_modified_when_modified_timelines(
        self, tilia, marker_tlui, tmp_path
    ):
        with Serve(Get.FROM_USER_SAVE_PATH_TILIA, (True, tmp_path / "temp.tla")):
            commands.execute("file.save")
        commands.execute("timeline.marker.add")
        assert tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_is_file_modified_modified_tile(self, tilia):
        params = get_empty_save_params()
        params["media_metadata"]["title"] = "modified title"
        assert tilia.file_manager.is_file_modified(params)

    def test_is_file_modified_removed_field_from_media_metadata(self, tilia):
        params = get_empty_save_params()
        params["media_metadata"].pop("title")
        assert tilia.file_manager.is_file_modified(params)

    def test_is_file_modified_modified_media_path(self, tilia):
        params = get_empty_save_params()
        params["media_path"] = "modified path"
        assert tilia.file_manager.is_file_modified(params)

    def test_is_file_modified_after_notes_edit(self, tilia):
        # Regression test for #377: editing the "notes" metadata field
        # (and any other field, including added custom fields) directly
        # mutates self.file.media_metadata, so comparing the live state
        # against itself never reported a change. The save-changes
        # dialog never fired on close.
        post(Post.MEDIA_METADATA_FIELD_SET, "notes", "user-typed notes")

        assert tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_is_file_modified_after_title_edit(self, tilia):
        # Same root cause as the notes case (#377), so guard the title
        # path explicitly. The reporter mentioned existing automatic
        # tests cover other fields, but only the test at line ~111
        # actually catches it — it passes a custom params dict and so
        # bypasses the live-vs-live comparison this test exercises.
        post(Post.MEDIA_METADATA_FIELD_SET, "title", "Renamed")

        assert tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_file_open_duration_confirmation_does_not_mark_modified(
        self, tilia, tmp_path
    ):
        # Opening a .tla occasionally sets media duration twice, due to the asynchronous nature of the YouTube player.
        # Confirmation reports with "keep" should not trigger a modification flag.
        tilia.set_file_media_duration(100, scale_timelines="keep")
        tmp_file_path = (tmp_path / "test_save.tla").resolve().__str__()
        tilia.file_manager.on_save_to_path_request(tmp_file_path)
        assert not tilia.file_manager.is_file_modified(get(Get.APP_STATE))

        tilia.set_file_media_duration(100.94, scale_timelines="keep")
        assert not tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_duration_change_after_save_marks_file_modified(self, tilia, tmp_path):
        tilia.set_file_media_duration(120, scale_timelines="prompt")
        tmp_file_path = (tmp_path / "test_save.tla").resolve().__str__()
        tilia.file_manager.on_save_to_path_request(tmp_file_path)
        tilia.set_file_media_duration(10, scale_timelines="prompt")
        assert tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_media_load_marks_file_modified(self, tilia):
        # Loading a different media file is a user action and must be
        # detected as a modification so the "save changes?" prompt fires.
        if not post(Post.APP_MEDIA_LOAD, EXAMPLE_MEDIA_PATH):
            pytest.skip("media failed to load")
        assert tilia.file_manager.is_file_modified(get(Get.APP_STATE))

    def test_import_metadata(self, tilia):
        data = {
            "title": "test",
            "artist": "artist",
            "album": "album",
            "genre": "genre",
            "year": "1999",
        }

        length = tilia.file_manager.file.media_metadata["media length"]

        with patch("builtins.open", mock_open(read_data=json.dumps(data))):
            post(Post.REQUEST_IMPORT_MEDIA_METADATA_FROM_PATH, "")

        # The media length isn't a field: the import keeps it (FR-035).
        assert tilia.file_manager.file.media_metadata == MediaMetadata.from_dict(
            {**data, "media length": length}
        )

    def test_import_metadata_invalid_json(self, tilia):
        data = "nonsense"

        with patch("builtins.open", mock_open(read_data=data)):
            with PatchPost("tilia.errors", Post.DISPLAY_ERROR) as post_mock:
                post(Post.REQUEST_IMPORT_MEDIA_METADATA_FROM_PATH, "")

                post_mock.assert_called()

    def test_import_metadata_file_does_not_exist(self, tilia):
        with PatchPost("tilia.errors", Post.DISPLAY_ERROR) as post_mock:
            post(Post.REQUEST_IMPORT_MEDIA_METADATA_FROM_PATH, "nonexistent.json")

            post_mock.assert_called()

    @pytest.mark.skipif(
        not sys.platform.startswith("win"), reason="Windows specific test"
    )
    def test_is_saved_with_posix_paths(self, qtui, tilia, tmp_path):
        file_path = tmp_path / "test.tla"
        load_local_media(EXAMPLE_MEDIA_PATH)

        with patch_file_dialog(True, [str(WindowsPath(file_path))]):
            commands.execute("file.save")

        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # The file stores no path of its own, and the core writes the media's with
        # forward slashes.
        assert "file_path" not in data
        assert data["media"]["path"]
        assert "\\" not in data["media"]["path"]

    def test_save_without_set_title_and_different_file_name(
        self, qtui, tilia, tmp_path
    ):
        # The file's name doesn't become its title (FR-008).
        tla_path = tmp_path / "Some Title.tla"
        with patch_file_dialog(True, [str(tla_path)]):
            commands.execute("file.save")

        assert tilia.file_manager.file.media_metadata[
            "title"
        ] == MediaMetadata.REQUIRED_FIELDS.get("title")

    def test_save_with_title_set_and_different_file_name(self, qtui, tilia, tmp_path):
        tilia.file_manager.file.media_metadata["title"] = "Title Already Set"
        tla_path = tmp_path / "Some Title.tla"
        with patch_file_dialog(True, [str(tla_path)]):
            commands.execute("file.save")

        assert tilia.file_manager.file.media_metadata["title"] == "Title Already Set"

    def test_a_failed_save_leaves_the_title(self, qtui, tilia, tmp_path):
        tla_path = tmp_path / "Non-existent Path" / "Some Other Title.tla"
        with patch_file_dialog(True, [str(tla_path)]):
            commands.execute("file.save")

        assert tilia.file_manager.file.media_metadata[
            "title"
        ] == MediaMetadata.REQUIRED_FIELDS.get("title")


HASH_KEYS = {"hash", "components_hash", "timelines_hash"}


def find_hash_keys(data, path=()):
    """Returns the path to every hash key in `data`, at any depth."""
    found = []
    if isinstance(data, dict):
        for key, value in data.items():
            if key in HASH_KEYS:
                found.append((*path, key))
            found += find_hash_keys(value, (*path, key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            found += find_hash_keys(value, (*path, index))
    return found


class TestHashesAreNotSaved:
    def test_saved_file_has_no_hashes(self, tilia, marker_tlui, tmp_path):
        commands.execute("timeline.marker.add")
        file_path = save_tilia_to_tmp_path(tmp_path)

        with open(file_path, encoding="utf-8") as f:
            data = json.load(f)

        marker_tl_data = data["timelines"][str(marker_tlui.id)]
        assert len(marker_tl_data["components"]) == 1
        assert find_hash_keys(data) == []

    @staticmethod
    def save_and_reopen_checking_no_hashes(tmp_path):
        file_path = save_tilia_to_tmp_path(tmp_path)
        with open(file_path, encoding="utf-8") as f:
            assert find_hash_keys(json.load(f)) == []
        post(Post.APP_CLEAR)
        commands.execute("file.open", path=file_path)

    def test_file_without_hashes_reopens_unmodified(self, tilia, marker_tlui, tmp_path):
        commands.execute("timeline.marker.add")
        self.save_and_reopen_checking_no_hashes(tmp_path)

        assert not get(Get.IS_FILE_MODIFIED)

    def test_change_after_reopening_file_without_hashes_is_detected(
        self, tilia, tls, marker_tlui, tmp_path
    ):
        self.save_and_reopen_checking_no_hashes(tmp_path)
        commands.execute("timeline.marker.add")

        assert get(Get.IS_FILE_MODIFIED)


PLUGIN_DATA = {"some_plugin": {"setting": 1}}


def save_with_extra_top_level_keys(tmp_path, **keys) -> str:
    """Saves the current state and adds `keys` to the file's top level.

    The current version never writes keys it doesn't know, so they have to be
    added by hand to stand in for a file from a newer version or another tool.
    """
    file_path = save_tilia_to_tmp_path(tmp_path)
    with open(file_path, encoding="utf-8") as f:
        data = json.load(f)
    data.update(keys)
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return file_path


class TestUnknownTopLevelKeys:
    def test_file_opens(self, tilia, tls, marker_tlui, tmp_path):
        commands.execute("timeline.marker.add")
        file_path = save_with_extra_top_level_keys(tmp_path, _plugin_data=PLUGIN_DATA)
        post(Post.APP_CLEAR)

        commands.execute("file.open", path=file_path)

        assert len(tls.get_timelines_by_type(MarkerTimeline)[0]) == 1

    def test_no_message_names_the_keys(
        self, tilia, marker_tlui, tmp_path, tilia_errors
    ):
        # The core keeps them and writes them back (WP3's FR-051a), so nothing
        # is lost and there is nothing to warn about.
        file_path = save_with_extra_top_level_keys(
            tmp_path, _plugin_data=PLUGIN_DATA, other_key=2
        )
        post(Post.APP_CLEAR)

        commands.execute("file.open", path=file_path)

        tilia_errors.assert_no_error()

    def test_no_warning_without_unknown_keys(
        self, tilia, marker_tlui, tmp_path, tilia_errors
    ):
        file_path = save_tilia_to_tmp_path(tmp_path)
        post(Post.APP_CLEAR)

        commands.execute("file.open", path=file_path)

        tilia_errors.assert_no_error()

    def test_file_is_not_modified_after_opening(self, tilia, marker_tlui, tmp_path):
        file_path = save_with_extra_top_level_keys(tmp_path, _plugin_data=PLUGIN_DATA)
        post(Post.APP_CLEAR)

        commands.execute("file.open", path=file_path)

        assert not get(Get.IS_FILE_MODIFIED)
