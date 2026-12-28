from __future__ import annotations

import functools
import json
import math
import os
import re
import traceback
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import tilia.constants
import tilia.dirs
import tilia.errors
from tilia.exceptions import NoReplyToRequest
from tilia.file import autosave, tla_bridge
from tilia.file.file_manager import read_file
from tilia.log import logger
from tilia.media.loader import load_media
from tilia.requests import Get, Post, get, listen, long_operation, post, serve
from tilia.settings import settings
from tilia.timelines.collection.collection import Timelines
from tilia.timelines.edit_gate import EditGate, changed_components
from tilia.timelines.pdf.timeline import PdfTimeline
from tilia.timelines.slider.timeline import SliderTimeline
from tilia.ui import commands
from tilia.ui.format import format_media_time
from tilia.ui.strings import SCALE_TIMELINE_PROMPT
from tilia.ui.windows.kinds import WindowKind
from tilia.undo_manager import PauseUndoManager
from tilia.utils import get_tilia_class_string
from tilia_core import rules, tla

if TYPE_CHECKING:
    from tilia.clipboard import Clipboard
    from tilia.file.file_manager import FileManager
    from tilia.file.open_document import OpenDocument
    from tilia.media.player import Player
    from tilia.undo_manager import UndoManager


class App:
    def __init__(
        self,
        file_manager: FileManager,
        clipboard: Clipboard,
        undo_manager: UndoManager,
        player: Player,
    ):
        self.player: Player | None = None
        self.file_manager = file_manager
        self.clipboard = clipboard
        self.undo_manager = undo_manager
        self.player = player
        self.duration = 0.0
        self.should_scale_timelines = "prompt"
        # The check at the end of each action (FR-062, FR-070).
        self.edit_gate = EditGate()
        self._is_restoring_state = False
        self._setup_timelines()
        self.file_manager.file.timelines_hash = self.get_timelines_state()[1]
        self._setup_requests()
        self._setup_commands()
        # The file open, or being opened: a PDF timeline's relative path is the
        # file's.
        self.cur_file_path: Path | None = None
        # The length TiLiA held once the media of the file open last loaded, before
        # its timelines were built: what the media reported as it loaded, if it did.
        self._length_on_load = 0.0
        # How many times TiLiA has settled whether to scale or crop the timelines to a
        # new length, asking or not: an answer given as a file opens is part of the
        # file as opened.
        self._length_answers = 0
        # The file opened last, which what TiLiA asks once it is open, after its
        # warnings, is about; None once it is cleared, or TiLiA closes.
        self._opening: OpenDocument | None = None

    def __str__(self):
        return get_tilia_class_string(self)

    def _setup_requests(self):
        LISTENS = {
            (Post.APP_CLEAR, self.on_clear),
            (Post.APP_MEDIA_LOAD, self.load_media),
            (Post.APP_STATE_RESTORE, self.on_restore_state),
            (Post.APP_STATE_RECOVER, self.recover_to_state),
            (Post.APP_SETUP_FILE, self.setup_file),
            (Post.APP_STATE_RECORD, self.on_record_state),
            (Post.APP_EDIT_DONE, self.on_edit_done),
            (Post.PLAYER_DURATION_AVAILABLE, self.set_file_media_duration),
        }

        SERVES = {
            (Get.ID, self.get_id),
            (Get.APP_STATE, self.get_app_state),
            (Get.MEDIA_DURATION, lambda: self.duration),
            (Get.VERIFIED_PATH, self._verify_path_exists),
            (Get.IS_FILE_MODIFIED, self.is_file_modified),
        }

        for post_, callback in LISTENS:
            listen(self, post_, callback)

        for request, callback in SERVES:
            serve(self, request, callback)

    def _setup_timelines(self):
        self.timelines = Timelines(self)

    def _setup_commands(self):
        commands.register("file.open", self.on_open, text="&Open...", shortcut="Ctrl+O")
        commands.register(
            "tilia.close",
            self.on_close,
            text="Close TiLiA",
        )
        commands.register(
            "edit.undo", self.undo_manager.undo, text="&Undo", shortcut="Ctrl+Z"
        )
        commands.register(
            "edit.redo", self.undo_manager.redo, text="&Redo", shortcut="Ctrl+Shift+Z"
        )

        (
            commands.register(
                "folder.open.autosaves",
                tilia.dirs.open_autosaves_dir,
                "Open autosa&ves folder...",
            ),
        )

        commands.register(
            "file.export.img",
            functools.partial(self.on_export, export_type="img"),
            text="&Image",
        )

        commands.register(
            "file.export.json",
            functools.partial(self.on_export, export_type="json"),
            text="&JSON",
            shortcut="Ctrl+J",
        )

    def set_file_media_duration(
        self,
        duration: float,
        scale_timelines: Literal["yes", "no", "prompt", "keep"] | None = None,
        is_late: bool = False,
    ) -> None:
        if scale_timelines:
            self.should_scale_timelines = scale_timelines
        # Post the new duration first so time_x_converter (and other
        # coordinate listeners) update before on_media_duration_changed
        # crops or scales components — otherwise the UI re-positions
        # cropped elements against the OLD media_duration and the
        # timeline appears to stop at the old end-time (#496).
        # is_confirmation tells file_manager this duration belongs to
        # media we already associated with the current file (#453's
        # "keep" mode, within normal jitter), not a user-driven change,
        # so it shouldn't be treated as an unsaved edit.
        post(
            Post.FILE_MEDIA_DURATION_CHANGED,
            duration,
            is_confirmation=self._confirms_file_length(duration, is_late),
        )
        file = self.file_manager.file
        changed_timelines = self.on_media_duration_changed(duration)
        # Unless the system opened another file while TiLiA asked: the length is
        # then the closed file's, and the undo states are the new one's.
        if is_late and self.file_manager.file is file:
            self._update_undo_states_after_late_duration(duration, changed_timelines)

    def _update_undo_states_after_late_duration(
        self, duration: float, changed_timelines: bool
    ) -> None:
        # This duration came after load_media recorded its state, so the states
        # for this media may hold a stale length. A scale or crop it caused
        # belongs to the current state: recording it apart would leave a state
        # with the unscaled components at the real length, and restoring one
        # would delete any component past the end of the media.
        self.undo_manager.update_media_length(get(Get.MEDIA_PATH), duration)
        if changed_timelines:
            self.undo_manager.replace_current_state(self.get_app_state())

    def _is_duration_confirmation(self, duration: float) -> bool:
        """Whether `duration`, reported for the file's own media, is the length the
        file stores on disk, within the tolerance: the file then keeps its own
        (FR-034). A file without a stored length has none to keep, not even one it
        has taken since it was read, until it is saved."""
        stored = self.file_manager.file.stored_media_length
        return (
            self.should_scale_timelines == "keep"
            and stored is not None
            and stored > 0
            and abs(duration - stored) < tilia.constants.DURATION_JITTER_TOLERANCE
        )

    def _confirms_file_length(self, duration: float, is_late: bool) -> bool:
        """Whether the file takes `duration` as its own media's length, confirmed,
        rather than as an edit. Not a report made as a restore reloads a recorded
        state's media, which needn't be the file's. Nor a late one, YouTube's, which
        can arrive once an undo or redo is over, unless the player has the file's
        media: the file's media path is that of the media opened or last saved, and
        doesn't follow the player. Other reports come as the player loads, before
        its media path is the new media's, so they aren't compared."""
        if self._is_restoring_state or not self._is_duration_confirmation(duration):
            return False
        return not is_late or get(Get.MEDIA_PATH) == self.file_manager.file.media_path

    def _keeps_timelines(self, duration: float) -> bool:
        """Whether `duration`, reported for the file's own media, is within the
        tolerance of the length the file stores or of the one TiLiA has: the
        timelines then stay as they are, with no question."""
        return self._is_duration_confirmation(duration) or (
            self.should_scale_timelines == "keep"
            and self.duration > 0
            and abs(duration - self.duration)
            < tilia.constants.DURATION_JITTER_TOLERANCE
        )

    def is_file_modified(self) -> bool:
        return self.file_manager.is_file_modified(self.get_app_state())

    def on_open(self, path: Path | str | None = None) -> bool:
        if isinstance(path, str):
            path = Path(path)

        # A save cancelled, or one that failed, keeps the file open and its changes.
        if not self.file_manager.on_close_modified_file():
            return False

        if not path:
            success, path = get(Get.FROM_USER_TILIA_FILE_PATH)
            if not success:
                return False
        if not self._close_metadata_window():
            return False
        answers = self._length_answers
        if not self._do_open(Path(path)):
            return False
        file = self.file_manager.file
        reported = self._length_on_load
        self._opening = file
        self._show_problems(file)
        self._when_window_shown(lambda: self._once_open(file, reported, answers))
        return True

    @staticmethod
    def _close_metadata_window() -> bool:
        # Before anything is cleared. The window is modal, but on macOS a file
        # opened from Finder still reaches on_open. With edits not applied the
        # window asks before it closes; if it stays open, the file isn't
        # opened, or its Apply would write them into that file.
        try:
            return get(Get.WINDOW_CLOSED, WindowKind.MEDIA_METADATA)
        except NoReplyToRequest:
            return True  # No windows, as in the CLI.

    def _once_open(self, file: OpenDocument, reported: float, answers: int) -> None:
        """What TiLiA asks once `file` is open, after its warnings, if any: about the
        length its media reported as it loaded (FR-034). A file named when TiLiA
        starts opens before TiLiA's window shows, and its warnings wait for the
        window: this waits for them. Asked once, and not if another file has been
        opened since, or TiLiA closed."""
        if self._opening is not file:
            return
        self._handle_length_reported_on_load(reported)
        if self._length_answers != answers:
            # The answer to scale or crop, given as the file opened, for the length
            # its media reported as it loaded or while its warnings were shown, is
            # part of the file as opened: the document follows it, and the undo
            # history starts again after it, so that undo can't take the timelines
            # back to a length the media no longer has
            # (TimeLineAnnotator/project-management#642, a).
            self.sync_document()
            self.reset_undo_manager()

    @staticmethod
    def _when_window_shown(callback: Callable[[], None]) -> None:
        """Calls `callback` once TiLiA's window has shown, after the dialogs waiting
        for it: at once if it has, or where there is none, as on the command line."""
        try:
            waits = get(Get.WHEN_WINDOW_SHOWN, callback)
        except NoReplyToRequest:
            waits = False
        if not waits:
            callback()

    def _handle_length_reported_on_load(self, reported: float) -> None:
        """A player that reports the media's length as it loads it, a local file's or
        the command line's YouTube player, reports while the file loads, before its
        timelines are built and while the file open is still the blank one, so that
        nothing could be kept, scaled or asked then. Once the file is open, after its
        warnings, that report, `reported`, is handled as a later one is: within the
        tolerance of the stored length, the stored one stays; beyond it, TiLiA asks
        to scale or crop, then takes the new length (FR-034). A file without a
        stored length took the reported one as it opened.

        Only that report: one that came after it, such as a YouTube page's while the
        warnings were shown, has been handled already. The YouTube page reports, as
        it loads, the length the file stores."""
        if self.duration != reported:
            return
        stored = self.file_manager.file.stored_media_length
        if not stored or not reported or reported == stored:
            return
        # The length the timelines were made for, which the report is compared with.
        self.duration = stored
        self.set_file_media_duration(reported, scale_timelines="keep")

    @long_operation("Loading file...")
    def _do_open(self, path: Path) -> bool:
        # Read first, then clear, so that a file that isn't opened leaves the one
        # open as it was.
        file = read_file(path)
        if file is None:
            return False

        open_before = _OpenBefore(self)
        self.cur_file_path = Path(file.file_path)
        self.on_clear()

        success = self.on_file_load(file)
        if not success:
            open_before.give_back(path.name)
            return False

        file.timelines, file.timelines_hash = self.get_timelines_state()
        self.file_manager.file = file
        # What the document reflects: the state the timelines just built give, with
        # TiLiA's own digests, so that nothing TiLiA filled in reaches the file.
        file.synced = self.get_app_state()
        # Where the media was found, or "" when the user declined to look for it:
        # the file keeps the path it stores (FR-032).
        file.note_media_found(get(Get.MEDIA_PATH))
        if not file.document.media_length and self.duration:
            # A file without a length takes the one its media reported as it loaded,
            # while the file open was still the blank one (FR-034): as a change,
            # which a save stores, since opening changes nothing (FR-003).
            self.file_manager.set_media_duration(self.duration)
        # The undo baseline must be recorded only now: until the line above,
        # file_manager holds the blank file from on_clear(), and undoing back
        # to a baseline taken from it would wipe the loaded metadata (#666).
        self.reset_undo_manager()
        post(Post.APP_FILE_LOADED, file)
        self.update_recent_files()

        return True

    @staticmethod
    def _show_problems(file: OpenDocument) -> None:
        """The warnings the file opened with, one line each, once it is open
        (FR-061). Nothing for a file with none.

        A warning about a timeline no longer in the document, which the person chose
        to discard, isn't listed: it won't be saved
        (TimeLineAnnotator/project-management#597, point 8)."""
        document = file.document
        warnings = [
            warning
            for warning in document.warnings
            if warning.timeline_id is None or warning.timeline_id in document.timelines
        ]
        if not warnings:
            return
        # The state the timelines just built give: what TiLiA shows.
        timelines = file.synced["timelines"]
        lines = [problem_line(warning, timelines) for warning in warnings]
        name = Path(file.file_path).name
        try:
            get(Get.FROM_USER_SHOW_PROBLEMS, name, lines)
        except NoReplyToRequest:
            # No interface shows them: the file is open all the same.
            logger.warning("'%s' has problems:\n%s", name, "\n".join(lines))

    def update_recent_files(self):
        try:
            geometry, window_state = get(Get.WINDOW_GEOMETRY), get(Get.WINDOW_STATE)
        except NoReplyToRequest:
            geometry, window_state = None, None

        settings.update_recent_files(
            self.file_manager.get_file_path(), geometry, window_state
        )

    def on_export(
        self,
        path: Path | str | None = None,
        export_type: Literal["json", "img"] = "json",
    ) -> None:
        if isinstance(path, str):
            path = Path(path)

        if not path:
            success, path = get(
                Get.FROM_USER_EXPORT_PATH, get(Get.MEDIA_TITLE), export_type
            )
            if not success:
                return

        match export_type:
            case "json":
                with open(path.__str__(), "w") as f:
                    json.dump(self.get_export_data(), f, indent=2)
            case "img":
                try:
                    get(Get.MAIN_WINDOW).on_export(path.__str__())
                except NoReplyToRequest:
                    return

    def on_close(self) -> None:
        success, confirm_save = self.file_manager.ask_save_changes_if_modified()
        if not success:
            return
        if confirm_save:
            if not self.file_manager.on_save_request():
                return

        # Nothing more is asked about the file open.
        self._opening = None
        post(Post.UI_EXIT, 0)

    def load_media(
        self,
        path: str,
        record: bool = True,
        scale_timelines: Literal["yes", "no", "prompt", "keep"] = "prompt",
        initial_duration: float | None = None,
    ) -> bool:
        """
        Returns True if the media was loaded successfully, False otherwise.
        """
        self.should_scale_timelines = scale_timelines
        if not path:
            self.player.unload_media()
            self.set_file_media_duration(0.0)
            return True

        return self._do_load_media(path, record, initial_duration)

    @long_operation("Loading media...")
    def _do_load_media(
        self,
        path: str,
        record: bool,
        initial_duration: float | None,
    ) -> bool:
        success, player = load_media(
            self.player, path, initial_duration=initial_duration
        )
        self.player = player

        if success and record:
            post(Post.PLAYER_CANCEL_LOOP)
            post(Post.APP_STATE_RECORD, "media load")

        return success

    def _restore_app_state(self, state: dict) -> None:
        with PauseUndoManager(), self._restoring_state():
            self.restore_player_state(
                state["media_path"], state["media_metadata"].get("media length", 0)
            )
            # A copy: the file's metadata changes in place (e.g. with the
            # length of media loaded later), which must not reach the state.
            self.file_manager.set_media_metadata(dict(state["media_metadata"]))
            if self.player.is_media_loaded:
                # The loaded media's length, not the snapshot's, is what the
                # file must save.
                self.file_manager.set_media_duration(self.duration)
            self.timelines.restore_state(state["timelines"])

    @contextmanager
    def _restoring_state(self) -> Iterator[None]:
        self._is_restoring_state = True
        try:
            yield
        finally:
            self._is_restoring_state = False

    def on_restore_state(self, state: dict) -> None:
        backup = self.get_app_state()
        try:
            self._restore_app_state(state)
        except Exception:
            self.recover_to_state(backup)
            tilia.errors.display_and_log(
                tilia.errors.UNDO_FAILED, traceback.format_exc()
            )
            return
        # Once for each undo or redo step: a single sync over several isn't always
        # exact. The document gets back what it held in `state`, which undo
        # recorded and the state alone can't tell.
        self.sync_document(by_person=False, back_to=state)
        # Undo and redo aren't checked: they go back to states accepted.
        self.edit_gate.accepted = state

    def recover_to_state(self, state: dict) -> None:
        """
        Clears the app and attempts to restore the given state.
        Unlike `on_restore_state` this will crash if an error occurs during
        the restoration.
        This is meant to be used after an exception occurred, so if the
        restoration fails, we are likely in an invalid state and
        therefore crashing is the best option.
        The file open stays the one it was, with its document: clearing alone
        would start a new one.
        """
        kept = self.file_manager.keep_file()
        self.on_clear()
        self.file_manager.give_back_file(kept)
        self._restore_app_state(state)
        self.sync_document(by_person=False)
        self.edit_gate.accepted = state

    def on_record_state(self, action, no_repeat=False, repeat_identifier=""):
        if not self.undo_manager.is_recording:
            # An undo or a redo restoring a state, which syncs once it has, or a part
            # of an action that pauses undo: the action is checked when it ends.
            return
        state = self.get_app_state()
        if not self._end_action(state):
            return
        self.undo_manager.record(
            state,
            action,
            no_repeat=no_repeat,
            repeat_identifier=repeat_identifier,
        )
        self._remember(state)

    def on_edit_done(self) -> None:
        """The end of a command on the command line, which records nothing."""
        self._end_action(self.get_app_state())

    def _end_action(self, state: dict) -> bool:
        """Whether the core's rules accept what a person's action leaves, `state`
        (FR-062, FR-070). Accepted, the document follows it, and keeps the problems
        a component still has that the action fixed in part. Refused, the timelines
        go back to the state last accepted, and the rule's reason is shown."""
        verdict = self.edit_gate.check(
            state,
            media_length=self._media_length_for_rules(state),
            page_counts=self._page_counts(),
            numbered=self._numbered_beats(),
        )
        if verdict.reason is not None:
            self._refuse(verdict.reason)
            return False
        file = self.file_manager.file
        # A person's action, which the document follows at once.
        file.sync(state)
        if verdict.kept:
            file.keep_read_problems(component_id for _, component_id in verdict.kept)
        self.edit_gate.accepted = state
        return True

    def _refuse(self, reason: str) -> None:
        """Takes the timelines back to the state last accepted, as an undo would,
        and says why. Only the timelines: what else the state holds, such as the
        file's fields, the gate doesn't check, and stays as it is."""
        accepted = self.edit_gate.accepted
        try:
            with PauseUndoManager():
                self.timelines.restore_state(accepted["timelines"])
        except Exception:
            logger.exception("Taking the timelines back to the state accepted.")
            self.recover_to_state(accepted)
        tilia.errors.display(tilia.errors.EDIT_REFUSED, reason)
        post(Post.APP_EDIT_REFUSED, reason)

    def _media_length_for_rules(self, state: dict) -> float:
        """The media length the document has once it follows `state`, as a write
        checks times with it: `math.inf` when it is unknown, or isn't one."""
        file = self.file_manager.file
        length = state["media_metadata"].get("media length")
        synced = file.synced
        if synced is not None and length == synced["media_metadata"].get(
            "media length"
        ):
            # Unchanged, or the player's report for the media the file has: the
            # document keeps its own (FR-034).
            length = file.document.media_length
        if not length or not rules.media_length(length):
            return math.inf
        return length

    def _numbered_beats(self) -> dict[str, frozenset[str]]:
        """By a beat timeline's id, the beats whose marks the document stores a
        number on, which the bridge keeps and rewrites (`tla_bridge`'s
        `_set_measure_number`)."""
        return {
            timeline.id: frozenset(
                beat_id
                for beat_id, beat in timeline.components.items()
                if isinstance(beat.attrs.get("measure"), dict)
                and "number" in beat.attrs["measure"]
            )
            for timeline in self.file_manager.file.document.timelines.values()
            if timeline.kind == "beat"
        }

    def _page_counts(self) -> dict[str, float]:
        """Each PDF timeline's page count, by its id: `math.inf` when its PDF wasn't
        found, as the upper bound can't be known then."""
        return {
            timeline.id: timeline.page_total if timeline.is_pdf_valid else math.inf
            for timeline in self.timelines
            if isinstance(timeline, PdfTimeline)
        }

    def sync_document(
        self, *, by_person: bool = True, back_to: dict | None = None
    ) -> None:
        """Makes the document of the file open follow TiLiA's state."""
        self.file_manager.file.sync(
            self.get_app_state(), by_person=by_person, back_to=back_to
        )

    def _remember(self, state: dict) -> None:
        """Keeps, for `state`, which undo has just recorded, what the document holds
        that the state can't tell, for as long as undo keeps the state."""
        file = self.file_manager.file
        file.remember(state)
        file.forget_all_but(entry["state"] for entry in self.undo_manager.stack)

    def get_id(self, id: str | None = None) -> str:
        """
        Returns an ID string: `id` as text if it is free, a new one otherwise.
        IDs are unique across timeline component and timelines.
        Other IDs might contain duplicates.
        """
        if id is None:
            return tla.new_id()

        id = str(id)

        timeline_ids = {c.id for c in self.timelines}
        component_lists = [
            tl.components for tl in self.timelines if tl.components is not None
        ]
        component_ids = {
            c.id for component_list in component_lists for c in component_list
        }

        if id in timeline_ids | component_ids:
            return tla.new_id()

        return id

    def on_media_duration_changed(self, duration: float) -> bool:
        """Returns True if the timelines were scaled or cropped."""
        # "keep" leaves the timelines untouched: they already match this
        # media (e.g. we just opened a file), so a duration report that
        # differs only by jitter — YouTube returns it asynchronously, see
        # tilia.constants.DURATION_JITTER_TOLERANCE — must neither prompt to scale
        # nor crop end components (#453). Only the duration itself is
        # updated, below. A difference at or above the tolerance is treated
        # as a genuine media change instead, falling back to "prompt" for
        # this report only -- should_scale_timelines itself is untouched,
        # so a later, smaller jitter report is still handled as "keep".
        #
        # While a state is being restored (undo, redo, recovery), the
        # snapshot's components replace the live ones right after the
        # duration is restored, so scaling or cropping the live ones is
        # pointless, and prompting would ask about a change that never
        # takes effect.
        effective_mode = self.should_scale_timelines
        if effective_mode == "keep" and not self._keeps_timelines(duration):
            effective_mode = "prompt"

        crop_or_scale = ""
        # Without a length, there is none to scale or crop from: the file takes the
        # one reported (FR-034).
        if (
            not self._is_restoring_state
            and self.duration > 0
            and not self.timelines.is_blank
            and duration != self.duration
            and effective_mode != "keep"
        ):
            self._length_answers += 1
            file = self.file_manager.file
            if effective_mode == "prompt":
                scale = self.prompt_scale_timelines(self.duration, duration)
                if self.file_manager.file is not file:
                    # The system opened another file while TiLiA asked, as it can
                    # while a dialog is up: the answer was about the file closed,
                    # and the new one's media has given TiLiA its length. Nothing
                    # more is asked about it.
                    return False
                if scale:
                    crop_or_scale = "scale"
                elif duration < self.duration:
                    crop = self.prompt_crop_timelines()
                    if self.file_manager.file is not file:
                        # The same, while TiLiA asked to crop.
                        return False
                    crop_or_scale = "crop" if crop else "scale"
            elif effective_mode == "yes":
                crop_or_scale = "scale"
            elif duration < self.duration:  # effective_mode == 'no'
                crop_or_scale = "crop"

            if crop_or_scale == "scale":
                self.timelines.scale_timeline_components(duration / self.duration)
            elif crop_or_scale == "crop":
                self.timelines.crop_timeline_components(duration)
            if crop_or_scale:
                self._accept_scale_or_crop()

        self.duration = duration
        return bool(crop_or_scale)

    def _accept_scale_or_crop(self) -> None:
        """A scale or a crop to the media's new length, as the person answered,
        isn't checked as an edit of the components it moves: TiLiA leaves none past
        the new end (FR-034). The document follows it at once, and the problems those
        components came with stay ones they came with, so that a save doesn't refuse
        them. Undo is left as it was: whether it can go back past the answer is
        TimeLineAnnotator/project-management#642's."""
        if not self.undo_manager.is_recording:
            # An undo restoring a state, which syncs once it has.
            return
        accepted = self.edit_gate.accepted
        state = self.get_app_state()
        file = self.file_manager.file
        file.sync(state)
        if accepted is not None:
            file.keep_read_problems(changed_components(accepted, state))
        self.edit_gate.accepted = state

    @staticmethod
    def prompt_scale_timelines(prev_duration: float, new_duration: float) -> bool:
        return get(
            Get.FROM_USER_YES_OR_NO,
            "Scale timelines",
            SCALE_TIMELINE_PROMPT.format(
                format_media_time(prev_duration), format_media_time(new_duration)
            ),
        )

    @staticmethod
    def prompt_crop_timelines() -> bool:
        crop_prompt = (
            "New media is smaller, "
            "so components may get deleted or cropped. "
            "Are you sure you don't want to scale existing timelines?"
        )
        return get(Get.FROM_USER_YES_OR_NO, "Crop timelines", crop_prompt)

    @staticmethod
    def _media_place(document_id: str, stored: str) -> str:
        """Where this document, storing the media path `stored`, last found its
        media on this computer, if the media is still there; else ""."""
        place = settings.get_media_place(document_id, stored)
        return place if place and os.path.isfile(place) else ""

    def _setup_file_media(
        self, document_id: str, media: tla.Media, duration: float | None
    ):
        """Loads the media of the file being opened: where the core finds it, else
        where this document, storing this media path, last found it on this
        computer, else where the user picks it, when asked (FR-030, FR-031). The
        file keeps the path it stores, and the place a local file is found and
        loaded is remembered on this computer only (FR-032)."""
        if duration:
            self.set_file_media_duration(duration)

        if media.kind == "none":
            # if no path is provided, we don't want to display an error
            # as user has set the duration manually
            return

        # Media that belongs to a file we just opened: the timelines were
        # saved to match it, so neither prompt to rescale nor crop when the
        # player reports its duration. "no" is not enough here — it still
        # crops when the reported duration comes back shorter, and YouTube
        # returns that duration asynchronously, often off by a few ms from
        # the stored value, which would silently delete end components (#453).
        if media.kind == "youtube" or media.path is not None:
            new_path = media.stored if media.path is None else media.path.as_posix()
            loaded = self.load_media(
                new_path, initial_duration=duration, scale_timelines="keep"
            )
            if loaded and media.kind == "local":
                settings.set_media_place(document_id, media.stored, new_path)
            return

        place = self._media_place(document_id, media.stored)
        if place and self.load_media(
            place, initial_duration=duration, scale_timelines="keep"
        ):
            return

        # No place, or one whose file won't load: TiLiA asks.
        tilia.errors.display(tilia.errors.MEDIA_NOT_FOUND, media.stored)
        confirm = get(Get.FROM_USER_RETRY_MEDIA_PATH)
        if confirm:
            success, new_path = get(Get.FROM_USER_MEDIA_PATH)
            if success:
                if self.load_media(new_path, initial_duration=duration):
                    settings.set_media_place(
                        document_id,
                        media.stored,
                        Path(os.path.abspath(new_path)).as_posix(),
                    )
                return

        post(Post.PLAYER_URL_CHANGED, "")

    def on_file_load(self, file: OpenDocument) -> bool:
        document = file.document
        try:
            if document.media_path or document.media_length:
                self._setup_file_media(
                    document.document_id,
                    tla.media(file.file_path, document),
                    document.media_length,
                )
            # What the media reported as it loaded: a report after this one has been
            # handled when it came.
            self._length_on_load = self.duration

            # As the reader keeps them: none is checked (FR-060).
            self.timelines.deserialize_timelines(tla_bridge.state_of(document))
            self._ensure_slider_timeline()
        except Exception:
            tilia.errors.display_and_log(
                tilia.errors.LOAD_FILE_ERROR, file.file_path, traceback.format_exc()
            )
            return False

        return True

    def _verify_path_exists(self, path: str) -> str:
        """The file a PDF timeline's path names, as the core finds it: a relative
        path from the folder the open file's paths are relative to, kept from its
        read or last save, as its saves and its media take it, so that a Save As
        or a link to the file changed since doesn't move it. That is the folder of
        the document's origin, which a save moves and `cur_file_path`, the file
        opened, doesn't. While a file loads, its document isn't the open one yet,
        and the folder is that of the file just read. "" when it names none."""
        if not path:
            return path
        document = self.file_manager.file.document
        if document is not None and document.origin is not None:
            found = tla.stored_file(document.origin, path, doc=document)
        elif self.cur_file_path is None:
            return path if Path(path).is_absolute() and Path(path).exists() else ""
        else:
            found = tla.stored_file(self.cur_file_path, path, doc=document)
        return found.as_posix() if found is not None else ""

    def on_clear(self) -> None:
        # What was still to be asked about the file open, once its window has shown,
        # isn't: the file is gone. A file given back after another failed to load
        # gets it back (`_OpenBefore`).
        self._opening = None
        self.timelines.clear()
        self.file_manager.new()
        self.file_manager.file.timelines_hash = self.get_timelines_state()[1]
        if self.player:
            self.player.clear()
            self.set_file_media_duration(0.0)
        self.undo_manager.clear()
        self.edit_gate.accepted = self.get_app_state()
        post(Post.REQUEST_CLEAR_UI)

    def reset_undo_manager(self):
        self.undo_manager.clear()
        state = self.get_app_state()
        self.undo_manager.record(state, "file start")
        self._remember(state)
        # What the file opened with, or a new one, is what the next action is
        # compared with: the problems a file came with aren't the action's.
        self.edit_gate.accepted = state

    def restore_player_state(self, media_path: str, duration: float) -> None:
        if self.player.media_path != media_path:
            # "keep": the restored timelines were recorded against this
            # media, so a length the player reports later (YouTube does so
            # asynchronously, after the restore) must not prompt to scale
            # them unless it really differs.
            self.load_media(
                media_path,
                record=False,
                scale_timelines="keep",
                initial_duration=duration,
            )

        # A loaded player reports the media's real length, which wins over
        # the snapshot's. Only a file without media (or whose media did not
        # load) takes its duration from the snapshot, no length included: a
        # length set without media is undone back to none.
        if duration != self.duration and not self.player.is_media_loaded:
            self.set_file_media_duration(duration)

    def get_timelines_state(self):
        return self.timelines.serialize_timelines()

    def get_app_state(self) -> dict:
        timelines_state, timelines_hash = self.timelines.serialize_timelines()
        return {
            "media_metadata": dict(self.file_manager.file.media_metadata),
            "timelines": timelines_state,
            "timelines_hash": timelines_hash,
            "media_path": get(Get.MEDIA_PATH),
        }

    def get_export_data(self):
        return {
            "timelines": self.timelines.get_export_data(),
            "media_metadata": dict(self.file_manager.file.media_metadata),
            "media_path": get(Get.MEDIA_PATH),
        }

    def _ensure_slider_timeline(self) -> None:
        """Shows a slider timeline first, where a new file has it, if none was
        loaded. The file doesn't store it until it is changed (FR-007)."""
        if not get(Get.TIMELINE_COLLECTION).has_timeline_of_type(SliderTimeline):
            slider = self.timelines.create_timeline_first(SliderTimeline)
            self.file_manager.set_timelines(*self.get_timelines_state())
            self.file_manager.file.note_unstored_timeline(slider.id, slider.get_state())

    def setup_file(self) -> None:
        self._ensure_slider_timeline()
        self.reset_undo_manager()


# What `str.splitlines` breaks a line at.
_LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")


def problem_line(
    warning: tla.ReadWarning, timelines: Mapping[str, Mapping[str, Any]]
) -> str:
    """A warning a file opened with, in TiLiA's terms: the name of the timeline it
    concerns and the time of its component, as TiLiA shows them, then the reason
    (FR-061). `timelines` is the state's. The reason alone where TiLiA shows
    neither: a warning without ids, or with ids of nothing TiLiA shows.

    A timeline TiLiA shows without its component, such as a beat without a time,
    gives its name alone, and a timeline without a name gives none
    (TimeLineAnnotator/project-management#597, points 2 and 3).

    The other components that a problem between components names, such as two
    hierarchies that cross, are named as its own is
    (TimeLineAnnotator/project-management#597, point 4, b).

    One warning, one line: a line break in the timeline's name or in the reason,
    which can quote a value as JSON keeps it, is a space."""
    where = _shown_place(warning.timeline_id, warning.component_id, timelines)
    reason = _naming_the_others(warning, timelines)
    line = f"{where}: {reason}" if where else reason
    return _LINE_BREAK.sub(" ", line)


def _shown_place(
    timeline_id: str | None,
    component_id: str | None,
    timelines: Mapping[str, Mapping[str, Any]],
) -> str:
    """Where TiLiA shows a component: its timeline's name, then its time. "" for
    nothing TiLiA shows."""
    timeline = timelines.get(timeline_id) if timeline_id else None
    if timeline is None:
        return ""
    where = [timeline["name"]] if timeline.get("name") else []
    components = timeline.get("components", {})
    component = components.get(component_id) if component_id else None
    if component is not None:
        where.extend(_shown_time(component))
    return ", ".join(where)


def _naming_the_others(
    warning: tla.ReadWarning, timelines: Mapping[str, Mapping[str, Any]]
) -> str:
    """The warning's reason, then the other components it is about, each where
    TiLiA shows it, and how many more, as the core counts them:
    `… (other component: Form, 00:01.0–00:03.0)`. Its message, which names them
    by their lines and places in the file, if TiLiA shows one of them nowhere."""
    if not warning.other_ids or warning.reason is None:
        return warning.message
    others = [_shown_place(*other, timelines) for other in warning.other_ids]
    if not all(others):
        return warning.message
    if warning.more:
        others.append(f"and {warning.more} more")
    what = "other component" if len(others) == 1 else "other components"
    return f"{warning.reason} ({what}: {'; '.join(others)})"


def _shown_time(component: Mapping[str, Any]) -> list[str]:
    """A component's time as TiLiA shows it, a span for a segment; none for a
    component without one, such as a staff."""
    start, end = component.get("start"), component.get("end")
    if start is not None and end is not None:
        return [f"{format_media_time(start)}–{format_media_time(end)}"]
    if component.get("time") is not None:
        return [format_media_time(component["time"])]
    return []


class _OpenBefore:
    """The file open before another is opened, to give back if the other fails to
    load part-way, once the app has been cleared: its state, its file with what
    tells whether it is modified, and its undo history; and, before the clearing, an
    autosave copy of its unsaved changes, if it has any."""

    def __init__(self, app: App):
        self.app = app
        self.state = app.get_app_state()
        self.file = app.file_manager.keep_file()
        self.opening = app._opening
        self.file_path = app.cur_file_path
        self.duration = app.duration
        self.should_scale_timelines = app.should_scale_timelines
        undo = app.undo_manager
        self.undo = undo.stack, undo.current_state_index, undo.last_repeat_id
        self.accepted = app.edit_gate.accepted
        # Before the clearing: unsaved changes are copied to an autosave, where
        # they are kept if the file can't be given back (FR-012).
        self.autosave_path: Path | None = (
            self._autosave() if app.file_manager.is_file_modified(self.state) else None
        )

    def _autosave(self) -> Path | None:
        """Writes an autosave copy of the file, as the autosaver does, and returns its
        path. None if it can't be written: that is logged, and the other file is
        loaded all the same (TimeLineAnnotator/project-management#603, a)."""
        file = self.app.file_manager.file
        try:
            # What TiLiA shows, as a save writes it: a change nothing recorded, such
            # as a late report of the media's length, isn't in the document yet.
            file.sync(self.state)
            return autosave.autosave(file.copy_for_writing())
        except Exception:
            logger.exception("Autosave of the file open before another failed.")
            return None

    def give_back(self, name: str) -> None:
        """Gives the file back once the file `name` has failed to load part-way."""
        app = self.app
        # What the other file left half loaded goes first, so that restoring this
        # one finds no timelines: it then asks nothing about scaling them.
        try:
            app.on_clear()
        except Exception:
            logger.exception("Clearing what a file that failed to load left.")
        try:
            self._restore()
        except Exception:
            logger.exception("Restoring the file open before, once.")
            try:
                app.on_clear()
                self._restore()
            except Exception:
                # It can't come back. TiLiA keeps the new file the clearing gave,
                # which a save doesn't write over the file open before. The message
                # names the copy that holds its unsaved changes; without one, the
                # command's failure says so.
                app.cur_file_path = None
                if self.autosave_path is None:
                    raise
                logger.exception("Restoring the file open before, again.")
                tilia.errors.display(
                    tilia.errors.OPEN_FILE_NOT_GIVEN_BACK, name, self.autosave_path
                )
                return
        app.file_manager.give_back_file(self.file)
        # What was still to be asked about it, once the window has shown, still is.
        app._opening = self.opening
        app.cur_file_path = self.file_path
        undo = app.undo_manager
        undo.stack, undo.current_state_index, undo.last_repeat_id = self.undo
        app.edit_gate.accepted = self.accepted

    def _restore(self) -> None:
        app = self.app
        # Its media's length first, while there are no timelines to scale: a media
        # loaded again reports it only later, and then reports the same.
        app.set_file_media_duration(self.duration)
        app._restore_app_state(self.state)
        app.should_scale_timelines = self.should_scale_timelines
