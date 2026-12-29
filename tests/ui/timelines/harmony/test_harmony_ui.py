import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tests.ui.timelines.harmony.interact import click_harmony_ui
from tests.ui.timelines.harmony.test_harmony_timeline_ui import add_harmony, add_mode
from tests.ui.timelines.interact import click_timeline_ui
from tests.utils import (
    get_blank_file_data,
    save_and_reopen,
    save_tilia_to_tmp_path,
    undoable,
)
from tilia.requests import Post, post
from tilia.timelines.harmony.timeline import HarmonyTimeline
from tilia.ui import commands


@pytest.fixture
def tlui(harmony_tlui):
    return harmony_tlui


class TestRightClick:
    def test_right_click(self, tlui):
        _, hui = tlui.create_harmony(0)
        with patch(
            "tilia.ui.timelines.harmony.context_menu.HarmonyContextMenu.exec"
        ) as exec_mock:
            tlui[0].on_right_click(0, 0, None)

        exec_mock.assert_called_once()


class TestCopyPaste:
    def test_paste_single_into_timeline(self, tlui):
        _, hui = tlui.create_harmony(0)
        click_harmony_ui(tlui[0])
        commands.execute("timeline.component.copy")
        click_timeline_ui(tlui, 10)
        commands.execute("media.seek", 50)
        commands.execute("timeline.component.paste")
        assert len(tlui) == 2
        assert tlui[1].get_data("time") == 50

    def test_paste_multiple_into_timeline(self, tlui):
        _, hui1 = tlui.create_harmony(0)
        _, hui2 = tlui.create_harmony(10)
        _, hui3 = tlui.create_harmony(20)
        click_harmony_ui(tlui[0])
        click_harmony_ui(tlui[1], modifier="ctrl")
        click_harmony_ui(tlui[2], modifier="ctrl")
        commands.execute("timeline.component.copy")
        click_timeline_ui(tlui, 10)
        commands.execute("media.seek", 50)
        commands.execute("timeline.component.paste")
        assert len(tlui) == 6
        assert tlui[3].get_data("time") == 50
        assert tlui[4].get_data("time") == 60
        assert tlui[5].get_data("time") == 70

    def test_paste_single_into_element(self, tlui):
        attributes_to_copy = {
            "step": 2,
            "accidental": 1,
            "quality": "minor",
            "applied_to": 4,
            "inversion": 1,
            "comments": "some comments",
            "display_mode": "letter",
            "custom_text": "some custom text",
        }
        _, copied_hui = tlui.create_harmony(0, **attributes_to_copy)
        tlui.create_harmony(
            10,
            step=1,
            accidental=-1,
            quality="major",
            applied_to=4,
            inversion=0,
            comments="other comments",
            display_mode="roman",
            custom_text="other custom text",
        )

        click_harmony_ui(tlui[0])
        commands.execute("timeline.component.copy")
        click_harmony_ui(tlui[1])
        commands.execute("timeline.component.paste")
        assert len(tlui) == 2
        for attr in attributes_to_copy.keys():
            assert tlui[1].get_data(attr) == attributes_to_copy[attr]

    def test_paste_multiple_into_element(self, tlui):
        attributes_to_copy = {
            "step": 2,
            "accidental": 1,
            "quality": "minor",
            "applied_to": 4,
            "inversion": 1,
            "comments": "some comments",
            "display_mode": "letter",
            "custom_text": "some custom text",
        }
        for i in range(3):
            tlui.create_harmony(i * 10, **attributes_to_copy)

        copied_huis = [tlui[0], tlui[1], tlui[2]]
        tlui.create_harmony(
            50,
            step=1,
            accidental=-1,
            quality="major",
            applied_to=4,
            inversion=0,
            comments="other comments",
            display_mode="roman",
            custom_text="other custom text",
        )
        target_hui = tlui[3]

        for hui in copied_huis:
            click_harmony_ui(hui, modifier="ctrl")
        commands.execute("timeline.component.copy")
        click_timeline_ui(tlui, 90)
        click_harmony_ui(target_hui)
        commands.execute("timeline.component.paste")
        assert len(tlui) == 6
        for attr in attributes_to_copy.keys():
            assert target_hui.get_data(attr) == attributes_to_copy[attr]


class TestDoubleClick:
    def test_harmony_seeks(self, harmony_tlui, tilia_state):
        add_harmony(10)
        harmony_tlui[0].on_double_left_click(None)

        assert tilia_state.current_time == 10

    def test_harmony_does_not_trigger_drag(self, harmony_tlui):
        add_harmony()
        mock = Mock()
        harmony_tlui[0].setup_drag = mock
        harmony_tlui[0].on_double_left_click(None)

        mock.assert_not_called()

    def test_mode_seeks(self, harmony_tlui, tilia_state):
        add_mode(10)
        harmony_tlui[0].on_double_left_click(None)

        assert tilia_state.current_time == 10

    def test_mode_does_not_trigger_drag(self, harmony_tlui):
        add_mode()
        mock = Mock()
        harmony_tlui[0].setup_drag = mock
        harmony_tlui[0].on_double_left_click(None)

        mock.assert_not_called()


class TestInversionInspectorItems:
    def test_major_triad_has_three_inversion_choices(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality="major")
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        assert inversion_combo.count() == 3  # inversions 0, 1, 2

    def test_ninth_chord_has_five_inversion_choices(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality="dominant-ninth")
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        assert inversion_combo.count() == 5  # inversions 0, 1, 2, 3, 4

    def test_inversion_choices_update_when_quality_changes(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality="major")
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        quality_combo = inspector.field_name_to_widgets["Quality"][1]
        assert inversion_combo.count() == 3  # major: inversions 0, 1, 2

        quality_combo.setCurrentIndex(quality_combo.findData("dominant-ninth"))

        assert inversion_combo.count() == 5  # dominant-ninth: inversions 0, 1, 2, 3, 4

    def test_inversion_clamped_to_max_when_quality_reduces_range(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality="dominant-ninth", inversion=4)
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        quality_combo = inspector.field_name_to_widgets["Quality"][1]
        assert inversion_combo.currentData() == 4

        quality_combo.setCurrentIndex(quality_combo.findData("major"))

        # inversion 4 is invalid for major; should clamp to max (2)
        assert inversion_combo.currentData() == 2


class TestChordFieldInspectorEdit:
    @pytest.mark.parametrize(
        "field_name, attr, new_value",
        [
            pytest.param("Accidental", "accidental", -1, id="chord-accidental"),
            pytest.param("Applied to", "applied_to", 2, id="chord-applied-to"),
            pytest.param("Inversion", "inversion", 1, id="chord-inversion"),
            pytest.param("Quality", "quality", "minor", id="chord-quality"),
            pytest.param("Step", "step", 3, id="chord-step"),
            pytest.param(
                "Display mode", "display_mode", "letter", id="chord-display-as"
            ),
        ],
    )
    def test_combo_field_edit_changes_component_and_ui(
        self,
        open_inspector_for,
        harmony_tlui,
        tluis,
        tmp_path,
        field_name,
        attr,
        new_value,
    ):
        # Editing the field through the inspector (not set_component_data)
        # changes the component, changes what the body shows, is undoable,
        # and survives save/reopen.
        add_harmony()
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        combo = inspector.field_name_to_widgets[field_name][1]
        text_before = harmony.body.toPlainText()

        with undoable():
            combo.setCurrentIndex(combo.findData(new_value))

        assert harmony.get_data(attr) == new_value
        assert harmony.body.toPlainText() != text_before

        save_and_reopen(tmp_path)
        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        assert reloaded_tlui.harmonies()[0].get_data(attr) == new_value

    @pytest.mark.parametrize(
        "initial_display_mode, new_display_mode, expect_custom_text",
        [
            pytest.param("roman", "custom", True, id="chord-display-as-custom"),
            pytest.param("custom", "roman", False, id="chord-display-as-not-custom"),
        ],
    )
    def test_display_mode_custom_transitions(
        self,
        open_inspector_for,
        harmony_tlui,
        tluis,
        tmp_path,
        initial_display_mode,
        new_display_mode,
        expect_custom_text,
    ):
        # Switching into "custom" shows the custom text verbatim; switching
        # away from "custom" shows the computed label again, not the stale
        # custom text. Each param uses a fresh element so the
        # single inspector-field edit under test stays a single undo entry
        # (two edits to the same field through the same open inspector
        # collapse into one entry — see
        # test_clearing_comments_via_inspector_is_undoable in
        # tests/ui/timelines/range/test_range_timeline_ui.py).
        add_harmony(display_mode=initial_display_mode, custom_text="my custom text")
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        display_combo = inspector.field_name_to_widgets["Display mode"][1]

        with undoable():
            display_combo.setCurrentIndex(display_combo.findData(new_display_mode))

        assert harmony.get_data("display_mode") == new_display_mode
        assert (harmony.body.toPlainText() == "my custom text") == expect_custom_text

        save_and_reopen(tmp_path)
        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        assert reloaded_tlui.harmonies()[0].get_data("display_mode") == new_display_mode

    @pytest.mark.parametrize(
        "font_type, expected_family",
        [
            pytest.param(
                "analytic",
                "MusAnalysis",
                id="chord-custom-text-font-analytic",
            ),
            pytest.param("normal", "Arial", id="chord-custom-text-font-regular"),
        ],
    )
    def test_custom_text_edit_under_font(
        self,
        open_inspector_for,
        harmony_tlui,
        tluis,
        tmp_path,
        font_type,
        expected_family,
    ):
        # "font 'regular'" in the checklist is FONT_TYPES's "normal" value
        # (tilia/timelines/harmony/constants.py); the combo has no entry
        # literally spelled "regular".
        add_harmony(
            display_mode="custom",
            custom_text_font_type=font_type,
            custom_text="old text",
        )
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        custom_label_edit = inspector.field_name_to_widgets["Custom label"][1]
        assert harmony.body.font().family() == expected_family

        with undoable():
            custom_label_edit.setText("new custom text")

        assert harmony.get_data("custom_text") == "new custom text"
        assert harmony.body.toPlainText() == "new custom text"
        assert harmony.body.font().family() == expected_family

        save_and_reopen(tmp_path)
        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        reloaded_harmony = reloaded_tlui.harmonies()[0]
        assert reloaded_harmony.get_data("custom_text") == "new custom text"
        assert reloaded_harmony.body.toPlainText() == "new custom text"

    def test_custom_label_font_combo_changes_body_font(
        self, open_inspector_for, harmony_tlui, tluis, tmp_path
    ):
        add_harmony(
            display_mode="custom",
            custom_text_font_type="analytic",
            custom_text="styled text",
        )
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        font_combo = inspector.field_name_to_widgets["Custom label font"][1]
        assert harmony.body.font().family() == "MusAnalysis"

        with undoable():
            font_combo.setCurrentIndex(font_combo.findData("normal"))

        assert harmony.get_data("custom_text_font_type") == "normal"
        assert harmony.body.font().family() == "Arial"

        save_and_reopen(tmp_path)
        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        assert (
            reloaded_tlui.harmonies()[0].get_data("custom_text_font_type") == "normal"
        )


class TestInvalidInversionInspectorEdit:
    @pytest.mark.xfail(
        strict=True,
        reason=(
            "An invalid inversion is silently discarded with no "
            "user-facing error. tilia/ui/timelines/base/timeline.py "
            "on_inspector_field_edited calls element.set_data(attr, value) "
            "and ignores the (value, success) tuple it returns, so "
            "validate_set_data()==False in "
            "tilia/timelines/base/component/base.py never reaches "
            "errors.display()/Post.DISPLAY_ERROR."
        ),
    )
    def test_invalid_inversion_is_refused_with_error(
        self, open_inspector_for, harmony_tlui, tilia_errors
    ):
        add_harmony(quality="major", inversion=0)  # major: valid inversions 0-2
        harmony = harmony_tlui.harmonies()[0]
        open_inspector_for(harmony)

        # The Inversion combo only ever lists valid choices for the current
        # quality, so a real user can't pick an invalid one through it.
        # Post the event the widget would send if it could, to exercise the
        # validation/error path itself.
        post(Post.INSPECTOR_FIELD_EDITED, "Inversion", 9, harmony.id, 0)

        assert harmony.get_data("inversion") == 0  # refused, not applied
        tilia_errors.assert_error()

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "No error is ever shown for an invalid inversion (see "
            "test_invalid_inversion_is_refused_with_error), so the "
            "wording can't be checked either. The historical message read "
            "'...for this letter type', which should say 'chord quality' "
            "instead."
        ),
    )
    def test_invalid_inversion_error_mentions_chord_quality(
        self, open_inspector_for, harmony_tlui, tilia_errors
    ):
        add_harmony(quality="major", inversion=0)
        harmony = harmony_tlui.harmonies()[0]
        open_inspector_for(harmony)

        post(Post.INSPECTOR_FIELD_EDITED, "Inversion", 9, harmony.id, 0)

        tilia_errors.assert_error()
        tilia_errors.assert_in_error_message("chord quality")


class TestDominantSeventhFlatNinth:
    def test_inspector_offers_it_after_dominant_seventh(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality="dominant-seventh-flat-ninth")
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        quality_combo = inspector.field_name_to_widgets["Quality"][1]
        index = quality_combo.findData("dominant-seventh-flat-ninth")
        assert quality_combo.itemData(index - 1) == "dominant-seventh"
        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        assert inversion_combo.count() == 4  # inversions 0, 1, 2, 3

    def test_survives_save_and_reopen(self, harmony_tlui, tluis, tmp_path):
        add_harmony(
            quality="dominant-seventh-flat-ninth", inversion=3, display_mode="letter"
        )

        save_and_reopen(tmp_path)

        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        harmony = reloaded_tlui.harmonies()[0]
        assert harmony.get_data("quality") == "dominant-seventh-flat-ninth"
        assert harmony.get_data("inversion") == 3
        assert harmony.label == "C7((b9))/B`b"


class TestAddedToneQualities:
    @pytest.mark.parametrize(
        "quality, listed_after, inversions",
        [
            (
                "dominant-seventh-added-thirteenth",
                "dominant-seventh-flat-thirteenth",
                3,
            ),
            ("dominant-ninth-sharp-eleventh", "dominant-ninth", 4),
            ("major-added-ninth", "major", 2),
            ("cadential-six-four", "major-added-ninth", 0),
        ],
    )
    def test_inspector_offers_it_after_its_base(
        self, quality, listed_after, inversions, open_inspector_for, harmony_tlui
    ):
        add_harmony(quality=quality)
        inspector = open_inspector_for(harmony_tlui.harmonies()[0])

        quality_combo = inspector.field_name_to_widgets["Quality"][1]
        index = quality_combo.findData(quality)
        assert quality_combo.itemData(index - 1) == listed_after
        inversion_combo = inspector.field_name_to_widgets["Inversion"][1]
        assert inversion_combo.count() == inversions + 1

    @pytest.mark.parametrize(
        "quality",
        [
            "dominant-seventh-sharp-ninth",
            "dominant-seventh-sharp-eleventh",
            "dominant-seventh-flat-thirteenth",
            "dominant-seventh-added-thirteenth",
            "dominant-ninth-sharp-eleventh",
            "major-seventh-sharp-eleventh",
            "major-seventh-added-sixth",
            "major-sixth-added-ninth",
            "minor-sixth-added-ninth",
            "major-added-ninth",
            "minor-added-ninth",
            "minor-seventh-added-eleventh",
        ],
    )
    def test_survives_save_and_reopen(self, quality, harmony_tlui, tluis, tmp_path):
        add_harmony(quality=quality, inversion=1, display_mode="letter")
        label = harmony_tlui.harmonies()[0].label

        save_and_reopen(tmp_path)

        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        harmony = reloaded_tlui.harmonies()[0]
        assert harmony.get_data("quality") == quality
        assert harmony.get_data("inversion") == 1
        assert harmony.label == label


class TestCadentialSixFour:
    def test_choosing_it_puts_the_root_in_the_bass(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(step=4, quality="major", inversion=2)
        harmony = harmony_tlui.harmonies()[0]
        open_inspector_for(harmony)

        with undoable():
            post(
                Post.INSPECTOR_FIELD_EDITED,
                "Quality",
                "cadential-six-four",
                harmony.id,
                0,
            )

        assert harmony.get_data("quality") == "cadential-six-four"
        assert harmony.get_data("inversion") == 0
        assert harmony.label == "V(64)"

    def test_inversion_is_refused(self, open_inspector_for, harmony_tlui):
        add_harmony(step=4, quality="cadential-six-four")
        harmony = harmony_tlui.harmonies()[0]
        open_inspector_for(harmony)

        # The Inversion combo lists only root position, so a user can't pick
        # another. Post the event the widget would send if it could.
        post(Post.INSPECTOR_FIELD_EDITED, "Inversion", 2, harmony.id, 0)

        assert harmony.get_data("inversion") == 0
        assert harmony.label == "V(64)"

    def test_survives_save_and_reopen(self, harmony_tlui, tluis, tmp_path):
        add_harmony(step=4, quality="cadential-six-four")

        save_and_reopen(tmp_path)

        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        harmony = reloaded_tlui.harmonies()[0]
        assert harmony.get_data("quality") == "cadential-six-four"
        assert harmony.label == "V(64)"


class TestUnknownQualityInFile:
    # A file saved by a newer TiLiA may have a quality this one doesn't know.
    # It is renamed in a file saved here, as this TiLiA can't make one.
    @pytest.fixture
    def open_file_with_unknown_quality(self, harmony_tlui, tmp_path, tilia_errors):
        add_mode()
        add_harmony(1, step=0)
        add_harmony(2, step=4, quality="dominant-seventh")
        add_harmony(3, step=0)
        path = save_tilia_to_tmp_path(tmp_path)

        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for timeline in data["timelines"].values():
            for component in timeline.get("components", {}).values():
                if component.get("quality") == "dominant-seventh":
                    component["quality"] = "some-future-quality"
        Path(path).write_text(json.dumps(data), encoding="utf-8")
        post(Post.APP_CLEAR)

        commands.execute("file.open", path=path)

    def test_rest_of_file_loads(self, open_file_with_unknown_quality, tluis):
        reloaded_tlui = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0]
        harmonies = reloaded_tlui.harmonies()
        assert sorted(h.get_data("time") for h in harmonies) == [1, 3]
        assert [h.label for h in harmonies] == ["I", "I"]
        assert len(reloaded_tlui.modes()) == 1

    def test_harmony_left_out_is_reported(
        self, open_file_with_unknown_quality, tilia_errors
    ):
        tilia_errors.assert_in_error_title("Load components error")
        tilia_errors.assert_in_error_message(
            "Harmony at '00:02.0' has an unknown chord quality"
        )


class TestChordDisplayModeInFile:
    # TiLiA < 0.6 called the letter display mode "chord". A later TiLiA saves
    # it as it read it: TiLiA 0.5.15's file saved again by TiLiA 0.7.0 has
    # version 0.7.0, 0.7's timeline kinds and still "chord". Each layout is
    # (version, slider kind, harmony kind, the harmony timeline's hash).
    @pytest.fixture(
        params=[
            (
                "0.5.15",
                "SLIDER_TIMELINE",
                "HARMONY_TIMELINE",
                "15f75ae87d5b300f7635f1fb1147aabd",
            ),
            ("0.7.0", "Slider", "Harmony", "9f8b71391fe157173e0c87f8eaa7ee7f"),
        ],
        ids=["0.5.15", "0.5.15 saved by 0.7.0"],
    )
    def file_with_chord_harmonies(self, request, tmp_path):
        version, slider_kind, harmony_kind, harmony_hash = request.param
        data = get_blank_file_data()
        data["version"] = version
        data["media_metadata"]["media length"] = 9.952
        data["timelines"] = {
            "0": {
                "is_visible": True,
                "ordinal": 1,
                "height": 40,
                "kind": slider_kind,
                "components": {},
                "components_hash": "",
                "hash": "",
            },
            "22": {
                "kind": harmony_kind,
                "level_count": 1,
                "level_height": 35,
                "is_visible": True,
                "name": "Harmony",
                "ordinal": 2,
                "visible_level_count": 2,
                "hash": harmony_hash,
                "components": {
                    "24": {
                        "time": 0.0,
                        "comments": "",
                        "step": 5,
                        "accidental": 0,
                        "quality": "minor",
                        "inversion": 0,
                        "applied_to": 0,
                        "level": 1,
                        "display_mode": "chord",
                        "custom_text": "",
                        "custom_text_font_type": "analytic",
                        "kind": "HARMONY",
                        "hash": "9ce53b4e28eb230d0bfaf965edad18d0",
                    },
                    "25": {
                        "time": 2.0,
                        "comments": "",
                        "step": 4,
                        "accidental": 0,
                        "quality": "major",
                        "inversion": 1,
                        "applied_to": 0,
                        "level": 1,
                        "display_mode": "chord",
                        "custom_text": "",
                        "custom_text_font_type": "analytic",
                        "kind": "HARMONY",
                        "hash": "c97a688412d23f53c5273b49f110b95b",
                    },
                    "23": {
                        "time": 0.0,
                        "step": 5,
                        "accidental": 0,
                        "type": "minor",
                        "comments": "",
                        "level": 2,
                        "kind": "MODE",
                        "hash": "874f88f320c9aed4e3275655fa5219e4",
                    },
                },
                "components_hash": "391232b7b3af5db2991163685ee254ac",
            },
        }
        path = tmp_path / "chord.tla"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_chord_opens_as_letter(
        self, file_with_chord_harmonies, tluis, tilia_errors
    ):
        commands.execute("file.open", path=file_with_chord_harmonies)

        tilia_errors.assert_no_error()
        harmonies = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0].harmonies()
        assert [h.get_data("display_mode") for h in harmonies] == ["letter"] * 2
        assert [h.label for h in harmonies] == ["Am", "G/B"]

    def test_saving_writes_letter(self, file_with_chord_harmonies, tluis, tmp_path):
        commands.execute("file.open", path=file_with_chord_harmonies)

        saved = json.loads(
            Path(save_tilia_to_tmp_path(tmp_path, "resaved")).read_text(
                encoding="utf-8"
            )
        )

        assert [
            component["display_mode"]
            for timeline in saved["timelines"].values()
            for component in timeline.get("components", {}).values()
            if component["kind"] == "HARMONY"
        ] == ["letter"] * 2

    def test_current_file_keeps_letter_and_roman(self, harmony_tlui, tluis, tmp_path):
        add_mode(step=5, type="minor")
        add_harmony(1, step=5, quality="minor", display_mode="letter")
        add_harmony(2, step=4, inversion=1, display_mode="roman")

        save_and_reopen(tmp_path)

        harmonies = tluis.get_timeline_uis_by_type(HarmonyTimeline)[0].harmonies()
        assert [h.get_data("display_mode") for h in harmonies] == ["letter", "roman"]
        assert [h.label for h in harmonies] == ["Am", "VII6"]


class TestSelectedLabelFont:
    # A selected harmony's label is bold. Changing its font keeps the bold of
    # the font before, so a selected label stays bold and another stays
    # regular.
    @pytest.mark.parametrize(
        "command, family",
        [
            ("timeline.harmony.component.display_as_letter", "MusAnalysis"),
            ("timeline.harmony.component.display_as_roman", "MusAnalysis"),
        ],
    )
    def test_selected_custom_text_shown_as_label_stays_bold(
        self, harmony_tlui, command, family
    ):
        add_harmony(
            display_mode="custom",
            custom_text="V or ii?",
            custom_text_font_type="normal",
        )
        harmony = harmony_tlui.harmonies()[0]
        click_harmony_ui(harmony)
        assert harmony.body.font().family() == "Arial"
        assert harmony.body.font().bold()

        commands.execute(command)

        assert harmony.body.font().family() == family
        assert harmony in harmony_tlui.selected_elements
        assert harmony.body.font().bold()

    @pytest.mark.parametrize(
        "font_type, family",
        [("normal", "Arial"), ("analytic", "MusAnalysis")],
    )
    def test_selected_label_shown_as_custom_text_stays_bold(
        self, open_inspector_for, harmony_tlui, font_type, family
    ):
        add_harmony(
            display_mode="letter",
            custom_text="V or ii?",
            custom_text_font_type=font_type,
        )
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        display_combo = inspector.field_name_to_widgets["Display mode"][1]

        display_combo.setCurrentIndex(display_combo.findData("custom"))

        assert harmony.body.font().family() == family
        assert harmony.body.font().bold()

    def test_selected_custom_text_font_change_stays_bold(
        self, open_inspector_for, harmony_tlui
    ):
        add_harmony(
            display_mode="custom",
            custom_text="V or ii?",
            custom_text_font_type="analytic",
        )
        harmony = harmony_tlui.harmonies()[0]
        inspector = open_inspector_for(harmony)
        font_combo = inspector.field_name_to_widgets["Custom label font"][1]

        font_combo.setCurrentIndex(font_combo.findData("normal"))

        assert harmony.body.font().family() == "Arial"
        assert harmony.body.font().bold()

    def test_label_not_selected_stays_regular(self, harmony_tlui):
        add_harmony(
            display_mode="custom",
            custom_text="V or ii?",
            custom_text_font_type="normal",
        )
        harmony = harmony_tlui.harmonies()[0]

        harmony_tlui.set_elements_attr([harmony], "display_mode", "letter")

        assert harmony.body.font().family() == "MusAnalysis"
        assert not harmony.body.font().bold()

    def test_label_is_regular_once_deselected(self, harmony_tlui):
        add_harmony(
            display_mode="custom",
            custom_text="V or ii?",
            custom_text_font_type="normal",
        )
        harmony = harmony_tlui.harmonies()[0]
        click_harmony_ui(harmony)
        commands.execute("timeline.harmony.component.display_as_letter")

        harmony_tlui.deselect_all_elements()

        assert not harmony.body.font().bold()
