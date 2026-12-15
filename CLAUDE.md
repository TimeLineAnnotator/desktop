# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

TiLiA (TimeLine Annotator) is a PySide6 desktop GUI for creating and visualizing timeline-based annotations over audio/video/PDF. Python 3.12–3.14.

## Environment

A virtual environment exists at `.venv`. Activate it before running any Python command (per `.windsurf/rules/virtualenv.md`).

## Common commands

```bash
# Install (editable) with dev extras and pre-commit hooks
pip install -e .
pip install --group dev       # includes pytest-xdist, for pytest -n auto
pip install --group ci-tests  # CI tooling: pytest-timeout, coverage, ruff
pre-commit install

# Run the app
tilia                       # Qt GUI
tilia --user-interface cli  # CLI (source-only, not in compiled builds)

# Tests (pytest-env auto-sets ENVIRONMENT=test and QT_QPA_PLATFORM=offscreen)
pytest                                                  # full suite (several minutes)
pytest -n auto                                          # full suite in parallel (~1.5 min)
pytest tests/ui/timelines/marker/test_marker_timeline_ui.py    # one file
pytest tests/ui/timelines/marker/test_marker_timeline_ui.py::TestCreateDelete::test_create_at_selected_time  # one test
pytest -k marker                                        # by keyword
coverage run -m pytest && coverage report -m            # coverage

# Lint / format (black + ruff; run automatically via pre-commit)
ruff check
black .

# Build a standalone executable with Nuitka
pip install -e . --group build
python scripts/deploy.py  # Python 3.12/3.13 only; output in build/<os_type>/exe; installer only if vpk is on PATH
```

Default pytest timeout is 10s (pytest-timeout). `ffmpeg` must be on PATH for audio export/convert features.

Prefer `-n auto` — the suite takes several minutes serially and about a minute and a half in parallel. A handful of
tests (notably in `tests/test_app.py` and the CLI roundtrip tests) fail intermittently under
`-n auto`, and which ones fail varies between runs; this predates any given change, so confirm a
failure reproduces serially before investigating it. The same goes for `undoable()` on a timeline
with several components: `TimelineComponentManager.restore_state` recreates components in
set-iteration order while `hash_components()` hashes them in list order, so whether the assertion
passes depends on `PYTHONHASHSEED`.

## Architecture

### Entry point and wiring

`tilia/__main__.py` → `tilia/boot.py::boot()` constructs the QApplication, then `setup_logic()` (builds `App` with `FileManager`, `Clipboard`, `UndoManager`, `QtAudioPlayer`), then `setup_ui()` (QtUI or CLI). The `App` class (`tilia/app.py`) owns the `Timelines` collection and coordinates file ops, media, undo, clipboard.

### Backend ↔ frontend split

Each timeline kind has **two parallel packages**: backend model under `tilia/timelines/<kind>/` and UI view under `tilia/ui/timelines/<kind>/`. Kinds are registered in `tilia/timelines/timeline_kinds.py` (`TimelineKind` enum: audiowave, beat, harmony, hierarchy, marker, pdf, score, slider; `range` is currently being added — see `.todo.md`). The UI side mirrors the backend structure closely; when adding or modifying a timeline, expect to touch both trees plus corresponding tests under `tests/timelines/<kind>/` and `tests/ui/timelines/<kind>/`.

Frontend constants and visual settings — paddings, margins, alignment options, fonts, color defaults — live under `tilia/ui/` (in the relevant UI module or as keys in `settings.py`), never under `tilia/timelines/<kind>/`. The backend is presentation-agnostic.

### Two communication systems (do not confuse them)

1. **Requests** (`tilia/requests/`): decoupled pub/sub between internal components. `Get` enum + `get()`/`serve()` for synchronous queries (including "ask the user" prompts via `Get.FROM_USER_*`); `Post` enum + `post()`/`listen()` for fire-and-forget events. Use this for component-to-component wiring.
2. **Commands** (`tilia/ui/commands.py`): the **only** mechanism for user-initiated actions (menu items, shortcuts, toolbar buttons). Register with dotted names (`file.open`, `timeline.component.copy`) via `commands.register(name, callback, text=..., shortcut=..., icon=...)` and invoke with `commands.execute(name, ...)`. The docstring at the top of `commands.py` is authoritative on conventions.

Rule of thumb: anything a user could trigger is a command; anything only the code triggers is a request.

### Other key modules

- `tilia/file/` — `.tla` file format (`TiliaFile` dataclass), save/load, autosave.
- `tilia/media/` — Qt-based audio/video players; YouTube player embeds HTML/CSS in `media/player/`.
- `tilia/parsers/` — CSV (`parsers/csv/<kind>.py`) and MusicXML (`parsers/score/musicxml.py`) import. `parsers/__init__.py::get_import_function` dispatches by `(TimelineKind, by={"time"|"measure"})`.
- `tilia/ui/qtui.py` — `QtUI` and `TiliaMainWindow`; builds menubar, toolbars, dock widgets.
- `tilia/ui/cli/` — click-style CLI exposing a subset of features.
- `tilia/undo_manager.py` — app-state snapshots; `PauseUndoManager` context manager suppresses recording.

## Code style

- **Type hints required** in production code (`tilia/`). Annotate all function/method parameters, return types, and instance attributes whose types aren't obvious from initialization. Tests (`tests/`) do not need type hints.
- **Use `ORDERING_ATTRS` / natural `__lt__`** when sorting timeline components. Each `TimelineComponent` subclass declares `ORDERING_ATTRS` (e.g. `Range = ("start", "row_id")`); `sorted(components)` already orders correctly. Adding `key=lambda c: c.start` is at best redundant and at worst hides the secondary tiebreaker.
- **Use the collection lookup helpers** instead of filtering timelines or timeline UIs by hand: `Timelines.get_timeline(s)_by_type` / `get_timeline(s)_by_attr` / `get_timeline`, and `TimelineUIs.get_timeline_uis_by_type` (takes the *Timeline* class, not the UI class) / `get_timeline_ui(s)_by_attr` / `get_timeline_ui`. The `timeline-lookup-helpers` pre-commit hook flags `[x for x in tluis if isinstance(x, ...)]`-style one-liners.
- **Don't `raise` for stale-UI references or internal-invariant violations** on paths reachable in production. Use `tilia.log.logger.error(...)` + early return. The default console threshold is `ERROR`; `WARNING` only surfaces under `dev.log_requests=True`, so `error` is the level that actually reaches users.

## Branches and PRs

Open pull requests against **`dev`**, not `main`. `dev` is the integration branch; `main` trails it by a long way.

Rebase onto `dev` before opening a PR. A branch cut from `main`, from a release tag, or from an older `dev` can be a hundred commits behind, and test-helper conventions move quickly — `tlui.create_hierarchy(...)` was replaced by `commands.execute("timeline.hierarchy.add", start=..., end=..., level=...)`, for instance — so tests that pass on the old base may not even run on `dev`.

## Commit hygiene

Split unrelated changes into their own commits, even if they were touched while building a feature: codebase-wide refactors (`type(Foo)` → `type[Foo]`), deprecation removals, mechanical fixes (block-signal patterns), `Post.*` additions consumed elsewhere, and doc/test-pattern updates that emerged from the work belong on their own commits with explanatory messages. Reviewers want to evaluate each rationale separately.

When you discover a pre-existing bug in code unrelated to the feature you're working on, prompt for opening a separate PR off `dev` rather than burying the fix in the feature branch.

## Testing conventions

Read `TESTING.md` first. Key points:

- **Simulate users, don't call internals.** Use `commands.execute(...)` everywhere possible — including test *setup*, not just the action under test. Calling `tlui.create_marker(0)` directly is the old style; `commands.execute("timeline.marker.add")` is preferred even when it's not the thing being tested. Older tests violate this; refactors are welcome.
- **Don't write `.tla` files by hand.** Build state with commands and round-trip it with `save_and_reopen(tmp_path)`; don't copy the older `get_blank_file_data()` + `json.dumps` pattern. Only files the current version can't produce (old formats, unknown timeline kinds) are an exception.
- **Fixtures** in `tests/conftest.py` + per-kind `fixtures.py` files (registered via `pytest_plugins` in the root conftest). Common: `tilia_state`, `user_actions`, `marker_tlui`, `beat_tlui`, etc.
- **Pass values as command arguments instead of mocking the dialog** when the command accepts them: `commands.execute("timelines.add.marker", name="Cadences")`, not `Serve(Get.FROM_USER_STRING, ...)` around it. If the command doesn't take the value yet, add the argument (see `tests/ui/test_command_value_arguments.py`) rather than serving the dialog. Drive the dialog only when it is what the test is about.
- **Modal dialogs block execution** and cannot be driven directly. Two workarounds:
  - Mock the Qt method (e.g. `QInputDialog.getInt`); helpers like `tests.utils.patch_file_dialog` exist.
  - If the dialog is triggered by a `Get.FROM_USER_*` request, use `Serve(Get.FROM_USER_INT, (True, 150))` as a context manager to short-circuit it. Prefer mocking the dialog when feasible (covers more code).
- **Menu/action presence checks**: use `get_submenu`, `get_command_action`, `get_qaction`, `get_command_names` from `tests/utils.py`. `CommandQAction` carries a `command_name` attribute that makes lookups by command possible.
- **Context menus: test both presence AND behavior.** Instantiate the context menu class directly to check which actions are present. Then write a separate test that actually triggers each action through the menu and asserts the outcome. Don't stop at presence checks.
- **Undo/redo: use `undoable()` for all user-initiated state changes.** Wrap the command call in `with undoable():` — this verifies the undo restores state exactly and redo returns to the post-action state. Every command that modifies state should have at least one `undoable()` test.
- **Drag: test at integration level only.** Use `drag_mouse_in_timeline_view(x, y)` after clicking the drag target. Don't test drag callbacks directly. Cover: normal drag, drag beyond limits (clamped), drag resulting in a state change (e.g. row change for vertical drag).
- **Keyboard navigation: simulate key presses.** Use `press_key(Qt.Key.Key_Up)` etc., not direct method calls. This exercises the full wiring from keypress event through to the outcome.
- **Settings: write explicit tests** when behavior depends on a settings value (e.g. height, color, alpha). Change the setting, trigger the relevant action/update, assert the visual property changed. Settings reads and writes go to a per-process throwaway store (`tests/__init__.py`), and `restore_settings_after_test` undoes every setting a test changes, so don't write per-test save/restore fixtures — set the values you depend on explicitly inside each test.
- **Interact helpers**: Put per-kind click helpers in `tests/ui/timelines/<kind>/interact.py` (e.g. `click_range_ui(element, button, modifier)`). These should compute coordinates from element data (time → X, row → Y) so test bodies stay readable. Import them at the top of the test file. Other shared setup that does more than one command (e.g. select a beat, then set its measure number) goes there too. Don't wrap a single command in a helper: call the command, even if the call repeats across files.
- **Media length**: change it with `tilia_state.set_duration(x, scale_timelines="no")` (crop) or `"yes"` (scale). A bare `tilia_state.duration = x` prompts to scale whenever there is a timeline other than the slider, even an empty one, and the modal hangs the offscreen test without tripping pytest-timeout. The mode sticks for the rest of the test and is reset between tests.
- **File layout for a new timeline kind:**
  - `tests/ui/timelines/<kind>/test_<kind>_timeline_ui.py` — primary test file; no separate element-level file needed unless the element has genuinely complex standalone behavior.
  - `tests/ui/timelines/<kind>/interact.py` — click/drag helpers.
  - `tests/parsers/csv/test_<kind>_from_csv.py` — CSV parser tests (separate from UI tests).
- Prefer end-to-end (backend-through-frontend) tests; backend-only tests are appropriate for complex pure logic but shouldn't be kept if they're coupled to implementation details.
- **Gold reference**: `tests/ui/timelines/marker/test_marker_timeline_ui.py`. When uncertain about structure or depth, match that file.

## Delivering a fix for human testing

Agents can't drive the desktop GUI, so an agent cannot verify its own fix in the
running app — a human has to. Writing the setup out programmatically was never worth
it when a human wrote the fix, because the tester could reach the scenario faster by
hand than the author could script it. That trade has flipped: generating the setup now
costs the author nothing. So every fix ships a repro bundle.

Nothing repro-specific is committed. The `.tla` and the commands that build it are
throwaway; the durable artifact is the regression test, written the way tests are
normally written. Generated files go in `.repro/`, which is gitignored.

1. **A scenario, as CLI commands**, in the PR description — the state the reviewer
   needs to be in before they do anything.
   - Keep it media-free: no `load-media`, just `metadata set-media-length`. That leaves
     `"media_path": ""` plus a `"media length"` in `media_metadata`, and
     `App._setup_file_media` returns early on an empty path, so the file opens with no
     prompt and no error.
   - CLI coverage is uneven. `timelines add` handles hierarchy, marker, beat, score,
     range and audiowave; `components` registers only the `beat` subparser, so
     `timelines import` (marker and hierarchy CSV, beat CSV, score MusicXML) is usually
     the route when a timeline needs components. Outside those, fall back to a throwaway
     pytest that builds the state through `commands.execute(...)` and saves via
     `commands.execute("file.save", ...)`, and paste that instead.
   - Don't hand-write the `.tla` JSON. It drifts from the real serialization format.
2. **Three commands** in the PR description, base ref and paths already filled in.

   Build the fixture, from the PR branch's checkout:

   ```bash
   mkdir -p .repro && printf '%s
'      'metadata set-media-length 60'      'timelines add beat --name "Measures" --beat-pattern 4'      "save \"$PWD/.repro/<issue>.tla\" --overwrite"      | uv run --python 3.12 tilia --user-interface cli
   ```

   See the bug, on the base ref:

   ```bash
   git worktree add --detach ../tilia-base <base-ref>
   cd ../tilia-base
   uv run --python 3.12 tilia "<absolute path to .repro/<issue>.tla>"
   ```

   See the fix, from the PR branch's checkout:

   ```bash
   uv run --python 3.12 tilia "$PWD/.repro/<issue>.tla"
   ```

   Close with `git worktree remove ../tilia-base`.

   Three things make these lines actually run:
   - **Every path handed to TiLiA must be absolute.** Outside `ENVIRONMENT=prod`,
     `dirs.setup_dirs` chdirs into the `tilia` package, so relative paths resolve
     against `tilia/` rather than the repo root — and `boot()` parses its arguments
     *before* that chdir, so `tilia .repro/x.tla` passes argparse validation and then
     fails to open with "File not found", while a CLI `save .repro/x.tla` writes inside
     `tilia/` without saying so. On Windows, run these in PowerShell: Git Bash expands
     `$PWD` to an MSYS path (`/c/Users/...`) that the interpreter cannot open.
   - **Go through the project environment, and pin the interpreter.** A bare `tilia`
     resolves to nothing without an activated `.venv`. `requires-python` allows up to
     3.13, so a fresh environment otherwise resolves to the version this project
     documents as flaky under PySide.
   - **Use a detached worktree for the base ref, never `git stash`.** The stash stack is
     shared across every worktree of a repository and agent sessions run in parallel
     worktrees here, so a pop can restore someone else's work. For the same reason keep
     `gh pr checkout <N>` out of the copy-paste lines: it aborts when the head branch is
     checked out elsewhere, its fast-forward fails once the local branch has diverged,
     and `--force` then discards whatever the reviewer changed locally. State the
     checkout once, above the commands, and say that re-running it can lose local edits.
3. **Three lines of acceptance criteria**: the action to perform, what the bug looked
   like, what correct looks like. Removing setup time doesn't help if the reviewer still
   has to reverse-engineer what they're judging.
4. **A line on what the bundle does not verify.** The fix, the regression test and the
   scenario all come from one author with one mental model. The before/after pair proves
   the scenario changed behavior; it cannot prove the scenario is the bug that was
   reported. A reviewer who builds the setup by hand is running an independent check,
   and the bundle removes that check while making the review feel more thorough. So
   derive the scenario and the acceptance criteria from the issue text rather than from
   the fix, and name the cases the bundle doesn't cover.

Verify the bundle before opening the PR by running the before-state command yourself.
A fixture that only ever shows the fixed state proves nothing. If the fix changes
serialization, generate the fixture on the base ref instead — one built by the fixed
code may not open there.

**When the bug needs real media** (playback, audiowave, video, PDF), a portable fixture
is impossible — say so instead of shipping one that can't reproduce it, and ask the user
for a suitable media file. Record the path in your memory so later sessions reuse the
same file rather than asking again.


## Debugging GUI-only bugs

When a bug is reported in the running app but the test suite is green, agents can't drive the desktop GUI themselves. The fallback is to instrument the suspect code path and ask the user to reproduce live:

- Add `print("[FEATURE-DEBUG] ...", flush=True)` lines at the points where the data flow is unclear (e.g. inside the command handler, around `set_component_data` calls, in `Post.*` listeners that might overwrite state). Use a unique tag per investigation so the prints are easy to grep and remove.
- Ask the user to run the exact action in TiLiA from a terminal and paste the tagged lines back. State which inspector / view / save-load step you want them to perform.
- Once the cause is identified, remove the prints in the same commit as the fix — don't ship debug output.
- Prefer this over speculation when tests cover the symptom but it still reproduces in the app: there's almost always a step in the live path (signal handler, focus change, dialog) that the test harness doesn't exercise.

## CI

`.github/workflows/run-tests.yml` runs ruff + pytest on Linux/macOS/Windows. Pull requests test Python 3.12 and 3.14; pushes to `dev` and `main` and manual runs test 3.12–3.14. Linting is `continue-on-error: true` — ruff failures won't fail CI, but they should still be fixed. After tests, CI boots the GUI and CLI for 10s each as a smoke check.

## Release notes

**Title and heading**

- The release title is the bare tag: `v0.6.3`.
- The body opens with an H1 naming the headline changes in sentence case, comma-separated with an Oxford comma: `# Zoom toolbar, fix YouTube load crash, and other patches`. A release that is only fixes is named after them: `# Fix missing pypdf dependency`, `# Score file loading fixes`, `# Bug fixes: player, score timeline, and theme detection`.
- A prose intro under the H1 is rare and reserved for big shifts that need explaining (v0.6.0: PySide, Nuitka, GitHub releases). It speaks as "we".

**Sections**, in this order, leaving out empty ones (a small patch is often just `## Fixes`):

1. `## Highlights` — new features, plus fixes big enough to headline (v0.6.1 "SVG score viewer is responsive again"). Breaking changes go here too (v0.6.2's `--file` → positional argument); there are no callouts.
2. `## Fixes`
3. `## Performance` (only when there is a speed-up worth its own section)
4. `## Internal`
5. `## Docs`

No `###` subsections, no `[!NOTE]`/`[!IMPORTANT]` callouts.

**Bullets**

- Highlights: `- **Name** — description.` The name is a short bold noun phrase, optionally prefixed with the area (``**CLI: `move` command**``, `**Score timeline: per-stave key and time signatures**`). After the spaced em dash the description starts lower-case, says what the user can now do in one or two sentences, and ends with a period.
- Fixes: one plain sentence per user-visible symptom, phrased as the new behaviour: "Deleting a timeline element mid-drag no longer crashes.", "Score timeline: note colour can now be changed." Not the code change. Area prefixes (`CLI:`, `macOS:`, `Score timeline:`) where it helps. Several small crashes can share one bullet ("Several crashes resolved: when ..., when ...").
- Internal: terse one-liners for contributors, often prefixed (`CI:`, `Test isolation:`).
- Docs: name the file first (`TESTING.md: ...`, `README points to ...`).
- Issue and PR references go at the end of the bullet: `(#470)` or `Closes #548.`
- UI paths are written plainly with an arrow, not bolded: `File → Export`. File names, flags and commands go in backticks.
- Write from the user's side of the release. Fixes to a feature that hadn't shipped yet (e.g. updater fixes before the updater's first release) are part of that feature, not separate fixes.

**Footer**

`**Full Changelog**: https://github.com/TimeLineAnnotator/desktop/compare/<prev>...<tag>`, and nothing else. A `## What's Changed` PR list is a last resort for when compare links can't show the release.
