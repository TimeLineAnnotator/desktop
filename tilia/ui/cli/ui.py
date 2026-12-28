from __future__ import annotations

import argparse
import os
import traceback
from pathlib import Path

from colorama import Fore

import tilia.constants
import tilia.errors
from tilia.log import logger
from tilia.media.player.qtplayer import QtPlayer
from tilia.requests import Get, serve
from tilia.requests.post import Post, listen, post
from tilia.settings import settings
from tilia.ui.cli import (
    clear,
    components,
    export,
    generate_scripts,
    io,
    load_media,
    metadata,
    open,
    quit,
    save,
    script,
    timelines,
)
from tilia.ui.cli.io import ask_yes_or_no, error, tabulate
from tilia.ui.cli.player import CLIVideoPlayer, CLIYoutubePlayer
from tilia.ui.timelines.constants import PLAYBACK_AREA_WIDTH


class CLI:
    def __init__(self):
        self.parser = argparse.ArgumentParser(
            exit_on_error=False, prog=tilia.constants.APP_NAME
        )
        self.subparsers = self.parser.add_subparsers(dest="command")
        self.setup_parsers()
        self.exception = None
        self._save_verbosity()
        self._is_running = False
        # For each command running, the inner last: how many of its actions the
        # check at the end of an action refused.
        self._refused: list[int] = []
        listen(
            self, Post.DISPLAY_ERROR, self.on_request_to_display_error
        )  # ignores error title
        listen(self, Post.APP_EDIT_REFUSED, self.on_edit_refused)
        # on_request_to_display_error already prints displayed errors to the
        # console; the logger only needs to write them to the log file.
        logger.console_shows_displayed_records = False

        SERVES = {
            (Get.PLAYER_CLASS, self.get_player_class),
            # AudioWaveTimeline.refresh() caps its amplitude divisions at the
            # playback area width. Only QtUI serves this, so without it
            # `timelines add audiowave` dies on NoReplyToRequest. Report the
            # same default QtUI starts at, so a timeline built here has the
            # resolution it would have had in the GUI.
            (Get.PLAYBACK_AREA_WIDTH, lambda: PLAYBACK_AREA_WIDTH),
            (Get.FROM_USER_YES_OR_NO, on_ask_yes_or_no),
            (Get.FROM_USER_CHOICE, on_ask_choice),
            (Get.FROM_USER_SHOULD_SAVE_CHANGES, on_ask_should_save_changes),
            (Get.FROM_USER_RETRY_MEDIA_PATH, on_ask_retry_media_file),
            (Get.FROM_USER_RETRY_PDF_PATH, on_ask_retry_pdf_file),
            (Get.FROM_USER_MEDIA_PATH, on_ask_media_path),
            (Get.FROM_USER_SAVE_PATH_TILIA, on_ask_save_path),
            (Get.FROM_USER_SHOW_PROBLEMS, on_show_problems),
            (
                Get.FROM_USER_UNKNOWN_TIMELINE_KIND_ACTION,
                on_ask_unknown_timeline_kind_action,
            ),
        }
        for request, callback in SERVES:
            serve(self, request, callback)

    def _save_verbosity(self):
        self._initial_verbosity = settings.get("dev", "log_requests")
        _set_verbosity(False)

    def setup_parsers(self):
        clear.setup_parser(self.subparsers)
        components.setup_parser(self.subparsers)
        export.setup_parser(self.subparsers)
        generate_scripts.setup_parser(self.subparsers, self.parse_and_run)
        load_media.setup_parser(self.subparsers, self.parse_and_run)
        metadata.setup_parser(self.subparsers)
        open.setup_parser(self.subparsers)
        quit.setup_parser(self.subparsers, self.exit)
        save.setup_parser(self.subparsers)
        script.setup_parser(self.subparsers, self.parse_and_run)
        timelines.setup_parser(self.subparsers)
        self.subparsers.add_parser("about", help="About TiLiA").set_defaults(func=about)

    @staticmethod
    def parse_command(arg_string):
        arg_string = arg_string.strip()
        args = []
        quoted_string = ""
        in_quotes = False
        for arg in arg_string.split(" "):
            if not in_quotes and arg.startswith('"') and arg.endswith('"'):
                args.append(arg[1:-1])
            elif not in_quotes and arg.startswith('"'):
                in_quotes = True
                quoted_string = arg[1:]
            elif in_quotes and not arg.endswith('"'):
                quoted_string += " " + arg
            elif in_quotes and arg.endswith('"'):
                in_quotes = False
                quoted_string += " " + arg[:-1]
                args.append(quoted_string)
            elif not in_quotes and arg.endswith('"'):
                return None
            else:
                args.append(arg)

        if in_quotes:
            return None
        return args

    def launch(self):
        """
        Launches the CLI.
        """
        tabulate(
            [f"--- {tilia.constants.APP_NAME} v{tilia.constants.VERSION} CLI ---"],
            [[tilia.constants.NOTICE]],
            align="l",
            border=False,
        )
        self._is_running = True
        while self._is_running:
            try:
                cmd = input(">>> ")
                self.parse_and_run(cmd)
            except EOFError:
                self.exit(0)

    def parse_and_run(self, cmd):
        """Returns True if command was unsuccessful, False otherwise"""
        args = self.parse_command(cmd)
        if args is None:
            post(
                Post.DISPLAY_ERROR,
                "Parse error",
                "Parse error: Invalid quoted arguments",
            )
            return True
        return self.run(args)

    def run(self, cmd: str) -> bool:
        """
        Parses the commands entered by the user.
        Return True if an uncaught exception occurred, or if the check at the end
        of an action refused what the command did, whose reason is printed
        (TimeLineAnnotator/project-management#656, b): a script stops there, as
        at a command that raises.
        The exception is stored in self.exception.
        """
        self._refused.append(0)
        try:
            try:
                namespace = self.parser.parse_args(cmd)
                if hasattr(namespace, "func"):
                    namespace.func(namespace)
                failed = False
            except argparse.ArgumentError as err:
                post(Post.DISPLAY_ERROR, "Argument error", str(err))
                self.exception = err
                failed = True
            except SystemExit as err:
                self.exception = err
                failed = True
            except Exception as err:
                self.exception = err
                post(Post.DISPLAY_ERROR, "CLI error", traceback.format_exc())
                failed = True
            # A command records nothing for undo: the file's document follows what
            # it did here, once the check at the end of an action allows it.
            post(Post.APP_EDIT_DONE)
        finally:
            refused = self._refused.pop()
        return failed or refused > 0

    def on_edit_refused(self, _reason: str) -> None:
        """Counts a refusal against the command running, not a script that runs
        it, as a command that raises fails alone."""
        if self._refused:
            self._refused[-1] += 1

    @staticmethod
    def on_request_to_display_error(_, message: str) -> None:
        """Ignores title and prints error message to output"""
        io.output(message, color=Fore.RED)

    @staticmethod
    def get_player_class(media_type: str):
        return {
            "video": CLIVideoPlayer,
            "audio": QtPlayer,
            "youtube": CLIYoutubePlayer,
        }[media_type]

    @staticmethod
    def show_crash_dialog(exc_message) -> None:
        post(Post.DISPLAY_ERROR, "CLI has crashed", "Error: " + exc_message)

    def exit(self, code: int, cause: str | None = None):
        _set_verbosity(self._initial_verbosity)
        self._is_running = False
        message = f"{cause}. Quitting..." if cause else "Quitting..."
        self.parser.exit(code, message)


def about(_):
    tabulate(
        ["where", "link"],
        [
            ["Website", tilia.constants.WEBSITE_URL],
            ["GitHub", tilia.constants.GITHUB_URL],
            ["Contact us", tilia.constants.EMAIL],
        ],
        header=False,
        title=f"{tilia.constants.APP_NAME} v{tilia.constants.VERSION}",
    )


def _set_verbosity(verbose):
    settings.set("dev", "log_requests", verbose)
    post(Post.SETTINGS_UPDATED, [*{"dev": {"log_requests", verbose}}])


def on_ask_yes_or_no(title: str, prompt: str, default: bool = True) -> bool:
    return ask_yes_or_no(f"{title}: {prompt}", default=default)


def on_ask_choice(
    title: str, message: str, buttons: list[str], default: str | None = None
) -> str | None:
    """The message, then the buttons as choices (contracts/controls.md), until the
    answer is one of them: its words in any case, with or without a closing "…".
    None at the end of the input, which chooses none. There is no default here: an
    empty answer asks again (TimeLineAnnotator/project-management#631, b)."""
    answers = {_as_answer(words): words for words in buttons}
    prompt = f"{message} [{'/'.join(buttons)}]: "
    while True:
        try:
            answer = input(prompt)
        except EOFError:
            return None
        if (chosen := answers.get(_as_answer(answer))) is not None:
            return chosen


def _as_answer(words: str) -> str:
    """`words` as an answer typed in the terminal compares."""
    return words.strip().removesuffix("…").removesuffix("...").strip().casefold()


def on_ask_save_path(_initial_name: str) -> tuple[bool, str | None]:
    """A path to save the file to, taken as `save <path>` takes one; an empty
    answer, or the end of the input, here or at the question whether to overwrite
    a file there, cancels (TimeLineAnnotator/project-management#618, a)."""
    try:
        answer = input("Path to save the file [leave empty to cancel]: ").strip()
        if not answer:
            return False, None
        path = save.confirmed_save_path(Path(answer))
    except EOFError:
        return False, None
    if path is None:
        return False, None
    return True, str(path)


def on_ask_should_save_changes() -> tuple[bool, bool]:
    return True, ask_yes_or_no("Save changes to current file?")


def on_ask_retry_media_file() -> bool:
    return on_ask_yes_or_no(
        "Invalid media path", "Would you like to load another media file?"
    )


def on_ask_retry_pdf_file() -> bool:
    return on_ask_yes_or_no("Invalid PDF", "Would you like to load another PDF file?")


def on_ask_unknown_timeline_kind_action(kinds: list[str]) -> tuple[bool, bool]:
    kind_list = ", ".join(sorted(set(kinds)))
    # (proceed, delete)
    outcomes = {
        "cancel": (False, False),
        "delete": (True, True),
        "ignore": (True, False),
    }
    valid_answers = {x for opt in outcomes for x in (opt, opt[0])}
    prompt = (
        f"Unknown timeline type(s) found: {kind_list}. "
        f"Delete, ignore (keep in file, unopened), or cancel opening? "
        f"[delete/ignore/cancel]: "
    )
    while (ans := input(prompt).lower()) not in valid_answers:
        pass
    return next(v for opt, v in outcomes.items() if ans in (opt, opt[0]))


def on_show_problems(name: str, lines: list[str]) -> None:
    """The warnings a file opened with: what the dialog says, then one line each."""
    io.output(tilia.errors.problems_message(name, len(lines)))
    for line in lines:
        io.output(line)


def on_ask_media_path() -> tuple[bool, str]:
    while True:
        ans = input("Media file path [leave empty to cancel]: ").strip()
        if not ans:
            return False, ""
        if os.path.exists(ans):
            return True, ans
        error(f"Path not found: {ans}")
