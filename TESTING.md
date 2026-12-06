The test suite is written in pytest. Below are some things to keep in my mind when writing tests. For examples of good and thorough tests, see `tests\ui\timelines\test_marker_timeline_ui.py`.  Older modules should be refactored at some point to follow the guidelines below.
## Pre-requisites
`pip install --group testing`
## How to simulate interaction with the UI?
- The `user_actions` fixture can be used to trigger actions on the UI. This is equivalent to pressing buttons on the UI. We should also check that the actions are available in the UI where we expect them.
- The `tilia_state` fixture can be used to make certain changes to state simulating user input. The media length starts at 100; change it with `tilia_state.set_duration(10, scale_timelines="no")` (crop) or `"yes"` (scale). A bare `tilia_state.duration = 10` asks whether to scale whenever there is a timeline other than the slider, even an empty one, and that modal blocks the test. The mode passed to `set_duration` applies to later changes in the same test too; it goes back to prompting between tests.
- The `press_key` and `type_string` functions can be used to simulate keyboard input.

### Modal dialogs
If a command accepts the value a dialog would ask for, pass it as an argument instead of mocking the dialog:

```python
commands.execute("timelines.add.marker", name="Cadences")
```

If the command doesn't take the value yet, add the argument (as `amount` in `BeatTimelineUI.on_set_amount_in_measure`, tested in `tests/ui/test_command_value_arguments.py`) instead of serving the dialog in every test that runs it.

Only drive the dialog when it is what the test is about (e.g. creating a timeline through the full prompt flow, or cancelling it).

Unfortunately, we can't simulate input to modal dialogs, as they block execution. When a test does need the dialog, we can:
- Mock methods of the modal dialogs (e.g. `QInputDialog.getInt`). There are utility functions that do that in some cases (e.g. `tests.utils.patch_file_dialog`)
- If the dialog is called in response to a `Get` request, the `Serve` context manager can be used to mock the return value of the request. E.g.:

```python
with Serve(Get.FROM_USER_INT, (True, 150)):
    commands.execute("timeline_height_set")
```

We should prefer the first option as it makes the test cover more code, but the second is more resilient to changes in implementation details.

Some known modal dialogs:
- `QInputDialog`
- `QMenu used as context menus`
- `QColorDialog`

An alternative to mocking modal dialogs would be appreciated. Experiments with mocking modal dialogs (to date) have not worked.

## How to simulate interaction with timelines?
We shouldn't use methods of the `Timeline` or the `TimelineUI` classes, but instead try to simulate user input or use commands. This makes for tests that are more resilient to changes in implementation. For instance, this:
```python
def test_me(tlui, marker_tlui):
    tlui.create_marker(0)
    assert len(marker_tlui) == 1
```

can be rewritten as:

```python
def test_me(marker_tlui):
    commands.execute("media.seek", 0)
    commands.execute("marker_add")
    assert not len(marker_tlui) == 1
```
You will find many examples of the former in the test suite, though. Refactors are welcome.

## Use helpers in `tests.utils`

Prefer existing helpers in `tests/utils.py` over inlining the same setup or assertion patterns. Search the suite before writing a new one.

Don't wrap a single command in a helper. If a command takes its values as arguments, call it directly, even when the same call repeats across files:

```python
for time in range(8):
    commands.execute("timeline.beat.add", time=time)
```

reads as plainly as an `_add_beats(range(8))`, and the reader doesn't have to look the helper up. A helper earns its place when it does more than call a command: selecting what the command acts on, computing click coordinates, setting up a dialog. Put it in `tests/utils.py` or, for one timeline kind, in `tests/ui/timelines/<kind>/interact.py` (e.g. `set_measure_number(beat_tlui, beat_index, number)`), not as a private copy in one test file.

Commonly useful helpers:

- **`save_and_reopen(tmp_path)`** — save the current state, clear, and reopen. Use for save/load round-trip tests instead of inlining `file.save_as` + `file.new` + `file.open`. `save_tilia_to_tmp_path(tmp_path)` returns the saved path without reopening.
- **`undoable()`** (context manager) — wrap a `commands.execute(...)` call to assert undoing restores the prior state and redoing returns to the post-action state. Cover every state-changing command with at least one `undoable()` test.
- **`reloadable(save_path)`** (decorator) — same idea applied to a `checks()` function: runs checks, saves, reopens, runs checks again.
- **`load_local_media(path)`** / **`load_youtube_media(url)`** — patch the file dialog / URL prompt and run the corresponding `media.load.*` command.
- **`assert_timeline_ui_update(tlui, attr)`** (context manager) — spy on `update_<attr>` and assert it ran during the wrapped block.
- **Menu / command discovery:** `get_command_action(menu, command_name)`, `get_command_from_toolbar(tlui, command_name)`, `get_command_names(menu)`, `get_submenu(menu, name)`, `get_main_window_menu(qtui, name)`, `get_context_menu(tlui, x, y)`, `get_actions_in_menu(menu)`. `get_command_action` walks ribbon-style toolbars where commands are wrapped in `QWidgetAction` containers.
- **Modal-dialog patches** (in `tests.mock`): `patch_file_dialog`, `patch_ask_for_string_dialog` — context managers that drive modals, as covered in the modal-dialogs section above.

## Don't write `.tla` files by hand

Build the state a test needs through user actions (`commands.execute(...)`, `tilia_state`) and round-trip it with `save_and_reopen(tmp_path)`. Don't assemble file data with `get_blank_file_data()` + `json.dumps` and write it to disk: hand-written files drift from what TiLiA actually saves and can encode states no user can reach. If no user flow can produce a state, question whether it needs a test at all. Some older tests still use the hand-written pattern; don't copy it.

The exception is loading files the current version can't produce, such as old file formats (migration) or timeline kinds it doesn't know.

## Index timelines and UI elements directly

Index `*_tlui` and timeline collections directly: `range_tlui[0]`, not `list(range_tlui)[0]`. Likewise `len(range_tlui)` over `len(list(range_tlui))`. UI elements are kept sorted by their components' `ORDERING_ATTRS`, so positional indexing is well-defined.

Prefer UI-layer access over backend access in tests: `range_tlui[0].get_data("joined_right")` exercises the same path the user does. Drop into the backend (`.timeline`, `.rows`, `.components`) only when the data isn't reachable from the UI side.

## How to test code that depends on settings?
Every test process, the xdist controller included, keeps its settings in a throwaway directory of its own (see `tests/__init__.py`), so production settings are never touched. The autouse `restore_settings_after_test` fixture undoes every setting a test changes, so no test inherits values from the one before. Tests that depend on a specific value should still set it explicitly with `settings.set("group", "name", value)`, so the test states what it relies on.

## How to test the right actions are available in the UI?
The `get_submenu`, `get_action` and `get_qaction` in the `tests.ui.utils` module should help.

## Test the backend or the frontend?
In my opinion, we should aim to test the backend behavior through the frontend, when possible. This way, we can be sure that both are functioning. Backend-specific tests can be useful for a particularly complex piece of logic or during development. Tests of the latter type should not be kept in the codebase, as they are usually coupled to implementation details and may be broken by refactors.
