"""The core's rules for a valid component, when a file is read and when a
document is written (FR-053, FR-054): reading keeps a component that breaks
one, with one warning per broken rule; writing refuses a new problem, and
writes back unchanged the problems a file came with."""

import copy
import dataclasses
import importlib.util
import json
import pickle
import sys
import threading
import time
from pathlib import Path

import pytest

from tilia_core import build, rules, tla
from tilia_core.tla import problems, reader, writer

BROKEN = Path(__file__).parent / "broken"
OLD = Path(__file__).parent / "old"
GOLDEN = Path(__file__).parent / "golden"


def _load_make_broken():
    spec = importlib.util.spec_from_file_location(
        "make_broken", BROKEN / "make_broken.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_broken = _load_make_broken()
IDS = make_broken.IDS
make_id = make_broken.make_id
FIRST, SECOND, THIRD, FOURTH = (make_id(100 + n) for n in range(4))
FORM = IDS["form"]
SECTION = IDS["section"]
CADENCES = IDS["cadences"]
CADENCE = IDS["cadence"]
BEATS = IDS["beats"]
BEAT_1, BEAT_2 = IDS["beat_1"], IDS["beat_2"]
TEXTURE = IDS["texture"]
MELODY_1, MELODY_2 = IDS["melody_1"], IDS["melody_2"]
ROW = "aZ3k9P"
HARMONIES = make_id(110)
PDF = make_id(111)
INSTALL = 'pip install "tilia-core[harmony]"'
OVERLAP = "Component would overlap with existing component."


def a_file(change=None):
    content = copy.deepcopy(make_broken.base())
    if change is not None:
        change(content)
    return make_broken.text_of(content).encode("utf-8")


def hierarchies(*components):
    """A change: the Form timeline holds these hierarchies, given as
    (id, attributes), in id order."""

    def change(content):
        content["timelines"][FORM]["components"] = {
            key: {"kind": "HIERARCHY", **attrs} for key, attrs in components
        }

    return change


def at_level(start, end, level, **attrs):
    return {"start": start, "end": end, "level": level, **attrs}


def markers(*components):
    def change(content):
        content["timelines"][CADENCES]["components"] = {
            key: {"kind": "MARKER", **attrs} for key, attrs in components
        }

    return change


def harmony_timeline(*components):
    def change(content):
        content["timelines"][HARMONIES] = {
            "kind": "Harmony",
            "name": "Keys",
            "ordinal": 6,
            "height": 30,
            "components": dict(components),
        }

    return change


def harmony(time, **attrs):
    return {"kind": "HARMONY", "time": time, **attrs}


def mode(time, **attrs):
    return {"kind": "MODE", "time": time, **attrs}


def with_media_length(length):
    def change(content):
        content["media"]["length"] = length

    return change


def together(*changes):
    def change(content):
        for one in changes:
            one(content)

    return change


LEVEL_0 = hierarchies((FIRST, at_level(0.0, 2.0, 0)))
CROSSING = hierarchies(
    (FIRST, at_level(0.0, 2.0, 1)),
    (SECOND, at_level(1.0, 3.0, 1)),
)

# One hierarchy over twelve that don't touch each other, the one over them first
# by id: it is at odds with all twelve, and each of them with it alone.
INNER = [make_id(200 + n) for n in range(12)]
INSIDE_ONE = hierarchies(
    (FIRST, at_level(0.0, 90.0, 1)),
    *((key, at_level(7.0 * n, 7.0 * n + 5.0, 1)) for n, key in enumerate(INNER)),
)


def component_place(timeline, component):
    return f"/timelines/{timeline}/components/{component}"


def line_of(data, key):
    """The line of the key `key` in a file's bytes."""
    lines = data.decode("utf-8").split("\n")
    return next(n for n, line in enumerate(lines, 1) if f'"{key}":' in line)


def named(data, *keys, timeline=FORM):
    """How a warning names other components, given by id."""
    others = "; ".join(
        f"line {line_of(data, key)}, {component_place(timeline, key)}" for key in keys
    )
    what = "other components" if len(keys) > 1 else "other component"
    return f"({what}: {others})"


@pytest.fixture
def without_music21(monkeypatch):
    find_spec = importlib.util.find_spec

    def find_spec_without_music21(name, *args, **kwargs):
        if name.partition(".")[0] == "music21":
            return None
        return find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec_without_music21)


@pytest.fixture
def music21():
    return pytest.importorskip("music21", reason="needs the harmony extra")


# Reading


class TestReading:
    def test_a_file_that_keeps_to_the_rules_has_no_warning(self):
        doc = tla.loads(a_file())
        assert doc.warnings == []
        assert doc.read_problems == []

    def test_a_hierarchy_at_level_0_is_kept_with_one_warning(self):
        data = a_file(LEVEL_0)
        doc = tla.loads(data)
        assert doc.warnings == [
            tla.ReadWarning(
                place=component_place(FORM, FIRST),
                line=line_of(data, FIRST),
                message=LEVEL_BELOW_1,
                timeline_id=FORM,
                component_id=FIRST,
                reason=LEVEL_BELOW_1,
            )
        ]
        assert doc.timelines[FORM].components[FIRST].attrs["level"] == 0

    def test_two_hierarchies_that_cross_have_one_warning_naming_the_other(self):
        data = a_file(CROSSING)
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place=component_place(FORM, FIRST),
                line=line_of(data, FIRST),
                message=f"{OVERLAP} {named(data, SECOND)}",
                timeline_id=FORM,
                component_id=FIRST,
                other_ids=((FORM, SECOND),),
                reason=OVERLAP,
            )
        ]

    def test_each_pair_that_crosses_is_named_once(self):
        data = a_file(
            hierarchies(
                (FIRST, at_level(0.0, 2.0, 1)),
                (SECOND, at_level(1.0, 3.0, 1)),
                (THIRD, at_level(1.5, 4.0, 1)),
            )
        )
        warnings = tla.loads(data).warnings
        assert [(w.place, w.message) for w in warnings] == [
            (
                component_place(FORM, FIRST),
                f"{OVERLAP} {named(data, SECOND, THIRD)}",
            ),
            (component_place(FORM, SECOND), f"{OVERLAP} {named(data, THIRD)}"),
        ]
        assert [w.other_ids for w in warnings] == [
            ((FORM, SECOND), (FORM, THIRD)),
            ((FORM, THIRD),),
        ]

    def test_a_hierarchy_that_crosses_many_names_the_first_ten(self):
        ids = [make_id(200 + n) for n in range(13)]
        data = a_file(
            hierarchies(
                (FIRST, at_level(0.0, 2.0, 1)),
                *((key, at_level(1.0, 3.0 + n, 1)) for n, key in enumerate(ids)),
            )
        )
        first = tla.loads(data).warnings[0]
        assert first.place == component_place(FORM, FIRST)
        assert first.message == (
            f"{OVERLAP} {named(data, *ids[:10])[:-1]}; and 3 more)"
        )
        # Those it names, how many more, and the reason without them.
        assert first.other_ids == tuple((FORM, key) for key in ids[:10])
        assert (first.more, first.reason) == (3, OVERLAP)

    def test_twelve_inside_one_hierarchy_are_named_by_it_and_by_the_last_two(self):
        # The first ten are named by the hierarchy that holds them, so its
        # warning is theirs. The last two are in its "and 2 more", which names
        # nothing, so each has a warning of its own.
        data = a_file(INSIDE_ONE)
        warnings = tla.loads(data).warnings
        assert [w.place for w in warnings] == [
            component_place(FORM, FIRST),
            component_place(FORM, INNER[10]),
            component_place(FORM, INNER[11]),
        ]
        assert warnings[0].message == (
            f"{OVERLAP} {named(data, *INNER[:10])[:-1]}; and 2 more)"
        )
        assert warnings[1].message == f"{OVERLAP} {named(data, FIRST)}"

    def test_two_markers_at_one_time_have_one_warning_naming_the_other(self):
        data = a_file(
            markers((FIRST, {"time": 1.0}), (SECOND, {"time": 1.0, "label": "b"}))
        )
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place=component_place(CADENCES, FIRST),
                line=line_of(data, FIRST),
                message="There is already a marker component at the selected position."
                f" {named(data, SECOND, timeline=CADENCES)}",
                timeline_id=CADENCES,
                component_id=FIRST,
                other_ids=((CADENCES, SECOND),),
                reason="There is already a marker component at the selected position.",
            )
        ]

    def test_a_warning_about_one_component_names_no_others(self):
        warnings = tla.loads(a_file(LEVEL_0)).warnings
        assert [w.other_ids for w in warnings] == [()]

    def test_a_join_names_what_comes_next_in_its_row(self):
        # Its reason names the next range, not the range it joins, and so do
        # its ids.
        data = a_file(A_BAD_JOIN)
        warnings = tla.loads(data).warnings
        joins = [w for w in warnings if w.message.startswith("joined_with_next")]
        assert [(w.component_id, w.other_ids) for w in joins] == [
            (FIRST, ((TEXTURE, SECOND),))
        ]
        assert joins[0].message.endswith(named(data, SECOND, timeline=TEXTURE))

    def test_two_beats_at_one_time_are_both_kept_with_a_warning_naming_them(self):
        def change(content):
            components = content["timelines"][BEATS]["components"]
            components[IDS["beat_2"]]["time"] = 0.0

        data = a_file(change)
        doc = tla.loads(data)
        assert doc.warnings == [
            tla.ReadWarning(
                place=component_place(BEATS, IDS["beat_1"]),
                line=line_of(data, IDS["beat_1"]),
                message="There is already a beat component at the selected position."
                f" {named(data, IDS['beat_2'], timeline=BEATS)}",
                timeline_id=BEATS,
                component_id=IDS["beat_1"],
                other_ids=((BEATS, IDS["beat_2"]),),
                reason="There is already a beat component at the selected position.",
            )
        ]
        assert len(doc.timelines[BEATS].components) == 2

    def test_a_harmony_and_a_mode_at_one_time_are_not_compared(self, music21):
        doc = tla.loads(
            a_file(harmony_timeline((FIRST, harmony(1.0)), (SECOND, mode(1.0))))
        )
        assert doc.warnings == []

    def test_every_rule_a_component_breaks_has_its_own_warning(self):
        data = a_file(hierarchies((FIRST, at_level(2.0, 3.0, 0, pre_start=2.5))))
        place = component_place(FORM, FIRST)
        line = line_of(data, FIRST)
        after = "pre_start can't be after start time."
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place, line, LEVEL_BELOW_1, FORM, FIRST, reason=LEVEL_BELOW_1
            ),
            tla.ReadWarning(place, line, after, FORM, FIRST, reason=after),
        ]

    def test_a_crossing_is_named_even_when_both_are_at_level_0(self):
        data = a_file(
            hierarchies(
                (FIRST, at_level(0.0, 2.0, 0)),
                (SECOND, at_level(1.0, 3.0, 0)),
            )
        )
        assert [w.message for w in tla.loads(data).warnings] == [
            "Level can't be below 1. Got '0'",
            f"{OVERLAP} {named(data, SECOND)}",
            "Level can't be below 1. Got '0'",
        ]

    def test_a_color_that_isnt_one_has_its_own_warning_after_the_others(self):
        data = a_file(hierarchies((FIRST, at_level(0.0, 2.0, 0, color="notacolor"))))
        assert [w.message for w in tla.loads(data).warnings] == [
            "Level can't be below 1. Got '0'",
            "notacolor is not a valid color.",
        ]

    def test_a_broken_join_is_warned_about_on_the_range_that_joins(self):
        def change(content):
            components = content["timelines"][TEXTURE]["components"]
            components[MELODY_2]["start"] = 1.5

        data = a_file(change)
        reason = (
            "joined_with_next=true but next range on row 'Melody' starts"
            " at 1.5 (must equal 1.0 for ranges to join)"
        )
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place=component_place(TEXTURE, MELODY_1),
                line=line_of(data, MELODY_1),
                message=f"{reason} {named(data, MELODY_2, timeline=TEXTURE)}",
                timeline_id=TEXTURE,
                component_id=MELODY_1,
                other_ids=((TEXTURE, MELODY_2),),
                reason=reason,
            )
        ]

    def test_a_row_with_only_a_bad_color_has_one_warning(self):
        def change(content):
            content["timelines"][TEXTURE]["rows"].append(dict(BASS))

        doc = tla.loads(a_file(change))
        assert [w.message for w in doc.warnings] == ["notacolor is not a valid color."]
        assert len(doc.read_problems) == 1

    def test_a_row_that_breaks_a_rule_is_warned_about_in_its_place(self):
        def change(content):
            content["timelines"][TEXTURE]["rows"].append(
                {"id": "Ab-12", "name": "Bass", "color": "notacolor"}
            )

        data = a_file(change)
        place = f"/timelines/{TEXTURE}/rows/1"
        line = data.decode().split("\n").index('          "id": "Ab-12",')
        bad_id = "Ab-12 is not a valid row id."
        assert tla.loads(data).warnings == [
            tla.ReadWarning(place, line, bad_id, TEXTURE, reason=bad_id),
            tla.ReadWarning(place, line, NOT_A_COLOR, TEXTURE, reason=NOT_A_COLOR),
        ]

    def test_a_component_the_rules_dont_cover_is_not_checked(self):
        # Known to the core, but not one its timeline holds: kept as it is,
        # with the check's warning alone.
        def change(content):
            content["timelines"][FORM]["components"][FIRST] = {
                "kind": "MARKER",
                "time": -1.0,
            }

        warnings = tla.loads(a_file(change)).warnings
        assert len(warnings) == 1
        assert "MARKER" in warnings[0].message

    def test_a_lone_surrogate_in_a_reason_can_be_printed(self):
        content = json.loads(a_file(markers((FIRST, {"time": 1.0, "color": "x"}))))
        content["timelines"][CADENCES]["components"][FIRST]["color"] = "re\ud83d"
        doc = tla.loads(json.dumps(content).encode())
        assert doc.warnings[0].message == "re\\ud83d is not a valid color."
        str(doc.warnings[0]).encode("utf-8")

    def test_a_file_in_another_layout_has_the_lines_of_its_own_text(self):
        content = json.loads(a_file(LEVEL_0))
        data = json.dumps(content, ensure_ascii=False).encode("utf-8")
        assert tla.loads(data).warnings[0].line == 1


class TestMediaLength:
    def test_a_time_beyond_the_media_length_is_warned_about(self):
        doc = tla.loads(
            a_file(together(with_media_length(60.0), markers((FIRST, {"time": 61.0}))))
        )
        assert [w.message for w in doc.warnings] == [
            "Time '01:01.0' is bigger than media time '01:00.0'"
        ]

    def test_with_an_unknown_length_no_time_is_beyond_it(self):
        assert tla.loads(a_file(markers((FIRST, {"time": 1e6})))).warnings == []

    def test_a_quarters_file_has_no_media_length_to_compare_with(self):
        # FR-080: its times are in quarter notes, and a media length in seconds.
        def change(content):
            content["time_unit"] = "quarters"
            content["media"]["length"] = 60.0

        doc = tla.loads(a_file(together(change, markers((FIRST, {"time": 61.0})))))
        assert doc.warnings == []

    @pytest.mark.parametrize(
        "length, shown",
        [
            (0, "0"),
            (0.0, "0.0"),
            (-5.0, "-5.0"),
            (10**400, str(10**400)),
            (-(10**400), str(-(10**400))),
        ],
    )
    def test_a_length_that_isnt_one_is_warned_about_once(self, length, shown):
        # TimeLineAnnotator/project-management#424: the components aren't
        # compared with it.
        data = a_file(with_media_length(length))
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place="/media/length",
                line=line_of(data, "length"),
                message=f"{shown} is not a valid media length.",
                reason=f"{shown} is not a valid media length.",
            )
        ]

    def test_a_length_that_isnt_one_is_written_back_unchanged(self, tmp_path):
        data = a_file(with_media_length(-5.0))
        path = tmp_path / "piece.tla"
        tla.write(path, tla.loads(data))
        assert path.read_bytes() == data

    @pytest.mark.parametrize("length", [0, -5.0, 10**400])
    def test_a_new_length_that_isnt_one_is_refused(self, tmp_path, length):
        doc = tla.loads(a_file())
        doc.media_length = length
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        assert [w.place for w in refused.value.problems] == ["/media/length"]

    def test_a_length_that_isnt_one_can_be_fixed(self, tmp_path):
        doc = tla.loads(a_file(with_media_length(-5.0)))
        doc.media_length = 60.0
        tla.write(tmp_path / "piece.tla", doc)
        assert tla.read(tmp_path / "piece.tla").warnings == []

    @pytest.mark.parametrize("read, new", [(-5.0, -7.0), (-5, -7), (0, -1), (-5.0, 0)])
    def test_another_length_that_isnt_one_is_a_new_problem(self, read, new, tmp_path):
        # Not the problem it was read with, though the same rule is broken.
        doc = tla.loads(a_file(with_media_length(read)))
        doc.media_length = new
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == ["/media/length"]


class TestPdfMarkers:
    # TimeLineAnnotator/project-management#423: the PDF isn't opened when a
    # file is read or written, so a page number is checked against its own
    # rules, not against the pages the PDF has.

    @staticmethod
    def pdf_markers(*components):
        def change(content):
            content["timelines"][PDF] = {
                "kind": "Pdf",
                "name": "Score",
                "ordinal": 6,
                "height": 30,
                "path": "missing.pdf",
                "components": {
                    key: {"kind": "PDF_MARKER", **attrs} for key, attrs in components
                },
            }

        return change

    def test_a_page_number_below_1_is_warned_about(self):
        doc = tla.loads(
            a_file(self.pdf_markers((FIRST, {"time": 1.0, "page_number": 0})))
        )
        assert [w.message for w in doc.warnings] == [
            "The PDF has no page with that number."
        ]

    def test_a_pdf_that_cant_be_found_breaks_no_rule(self):
        doc = tla.loads(
            a_file(self.pdf_markers((FIRST, {"time": 1.0, "page_number": 10**6})))
        )
        assert doc.warnings == []


class TestBeatPattern:
    @staticmethod
    def with_pattern(pattern):
        def change(content):
            timeline = content["timelines"][BEATS]
            components = timeline.pop("components")
            timeline["beat_pattern"] = pattern
            timeline["components"] = components

        return change

    def test_one_that_doesnt_parse_is_kept_with_a_warning_naming_the_timeline(self):
        data = a_file(self.with_pattern("abc"))
        doc = tla.loads(data)
        reason = (
            'the beat pattern "abc" of the timeline "Beats" isn\'t a valid pattern:'
            " Unexpected 'a'."
        )
        assert doc.warnings == [
            tla.ReadWarning(
                place=f"/timelines/{BEATS}/beat_pattern",
                line=line_of(data, "beat_pattern"),
                message=reason,
                timeline_id=BEATS,
                reason=reason,
            )
        ]
        assert doc.timelines[BEATS].attrs["beat_pattern"] == "abc"

    @pytest.mark.parametrize("pattern", ["10[", ""])
    def test_one_that_more_typing_could_complete_is_kept_with_a_warning(self, pattern):
        doc = tla.loads(a_file(self.with_pattern(pattern)))
        assert [w.place for w in doc.warnings] == [f"/timelines/{BEATS}/beat_pattern"]

    @pytest.mark.parametrize("pattern", ["4", "10[4] 3", None])
    def test_one_that_parses_has_no_warning(self, pattern):
        assert tla.loads(a_file(self.with_pattern(pattern))).warnings == []

    def test_one_that_doesnt_parse_is_written_back_unchanged(self, tmp_path):
        data = a_file(self.with_pattern("abc"))
        path = tmp_path / "piece.tla"
        tla.write(path, tla.loads(data))
        assert path.read_bytes() == data

    def test_a_new_one_is_refused(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[BEATS].attrs["beat_pattern"] = "abc"
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules):
            tla.write(path, doc)
        assert not path.exists()

    def test_a_changed_one_is_refused(self, tmp_path):
        doc = tla.loads(a_file(self.with_pattern("abc")))
        doc.timelines[BEATS].attrs["beat_pattern"] = "def"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        assert refused.value.problems[0].message == (
            'the beat pattern "def" of the timeline "Beats" isn\'t a valid pattern:'
            " Unexpected 'd'."
        )

    def test_one_that_is_fixed_is_written(self, tmp_path):
        doc = tla.loads(a_file(self.with_pattern("abc")))
        doc.timelines[BEATS].attrs["beat_pattern"] = "3"
        tla.write(tmp_path / "piece.tla", doc)
        assert tla.read(tmp_path / "piece.tla").warnings == []


# One text for a bad beat pattern on every path that gives one
# (TimeLineAnnotator/project-management#674): the check, the reader, the writer
# and a script's `add_timeline`.
KEPT_PATTERNS = [
    "4",
    "3 2",
    "4 4 3",
    "10[4] 3",
    "10[4] 3 15[4]",
    "2[4 3[3]]",
    "[4 3]",
    " 4 ",
    "4\t3",
    "000000004",
    "100000[1]",
]
# Each refused pattern, with the reason that ends the text: the parser's, but for
# an empty pattern and a character shown as JSON does
# (TimeLineAnnotator/project-management#680).
REFUSED_PATTERNS = {
    # From the writer's tests and the migration's.
    "abc": "Unexpected 'a'.",
    "def": "Unexpected 'd'.",
    "x y": "Unexpected 'x'.",
    "3 x": "Unexpected 'x'.",
    "4 x": "Unexpected 'x'.",
    "4  true": "Unexpected 't'.",
    # At least one for each way the parser refuses a pattern.
    "0": "Bar lengths must be at least 1.",
    "4 0": "Bar lengths must be at least 1.",
    "0[4]": "Repeat count must be at least 1.",
    "4.5": "Unexpected '.'.",
    "-4": "Unexpected '-'.",
    "²": "Unexpected '²'.",  # a digit int() reads, but not an ASCII one
    "]": "Unmatched ']'.",
    "4]": "Unmatched ']'.",
    "[]": "Empty group '[]'.",
    "1234567890": "Numbers can have at most 9 digits.",
    "100001[1]": "Pattern expands to more than 100000 bars.",
    "60000[1] 60000[1]": "Pattern expands to more than 100000 bars.",
    "[" * 33 + "4" + "]" * 33: "Groups can be nested at most 32 deep.",
    "'": 'Unexpected "\'".',
    "4 '3'": 'Unexpected "\'".',
    '"': 'Unexpected "\\"".',
    "’": 'Unexpected "’".',
    # What more typing could complete.
    "": "It has no bar length.",
    "   ": "It has no bar length.",
    "\t\n": "It has no bar length.",
    "10[": "Unclosed '['.",
    "2[4 3": "Unclosed '['.",
}
NAMES = ["Beats", "", 'Bässe "2"']


def bad_pattern_text(pattern, name, reason):
    shown, named_so = (json.dumps(text, ensure_ascii=False) for text in (pattern, name))
    return (
        f"the beat pattern {shown} of the timeline {named_so}"
        f" isn't a valid pattern: {reason}"
    )


def a_file_with_pattern(pattern, name):
    content = copy.deepcopy(make_broken.base())
    content["timelines"][BEATS].update(beat_pattern=pattern, name=name)
    return json.dumps(content).encode("ascii")  # "\ud83d", as JSON can hold it


def a_document_with_pattern(pattern, name):
    doc = tla.loads(a_file())
    doc.timelines[BEATS].name = name
    doc.timelines[BEATS].attrs["beat_pattern"] = pattern
    return doc


def refused_by_the_writer(pattern, name, tmp_path):
    with pytest.raises(tla.BrokenRules) as refused:
        tla.write(tmp_path / "piece.tla", a_document_with_pattern(pattern, name))
    assert not (tmp_path / "piece.tla").exists()
    return refused.value


def refused_by_a_script(pattern, name):
    doc = build.new_script_document()
    build.set_media_length(doc, 60.0)
    with pytest.raises(ValueError) as refused:
        build.add_timeline(doc, "beat", name, beat_pattern=pattern)
    assert doc.timelines == {}
    return str(refused.value)


class TestOneTextForABadBeatPattern:
    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("pattern, reason", REFUSED_PATTERNS.items())
    def test_the_check_gives_it(self, pattern, reason, name):
        assert rules.beat_pattern(pattern, timeline_name=name) == (
            False,
            bad_pattern_text(pattern, name, reason),
        )

    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("pattern, reason", REFUSED_PATTERNS.items())
    def test_the_writer_refuses_one_with_it(self, pattern, reason, name, tmp_path):
        text = bad_pattern_text(pattern, name, reason)
        refused = refused_by_the_writer(pattern, name, tmp_path)
        assert [(p.place, p.message, p.reason) for p in refused.problems] == [
            (f"/timelines/{BEATS}/beat_pattern", text, text)
        ]
        line = refused.problems[0].line
        assert str(refused) == f"piece.tla: nothing was written: line {line}: {text}"

    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("pattern, reason", REFUSED_PATTERNS.items())
    def test_the_reader_warns_with_it(self, pattern, reason, name):
        text = bad_pattern_text(pattern, name, reason)
        doc = tla.loads(a_file_with_pattern(pattern, name))
        assert [(w.message, w.reason) for w in doc.warnings] == [(text, text)]
        assert [(p.code, p.reason) for p in doc.read_problems] == [
            ("bad_beat_pattern", text)
        ]

    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("pattern, reason", REFUSED_PATTERNS.items())
    def test_a_script_is_refused_with_it(self, pattern, reason, name):
        text = bad_pattern_text(pattern, name, reason)
        assert refused_by_a_script(pattern, name) == text

    # The writer writes text in NFC, and a message shows a lone surrogate as its
    # escape, so that it can be printed. A character of the pattern that can't be
    # seen is JSON's escape, in the pattern and in the reason
    # (TimeLineAnnotator/project-management#680, 2b).
    @pytest.mark.parametrize(
        "pattern, name, text",
        [
            (
                "é",
                "Beats",
                'the beat pattern "é" of the timeline "Beats" isn\'t a valid'
                " pattern: Unexpected 'é'.",
            ),
            (
                "0",
                "Bässe",
                'the beat pattern "0" of the timeline "Bässe" isn\'t a valid'
                " pattern: Bar lengths must be at least 1.",
            ),
            (
                "\ud83d",
                "Beats",
                'the beat pattern "\\ud83d" of the timeline "Beats" isn\'t a valid'
                ' pattern: Unexpected "\\ud83d".',
            ),
            (
                "0",
                "Tune \ud83d",
                'the beat pattern "0" of the timeline "Tune \\ud83d" isn\'t a valid'
                " pattern: Bar lengths must be at least 1.",
            ),
            (
                "\x00",
                "Beats",
                'the beat pattern "\\u0000" of the timeline "Beats" isn\'t a valid'
                ' pattern: Unexpected "\\u0000".',
            ),
            (
                "4 \u200b",
                "Beats",
                'the beat pattern "4 \\u200b" of the timeline "Beats" isn\'t a valid'
                ' pattern: Unexpected "\\u200b".',
            ),
            (
                "4\ufe0f\u20e3",
                "Beats",
                'the beat pattern "4\\ufe0f\\u20e3" of the timeline "Beats" isn\'t a'
                ' valid pattern: Unexpected "\\ufe0f".',
            ),
            (
                "\U000e0100",
                "Beats",
                'the beat pattern "\\udb40\\udd00" of the timeline "Beats" isn\'t a'
                ' valid pattern: Unexpected "\\udb40\\udd00".',
            ),
            (
                "4\u00a0x",
                "Beats",
                'the beat pattern "4\u00a0x" of the timeline "Beats" isn\'t a valid'
                " pattern: Unexpected 'x'.",
            ),
            (
                "0",
                "Tune\u200b",
                'the beat pattern "0" of the timeline "Tune\u200b" isn\'t a valid'
                " pattern: Bar lengths must be at least 1.",
            ),
        ],
        ids=[
            "a pattern not in NFC",
            "a name not in NFC",
            "a lone surrogate in the pattern",
            "a lone surrogate in the name",
            "a control character",
            "a zero-width space",
            "a keycap, with a variation selector",
            "a character past U+FFFF that can't be seen",
            "a no-break space, which separates bars",
            "a character that can't be seen in the name",
        ],
    )
    def test_however_the_pattern_and_the_name_are_spelled(
        self, pattern, name, text, tmp_path
    ):
        refused = refused_by_the_writer(pattern, name, tmp_path)
        assert [p.message for p in refused.problems] == [text]
        doc = tla.loads(a_file_with_pattern(pattern, name))
        assert [w.message for w in doc.warnings] == [text]
        assert [p.reason for p in doc.read_problems] == [text]
        assert rules.beat_pattern(pattern, timeline_name=name) == (False, text)
        assert refused_by_a_script(pattern, name) == text

    @pytest.mark.parametrize("pattern", KEPT_PATTERNS)
    def test_no_path_refuses_one_the_check_keeps(self, pattern, tmp_path):
        assert rules.beat_pattern(pattern, timeline_name="Beats") == rules.OK
        assert tla.loads(a_file_with_pattern(pattern, "Beats")).warnings == []
        path = tmp_path / "piece.tla"
        tla.write(path, a_document_with_pattern(pattern, "Beats"))
        read = tla.read(path)
        assert read.timelines[BEATS].attrs["beat_pattern"] == pattern
        assert read.warnings == []
        doc = build.new_script_document()
        build.set_media_length(doc, 60.0)
        added = build.add_timeline(doc, "beat", "Beats", beat_pattern=pattern)
        assert doc.timelines[added].attrs["beat_pattern"] == pattern

    def test_none_is_kept_by_the_check_and_written(self, tmp_path):
        assert rules.beat_pattern(None, timeline_name="Beats") == rules.OK
        path = tmp_path / "piece.tla"
        tla.write(path, a_document_with_pattern(None, "Beats"))
        assert tla.read(path).warnings == []


# Writing


class TestWriting:
    @pytest.mark.parametrize("change", [LEVEL_0, CROSSING])
    def test_a_file_written_back_unchanged_gives_the_same_bytes(self, change, tmp_path):
        data = a_file(change)
        path = tmp_path / "piece.tla"
        doc = tla.loads(data)
        warnings = list(doc.warnings)
        fingerprint = tla.write(path, doc)
        assert path.read_bytes() == data
        assert fingerprint == tla.fingerprint(path)
        assert doc.warnings == warnings
        assert tla.read(path).warnings == warnings

    def test_written_to_another_folder_its_problems_are_written_back(self, tmp_path):
        # Its paths are rebased (FR-033), which changes no component.
        def change(content):
            LEVEL_0(content)
            content["media"]["path"] = "piece.mp3"

        here = tmp_path / "here" / "piece.tla"
        here.parent.mkdir()
        here.write_bytes(a_file(change))
        there = tmp_path / "there" / "piece.tla"
        there.parent.mkdir()
        doc = tla.read(here)
        tla.write(there, doc)
        assert doc.media_path == "../here/piece.mp3"
        assert [w.message for w in tla.read(there).warnings] == [
            "Level can't be below 1. Got '0'"
        ]

    def test_a_change_to_the_component_that_breaks_a_rule_is_refused(self, tmp_path):
        data = a_file(LEVEL_0)
        doc = tla.loads(data)
        doc.timelines[FORM].components[FIRST].attrs["label"] = "A"
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        assert refused.value.path == path
        problems = refused.value.problems
        assert [(w.place, w.message) for w in problems] == [
            (component_place(FORM, FIRST), "Level can't be below 1. Got '0'")
        ]
        # The line in what would have been written.
        assert problems[0].line == line_of(writer.checked_bytes(doc), FIRST)

    @pytest.mark.parametrize("changed", [FIRST, SECOND])
    def test_a_change_to_either_of_two_that_cross_is_refused(self, changed, tmp_path):
        doc = tla.loads(a_file(CROSSING))
        doc.timelines[FORM].components[changed].attrs["label"] = "A"
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        problems = refused.value.problems
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert problems[0].message.startswith(OVERLAP)
        assert component_place(FORM, SECOND) in problems[0].message
        assert problems[0].other_ids == ((FORM, SECOND),)

    def test_a_refusal_gives_the_ids_of_the_others_it_names(self, tmp_path):
        # The first crosses the second and the third; only the third changed,
        # and the refusal names it alone.
        data = a_file(
            hierarchies(
                (FIRST, at_level(0.0, 2.0, 1)),
                (SECOND, at_level(1.0, 3.0, 1)),
                (THIRD, at_level(1.5, 4.0, 1)),
            )
        )
        doc = tla.loads(data)
        doc.timelines[FORM].components[THIRD].attrs["label"] = "A"
        first = refused(doc, tmp_path)[0]
        assert first.place == component_place(FORM, FIRST)
        assert component_place(FORM, SECOND) not in first.message
        assert first.other_ids == ((FORM, THIRD),)

    @pytest.mark.parametrize("index", range(12))
    def test_a_change_to_one_of_twelve_inside_a_hierarchy_is_refused(
        self, index, tmp_path
    ):
        # Whichever of the twelve it is, and not only the ten the hierarchy's
        # warning names: the other two are at odds with it all the same.
        doc = tla.loads(a_file(INSIDE_ONE))
        doc.timelines[FORM].components[INNER[index]].attrs["label"] = "A"
        problems = refused(doc, tmp_path)
        assert len(problems) == 1
        assert problems[0].message.startswith(OVERLAP)

    def test_a_refused_write_leaves_the_file_as_it_was(self, tmp_path):
        data = a_file(LEVEL_0)
        path = tmp_path / "piece.tla"
        path.write_bytes(data)
        doc = tla.read(path)
        doc.timelines[FORM].components[FIRST].attrs["end"] = 3.0
        kept = list(doc.read_problems)
        with pytest.raises(tla.BrokenRules):
            tla.write(path, doc)
        assert path.read_bytes() == data
        assert doc.read_problems == kept

    def test_broken_rules_come_before_the_file_is_looked_at(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[FORM].components[FIRST] = tla.Component(
            id=FIRST,
            kind="hierarchy",
            attrs=at_level(1.0, 3.0, 1),
        )
        path = tmp_path / "piece.tla"
        path.write_bytes(b"something else")
        with pytest.raises(tla.BrokenRules):
            tla.write(path, doc, expect=tla.ABSENT)
        assert path.read_bytes() == b"something else"

    @pytest.mark.parametrize(
        "edit",
        [
            lambda c: c.metadata.update(tags=["checked"]),
            lambda c: c.extra.update(unknown=1),
            lambda c: c.attrs.update(comments="a comment"),
        ],
    )
    def test_any_change_to_a_component_counts(self, edit, tmp_path):
        doc = tla.loads(a_file(LEVEL_0))
        edit(doc.timelines[FORM].components[FIRST])
        with pytest.raises(tla.BrokenRules):
            tla.write(tmp_path / "piece.tla", doc)

    def test_a_change_to_a_component_not_involved_is_written(self, tmp_path):
        doc = tla.loads(a_file(CROSSING))
        doc.timelines[CADENCES].components[CADENCE].attrs["label"] = "HC"
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        read = tla.read(path)
        assert read.timelines[CADENCES].components[CADENCE].attrs["label"] == "HC"
        assert [w.place for w in read.warnings] == [component_place(FORM, FIRST)]

    def test_a_new_component_at_a_problems_place_is_a_new_problem(self, tmp_path):
        # Another hierarchy crossing the first: its problem isn't one read.
        doc = tla.loads(a_file(CROSSING))
        doc.timelines[FORM].components[THIRD] = tla.Component(
            id=THIRD, kind="hierarchy", attrs=at_level(1.5, 4.0, 1)
        )
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        messages = [w.message for w in refused.value.problems]
        assert len(messages) == 2
        assert component_place(FORM, THIRD) in messages[0]
        assert component_place(FORM, SECOND) not in messages[0]
        assert component_place(FORM, THIRD) in messages[1]

    def test_every_new_problem_is_listed(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[FORM].components[SECTION].attrs["level"] = 0
        doc.timelines[CADENCES].components[CADENCE].attrs["time"] = -1.0
        doc.timelines[CADENCES].components[CADENCE].attrs["color"] = "notacolor"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        assert [w.message for w in refused.value.problems] == [
            "Level can't be below 1. Got '0'",
            "Time can't be negative. Got '-00:01.0'",
            "notacolor is not a valid color.",
        ]

    def test_once_fixed_it_writes_without_a_warning(self, tmp_path):
        doc = tla.loads(a_file(CROSSING))
        doc.timelines[FORM].components[SECOND].attrs["start"] = 2.0
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert tla.read(path).warnings == []

    def test_a_file_can_be_fixed_over_several_sessions(self, tmp_path):
        path = tmp_path / "piece.tla"
        path.write_bytes(
            a_file(
                together(
                    LEVEL_0,
                    markers((SECOND, {"time": 1.0}), (THIRD, {"time": 1.0})),
                )
            )
        )
        doc = tla.read(path)
        assert len(doc.warnings) == 2

        doc.timelines[CADENCES].components[THIRD].attrs["time"] = 2.0
        tla.write(path, doc)

        doc = tla.read(path)
        assert [w.place for w in doc.warnings] == [component_place(FORM, FIRST)]

        doc.timelines[FORM].components[FIRST].attrs["level"] = 1
        tla.write(path, doc)
        assert tla.read(path).warnings == []

    def test_taking_one_of_those_it_crosses_away_keeps_the_others(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1)),
                    (SECOND, at_level(1.0, 3.0, 1)),
                    (THIRD, at_level(1.5, 4.0, 1)),
                )
            )
        )
        del doc.timelines[FORM].components[THIRD]
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert [w.place for w in tla.read(path).warnings] == [
            component_place(FORM, FIRST)
        ]

    def test_a_problem_fixed_and_written_cant_come_back(self, tmp_path):
        # The document follows the file: the file no longer has the problem.
        doc = tla.loads(a_file(LEVEL_0))
        attrs = doc.timelines[FORM].components[FIRST].attrs
        path = tmp_path / "piece.tla"
        attrs["level"] = 1
        tla.write(path, doc)
        attrs["level"] = 0
        with pytest.raises(tla.BrokenRules):
            tla.write(path, doc)

    def test_a_problem_set_back_as_it_was_read_is_written(self, tmp_path):
        data = a_file(LEVEL_0)
        doc = tla.loads(data)
        attrs = doc.timelines[FORM].components[FIRST].attrs
        attrs["level"] = 1
        attrs["level"] = 0
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert path.read_bytes() == data

    def test_a_media_length_that_puts_a_time_beyond_it_is_a_new_problem(self, tmp_path):
        doc = tla.loads(
            a_file(together(with_media_length(60.0), markers((FIRST, {"time": 30.0}))))
        )
        doc.media_length = 20.0
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        assert [w.place for w in refused.value.problems][0] == component_place(
            CADENCES, FIRST
        )

    def test_a_document_made_in_memory_has_nothing_read_to_keep(self, tmp_path):
        doc = tla.new_document()
        form = tla.new_id()
        component = tla.new_id()
        doc.timelines[form] = tla.Timeline(
            id=form,
            kind="hierarchy",
            ordinal=1,
            attrs={"height": 60},
            components={
                component: tla.Component(
                    id=component, kind="hierarchy", attrs=at_level(0.0, 2.0, 0)
                )
            },
        )
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        assert refused.value.problems[0].place == component_place(form, component)

        doc.timelines[form].components[component].attrs["level"] = 1
        tla.write(path, doc)
        assert tla.read(path).warnings == []

    def test_an_integer_given_as_a_float_is_checked_as_written(self, tmp_path):
        # FR-051a: it is written as an integer, which keeps to the rules.
        doc = tla.loads(a_file())
        doc.timelines[FORM].components[SECTION].attrs["level"] = 2.0
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert tla.read(path).timelines[FORM].components[SECTION].attrs["level"] == 2

    def test_a_problem_given_as_a_float_is_the_problem_read(self, tmp_path):
        data = a_file(LEVEL_0)
        doc = tla.loads(data)
        doc.timelines[FORM].components[FIRST].attrs["level"] = 0.0
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert path.read_bytes() == data

    def test_canonical_bytes_doesnt_refuse(self):
        doc = tla.loads(a_file(LEVEL_0))
        doc.timelines[FORM].components[FIRST].attrs["end"] = 3.0
        tla.canonical_bytes(doc)
        writer.checked_bytes(doc)
        tla.fingerprint_of(doc)

    def test_copies_of_a_document_keep_what_was_read(self, tmp_path):
        data = a_file(LEVEL_0)
        doc = tla.loads(data)
        for copied in (copy.deepcopy(doc), dataclasses.replace(doc)):
            path = tmp_path / "piece.tla"
            tla.write(path, copied)
            assert path.read_bytes() == data


# What counts as a new problem: what is wrong, not how it reads (FR-054;
# TimeLineAnnotator/project-management#494). In the first class the component
# with the problem isn't touched, whatever a reason quotes or a place was.

BASS = {"id": "bbbbbb", "name": "Bass", "color": "notacolor"}
TUNE = {"id": "cccccc", "name": "Tune"}


def ranges(*components, rows=None):
    """A change: the Texture timeline holds these ranges, given as (id,
    attributes), on the row `ROW` unless they say otherwise, and has `rows`."""

    def change(content):
        timeline = content["timelines"][TEXTURE]
        timeline["components"] = {
            key: {"kind": "RANGE", "row_id": ROW, **attrs} for key, attrs in components
        }
        if rows is not None:
            timeline["rows"] = copy.deepcopy(rows)

    return change


def a_range(start, end, **attrs):
    return {"start": start, "end": end, **attrs}


def beats(*components):
    def change(content):
        content["timelines"][BEATS]["components"].update(
            {key: {"kind": "BEAT", **attrs} for key, attrs in components}
        )

    return change


def written(doc, tmp_path):
    path = tmp_path / "piece.tla"
    tla.write(path, doc)
    return path


def refused(doc, tmp_path):
    """The problems `write` refuses `doc` for, and nothing written."""
    path = tmp_path / "piece.tla"
    with pytest.raises(tla.BrokenRules) as error:
        tla.write(path, doc)
    assert not path.exists()
    return error.value.problems


PAST_THE_END = {
    "marker": (CADENCES, markers((FIRST, {"time": 150.0}))),
    "beat": (BEATS, beats((FIRST, {"time": 150.0}))),
    "hierarchy": (FORM, hierarchies((FIRST, at_level(140.0, 150.0, 1)))),
    "range": (TEXTURE, ranges((FIRST, a_range(140.0, 150.0)))),
}
A_MARKER_PAST_THE_END = together(with_media_length(100.0), PAST_THE_END["marker"][1])
A_GROUP = [make_id(300 + n) for n in range(20)]


def a_group(size):
    """A change: `size` markers at one time, in id order."""
    return markers(*((key, {"time": 5.0}) for key in A_GROUP[:size]))


class TestAnEditElsewhereIsNoNewProblem:
    def test_a_timeline_renamed_keeps_its_beat_pattern(self, tmp_path):
        doc = tla.loads(a_file(TestBeatPattern.with_pattern("x y")))
        doc.timelines[BEATS].name = "Renamed"
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[BEATS].name == "Renamed"
        assert read.timelines[BEATS].attrs["beat_pattern"] == "x y"
        assert [w.message for w in read.warnings] == [
            'the beat pattern "x y" of the timeline "Renamed" isn\'t a valid pattern:'
            " Unexpected 'x'."
        ]

    @pytest.mark.parametrize(
        "edit",
        [
            lambda rows: rows.insert(0, dict(TUNE)),
            lambda rows: rows.pop(0),
            lambda rows: rows.reverse(),
        ],
        ids=["a good row inserted first", "row 0 deleted", "the rows reversed"],
    )
    def test_a_row_keeps_its_problem_wherever_it_moves(self, edit, tmp_path):
        rows = [{"id": ROW, "name": "Melody"}, BASS]
        doc = tla.loads(a_file(ranges(rows=rows)))
        assert [w.place for w in doc.warnings] == [f"/timelines/{TEXTURE}/rows/1"]
        kept = doc.timelines[TEXTURE].attrs["rows"]
        edit(kept)
        read = tla.read(written(doc, tmp_path))
        index = [row["id"] for row in kept].index(BASS["id"])
        assert [(w.place, w.message) for w in read.warnings] == [
            (f"/timelines/{TEXTURE}/rows/{index}", "notacolor is not a valid color.")
        ]

    def test_a_range_between_a_join_can_be_deleted(self, tmp_path):
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=THIRD)),
                    (SECOND, a_range(3.0, 3.5)),
                    (THIRD, a_range(5.0, 6.0)),
                )
            )
        )
        assert SECOND in doc.warnings[0].message
        del doc.timelines[TEXTURE].components[SECOND]
        read = tla.read(written(doc, tmp_path))
        assert [w.place for w in read.warnings] == [component_place(TEXTURE, FIRST)]
        assert "starts at 5.0" in read.warnings[0].message

    def test_a_range_between_a_join_can_change(self, tmp_path):
        # TimeLineAnnotator/project-management#496, point 2, option A. The
        # problem is between the range and the one it joins, in `joined_right`.
        # What the reason quotes of the next range is how it reads.
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=THIRD)),
                    (SECOND, a_range(3.0, 3.5)),
                    (THIRD, a_range(5.0, 6.0)),
                )
            )
        )
        doc.timelines[TEXTURE].components[SECOND].attrs["start"] = 3.2
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[TEXTURE].components[SECOND].attrs["start"] == 3.2
        assert [w.place for w in read.warnings] == [component_place(TEXTURE, FIRST)]

    def test_a_good_range_can_be_added_after_a_backward_join(self, tmp_path):
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0)),
                    (SECOND, a_range(5.0, 6.0, joined_right=FIRST)),
                )
            )
        )
        assert "last range of row" in doc.warnings[0].message
        doc.timelines[TEXTURE].components[THIRD] = tla.Component(
            id=THIRD, kind="range", attrs={**a_range(8.0, 9.0), "row_id": ROW}
        )
        read = tla.read(written(doc, tmp_path))
        assert [w.place for w in read.warnings] == [component_place(TEXTURE, SECOND)]
        assert "starts at 8.0" in read.warnings[0].message

    def test_a_row_renamed_keeps_a_join_on_it(self, tmp_path):
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=SECOND)),
                    (SECOND, a_range(3.0, 4.0)),
                )
            )
        )
        assert "row 'Melody'" in doc.warnings[0].message
        doc.timelines[TEXTURE].attrs["rows"][0]["name"] = "Tune"
        read = tla.read(written(doc, tmp_path))
        assert "row 'Tune'" in read.warnings[0].message

    @pytest.mark.parametrize("kind", PAST_THE_END)
    @pytest.mark.parametrize("length", [120.0, 130.5, 90.0, 100.01])
    def test_a_time_past_the_end_stays_with_a_new_length(self, kind, length, tmp_path):
        timeline, change = PAST_THE_END[kind]
        doc = tla.loads(a_file(together(with_media_length(100.0), change)))
        assert len(doc.warnings) == 1
        doc.media_length = length
        read = tla.read(written(doc, tmp_path))
        assert read.media_length == length
        assert [w.place for w in read.warnings] == [component_place(timeline, FIRST)]

    def test_a_length_past_it_fixes_the_problem(self, tmp_path):
        doc = tla.loads(a_file(A_MARKER_PAST_THE_END))
        doc.media_length = 200.0
        assert tla.read(written(doc, tmp_path)).warnings == []

    def test_a_hierarchy_past_the_end_by_its_start_or_its_end_is_one_problem(
        self, tmp_path
    ):
        # At 100 its end is past it, and at 85 its start, which the reasons say.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(90.0, 110.0, 1))),
                )
            )
        )
        assert doc.warnings[0].message.startswith("End time")
        doc.media_length = 85.0
        read = tla.read(written(doc, tmp_path))
        assert read.warnings[0].message.startswith("Start time")

    @pytest.mark.parametrize("kind", PAST_THE_END)
    def test_a_length_first_learned_is_no_new_problem(self, kind, tmp_path):
        # With no length, a time isn't compared with any: it had this problem
        # all along, for all the reader could tell.
        timeline, change = PAST_THE_END[kind]
        doc = tla.loads(a_file(change))
        assert doc.warnings == []
        doc.media_length = 100.0
        read = tla.read(written(doc, tmp_path))
        assert [w.place for w in read.warnings] == [component_place(timeline, FIRST)]

    def test_a_length_first_learned_after_a_write_is_no_new_problem(self, tmp_path):
        doc = tla.loads(a_file(PAST_THE_END["marker"][1]))
        written(doc, tmp_path)
        doc.media_length = 100.0
        written(doc, tmp_path)

    @pytest.mark.parametrize("size", [11, 12, 13, 20])
    def test_any_of_a_group_at_one_time_can_be_deleted(self, size, tmp_path):
        data = a_file(a_group(size))
        for gone in A_GROUP[:size]:
            doc = tla.loads(data)
            del doc.timelines[CADENCES].components[gone]
            written(doc, tmp_path)

    @pytest.mark.parametrize("size", [11, 12, 13, 20])
    def test_any_of_a_group_at_one_time_can_be_moved_away(self, size, tmp_path):
        data = a_file(a_group(size))
        for moved in A_GROUP[:size]:
            doc = tla.loads(data)
            doc.timelines[CADENCES].components[moved].attrs["time"] = 7.0
            written(doc, tmp_path)

    def test_several_of_a_group_can_be_deleted_over_several_sessions(self, tmp_path):
        doc = tla.loads(a_file(a_group(13)))
        for gone in A_GROUP[:11]:
            del doc.timelines[CADENCES].components[gone]
            written(doc, tmp_path)
        assert len(tla.read(tmp_path / "piece.tla").warnings) == 1

    def test_a_warning_still_names_ten_others_at_most(self):
        first = tla.loads(a_file(a_group(13))).warnings[0].message
        assert first.endswith("; and 2 more)")
        assert first.count("/components/") == 10


class TestStillANewProblem:
    @pytest.mark.parametrize(
        "attrs, message",
        [
            ({"time": -1.0}, "Time can't be negative. Got '-00:01.0'"),
            ({"time": 150.0}, "Time '02:30.0' is bigger than media time '01:40.0'"),
            ({"time": 5.0, "color": "bad"}, "bad is not a valid color."),
        ],
    )
    def test_a_new_problem_on_a_new_component(self, attrs, message, tmp_path):
        doc = tla.loads(a_file(with_media_length(100.0)))
        doc.timelines[CADENCES].components[FIRST] = tla.Component(
            id=FIRST, kind="marker", attrs=attrs
        )
        problems = refused(doc, tmp_path)
        assert [(w.place, w.message) for w in problems] == [
            (component_place(CADENCES, FIRST), message)
        ]

    def test_a_new_component_past_a_length_first_learned(self, tmp_path):
        doc = tla.loads(a_file())
        doc.media_length = 100.0
        doc.timelines[CADENCES].components[FIRST] = tla.Component(
            id=FIRST, kind="marker", attrs={"time": 150.0}
        )
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_a_new_component_past_the_end_beside_one_read_past_it(self, tmp_path):
        doc = tla.loads(a_file(A_MARKER_PAST_THE_END))
        doc.timelines[CADENCES].components[SECOND] = tla.Component(
            id=SECOND, kind="marker", attrs={"time": 160.0}
        )
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, SECOND)
        ]

    def test_a_new_component_in_a_group_at_one_time(self, tmp_path):
        doc = tla.loads(a_file(a_group(13)))
        doc.timelines[CADENCES].components[FIRST] = tla.Component(
            id=FIRST, kind="marker", attrs={"time": 5.0}
        )
        assert refused(doc, tmp_path)

    def test_a_beat_moved_onto_another(self, tmp_path):
        doc = tla.loads(a_file())
        assert doc.read_problems == []
        doc.timelines[BEATS].components[BEAT_2].attrs["time"] = 0.0
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(BEATS, BEAT_1)]
        assert problems[0].message.startswith(
            "There is already a beat component at the selected position."
        )

    def test_a_marker_moved_onto_one_of_two_at_one_time(self, tmp_path):
        doc = tla.loads(
            a_file(
                markers(
                    (FIRST, {"time": 1.0}),
                    (SECOND, {"time": 1.0}),
                    (THIRD, {"time": 2.0}),
                )
            )
        )
        doc.timelines[CADENCES].components[THIRD].attrs["time"] = 1.0
        message = refused(doc, tmp_path)[0].message
        assert component_place(CADENCES, THIRD) in message
        assert component_place(CADENCES, SECOND) not in message

    def test_a_component_changed_breaks_a_rule_it_didnt_break(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[CADENCES].components[CADENCE].attrs["time"] = -1.0
        assert [w.message for w in refused(doc, tmp_path)] == [
            "Time can't be negative. Got '-00:01.0'"
        ]

    def test_a_component_with_a_problem_changed_breaks_another_rule(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0))
        doc.timelines[FORM].components[FIRST].attrs["end"] = -1.0
        assert "End time '-1.0' should be bigger than start time '0.0'" in [
            w.message for w in refused(doc, tmp_path)
        ]

    def test_a_component_with_a_problem_changed_keeps_it(self, tmp_path):
        # FR-054, for a caller that doesn't call tla.keep_read_problems
        # (TimeLineAnnotator/project-management#439).
        doc = tla.loads(a_file(A_MARKER_PAST_THE_END))
        doc.timelines[CADENCES].components[FIRST].attrs["label"] = "A"
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_a_component_changed_past_a_new_length(self, tmp_path):
        doc = tla.loads(a_file(A_MARKER_PAST_THE_END))
        doc.media_length = 120.0
        doc.timelines[CADENCES].components[FIRST].attrs["label"] = "A"
        assert refused(doc, tmp_path)

    @pytest.mark.parametrize(
        "edit",
        [lambda attrs: attrs.update(time=160.0), lambda attrs: attrs.update(label="A")],
        ids=["moved", "labelled"],
    )
    def test_a_component_changed_past_a_length_first_learned(self, edit, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 150.0}))))
        doc.media_length = 100.0
        edit(doc.timelines[CADENCES].components[FIRST].attrs)
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_a_range_joined_to_one_that_moved(self, tmp_path):
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=SECOND)),
                    (SECOND, a_range(3.0, 4.0)),
                )
            )
        )
        doc.timelines[TEXTURE].components[SECOND].attrs["start"] = 3.5
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(TEXTURE, FIRST)]
        assert "starts at 3.5" in problems[0].message

    def test_a_range_joined_to_one_that_changed(self, tmp_path):
        # TimeLineAnnotator/project-management#496, point 2, option A: TiLiA
        # checks this with the edit (WP6), and the core stays as it is.
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=THIRD)),
                    (SECOND, a_range(3.0, 3.5)),
                    (THIRD, a_range(5.0, 6.0)),
                )
            )
        )
        doc.timelines[TEXTURE].components[THIRD].attrs["label"] = "A"
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(TEXTURE, FIRST)]
        # As the rule names them: what comes next in its row.
        assert component_place(TEXTURE, SECOND) in problems[0].message
        assert component_place(TEXTURE, THIRD) not in problems[0].message

    @pytest.mark.parametrize(
        "read_with, length, time, reason",
        [
            (
                100.0,
                20.0,
                50.0,
                "Time '00:50.0' is bigger than media time '00:20.0'",
            ),
            (
                -5.0,
                100.0,
                150.0,
                "Time '02:30.0' is bigger than media time '01:40.0'",
            ),
        ],
        ids=["a shorter length", "a length after one that wasn't"],
    )
    def test_a_length_that_puts_an_unchanged_marker_past_it_for_the_first_time(
        self, read_with, length, time, reason, tmp_path
    ):
        # TimeLineAnnotator/project-management#496, point 1, option B. What the
        # file came with kept to its length, so there is no code to stay the same.
        doc = tla.loads(
            a_file(
                together(with_media_length(read_with), markers((FIRST, {"time": time})))
            )
        )
        place = component_place(CADENCES, FIRST)
        assert place not in [problem.place for problem in doc.read_problems]
        doc.media_length = length
        problems = refused(doc, tmp_path)
        assert [(w.place, w.message) for w in problems] == [(place, reason)]

    def test_an_unchanged_component_goes_past_a_length_it_was_read_within(
        self, tmp_path
    ):
        # Its level is what it was read with. Being past the end isn't.
        level_0 = hierarchies((FIRST, at_level(0.0, 5.0, 0)))
        doc = tla.loads(a_file(together(with_media_length(100.0), level_0)))
        assert len(doc.read_problems) == 1
        doc.media_length = 3.0
        problems = refused(doc, tmp_path)
        assert [(w.place, w.message) for w in problems] == [
            (
                component_place(FORM, FIRST),
                "End time '5.0' is bigger than media time '3.0'",
            )
        ]

    def test_an_unchanged_component_breaks_a_rule_it_wasnt_read_with(self, tmp_path):
        # Its color is what it was read with. Its join is new, for a range added
        # before the next.
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=THIRD, color="notacolor")),
                    (THIRD, a_range(1.0, 2.0)),
                )
            )
        )
        assert len(doc.read_problems) == 1
        doc.timelines[TEXTURE].components[SECOND] = tla.Component(
            id=SECOND, kind="range", attrs={**a_range(0.5, 0.7), "row_id": ROW}
        )
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(TEXTURE, FIRST)]
        assert problems[0].message.startswith("joined_with_next=true")

    def test_a_range_added_before_the_next_breaks_a_join_read_whole(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[TEXTURE].components[FIRST] = tla.Component(
            id=FIRST, kind="range", attrs={**a_range(0.5, 0.7), "row_id": ROW}
        )
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(TEXTURE, MELODY_1)
        ]

    def test_two_at_one_time_both_moved_to_another(self, tmp_path):
        doc = tla.loads(
            a_file(markers((FIRST, {"time": 1.0}), (SECOND, {"time": 1.0})))
        )
        components = doc.timelines[CADENCES].components
        components[FIRST].attrs["time"] = components[SECOND].attrs["time"] = 2.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_two_that_cross_and_one_changed_to_lie_at_the_same_place(self, tmp_path):
        doc = tla.loads(a_file(CROSSING))
        attrs = doc.timelines[FORM].components[SECOND].attrs
        attrs["start"], attrs["end"] = 0.0, 2.0
        messages = [w.message for w in refused(doc, tmp_path)]
        assert any(
            message.startswith("There is already a hierarchy component")
            for message in messages
        )

    def test_a_kind_changed_and_all_else_the_same(self, music21, tmp_path):
        doc = tla.loads(a_file(harmony_timeline((FIRST, harmony(-1.0)))))
        assert len(doc.read_problems) == 1
        doc.timelines[HARMONIES].components[FIRST] = tla.Component(
            id=FIRST, kind="mode", attrs={"time": -1.0}
        )
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(HARMONIES, FIRST)
        ]

    def test_a_row_with_a_problem_changed(self, tmp_path):
        doc = tla.loads(a_file(ranges(rows=[{"id": ROW, "name": "Melody"}, BASS])))
        doc.timelines[TEXTURE].attrs["rows"][1]["name"] = "Low"
        assert [w.message for w in refused(doc, tmp_path)] == [
            "notacolor is not a valid color."
        ]

    def test_a_new_row_with_a_problem(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[TEXTURE].attrs["rows"].append(dict(BASS))
        assert [w.place for w in refused(doc, tmp_path)] == [
            f"/timelines/{TEXTURE}/rows/1"
        ]

    def test_a_refused_row_is_named_where_it_is_now(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[TEXTURE].attrs["rows"].insert(0, dict(BASS))
        assert [w.place for w in refused(doc, tmp_path)] == [
            f"/timelines/{TEXTURE}/rows/0"
        ]


class TestWithNoLengthRead:
    """Every component's state is kept for a length given later, but only then."""

    def test_each_component_the_rules_cover_is_kept(self):
        def change(content):
            content["timelines"][CADENCES]["components"][FIRST] = {"kind": "FUTURE"}

        kept = tla.loads(a_file(change)).read_unmeasured
        assert component_place(CADENCES, CADENCE) in kept
        assert component_place(BEATS, BEAT_1) in kept
        assert component_place(CADENCES, FIRST) not in kept

    def test_none_is_kept_with_a_length(self):
        assert tla.loads(a_file(with_media_length(100.0))).read_unmeasured == {}

    def test_none_is_kept_in_quarters(self):
        def change(content):
            content["time_unit"] = "quarters"

        assert tla.loads(a_file(change)).read_unmeasured == {}

    def test_none_is_kept_once_it_is_written_with_a_length(self, tmp_path):
        doc = tla.loads(a_file())
        assert doc.read_unmeasured != {}
        doc.media_length = 100.0
        written(doc, tmp_path)
        assert doc.read_unmeasured == {}

    def test_what_is_kept_follows_the_file_while_it_has_no_length(self, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 1.5}))))
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 150.0
        written(doc, tmp_path)
        doc.media_length = 100.0
        written(doc, tmp_path)


class TestStatesMadeWhenAWriteNeedsThem:
    """A document read with no media length makes its components' states only for
    a write that finds a time past the end, and makes them from what was read, so
    that what a write refuses is what it would have refused had they been kept."""

    @pytest.fixture
    def made(self, monkeypatch):
        """How many times the states of a whole document were made."""
        calls = []
        make = problems.unmeasured

        def counted(document):
            calls.append(document)
            return make(document)

        monkeypatch.setattr(problems, "unmeasured", counted)
        return calls

    def test_a_read_makes_none(self, made):
        doc = tla.loads(a_file(PAST_THE_END["marker"][1]))
        assert doc.warnings == []
        assert made == []

    def test_a_write_with_nothing_past_the_end_makes_none(self, made, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 50.0}))))
        written(doc, tmp_path)  # with no length
        doc.media_length = 100.0
        written(doc, tmp_path)
        assert made == []

    def test_a_write_with_a_time_past_the_end_makes_them_once(self, made, tmp_path):
        doc = tla.loads(
            a_file(markers((FIRST, {"time": 150.0}), (SECOND, {"time": 160.0})))
        )
        doc.media_length = 100.0
        written(doc, tmp_path)
        assert len(made) == 1

    @pytest.mark.parametrize("kind", PAST_THE_END)
    def test_a_component_changed_since_it_was_read_is_a_new_problem(
        self, kind, tmp_path
    ):
        # By its state as it was read, not as it is when the states are made.
        timeline, change = PAST_THE_END[kind]
        doc = tla.loads(a_file(change))
        doc.timelines[timeline].components[FIRST].attrs["label"] = "changed"
        doc.media_length = 100.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(timeline, FIRST)
        ]

    def test_a_change_inside_a_value_is_a_new_problem(self, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, {"time": 150.0, "measure": {}}))))
        doc.timelines[BEATS].components[FIRST].attrs["measure"]["label"] = "changed"
        doc.media_length = 100.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(BEATS, FIRST)
        ]

    def test_the_time_moved_past_the_end_is_a_new_problem(self, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 50.0}))))
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 150.0
        doc.media_length = 100.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_only_the_changed_one_of_two_is_new(self, tmp_path):
        doc = tla.loads(
            a_file(markers((FIRST, {"time": 150.0}), (SECOND, {"time": 160.0})))
        )
        doc.timelines[CADENCES].components[SECOND].attrs["label"] = "changed"
        doc.media_length = 100.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, SECOND)
        ]

    def test_a_change_put_back_is_no_new_problem(self, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 150.0}))))
        attrs = doc.timelines[CADENCES].components[FIRST].attrs
        attrs["label"] = "changed"
        doc.media_length = 100.0
        refused(doc, tmp_path)
        del attrs["label"]
        written(doc, tmp_path)

    def test_a_float_read_as_an_integer_is_compared_as_it_was_read(self, tmp_path):
        # The check makes the level an integer: the states are made after it.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 1.0)))))
        doc.media_length = 100.0
        written(doc, tmp_path)

    @staticmethod
    def an_old_file():
        """A TiLiA 0.6 file with no media length, one hierarchy past the end of
        any length under 150."""
        content = json.loads(old_file({"start": 140.0, "end": 150.0, "level": 1}))
        content["media_metadata"] = {}
        return json.dumps(content, indent=2).encode("utf-8")

    def test_an_old_file_unchanged_is_no_new_problem(self, tmp_path):
        doc = tla.loads(self.an_old_file())
        assert doc.media_length is None
        doc.media_length = 100.0
        written(doc, tmp_path)

    def test_an_old_file_changed_since_it_was_read_is_a_new_problem(self, tmp_path):
        doc = tla.loads(self.an_old_file())
        form = next(iter(doc.timelines.values()))
        next(iter(form.components.values())).attrs["label"] = "changed"
        doc.media_length = 100.0
        assert len(refused(doc, tmp_path)) == 1

    def test_an_old_file_read_from_a_path_keeps_its_states(self, tmp_path):
        # Its paths are made relative to it, but its components don't change.
        path = tmp_path / "old.tla"
        path.write_bytes(self.an_old_file())
        doc = tla.read(path)
        doc.media_length = 100.0
        written(doc, tmp_path)

    def test_the_file_is_not_read_again(self, tmp_path):
        path = tmp_path / "piece.tla"
        path.write_bytes(a_file(markers((FIRST, {"time": 150.0}))))
        doc = tla.read(path)
        path.unlink()
        doc.media_length = 100.0
        written(doc, tmp_path)

    def test_what_replaced_the_file_is_not_what_was_read(self, tmp_path):
        path = tmp_path / "read.tla"
        path.write_bytes(a_file(markers((FIRST, {"time": 150.0}))))
        doc = tla.read(path)
        path.write_bytes(a_file(markers((FIRST, {"time": 170.0}))))
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 170.0
        doc.media_length = 100.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    def test_a_write_keeps_the_states_of_what_it_wrote(self, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 150.0}))))
        attrs = doc.timelines[CADENCES].components[FIRST].attrs
        attrs["label"] = "written"
        tla.write(tmp_path / "first.tla", doc)
        attrs["label"] = "changed since"
        doc.media_length = 100.0
        refused(doc, tmp_path)
        attrs["label"] = "written"
        written(doc, tmp_path)

    def test_the_states_are_what_was_read_whenever_they_are_looked_at(self):
        data = a_file(markers((FIRST, {"time": 150.0})))
        before = dict(tla.loads(data).read_unmeasured)
        doc = tla.loads(data)
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 1.0
        del doc.timelines[FORM]
        assert dict(doc.read_unmeasured) == before
        assert before[component_place(CADENCES, FIRST)]

    def test_they_read_copy_and_pickle_as_a_dict_does(self):
        data = a_file(markers((FIRST, {"time": 150.0})))
        states = tla.loads(data).read_unmeasured
        expected = dict(tla.loads(data).read_unmeasured)
        assert repr(states) == repr(expected)
        assert states == expected
        assert expected == states
        assert len(states) == len(expected)
        assert set(states) == set(expected)
        assert copy.deepcopy(states) == expected
        assert pickle.loads(pickle.dumps(states)) == expected

        doc = tla.loads(data)
        assert dataclasses.asdict(doc)["read_unmeasured"] == expected
        assert type(dataclasses.asdict(doc)["read_unmeasured"]) is dict

    def test_a_copy_made_before_they_are_looked_at_compares_as_read(self, tmp_path):
        doc = copy.deepcopy(tla.loads(a_file(markers((FIRST, {"time": 150.0})))))
        doc.timelines[CADENCES].components[FIRST].attrs["label"] = "changed"
        doc.media_length = 100.0
        refused(doc, tmp_path)

    def test_a_pickled_document_compares_as_read(self, tmp_path):
        data = a_file(markers((FIRST, {"time": 150.0})))
        doc = pickle.loads(pickle.dumps(tla.loads(data)))
        doc.timelines[CADENCES].components[FIRST].attrs["label"] = "changed"
        doc.media_length = 100.0
        refused(doc, tmp_path)
        doc = pickle.loads(pickle.dumps(tla.loads(data)))
        doc.media_length = 100.0
        written(doc, tmp_path)


class TestStatesMadeOnceForEveryone:
    """The states are made once, from the bytes as they were read: two threads may
    look at them at once, and a caller may change the buffer it read from."""

    def test_two_threads_looking_at_once_get_them_made_once(self, monkeypatch):
        components = [(make_id(1000 + n), {"time": 150.0}) for n in range(2000)]
        data = a_file(markers(*components))
        expected = dict(tla.loads(data).read_unmeasured)
        doc = tla.loads(data)
        calls = []
        make = problems.unmeasured

        def slow(document):
            calls.append(document)
            time.sleep(0.2)  # long enough for the other thread to look too
            return make(document)

        monkeypatch.setattr(problems, "unmeasured", slow)
        both = threading.Barrier(2)
        found, raised = [], []

        def look():
            both.wait()
            try:
                found.append((doc.read_unmeasured.get("x"), len(doc.read_unmeasured)))
            except Exception as error:
                raised.append(error)

        threads = [threading.Thread(target=look) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert raised == []
        assert found == [(None, len(expected))] * 2
        assert dict(doc.read_unmeasured) == expected
        assert len(calls) == 1

    def test_a_copy_or_a_pickle_reads_the_same_before_and_after_they_are_made(self):
        data = a_file(markers((FIRST, {"time": 150.0})))
        states = tla.loads(data).read_unmeasured
        expected = dict(tla.loads(data).read_unmeasured)
        assert copy.copy(states) == expected
        assert pickle.loads(pickle.dumps(states)) == expected
        assert copy.copy(states) == expected  # made by now
        assert pickle.loads(pickle.dumps(states)) == expected

    @staticmethod
    def a_buffer_changed_after_it_was_read(data, *, changed):
        buffer = bytearray(data)
        doc = tla.loads(buffer)
        buffer[:] = changed
        doc.media_length = 100.0
        return doc

    def test_a_buffer_changed_after_the_read_changes_nothing(self, tmp_path):
        doc = self.a_buffer_changed_after_it_was_read(
            a_file(markers((FIRST, {"time": 150.0}))),
            changed=a_file(markers((FIRST, {"time": 170.0}))),
        )
        written(doc, tmp_path)

    def test_an_old_files_buffer_changed_after_the_read_changes_nothing(self, tmp_path):
        old = TestStatesMadeWhenAWriteNeedsThem.an_old_file()
        changed = json.loads(old)
        component = changed["timelines"]["3"]["components"]["17"]
        component["end"] = 170.0
        doc = self.a_buffer_changed_after_it_was_read(
            old, changed=json.dumps(changed, indent=2).encode("utf-8")
        )
        written(doc, tmp_path)

    def test_a_buffer_changed_after_the_read_still_compares_what_was_read(
        self, tmp_path
    ):
        doc = self.a_buffer_changed_after_it_was_read(
            a_file(markers((FIRST, {"time": 150.0}))),
            changed=a_file(markers((FIRST, {"time": 170.0}))),
        )
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 170.0
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(CADENCES, FIRST)
        ]

    @pytest.mark.parametrize("old", [False, True], ids=["a file", "an old file"])
    def test_a_buffer_is_copied_once(self, old):
        # The states and the fingerprint are made from the same copy.
        if old:
            data = TestStatesMadeWhenAWriteNeedsThem.an_old_file()
        else:
            data = a_file(markers((FIRST, {"time": 150.0})))
        doc = tla.loads(bytearray(data))
        kept = doc.read_unmeasured._as_read.args[0]
        assert type(kept) is bytes
        assert kept == data
        assert doc._fingerprint._make.args[0] is kept


class TestALongIntegerWithNoLengthRead:
    """Every Python reads and writes an integer of fewer than 640 digits. A longer
    one may not read again, so the states of its file are made while it is read,
    as they have always been."""

    @pytest.fixture
    def limit(self):
        before = sys.get_int_max_str_digits()
        yield sys.set_int_max_str_digits
        sys.set_int_max_str_digits(before)

    @staticmethod
    def a_file_with(digits, length=None):
        """A marker past the end of a length under 150, and one holding an integer."""
        with_digits = {"time": 5.0, "unknown": "digits"}
        data = a_file(
            together(
                with_media_length(length),
                markers((FIRST, {"time": 150.0}), (SECOND, with_digits)),
            )
        ).decode("utf-8")
        return data.replace('"digits"', "1" * digits).encode("utf-8")

    @pytest.mark.parametrize("length", [None, 200.0], ids=["no length", "a length"])
    def test_one_a_write_would_refuse_is_refused_while_reading(self, limit, length):
        # Its fingerprint is made while it is read too, with a length or not.
        limit(0)
        with pytest.raises(ValueError, match="an integer too long to read back"):
            tla.loads(self.a_file_with(4301, length))

    def test_with_a_length_it_is_read(self, monkeypatch):
        calls = []
        make = problems.unmeasured
        monkeypatch.setattr(
            problems, "unmeasured", lambda doc: calls.append(doc) or make(doc)
        )
        doc = tla.loads(self.a_file_with(1000, length=200.0))
        assert doc.read_unmeasured == {}
        assert calls == []

    def test_under_the_usual_limit_it_is_refused_as_too_long(self):
        with pytest.raises(tla.UnreadableFile, match="too large"):
            tla.loads(self.a_file_with(4301))

    def test_a_limit_lowered_since_it_was_read_changes_nothing(self, limit, tmp_path):
        doc = tla.loads(self.a_file_with(1000))
        limit(640)
        del doc.timelines[CADENCES].components[SECOND]
        doc.media_length = 100.0
        written(doc, tmp_path)

    def test_a_limit_lowered_since_it_was_written_changes_nothing(
        self, limit, tmp_path
    ):
        # The states of what a write wrote are made as it writes.
        doc = tla.loads(self.a_file_with(1000))
        written(doc, tmp_path)
        limit(640)
        del doc.timelines[CADENCES].components[SECOND]
        doc.media_length = 100.0
        written(doc, tmp_path)

    @pytest.mark.parametrize(
        "change, searches",
        [
            (None, 1),
            (with_media_length(100.0), 0),
            (lambda content: content.update(time_unit="quarters"), 0),
        ],
        ids=["no length", "a length", "quarters"],
    )
    def test_a_write_searches_what_it_wrote_only_for_states_to_make(
        self, change, searches, monkeypatch, tmp_path
    ):
        doc = tla.loads(a_file(change))
        search = writer.has_long_integer
        found = []
        monkeypatch.setattr(
            writer, "has_long_integer", lambda data: found.append(data) or search(data)
        )
        written(doc, tmp_path)
        assert len(found) == searches

    @staticmethod
    def an_old_file_with(digits):
        """A TiLiA 0.6 file with no media length, a hierarchy past the end of a
        length under 150, and an integer."""
        content = json.loads(old_file({"start": 140.0, "end": 150.0, "level": 1}))
        content["media_metadata"] = {}
        content["count"] = "digits"
        data = json.dumps(content, indent=2)
        return data.replace('"digits"', "1" * digits).encode("utf-8")

    @pytest.mark.parametrize("old", [False, True], ids=["a file", "an old file"])
    def test_its_states_and_fingerprint_are_made_while_reading(self, old, monkeypatch):
        # Both from one look for a long integer.
        made = []

        def counted(module, name):
            make = getattr(module, name)

            def count(*args, **kwargs):
                made.append(name)
                return make(*args, **kwargs)

            monkeypatch.setattr(module, name, count)

        counted(reader, "has_long_integer")
        counted(writer, "_fingerprint_of_bytes")
        counted(problems, "unmeasured")
        with_digits = self.an_old_file_with if old else self.a_file_with
        tla.loads(with_digits(640))
        assert made == ["has_long_integer", "_fingerprint_of_bytes", "unmeasured"]
        made.clear()
        tla.loads(with_digits(639))
        assert made == ["has_long_integer"]


class TestWhatIsComparedIsWhatIsWritten:
    """What the writer leaves out of what it writes isn't a change."""

    @pytest.mark.parametrize(
        "mark",
        [
            {"metadata": {}},
            {"metadata": {}, "force_display": False, "source": None},
            {"metadata": None},
            {"force_display": False},
        ],
    )
    @pytest.mark.parametrize(
        "time", [150.0, 1.0], ids=["past the end", "with another at one time"]
    )
    def test_a_measure_mark_with_what_is_left_out(self, mark, time, tmp_path):
        def change(content):
            content["media"]["length"] = 100.0
            content["timelines"][BEATS]["components"][FIRST] = {
                "kind": "BEAT",
                "time": time,
                "measure": mark,
            }

        doc = tla.loads(a_file(change))
        assert len(doc.read_problems) == 1
        again = tla.read(written(doc, tmp_path))
        assert len(again.read_problems) == 1
        written(again, tmp_path)

    def test_a_row_with_what_is_left_out(self, tmp_path):
        rows = [{"id": ROW, "name": "Melody"}, {**BASS, "height": None}]
        doc = tla.loads(a_file(ranges(rows=rows)))
        assert len(doc.read_problems) == 1
        written(doc, tmp_path)

    def test_an_empty_mark_on_the_other_of_two_at_one_time(self, tmp_path):
        def change(content):
            components = content["timelines"][BEATS]["components"]
            components[BEAT_1]["measure"] = {"metadata": {}}
            components[BEAT_2]["time"] = 0.0

        written(tla.loads(a_file(change)), tmp_path)

    def test_with_no_length_it_is_compared_as_written_too(self, tmp_path):
        def change(content):
            content["timelines"][BEATS]["components"][FIRST] = {
                "kind": "BEAT",
                "time": 150.0,
                "measure": {"metadata": {}},
            }

        doc = tla.loads(a_file(change))
        doc.media_length = 100.0
        written(doc, tmp_path)


def into_cadences(component):
    """A document with `component`, of id `FIRST`, in its marker timeline."""
    doc = tla.loads(a_file())
    doc.timelines[CADENCES].components[FIRST] = component
    return doc


def a_hierarchy(**keys):
    return tla.Component(
        id=FIRST, kind="hierarchy", attrs={"start": 5.0, "end": 1.0, "level": 0}, **keys
    )


class TestAKnownKindInAnotherTimeline:
    # What the reader makes of it, from its first write (FR-054;
    # TimeLineAnnotator/project-management#496, point 3, option A): kept key for
    # key, in code-point order, as one of a kind the core doesn't know, to which
    # no rule applies. So a read and a second write change no byte.

    EVERY_SHAPE = {
        "the example": lambda: a_hierarchy(),
        "at its kind's defaults": lambda: tla.Component(
            id=FIRST,
            kind="hierarchy",
            attrs={"start": 5.0, "end": 1.0, "level": 1, "label": "", "comments": ""},
        ),
        "with None": lambda: tla.Component(
            id=FIRST,
            kind="hierarchy",
            attrs={"start": 1.0, "end": 5.0, "level": 1, "label": None},
        ),
        "with metadata": lambda: a_hierarchy(metadata={"z": "1", "a": "2"}),
        "with empty metadata": lambda: a_hierarchy(metadata={}),
        "with a key of its own": lambda: a_hierarchy(extra={"zz": 1, "aa": 2}),
        "a beat with its mark": lambda: tla.Component(
            id=FIRST,
            kind="beat",
            attrs={"time": 5.0, "measure": {"number": -1, "label": "", "metadata": {}}},
        ),
        "a legacy score's": lambda: tla.Component(
            id=FIRST, kind="clef", attrs={"line_number": 2, "step": 0, "octave": 0}
        ),
    }
    every_shape = pytest.mark.parametrize(
        "component", EVERY_SHAPE.values(), ids=EVERY_SHAPE.keys()
    )

    def test_it_is_written_and_reads_back_kept_as_it_is(self, tmp_path):
        read = tla.read(written(into_cadences(a_hierarchy()), tmp_path))
        kept = read.timelines[CADENCES].components[FIRST]
        assert kept.kind == tla.UnknownKind("HIERARCHY")
        assert kept.extra == {"start": 5.0, "end": 1.0, "level": 0}
        assert read.read_problems == []
        assert [w.place for w in read.warnings] == [component_place(CADENCES, FIRST)]
        assert "it is kept as it is" in read.warnings[0].message

    def test_its_first_write_is_in_code_point_order(self, tmp_path):
        content = json.loads(
            written(into_cadences(a_hierarchy()), tmp_path).read_bytes()
        )
        assert list(content["timelines"][CADENCES]["components"][FIRST].items()) == [
            ("kind", "HIERARCHY"),
            ("end", 1.0),
            ("level", 0),
            ("start", 5.0),
        ]

    def test_its_first_write_has_every_key(self, tmp_path):
        # In a timeline that holds hierarchies, its empty label and comments
        # are left out.
        component = self.EVERY_SHAPE["at its kind's defaults"]()
        content = json.loads(written(into_cadences(component), tmp_path).read_bytes())
        assert list(content["timelines"][CADENCES]["components"][FIRST]) == [
            "kind",
            "comments",
            "end",
            "label",
            "level",
            "start",
        ]

    def test_its_metadata_comes_after_its_kind(self, tmp_path):
        component = a_hierarchy(metadata={"z": "1"})
        content = json.loads(written(into_cadences(component), tmp_path).read_bytes())
        assert list(content["timelines"][CADENCES]["components"][FIRST]) == [
            "kind",
            "metadata",
            "end",
            "level",
            "start",
        ]

    @every_shape
    def test_a_read_and_a_second_write_change_no_byte(self, component, tmp_path):
        path = written(into_cadences(component()), tmp_path)
        data = path.read_bytes()
        tla.write(path, tla.read(path))
        assert path.read_bytes() == data

    @every_shape
    def test_what_write_gives_is_the_fingerprint_of_the_file(self, component, tmp_path):
        path = tmp_path / "piece.tla"
        doc = into_cadences(component())
        given = tla.write(path, doc)
        assert given == tla.fingerprint(path)
        assert given == tla.fingerprint_of(doc)
        assert given == tla.fingerprint_of(tla.read(path))

    @every_shape
    def test_a_write_expecting_that_fingerprint_goes_through(self, component, tmp_path):
        path = tmp_path / "piece.tla"
        doc = into_cadences(component())
        first = tla.write(path, doc)
        assert tla.write(path, tla.read(path), expect=first) == first
        assert tla.write(path, doc, expect=first) == first

    def test_a_float_for_an_integer_elsewhere_keeps_its_bytes(self):
        # That has the document read again to be written: the same bytes either way.
        doc = into_cadences(a_hierarchy())
        data = tla.canonical_bytes(doc)
        doc.timelines[BEATS].ordinal = float(doc.timelines[BEATS].ordinal)
        assert tla.canonical_bytes(doc) == data

    def test_one_moved_there_keeps_what_the_reader_filled_in(self, tmp_path):
        doc = tla.loads(a_file())
        moved = doc.timelines[CADENCES].components.pop(CADENCE)
        doc.timelines[FORM].components[CADENCE] = moved
        path = written(doc, tmp_path)
        data = path.read_bytes()
        kept = json.loads(data)["timelines"][FORM]["components"][CADENCE]
        assert list(kept)[:2] == ["kind", "color"]
        assert kept["label"] == "PAC"
        assert kept["comments"] == ""
        tla.write(path, tla.read(path))
        assert path.read_bytes() == data

    def test_a_kind_its_timeline_holds_is_in_its_kinds_order(self, tmp_path):
        doc = tla.loads(a_file(hierarchies()))
        doc.timelines[FORM].components[FIRST] = tla.Component(
            id=FIRST,
            kind="hierarchy",
            attrs={"end": 5.0, "start": 1.0, "level": 1, "label": ""},
        )
        content = json.loads(written(doc, tmp_path).read_bytes())
        assert list(content["timelines"][FORM]["components"][FIRST]) == [
            "kind",
            "start",
            "end",
            "level",
        ]

    def test_a_timeline_of_a_kind_the_core_doesnt_know_holds_no_known_kind(
        self, tmp_path
    ):
        doc = tla.loads(a_file())
        doc.timelines[FIRST] = tla.Timeline(
            id=FIRST,
            kind=tla.UnknownKind("Plugin"),
            ordinal=9,
            components={
                SECOND: tla.Component(
                    id=SECOND, kind="marker", attrs={"time": 1.0, "label": ""}
                )
            },
        )
        path = written(doc, tmp_path)
        data = path.read_bytes()
        kept = json.loads(data)["timelines"][FIRST]["components"][SECOND]
        assert list(kept) == ["kind", "label", "time"]
        tla.write(path, tla.read(path))
        assert path.read_bytes() == data


class TestWhatWasReadIsNotWhatADocumentIs:
    """Two documents that hold the same are equal, whatever the one was read with
    and the other made."""

    def test_the_problems_read_are_not_compared(self):
        read = tla.loads(a_file(LEVEL_0))
        assert read.read_problems
        other = copy.deepcopy(read)
        other.read_problems = []
        assert read == other

    def test_the_states_read_with_no_length_are_not_compared(self):
        read = tla.loads(a_file(PAST_THE_END["marker"][1]))
        assert read.read_unmeasured
        other = copy.deepcopy(read)
        other.read_unmeasured = {}
        assert read == other

    def test_what_is_held_still_is(self):
        read = tla.loads(a_file(LEVEL_0))
        other = copy.deepcopy(read)
        other.timelines[FORM].components[FIRST].attrs["level"] = 1
        assert read != other


class TestAFailedWrite:
    """What was read stays what was read until the file is written."""

    @staticmethod
    def fixed():
        # Its problems are no longer those of what would be written.
        doc = tla.loads(a_file(LEVEL_0))
        del doc.timelines[FORM].components[FIRST]
        return doc

    def test_a_file_that_changed_leaves_the_problems_read(self, tmp_path):
        doc = self.fixed()
        kept = list(doc.read_problems)
        assert kept != []
        path = tmp_path / "piece.tla"
        path.write_bytes(a_file())
        with pytest.raises(tla.FileChanged):
            tla.write(path, doc, expect="0" * 64)
        assert doc.read_problems == kept

    def test_a_folder_in_the_way_leaves_the_problems_read(self, tmp_path):
        doc = self.fixed()
        kept = list(doc.read_problems)
        with pytest.raises(IsADirectoryError):
            tla.write(tmp_path, doc)
        assert doc.read_problems == kept

    def test_a_failed_write_can_be_set_back_and_written(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0))
        taken = doc.timelines[FORM].components.pop(FIRST)
        with pytest.raises(IsADirectoryError):
            tla.write(tmp_path, doc)
        doc.timelines[FORM].components[FIRST] = taken
        written(doc, tmp_path)

    def test_with_no_length_it_leaves_the_states_read(self, tmp_path):
        doc = tla.loads(a_file(markers((FIRST, {"time": 150.0}))))
        kept = dict(doc.read_unmeasured)
        assert component_place(CADENCES, FIRST) in kept
        doc.timelines[CADENCES].components[FIRST].attrs["time"] = 1.5
        with pytest.raises(IsADirectoryError):
            tla.write(tmp_path, doc)
        assert doc.read_unmeasured == kept


class TestBrokenRules:
    def refused(self, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[FORM].components[SECTION].attrs["level"] = 0
        doc.timelines[CADENCES].components[CADENCE].attrs["color"] = "re\ud83d"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        return refused.value

    def test_it_is_a_value_error(self, tmp_path):
        assert isinstance(self.refused(tmp_path), ValueError)

    def test_it_reads_as_a_sentence_naming_each_problem(self, tmp_path):
        error = self.refused(tmp_path)
        lines = [problem.line for problem in error.problems]
        assert str(error) == (
            f"piece.tla: nothing was written: line {lines[0]}: Level can't be"
            f" below 1. Got '0'; line {lines[1]}: re\\ud83d is not a valid color."
        )
        str(error).encode("utf-8")

    def test_it_can_be_copied_and_pickled(self, tmp_path):
        error = self.refused(tmp_path)
        for again in (copy.copy(error), pickle.loads(pickle.dumps(error))):
            assert isinstance(again, tla.BrokenRules)
            assert again.path == error.path
            assert again.problems == error.problems
            assert str(again) == str(error)

    def test_a_file_name_with_a_lone_surrogate_can_be_printed(self):
        # On Linux, a file name that isn't UTF-8 holds lone surrogates.
        error = tla.BrokenRules("caf\udce9.tla", [tla.ReadWarning("", None, "no")])
        assert str(error) == "caf\\udce9.tla: nothing was written: no"
        str(error).encode("utf-8")


# Without the `harmony` extra


KEYS = harmony_timeline((FIRST, harmony(1.0)), (SECOND, mode(2.0)))


class TestWithoutMusic21:
    def test_a_file_with_harmonies_reads_with_one_note(self, without_music21):
        doc = tla.loads(a_file(KEYS))
        assert doc.warnings == [
            tla.ReadWarning(
                place="",
                line=None,
                message="a harmony's quality and inversion and a mode's type weren't"
                f" checked: checking a harmony needs: {INSTALL}",
            )
        ]
        assert doc.read_problems == []

    def test_its_other_checks_are_made(self, without_music21):
        data = a_file(
            harmony_timeline(
                (FIRST, harmony(-1.0)),
                (SECOND, harmony(1.0, step=9)),
                (THIRD, harmony(2.0)),
                (FOURTH, harmony(2.0)),
            )
        )
        messages = [w.message for w in tla.loads(data).warnings]
        assert messages[:-1] == [
            "Time can't be negative. Got '-00:01.0'",
            "9 is not a valid step.",
            "There is already a harmony component at the selected position."
            f" {named(data, FOURTH, timeline=HARMONIES)}",
        ]
        assert INSTALL in messages[-1]

    def test_the_note_is_given_when_every_harmony_breaks_another_rule(
        self, without_music21
    ):
        doc = tla.loads(a_file(harmony_timeline((FIRST, harmony(-1.0)))))
        assert INSTALL in doc.warnings[-1].message
        assert len(doc.warnings) == 2

    def test_a_file_with_only_modes_names_a_mode(self, without_music21):
        doc = tla.loads(a_file(harmony_timeline((FIRST, mode(1.0)))))
        assert f"checking a mode needs: {INSTALL}" in doc.warnings[0].message

    def test_a_file_without_harmonies_has_no_note(self, without_music21):
        assert tla.loads(a_file()).warnings == []

    def test_an_empty_harmony_timeline_has_no_note(self, without_music21):
        assert tla.loads(a_file(harmony_timeline())).warnings == []

    def test_a_harmony_of_a_kind_its_timeline_doesnt_hold_has_no_note(
        self, without_music21
    ):
        # Kept as it is, not as a harmony.
        def change(content):
            content["timelines"][CADENCES]["components"][FIRST] = harmony(1.0)

        messages = [w.message for w in tla.loads(a_file(change)).warnings]
        assert not any(INSTALL in message for message in messages)

    def test_writing_it_is_refused_naming_the_command(self, without_music21, tmp_path):
        path = tmp_path / "piece.tla"
        doc = tla.loads(a_file(KEYS))
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        assert refused.value.problems == [
            tla.ReadWarning(
                place="",
                line=None,
                message=f"checking a harmony needs: {INSTALL}",
            )
        ]
        assert INSTALL in str(refused.value)

    @pytest.fixture
    def music21_that_wont_import(self, monkeypatch):
        # Installed, but its import fails with a text that holds a lone
        # surrogate, as a path or a key cut inside an emoji would.
        find_spec = importlib.util.find_spec

        def find_spec_that_fails(name, *args, **kwargs):
            if name.partition(".")[0] == "music21":
                raise ImportError("no module at caf\udce9\ud83d")
            return find_spec(name, *args, **kwargs)

        monkeypatch.setattr(importlib.util, "find_spec", find_spec_that_fails)

    def test_a_note_with_a_lone_surrogate_can_be_printed_on_reading(
        self, music21_that_wont_import
    ):
        note = tla.loads(a_file(KEYS)).warnings[-1]
        assert "caf\\udce9\\ud83d" in note.message
        str(note).encode("utf-8")

    def test_a_refusal_with_a_lone_surrogate_in_its_note_can_be_printed(
        self, music21_that_wont_import, tmp_path
    ):
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", tla.loads(a_file(KEYS)))
        (note,) = refused.value.problems
        assert "caf\\udce9\\ud83d" in note.message
        note.message.encode("utf-8")
        str(refused.value).encode("utf-8")

    def test_writing_it_is_refused_when_every_harmony_breaks_another_rule(
        self, without_music21, tmp_path
    ):
        path = tmp_path / "piece.tla"
        doc = tla.loads(a_file(harmony_timeline((FIRST, harmony(-1.0)))))
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        assert INSTALL in str(refused.value)

    def test_a_new_problem_is_listed_with_the_command(self, without_music21, tmp_path):
        doc = tla.loads(a_file(KEYS))
        doc.timelines[FORM].components[SECTION].attrs["level"] = 0
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(tmp_path / "piece.tla", doc)
        assert [w.message for w in refused.value.problems] == [
            "Level can't be below 1. Got '0'",
            f"checking a harmony needs: {INSTALL}",
        ]

    def test_writing_it_is_refused_with_a_kind_it_doesnt_know_first(
        self, without_music21, tmp_path
    ):
        # In id order: the first of the timeline can't say for the rest.
        doc = tla.loads(
            a_file(
                harmony_timeline((FIRST, {"kind": "FUTURE"}), (SECOND, harmony(1.0)))
            )
        )
        assert isinstance(
            doc.timelines[HARMONIES].components[FIRST].kind, tla.UnknownKind
        )
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules, match="checking a harmony needs"):
            tla.write(path, doc)
        assert not path.exists()

    def test_a_document_without_harmonies_is_written(self, without_music21, tmp_path):
        data = a_file(LEVEL_0)
        path = tmp_path / "piece.tla"
        tla.write(path, tla.loads(data))
        assert path.read_bytes() == data

    def test_a_music21_that_wont_import_gives_the_reason(self, monkeypatch, tmp_path):
        find_spec = importlib.util.find_spec

        def found(name, *args, **kwargs):
            if name.partition(".")[0] == "music21":
                return object()
            return find_spec(name, *args, **kwargs)

        monkeypatch.setattr(importlib.util, "find_spec", found)
        for name in ("music21", "music21.harmony", "music21.key"):
            monkeypatch.setitem(sys.modules, name, None)
        doc = tla.loads(a_file(KEYS))
        assert "can't be imported" in doc.warnings[0].message
        assert INSTALL in doc.warnings[0].message
        with pytest.raises(tla.BrokenRules, match="can't be imported"):
            tla.write(tmp_path / "piece.tla", doc)


class TestWithMusic21:
    def test_a_quality_that_isnt_one_is_warned_about_and_written_back(
        self, music21, tmp_path
    ):
        data = a_file(harmony_timeline((FIRST, harmony(1.0, quality="made-up"))))
        doc = tla.loads(data)
        assert [w.message for w in doc.warnings] == ["made-up is not a valid quality."]
        path = tmp_path / "piece.tla"
        tla.write(path, doc)
        assert path.read_bytes() == data

    def test_a_new_quality_that_isnt_one_is_refused(self, music21, tmp_path):
        doc = tla.loads(a_file(harmony_timeline((FIRST, harmony(1.0)))))
        doc.timelines[HARMONIES].components[FIRST].attrs["quality"] = "made-up"
        with pytest.raises(tla.BrokenRules):
            tla.write(tmp_path / "piece.tla", doc)

    def test_a_file_with_harmonies_is_written(self, music21, tmp_path):
        data = a_file(harmony_timeline((FIRST, harmony(1.0)), (SECOND, mode(1.0))))
        path = tmp_path / "piece.tla"
        tla.write(path, tla.loads(data))
        assert path.read_bytes() == data


class TestBeatWithoutATime:
    """The check's warning says it, as #285 asks; the rule it breaks adds none,
    and still refuses a new one."""

    @staticmethod
    def without_a_time(content):
        del content["timelines"][BEATS]["components"][BEAT_2]["time"]

    def test_it_has_one_warning_the_checks(self):
        data = a_file(self.without_a_time)
        assert tla.loads(data).warnings == [
            tla.ReadWarning(
                place=component_place(BEATS, BEAT_2),
                line=line_of(data, BEAT_2),
                message='a beat of the timeline "Beats" has no time',
                timeline_id=BEATS,
                component_id=BEAT_2,
            )
        ]

    def test_it_is_written_back_unchanged(self, tmp_path):
        data = a_file(self.without_a_time)
        path = tmp_path / "piece.tla"
        tla.write(path, tla.loads(data))
        assert path.read_bytes() == data

    def test_a_new_one_is_refused(self, tmp_path):
        data = a_file()
        doc = tla.loads(data)
        del doc.timelines[BEATS].components[BEAT_2].attrs["time"]
        path = tmp_path / "piece.tla"
        with pytest.raises(tla.BrokenRules) as refused:
            tla.write(path, doc)
        assert not path.exists()
        assert refused.value.problems == [
            tla.ReadWarning(
                place=component_place(BEATS, BEAT_2),
                line=line_of(data, BEAT_2),
                message="None is not a valid time.",
                timeline_id=BEATS,
                component_id=BEAT_2,
                reason="None is not a valid time.",
            )
        ]

    def test_a_change_to_one_is_refused(self, tmp_path):
        doc = tla.loads(a_file(self.without_a_time))
        doc.timelines[BEATS].components[BEAT_2].metadata["note"] = "seen"
        with pytest.raises(tla.BrokenRules):
            tla.write(tmp_path / "piece.tla", doc)

    def test_another_beats_time_is_still_warned_about_by_the_rules(self):
        def change(content):
            self.without_a_time(content)
            content["timelines"][BEATS]["components"][BEAT_1]["time"] = -1.0

        assert [w.message for w in tla.loads(a_file(change)).warnings] == [
            'a beat of the timeline "Beats" has no time',
            "Time can't be negative. Got '-00:01.0'",
        ]


BELOW_0 = "Measure number can't be below 0. Got '-1'"
A_DOWNBEAT = {"time": 5.0, "measure": {"number": -1}}
A_CLOSING_TAP = {"time": 5.0, "measure": {"number": -1}, "closing": True}
MARKED = pytest.mark.parametrize(
    "beat", [A_DOWNBEAT, A_CLOSING_TAP], ids=["a downbeat", "a closing tap"]
)
# The check's own, on any closing tap with a mark. It isn't a rule's problem.
CLOSING_TAP_MARKED = (
    'a closing tap in the timeline "Beats" has a measure mark, which starts no measure'
)


class TestAMeasureNumberBelow0:
    """In a file, as any rule is (FR-053, FR-054;
    TimeLineAnnotator/project-management#420). A closing tap's mark starts no
    measure, and its number is checked all the same."""

    @staticmethod
    def the_beat(doc):
        return doc.timelines[BEATS].components[FIRST]

    @MARKED
    def test_it_is_warned_about_with_its_reason_and_its_place(self, beat):
        data = a_file(beats((FIRST, beat)))
        doc = tla.loads(data)
        assert doc.warnings[-1] == tla.ReadWarning(
            place=component_place(BEATS, FIRST),
            line=line_of(data, FIRST),
            message=BELOW_0,
            timeline_id=BEATS,
            component_id=FIRST,
            reason=BELOW_0,
        )
        assert [p.code for p in doc.read_problems] == [rules.NEGATIVE_MEASURE_NUMBER]

    def test_a_downbeats_is_its_one_warning(self):
        assert len(tla.loads(a_file(beats((FIRST, A_DOWNBEAT)))).warnings) == 1

    def test_a_closing_taps_comes_after_the_checks(self):
        doc = tla.loads(a_file(beats((FIRST, A_CLOSING_TAP))))
        assert [w.message for w in doc.warnings] == [CLOSING_TAP_MARKED, BELOW_0]

    @MARKED
    def test_written_back_unchanged_it_gives_the_same_bytes(self, beat, tmp_path):
        data = a_file(beats((FIRST, beat)))
        doc = tla.loads(data)
        path = written(doc, tmp_path)
        assert path.read_bytes() == data
        assert tla.read(path).warnings == doc.warnings

    @MARKED
    def test_a_write_that_adds_it_is_refused(self, beat, tmp_path):
        doc = tla.loads(a_file())
        doc.timelines[BEATS].components[FIRST] = tla.Component(
            id=FIRST, kind="beat", attrs=copy.deepcopy(beat)
        )
        assert [(w.place, w.message) for w in refused(doc, tmp_path)] == [
            (component_place(BEATS, FIRST), BELOW_0)
        ]

    @MARKED
    def test_a_write_that_gives_a_beat_it_is_refused(self, beat, tmp_path):
        doc = tla.loads(
            a_file(beats((FIRST, {**beat, "measure": {"number": 2, "label": "2"}})))
        )
        assert not doc.read_problems
        self.the_beat(doc).attrs["measure"]["number"] = -1
        assert [(w.place, w.message) for w in refused(doc, tmp_path)] == [
            (component_place(BEATS, FIRST), BELOW_0)
        ]

    def test_a_number_given_as_a_float_is_refused_as_written(self, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, {"time": 5.0, "measure": {"number": 2}}))))
        self.the_beat(doc).attrs["measure"]["number"] = -1.0
        assert [w.message for w in refused(doc, tmp_path)] == [BELOW_0]

    @MARKED
    @pytest.mark.parametrize(
        "edit",
        [
            lambda beat: beat.attrs.__setitem__("time", 6.0),
            lambda beat: beat.attrs["measure"].__setitem__("label", "pickup"),
            lambda beat: beat.attrs.__setitem__(
                "beat_unit", {"denominator": 8, "units": "1"}
            ),
            lambda beat: beat.metadata.__setitem__("note", "x"),
            lambda beat: beat.extra.__setitem__("from_a_plugin", 1),
        ],
        ids=[
            "its time",
            "its mark's label",
            "its beat unit",
            "metadata",
            "unknown key",
        ],
    )
    def test_a_change_to_another_value_on_it_is_refused(self, beat, edit, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, beat))))
        edit(self.the_beat(doc))
        assert [(w.place, w.message) for w in refused(doc, tmp_path)] == [
            (component_place(BEATS, FIRST), BELOW_0)
        ]

    @MARKED
    def test_another_number_below_0_is_refused_with_its_own_reason(
        self, beat, tmp_path
    ):
        doc = tla.loads(a_file(beats((FIRST, beat))))
        self.the_beat(doc).attrs["measure"]["number"] = -2
        assert [w.message for w in refused(doc, tmp_path)] == [
            "Measure number can't be below 0. Got '-2'"
        ]

    @MARKED
    def test_an_edit_elsewhere_is_written(self, beat, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, beat))))
        doc.timelines[BEATS].name = "Taps"
        doc.timelines[BEATS].components[BEAT_2].attrs["time"] = 2.0
        read = tla.read(written(doc, tmp_path))
        assert read.warnings[-1].message == BELOW_0

    @MARKED
    def test_set_to_0_or_above_it_is_written_without_a_warning(self, beat, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, beat))))
        self.the_beat(doc).attrs["measure"]["number"] = 0
        read = tla.read(written(doc, tmp_path))
        assert read.read_problems == []
        assert BELOW_0 not in [w.message for w in read.warnings]

    @MARKED
    def test_0_keeps_to_the_rule(self, beat, tmp_path):
        doc = tla.loads(a_file(beats((FIRST, {**beat, "measure": {"number": 0}}))))
        assert doc.read_problems == []
        written(doc, tmp_path)

    def test_it_is_warned_about_with_the_other_rules_it_breaks(self, tmp_path):
        data = a_file(
            together(
                with_media_length(60.0),
                beats((FIRST, {"time": 70.0, "measure": {"number": -1}})),
            )
        )
        doc = tla.loads(data)
        assert [p.code for p in doc.read_problems] == [
            rules.PAST_MEDIA_END,
            rules.NEGATIVE_MEASURE_NUMBER,
        ]
        assert written(doc, tmp_path).read_bytes() == data


class TestFingerprint:
    def test_a_write_expecting_a_fingerprint_keeps_the_files_problems(self, tmp_path):
        data = a_file(LEVEL_0)
        path = tmp_path / "piece.tla"
        path.write_bytes(data)
        tla.write(path, tla.read(path), expect=tla.fingerprint(path))
        assert path.read_bytes() == data

    @pytest.mark.parametrize(
        "data",
        [
            a_file(LEVEL_0),
            json.dumps(
                {
                    "file_path": "",
                    "media_path": "",
                    "media_metadata": {"media length": 60.0},
                    "timelines": {},
                    "app_name": "TiLiA",
                    "version": "0.6.0",
                }
            ).encode(),
        ],
        ids=["current", "old"],
    )
    def test_it_doesnt_check_the_rules(self, data, monkeypatch, tmp_path):
        def not_called(*args, **kwargs):
            raise AssertionError("the rules were checked")

        monkeypatch.setattr(rules, "check_timeline", not_called)
        monkeypatch.setattr(rules, "media_length", not_called)
        path = tmp_path / "piece.tla"
        path.write_bytes(data)
        assert len(tla.fingerprint(path)) == 64

    def test_it_is_the_fingerprint_of_what_reading_gives(self, tmp_path):
        data = a_file(LEVEL_0)
        path = tmp_path / "piece.tla"
        path.write_bytes(data)
        assert tla.fingerprint(path) == tla.fingerprint_of(tla.read(path))

    def test_it_is_refused_as_reading_refuses(self, tmp_path):
        path = tmp_path / "piece.tla"
        path.write_bytes(b"{}")
        with pytest.raises(tla.UnreadableFile):
            tla.fingerprint(path)


# Old files


def old_file(*hierarchy_attrs):
    """A TiLiA 0.6 file with one hierarchy timeline holding these hierarchies,
    with ids 17 on, and the timeline's id 3."""
    return json.dumps(
        {
            "file_path": "",
            "media_path": "",
            "media_metadata": {"media length": 60.0},
            "timelines": {
                "3": {
                    "kind": "Hierarchy",
                    "name": "Form",
                    "ordinal": 1,
                    "height": 30,
                    "is_visible": True,
                    "components": {
                        str(17 + n): {"kind": "HIERARCHY", "hash": "0e1f", **attrs}
                        for n, attrs in enumerate(hierarchy_attrs)
                    },
                }
            },
            "app_name": "TiLiA",
            "version": "0.6.0",
        },
        indent=2,
    ).encode("utf-8")


class TestOldFiles:
    def test_a_problem_is_named_in_the_old_files_terms(self):
        data = old_file({"start": 0.0, "end": 2.0, "level": 0})
        doc = tla.loads(data)
        (timeline,) = [t for t in doc.timelines.values() if t.kind == "hierarchy"]
        (component,) = timeline.components
        assert doc.warnings == [
            tla.ReadWarning(
                place="/timelines/3/components/17",
                line=line_of(data, "17"),
                message=LEVEL_BELOW_1,
                timeline_id=timeline.id,
                component_id=component,
                reason=LEVEL_BELOW_1,
            )
        ]

    def test_the_other_component_is_named_in_the_old_files_terms(self):
        data = old_file(
            {"start": 0.0, "end": 2.0, "level": 1},
            {"start": 1.0, "end": 3.0, "level": 1},
        )
        warnings = tla.loads(data).warnings
        assert len(warnings) == 1
        place = warnings[0].place
        other = "18" if place.endswith("/17") else "17"
        assert warnings[0].message == (
            f"{OVERLAP} (other component: line {line_of(data, other)},"
            f" /timelines/3/components/{other})"
        )

    def test_crossings_give_the_others_migrated_ids(self):
        # 0.7.0.tla's hierarchy 2 crosses 3, 4 and 5, and 3 crosses 5. The
        # reasons name the old file's places; the ids are the document's.
        doc = tla.read(OLD / "0.7.0.tla")
        (form,) = [key for key, t in doc.timelines.items() if t.kind == "hierarchy"]
        by_span = {
            (c.attrs["start"], c.attrs["end"], c.attrs["level"]): key
            for key, c in doc.timelines[form].components.items()
        }
        old = {
            "2": by_span[(0, 9.952, 1)],
            "3": by_span[(0.0, 4.5, 1)],
            "4": by_span[(4.5, 9.952, 1)],
            "5": by_span[(0.0, 2.0, 2)],
        }
        crossings = [w for w in doc.warnings if w.message.startswith(OVERLAP)]
        assert [(w.place, w.component_id, w.other_ids) for w in crossings] == [
            (
                "/timelines/1/components/2",
                old["2"],
                ((form, old["3"]), (form, old["4"]), (form, old["5"])),
            ),
            ("/timelines/1/components/3", old["3"], ((form, old["5"]),)),
        ]
        assert crossings[1].message.endswith("/timelines/1/components/5)")

    def test_two_markers_at_one_time_give_the_others_migrated_id(self):
        # 0.7.0.tla with its second marker, "PAC", moved to the first's time.
        content = json.loads((OLD / "0.7.0.tla").read_bytes())
        content["timelines"]["6"]["components"]["8"]["time"] = 1.25
        doc = tla.loads(json.dumps(content, indent=2).encode("utf-8"))
        (cadences,) = [key for key, t in doc.timelines.items() if t.kind == "marker"]
        labelled = {
            c.attrs["label"]: key
            for key, c in doc.timelines[cadences].components.items()
        }
        (same_time,) = [
            w for w in doc.warnings if w.message.startswith("There is already a marker")
        ]
        assert same_time.place == "/timelines/6/components/7"
        assert same_time.message.endswith("/timelines/6/components/8)")
        assert (same_time.component_id, same_time.other_ids) == (
            labelled["HC"],
            ((cadences, labelled["PAC"]),),
        )

    def test_a_warning_about_one_old_component_names_no_others(self):
        doc = tla.loads(old_file({"start": 0.0, "end": 2.0, "level": 0}))
        assert [w.other_ids for w in doc.warnings] == [()]

    def test_a_measure_number_below_0_is_named_in_the_old_files_terms(self, tmp_path):
        # TiLiA 0.x keeps the numbers in a list on the timeline.
        data = json.dumps(
            {
                "file_path": "",
                "media_path": "",
                "media_metadata": {"media length": 60.0},
                "timelines": {
                    "3": {
                        "kind": "Beat",
                        "name": "Beats",
                        "ordinal": 1,
                        "height": 30,
                        "is_visible": True,
                        "beat_pattern": [2],
                        "beats_in_measure": [2, 2],
                        "measure_numbers": [-1, 0],
                        "measures_to_force_display": [],
                        "components": {
                            str(17 + n): {
                                "kind": "BEAT",
                                "hash": "0e1f",
                                "time": float(n),
                            }
                            for n in range(4)
                        },
                    }
                },
                "app_name": "TiLiA",
                "version": "0.6.0",
            },
            indent=2,
        ).encode("utf-8")
        doc = tla.loads(data)
        (timeline,) = [t for t in doc.timelines.values() if t.kind == "beat"]
        (component,) = [
            key
            for key, c in timeline.components.items()
            if c.attrs.get("measure", {}).get("number", 0) < 0
        ]
        assert doc.warnings == [
            tla.ReadWarning(
                place="/timelines/3/components/17",
                line=line_of(data, "17"),
                message=BELOW_0,
                timeline_id=timeline.id,
                component_id=component,
                reason=BELOW_0,
            )
        ]
        written(doc, tmp_path)

    def test_it_migrates_with_its_problem(self, tmp_path):
        data = old_file({"start": 0.0, "end": 2.0, "level": 0})
        path = tmp_path / "piece.tla"
        path.write_bytes(data)
        doc = tla.read(path)
        tla.write(path, doc, expect=tla.fingerprint(path))
        migrated = tla.read(path)
        component = next(iter(next(iter(migrated.timelines.values())).components))
        timeline = next(iter(migrated.timelines))
        assert [(w.place, w.message) for w in migrated.warnings] == [
            (
                component_place(timeline, component),
                "Level can't be below 1. Got '0'",
            )
        ]
        assert path.read_bytes() == tla.canonical_bytes(migrated)

    def test_a_change_to_a_component_with_a_problem_is_refused(self, tmp_path):
        doc = tla.loads(old_file({"start": 0.0, "end": 2.0, "level": 0}))
        timeline = next(iter(doc.timelines.values()))
        next(iter(timeline.components.values())).attrs["label"] = "A"
        with pytest.raises(tla.BrokenRules):
            tla.write(tmp_path / "piece.tla", doc)

    @pytest.mark.parametrize("path", sorted(OLD.glob("*.tla")), ids=lambda p: p.name)
    def test_each_old_version_migrates_with_the_problems_it_has(
        self, path, tmp_path, music21
    ):
        doc = tla.read(path)
        found = len(doc.read_problems)
        written = tmp_path / path.name
        tla.write(written, doc)
        again = tla.read(written)
        assert len(again.read_problems) == found
        data = written.read_bytes()
        tla.write(written, again)
        assert written.read_bytes() == data

    @pytest.mark.skipif(
        not hasattr(tla, "migrate_folder"),
        reason="needs tilia migrate, TimeLineAnnotator/project-management#183",
    )
    def test_its_warning_is_in_tilia_migrates_report(self, tmp_path):
        data = old_file({"start": 0.0, "end": 2.0, "level": 0})
        (tmp_path / "piece.tla").write_bytes(data)
        report = tla.migrate_folder(tmp_path, apply=True)
        assert report.files[0].outcome == "migrated"
        assert [w.message for w in report.files[0].warnings] == [
            "Level can't be below 1. Got '0'"
        ]


@pytest.mark.parametrize("path", sorted(GOLDEN.glob("*.tla")), ids=lambda p: p.name)
def test_the_golden_files_keep_to_the_rules(path, music21):
    assert tla.read(path).read_problems == []


def test_the_reader_finds_what_the_rules_find():
    # The reader adds no rule of its own: what it warns about is what the
    # rules give for the same component.
    outcome = rules.hierarchy(float("inf"), (), at_level(0.0, 2.0, 0))
    assert [w.message for w in tla.loads(a_file(LEVEL_0)).warnings] == [outcome.reason]


class TestKeyOrderIsNotAChange:
    """The order of an object's keys in memory is not what is written."""

    def test_a_nested_object_with_its_keys_in_another_order(self, tmp_path):
        def change(content):
            content["media"]["length"] = 100.0
            content["timelines"][BEATS]["components"][FIRST] = {
                "kind": "BEAT",
                "time": 150.0,
                "measure": {"metadata": {"b": "1", "a": "2"}},
            }

        doc = tla.loads(a_file(change))
        assert len(doc.read_problems) == 1
        measure = doc.timelines[BEATS].components[FIRST].attrs["measure"]
        measure["metadata"] = {"a": "2", "b": "1"}
        written(doc, tmp_path)


# A component an edit fixed in part (TimeLineAnnotator/project-management#439)

LEVEL_0_BEFORE_0 = hierarchies((FIRST, at_level(-1.0, 2.0, 0)))
LEVEL_BELOW_1 = "Level can't be below 1. Got '0'"
BEFORE_0 = "Start time can't be negative. Got '-1.0'"
NOT_A_COLOR = "notacolor is not a valid color."
OUTSIDE = "Range is outside media bounds."
# A range joined over another to a range with two problems of its own, a color
# that isn't one and a pre_start after its start; the first has a color that
# isn't one, and the join.
A_BAD_JOIN = ranges(
    (FIRST, a_range(0.0, 1.0, joined_right=THIRD, color="notacolor")),
    (SECOND, a_range(3.0, 3.5)),
    (THIRD, a_range(5.0, 6.0, color="notacolor", pre_start=5.5)),
)
# A range joined to the next in its row, which doesn't start at its end, and has
# the same two problems of its own.
A_JOIN_TO_THE_NEXT = ranges(
    (FIRST, a_range(0.0, 1.0, joined_right=SECOND)),
    (SECOND, a_range(3.0, 4.0, color="notacolor", pre_start=3.5)),
)
# The first, by id, crosses the second; the third is apart, with no problem.
B_CROSSES_C_A_APART = hierarchies(
    (FIRST, at_level(2.0, 4.0, 1)),
    (SECOND, at_level(3.0, 6.0, 1)),
    (THIRD, at_level(10.0, 11.0, 1)),
)
# The first crosses the second; the third, apart, has a color that isn't one.
A_CROSSES_B_C_BAD_COLOR = hierarchies(
    (FIRST, at_level(0.0, 2.0, 1)),
    (SECOND, at_level(1.0, 3.0, 1)),
    (THIRD, at_level(10.0, 12.0, 1, color="notacolor")),
)
LEVEL_0_AT_0 = at_level(0.0, 1.0, 0)
# A change: the first component is a hierarchy at level 1 in the Form timeline,
# or a range on the row `ROW` in the Texture timeline.
SEGMENT_IN = {
    FORM: lambda start, end, **attrs: hierarchies(
        (FIRST, at_level(start, end, 1, **attrs))
    ),
    TEXTURE: lambda start, end, **attrs: ranges((FIRST, a_range(start, end, **attrs))),
}


def changed(doc, component, timeline=FORM, **attrs):
    doc.timelines[timeline].components[component].attrs.update(attrs)


def fixed_in_part(doc, component=FIRST, timeline=FORM, **attrs):
    """The component changed, then the call TiLiA makes after an edit it allowed
    (WP6's FR-062)."""
    changed(doc, component, timeline, **attrs)
    tla.keep_read_problems(doc, component)


class TestKeepReadProblems:
    """`tla.keep_read_problems`: after an edit that fixes one of a component's
    problems and adds none, the problems it still has, which it was read with,
    go on counting as ones it came with, so that a write doesn't refuse them
    (FR-054)."""

    def test_a_component_fixed_in_part_is_refused_without_the_call(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        changed(doc, FIRST, level=1)
        assert [(w.place, w.message) for w in refused(doc, tmp_path)] == [
            (component_place(FORM, FIRST), BEFORE_0)
        ]

    def test_a_component_fixed_in_part_is_written_after_the_call(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[FORM].components[FIRST].attrs["level"] == 1
        assert [(w.place, w.message) for w in read.warnings] == [
            (component_place(FORM, FIRST), BEFORE_0)
        ]

    def test_an_old_file_fixed_in_part_is_migrated(self, tmp_path):
        doc = tla.loads(old_file({"start": -1.0, "end": 2.0, "level": 0}))
        (timeline,) = doc.timelines
        (component,) = doc.timelines[timeline].components
        changed(doc, component, timeline, level=1)
        assert [w.message for w in refused(doc, tmp_path)] == [BEFORE_0]
        tla.keep_read_problems(doc, component)
        assert [w.message for w in tla.read(written(doc, tmp_path)).warnings] == [
            BEFORE_0
        ]

    def test_it_can_then_be_fixed_whole(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        changed(doc, FIRST, start=0.0)
        assert tla.read(written(doc, tmp_path)).warnings == []

    def test_set_back_as_it_was_read_it_is_written_as_it_was(self, tmp_path):
        # As an undo of the edit sets it back.
        data = a_file(LEVEL_0_BEFORE_0)
        doc = tla.loads(data)
        fixed_in_part(doc, level=1)
        changed(doc, FIRST, level=0)
        assert written(doc, tmp_path).read_bytes() == data

    def test_a_change_after_the_call_is_refused(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        changed(doc, FIRST, label="A")
        assert [w.message for w in refused(doc, tmp_path)] == [BEFORE_0]

    def test_once_written_what_it_was_read_as_is_new(self, tmp_path):
        # The document follows the file: a problem fixed and written can't
        # come back.
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        path = written(doc, tmp_path)
        changed(doc, FIRST, level=0)
        with pytest.raises(tla.BrokenRules) as error:
            tla.write(path, doc)
        assert [w.message for w in error.value.problems] == [BEFORE_0, LEVEL_BELOW_1]

    def test_a_problem_it_wasnt_read_with_is_still_refused(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1, color="notacolor")
        assert [w.message for w in refused(doc, tmp_path)] == [NOT_A_COLOR]

    def test_a_crossing_it_wasnt_read_with_is_still_refused(self, tmp_path):
        # Inside the other, it crosses it at level 1, and not at level 0, below.
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(1.5, 2.5, 0, color="notacolor")),
                    (SECOND, at_level(1.0, 3.0, 1)),
                )
            )
        )
        fixed_in_part(doc, level=1)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert problems[0].message.startswith(OVERLAP)

    def test_a_time_past_the_end_it_was_read_with_is_kept(self, tmp_path):
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(140.0, 150.0, 0))),
                )
            )
        )
        fixed_in_part(doc, level=1)
        assert [w.message for w in tla.read(written(doc, tmp_path)).warnings] == [
            "Start time '140.0' is bigger than media time '100.0'"
        ]

    def test_a_time_past_a_length_first_learned_is_kept(self, tmp_path):
        # Read with no length, its times weren't compared with any: past the end
        # of one given since is a problem it came with.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 0)))))
        doc.media_length = 100.0
        changed(doc, FIRST, level=1)
        assert len(refused(doc, tmp_path)) == 1
        tla.keep_read_problems(doc, FIRST)
        written(doc, tmp_path)

    def test_unchanged_past_a_length_first_learned_it_keeps_nothing_more(self):
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 0)))))
        doc.media_length = 100.0
        read = list(doc.read_problems)
        tla.keep_read_problems(doc, FIRST)
        assert doc.read_problems == read

    def test_an_integer_given_as_a_float_is_kept_as_written(self, tmp_path):
        # FR-051a: what a write compares is what it writes.
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1.0)
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[FORM].components[FIRST].attrs["level"] == 1

    def test_a_crossing_it_was_read_with_is_kept(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1, color="notacolor")),
                    (SECOND, at_level(1.0, 3.0, 1)),
                )
            )
        )
        fixed_in_part(doc, color=None)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert [w.place for w in warnings] == [component_place(FORM, FIRST)]
        assert warnings[0].message.startswith(OVERLAP)

    def test_a_crossing_named_on_the_other_is_kept(self, tmp_path):
        # A crossing is one problem, on the first of the two, which hasn't
        # changed.
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1)),
                    (SECOND, at_level(1.0, 3.0, 1, color="notacolor")),
                )
            )
        )
        changed(doc, SECOND, color=None)
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(FORM, FIRST)
        ]
        tla.keep_read_problems(doc, SECOND)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert [w.place for w in warnings] == [component_place(FORM, FIRST)]
        assert component_place(FORM, SECOND) in warnings[0].message

    def test_two_that_cross_fixed_in_part_in_turn(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1, color="notacolor")),
                    (SECOND, at_level(1.0, 3.0, 1, color="notacolor")),
                )
            )
        )
        fixed_in_part(doc, SECOND, color=None)
        fixed_in_part(doc, FIRST, color=None)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert [w.place for w in warnings] == [component_place(FORM, FIRST)]
        assert warnings[0].message.startswith(OVERLAP)

    def test_its_join_is_kept(self, tmp_path):
        doc = tla.loads(a_file(A_BAD_JOIN))
        fixed_in_part(doc, FIRST, TEXTURE, color=None)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert component_place(TEXTURE, FIRST) in [w.place for w in warnings]

    def test_another_components_problem_isnt_kept(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(-1.0, 2.0, 0)),
                    (SECOND, at_level(5.0, 6.0, 0)),
                )
            )
        )
        changed(doc, SECOND, label="A")
        fixed_in_part(doc, level=1)
        assert [(w.place, w.message) for w in refused(doc, tmp_path)] == [
            (component_place(FORM, SECOND), LEVEL_BELOW_1)
        ]

    def test_a_crossing_with_another_that_changed_isnt_kept(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1, color="notacolor")),
                    (SECOND, at_level(1.0, 3.0, 1)),
                )
            )
        )
        changed(doc, SECOND, label="A")
        fixed_in_part(doc, color=None)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert component_place(FORM, SECOND) in problems[0].message

    def test_a_crossing_named_on_another_that_changed_isnt_kept(self, tmp_path):
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 2.0, 1)),
                    (SECOND, at_level(1.0, 3.0, 1, color="notacolor")),
                )
            )
        )
        changed(doc, FIRST, label="A")
        fixed_in_part(doc, SECOND, color=None)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert problems[0].message.startswith(OVERLAP)

    def test_a_join_to_it_stays_new(self, tmp_path):
        # The join is the problem of the range that joins: changing the range it
        # joins makes it new (TimeLineAnnotator/project-management#496, point 2,
        # option A), and keeping that range's own problems doesn't keep it.
        doc = tla.loads(a_file(A_BAD_JOIN))
        fixed_in_part(doc, THIRD, TEXTURE, color=None)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(TEXTURE, FIRST)]

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    @pytest.mark.parametrize(
        "color", [None, "notacolor"], ids=["read with no problem", "fixed in part"]
    )
    def test_a_crossing_named_on_another_it_wasnt_read_with(
        self, color, call, tmp_path
    ):
        # The first, by id, was read crossing the second. The third, read apart,
        # is moved to cross the first, which names it.
        def change(content):
            B_CROSSES_C_A_APART(content)
            if color is not None:
                content["timelines"][FORM]["components"][THIRD]["color"] = color

        doc = tla.loads(a_file(change))
        changed(doc, THIRD, start=0.0, end=3.0, color=None)
        if call:
            tla.keep_read_problems(doc, THIRD)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert component_place(FORM, THIRD) in problems[0].message

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_a_crossing_with_another_that_has_a_problem(self, call, tmp_path):
        # The first was read crossing the second; the third has a problem of its
        # own. The first is moved to cross the third instead.
        doc = tla.loads(a_file(A_CROSSES_B_C_BAD_COLOR))
        changed(doc, FIRST, start=9.0, end=11.0)
        if call:
            tla.keep_read_problems(doc, FIRST)
        problems = refused(doc, tmp_path)
        assert [w.place for w in problems] == [component_place(FORM, FIRST)]
        assert component_place(FORM, THIRD) in problems[0].message

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    @pytest.mark.parametrize(
        "edit", [{"color": None}, {"label": "A"}], ids=["fixed in part", "labelled"]
    )
    def test_a_join_to_it_from_the_range_before(self, edit, call, tmp_path):
        # The range it joins is also what comes next in its row.
        doc = tla.loads(a_file(A_JOIN_TO_THE_NEXT))
        changed(doc, SECOND, TEXTURE, **edit)
        if call:
            tla.keep_read_problems(doc, SECOND)
        places = [w.place for w in refused(doc, tmp_path)]
        assert component_place(TEXTURE, FIRST) in places
        if call:  # its own problems are kept
            assert places == [component_place(TEXTURE, FIRST)]

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_moved_past_a_length_learned_since(self, call, tmp_path):
        # Read with no length, within the one given since; moved past it.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(10.0, 20.0, 0)))))
        doc.media_length = 100.0
        changed(doc, FIRST, level=1, end=150.0)
        if call:
            tla.keep_read_problems(doc, FIRST)
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '150.0' is bigger than media time '100.0'"
        ]

    @pytest.mark.parametrize(
        "change",
        [
            hierarchies((FIRST, LEVEL_0_AT_0), (SECOND, at_level(10.0, 20.0, 1))),
            hierarchies((SECOND, at_level(10.0, 20.0, 1))),
        ],
        ids=["read with no problem", "in a document read with none"],
    )
    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_moved_past_a_length_learned_since_with_no_problem(
        self, call, change, tmp_path
    ):
        doc = tla.loads(a_file(change))
        doc.media_length = 100.0
        changed(doc, SECOND, end=150.0)
        if call:
            tla.keep_read_problems(doc, SECOND)
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(FORM, SECOND)
        ]

    def test_a_crossing_of_many_after_one_of_them_is_deleted(self, tmp_path):
        # The first is over twelve, and names the first ten; the last two name
        # it. Once one of the ten is deleted, it names the eleventh too, which
        # the eleventh's own problem was read naming.
        def change(content):
            INSIDE_ONE(content)
            content["timelines"][FORM]["components"][INNER[3]]["color"] = "notacolor"

        doc = tla.loads(a_file(change))
        del doc.timelines[FORM].components[INNER[0]]
        changed(doc, INNER[3], color=None)
        assert len(refused(doc, tmp_path)) == 1
        tla.keep_read_problems(doc, INNER[3])
        written(doc, tmp_path)

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    @pytest.mark.parametrize("deleted", [0, 2], ids=["as kept", "two deleted"])
    def test_a_crossing_of_many_it_wasnt_read_with(self, deleted, call, tmp_path):
        # The first is over eleven, and names the first ten; the eleventh names
        # it. The twelfth is apart, with a problem of its own. Moved to end
        # later, the first crosses the twelfth too, on the twelfth. Once two of
        # the ten are deleted, it names the twelfth itself.
        doc = tla.loads(
            a_file(
                hierarchies(
                    (FIRST, at_level(0.0, 76.0, 1, color="notacolor")),
                    *(
                        (key, at_level(7.0 * n, 7.0 * n + 5.0, 1))
                        for n, key in enumerate(INNER[:11])
                    ),
                    (INNER[11], at_level(77.0, 82.0, 1, color="notacolor")),
                )
            )
        )
        changed(doc, FIRST, color=None, end=90.0)
        if call:
            tla.keep_read_problems(doc, FIRST)
        for key in INNER[:deleted]:
            del doc.timelines[FORM].components[key]
        problems = refused(doc, tmp_path)
        twelfth = component_place(FORM, INNER[11])
        assert any(w.place == twelfth or twelfth in w.message for w in problems)

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_a_join_to_a_range_that_joins_it(self, call, tmp_path):
        # The first was read joined to the third, and the second joined back to
        # the first. Joined to the second instead, its join is new.
        doc = tla.loads(
            a_file(
                ranges(
                    (FIRST, a_range(0.0, 1.0, joined_right=THIRD, color="notacolor")),
                    (SECOND, a_range(2.0, 3.0, joined_right=FIRST)),
                    (THIRD, a_range(5.0, 6.0)),
                )
            )
        )
        changed(doc, FIRST, TEXTURE, color=None, joined_right=SECOND)
        if call:
            tla.keep_read_problems(doc, FIRST)
        assert component_place(TEXTURE, FIRST) in [
            w.place for w in refused(doc, tmp_path)
        ]

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_past_a_shorter_length_read_with_a_length(self, call, tmp_path):
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 50.0, 0))),
                )
            )
        )
        doc.media_length = 20.0
        changed(doc, FIRST, level=1)
        if call:
            tla.keep_read_problems(doc, FIRST)
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '50.0' is bigger than media time '20.0'"
        ]

    def test_it_raises_what_write_raises_for_its_timeline(self, tmp_path):
        # A measure table that names no timeline: the reader refuses the
        # timeline, and the place and line are those in what would be written.
        doc = tla.loads(a_file(A_BAD_JOIN))
        doc.timelines[TEXTURE].attrs["measure_table"] = tla.new_id()
        changed(doc, THIRD, TEXTURE, color=None)
        with pytest.raises(tla.UnreadableFile) as writing:
            tla.write(tmp_path / "piece.tla", doc)
        with pytest.raises(tla.UnreadableFile) as keeping:
            tla.keep_read_problems(doc, THIRD)
        assert (keeping.value.place, keeping.value.line, keeping.value.message) == (
            writing.value.place,
            writing.value.line,
            writing.value.message,
        )

    def test_what_another_timeline_breaks_is_for_write(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        doc.timelines[TEXTURE].components[MELODY_1].attrs["joined_right"] = tla.new_id()
        fixed_in_part(doc, level=1)
        with pytest.raises(tla.UnreadableFile):
            tla.write(tmp_path / "piece.tla", doc)

    @pytest.mark.parametrize(
        "added", [{}, {"pre_start": -5.0}], ids=["fixed in part", "with a pre_start"]
    )
    def test_another_of_a_code_it_was_read_with(self, added, tmp_path):
        # Read with a negative start and level 0. The edit fixes the level, and
        # may add a negative pre_start, of the same code as the start's
        # (TimeLineAnnotator/project-management#557, option b).
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1, **added)
        if added:
            assert [w.message for w in refused(doc, tmp_path)] == [
                "pre_start is outside media bounds."
            ]
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize(
        "added", [{}, {"post_end": 160.0}], ids=["fixed in part", "with a post_end"]
    )
    def test_another_past_the_end(self, added, tmp_path):
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 150.0, 0))),
                )
            )
        )
        fixed_in_part(doc, level=1, **added)
        if added:
            assert [w.message for w in refused(doc, tmp_path)] == [
                "post_end is outside media bounds."
            ]
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize(
        "added", [{}, {"pre_start": -5.0}], ids=["fixed in part", "with a pre_start"]
    )
    def test_another_of_a_code_a_range_was_read_with(self, added, tmp_path):
        doc = tla.loads(a_file(ranges((FIRST, a_range(-1.0, 1.0, color="notacolor")))))
        fixed_in_part(doc, FIRST, TEXTURE, color=None, **added)
        if added:
            assert [w.message for w in refused(doc, tmp_path)] == [
                "pre_start is outside media bounds."
            ]
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize(
        "moved", [{}, {"end": 120.0}], ids=["fixed in part", "its end moved"]
    )
    def test_another_past_a_length_learned_since(self, moved, tmp_path):
        # Read with no length, past the one given since by its post_end alone.
        doc = tla.loads(
            a_file(hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))))
        )
        doc.media_length = 100.0
        fixed_in_part(doc, level=1, **moved)
        if moved:
            assert [w.message for w in refused(doc, tmp_path)] == [
                "End time '120.0' is bigger than media time '100.0'"
            ]
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize("call", [False, True], ids=["unchanged", "fixed in part"])
    @pytest.mark.parametrize(
        "timeline, change, fix, refusal",
        [
            (
                FORM,
                hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))),
                {"level": 1},
                "End time '90.0' is bigger than media time '50.0'",
            ),
            (
                TEXTURE,
                ranges((FIRST, a_range(10.0, 90.0, color="notacolor", post_end=150.0))),
                {"color": None},
                OUTSIDE,
            ),
        ],
        ids=["hierarchy", "range"],
    )
    def test_a_shorter_length_after_the_call(
        self, timeline, change, fix, refusal, call, tmp_path
    ):
        # Past the end by its post_end alone. A shorter length puts its end
        # past too. Unchanged, it is old by whichever of its times (FR-054).
        # Changed, its end past the end is new, the call made before the
        # length or after it, as #587 refuses it when the length comes first:
        # judged at the length written, a time is kept only past the end by a
        # rule the component was read past it by
        # (TimeLineAnnotator/project-management#659, option b).
        doc = tla.loads(a_file(together(with_media_length(100.0), change)))
        if call:
            fixed_in_part(doc, FIRST, timeline, **fix)
        doc.media_length = 50.0
        if call:
            assert [w.message for w in refused(doc, tmp_path)] == [refusal]
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize("length", [99.0, 110.0, 50.0])
    @pytest.mark.parametrize(
        "timeline, change, fix, read_with",
        [
            (
                FORM,
                hierarchies((FIRST, at_level(10.0, 20.0, 0, post_end=150.0))),
                {"level": 1},
                100.0,
            ),
            (
                TEXTURE,
                ranges((FIRST, a_range(10.0, 20.0, color="notacolor", post_end=150.0))),
                {"color": None},
                100.0,
            ),
            (
                FORM,
                hierarchies((FIRST, at_level(10.0, 20.0, 0, post_end=150.0))),
                {"level": 1},
                None,
            ),
        ],
        ids=["hierarchy", "range", "read with no length"],
    )
    def test_another_past_the_end_after_a_length_change(
        self, timeline, change, fix, read_with, length, tmp_path
    ):
        # Past the end of 100 by its post_end. The edit puts its end past too,
        # which the call doesn't keep (TimeLineAnnotator/project-management#557).
        # Another length, at which the end is still past, doesn't make it old:
        # the edit put it there, not the length.
        doc = tla.loads(a_file(together(with_media_length(read_with), change)))
        doc.media_length = 100.0
        fixed_in_part(doc, FIRST, timeline, end=120.0, **fix)
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(timeline, FIRST)
        ]
        doc.media_length = length
        assert [w.place for w in refused(doc, tmp_path)] == [
            component_place(timeline, FIRST)
        ]

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_a_shorter_length_before_the_call(self, call, tmp_path):
        # Read past the end of 100 by its post_end. A length of 50 puts its end
        # past too, which, unchanged, is old by whichever of its times (FR-054).
        # Once an edit changes it, its end past 50 is new, with the call too: the
        # call keeps what it was read with
        # (TimeLineAnnotator/project-management#587, option b).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))),
                )
            )
        )
        doc.media_length = 50.0
        changed(doc, FIRST, level=1)
        if call:
            tla.keep_read_problems(doc, FIRST)
            assert [w.message for w in refused(doc, tmp_path)] == [
                "End time '90.0' is bigger than media time '50.0'"
            ]
        else:
            assert len(refused(doc, tmp_path)) == 2

    @pytest.mark.parametrize(
        "length", [None, 30.0], ids=["at 100", "through a length of 30"]
    )
    def test_an_edit_past_the_end_through_a_shorter_length(self, length, tmp_path):
        # Read at 100 past the end by its post_end alone. The edit moves its end
        # past 100, which is new (TimeLineAnnotator/project-management#557),
        # however short the length was at the call
        # (TimeLineAnnotator/project-management#587, option b).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 40.0, 0, post_end=150.0))),
                )
            )
        )
        if length is not None:
            doc.media_length = length
        fixed_in_part(doc, level=1, end=120.0)
        doc.media_length = 100.0
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '120.0' is bigger than media time '100.0'"
        ]

    def test_a_second_call_at_a_shorter_length(self, tmp_path):
        # The end the edit put past 100 is refused at the call; a second call at
        # the same state, at a shorter length, doesn't keep it either.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 40.0, 0, post_end=150.0))),
                )
            )
        )
        fixed_in_part(doc, level=1, end=120.0)
        assert len(refused(doc, tmp_path)) == 1
        doc.media_length = 30.0
        fixed_in_part(doc, label="x")
        del doc.timelines[FORM].components[FIRST].attrs["label"]
        tla.keep_read_problems(doc, FIRST)
        doc.media_length = 100.0
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '120.0' is bigger than media time '100.0'"
        ]

    @pytest.mark.parametrize("call", [False, True], ids=["without", "with the call"])
    def test_a_shorter_length_before_the_call_read_within_it(self, call, tmp_path):
        # Read within 100, with another problem. A length of 50 puts its end past
        # for the first time, which is new
        # (TimeLineAnnotator/project-management#496, point 1), the call or not.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 90.0, 0))),
                )
            )
        )
        doc.media_length = 50.0
        changed(doc, FIRST, level=1)
        if call:
            tla.keep_read_problems(doc, FIRST)
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '90.0' is bigger than media time '50.0'"
        ]

    def test_past_the_end_by_its_end_then_its_start(self, tmp_path):
        # One rule for both times of a hierarchy: read past the end by its end,
        # an edit that puts its start past it too adds no problem.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 150.0, 0))),
                )
            )
        )
        fixed_in_part(doc, level=1, start=120.0)
        written(doc, tmp_path)

    def test_a_range_before_0_and_past_the_end_is_fixed_by_its_start(self, tmp_path):
        # Two rules, each with its warning: fixing the start leaves the end
        # past the end, which it was read with
        # (TimeLineAnnotator/project-management#576).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    ranges((FIRST, a_range(-1.0, 150.0, color="notacolor"))),
                )
            )
        )
        place = component_place(TEXTURE, FIRST)
        assert [(w.place, w.message) for w in doc.warnings] == [
            (place, OUTSIDE),
            (place, OUTSIDE),
            (place, NOT_A_COLOR),
        ]
        fixed_in_part(doc, FIRST, TEXTURE, start=0.0)
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[TEXTURE].components[FIRST].attrs["start"] == 0.0
        assert [(w.place, w.message) for w in read.warnings] == [
            (place, OUTSIDE),
            (place, NOT_A_COLOR),
        ]

    def test_a_range_before_0_and_past_the_end_is_fixed_by_its_end(self, tmp_path):
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    ranges((FIRST, a_range(-1.0, 150.0))),
                )
            )
        )
        fixed_in_part(doc, FIRST, TEXTURE, end=90.0)
        read = tla.read(written(doc, tmp_path))
        assert [w.message for w in read.warnings] == [OUTSIDE]

    @pytest.mark.parametrize("timeline", [FORM, TEXTURE], ids=["hierarchy", "range"])
    def test_a_pre_start_before_0_and_after_the_start(self, timeline, tmp_path):
        # Read with both of the pre_start's rules broken: an edit that fixes
        # one keeps the other, which it was read with.
        doc = tla.loads(a_file(SEGMENT_IN[timeline](-5.0, 2.0, pre_start=-1.0)))
        assert [w.message for w in doc.warnings][1:] == [
            "pre_start is outside media bounds.",
            "pre_start can't be after start time.",
        ]
        fixed_in_part(doc, FIRST, timeline, pre_start=0.0)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert [w.message for w in warnings][1:] == [
            "pre_start can't be after start time."
        ]

    @pytest.mark.parametrize("timeline", [FORM, TEXTURE], ids=["hierarchy", "range"])
    def test_a_post_end_past_the_end_and_before_the_end(self, timeline, tmp_path):
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    SEGMENT_IN[timeline](10.0, 150.0, post_end=120.0),
                )
            )
        )
        assert [w.message for w in doc.warnings][1:] == [
            "post_end is outside media bounds.",
            "post_end can't be before end time.",
        ]
        fixed_in_part(doc, FIRST, timeline, post_end=100.0)
        warnings = tla.read(written(doc, tmp_path)).warnings
        assert [w.message for w in warnings][1:] == [
            "post_end can't be before end time."
        ]

    def test_an_end_put_past_the_end_beside_a_start_before_0_is_new(self, tmp_path):
        # Read before 0 alone. The edit puts its end past the end too, a rule
        # the start no longer hides, which the call doesn't keep.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    ranges((FIRST, a_range(-1.0, 50.0, color="notacolor"))),
                )
            )
        )
        fixed_in_part(doc, FIRST, TEXTURE, end=150.0)
        assert [w.message for w in refused(doc, tmp_path)] == [OUTSIDE]

    def test_a_pre_start_put_after_the_start_beside_one_before_0_is_new(self, tmp_path):
        # Read with a pre_start before 0, at its start. The edit puts it after
        # the start, a rule its being before 0 no longer hides.
        doc = tla.loads(a_file(SEGMENT_IN[FORM](-5.0, 2.0, pre_start=-5.0)))
        fixed_in_part(doc, pre_start=-1.0)
        assert [w.message for w in refused(doc, tmp_path)] == [
            "pre_start can't be after start time."
        ]

    def test_past_a_length_first_learned_by_its_end_beside_a_start_before_0(
        self, tmp_path
    ):
        # Read with no length, before 0 and past the end of the one given
        # since: its end past it is a problem it came with, now that the
        # start doesn't hide it, so fixing the start writes it.
        doc = tla.loads(a_file(ranges((FIRST, a_range(-1.0, 150.0)))))
        doc.media_length = 100.0
        fixed_in_part(doc, FIRST, TEXTURE, start=0.0)
        read = tla.read(written(doc, tmp_path))
        assert [w.message for w in read.warnings] == [OUTSIDE]

    def test_unchanged_past_the_end_by_another_time_as_ever(self, tmp_path):
        # FR-054, without the call: a component that was past the end stays old,
        # by whichever of its times.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))),
                )
            )
        )
        doc.media_length = 80.0
        written(doc, tmp_path)

    def test_copies_made_after_the_call_keep_it(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        for other in (
            copy.copy(doc),
            copy.deepcopy(doc),
            pickle.loads(pickle.dumps(doc)),
        ):
            written(other, tmp_path)

    def test_a_component_nothing_read_is_about_checks_nothing(self, monkeypatch):
        # Read with a length and with no problem, nothing of it can be old.
        # Read with none, its times were never compared with a length, so the
        # call keeps its state for them, and checks it
        # (TimeLineAnnotator/project-management#665).
        doc = tla.loads(a_file(together(with_media_length(100.0), LEVEL_0_BEFORE_0)))
        changed(doc, CADENCE, CADENCES, label="A")
        monkeypatch.setattr(writer, "checked_bytes", None)  # any check fails
        tla.keep_read_problems(doc, CADENCE)

    @pytest.mark.parametrize(
        "table", [None, BEATS], ids=["alone", "with its measure table"]
    )
    def test_only_its_timeline_is_checked(self, table, monkeypatch, tmp_path):
        checked = []
        checked_bytes = writer.checked_bytes

        def checking(doc, **kwargs):
            checked.append(set(doc.timelines))
            return checked_bytes(doc, **kwargs)

        def change(content):
            LEVEL_0_BEFORE_0(content)
            if table is not None:
                content["timelines"][FORM]["measure_table"] = table

        doc = tla.loads(a_file(change))
        changed(doc, FIRST, level=1)
        monkeypatch.setattr(writer, "checked_bytes", checking)
        tla.keep_read_problems(doc, FIRST)
        assert checked == [{FORM} if table is None else {FORM, table}]
        monkeypatch.undo()
        assert [w.message for w in tla.read(written(doc, tmp_path)).warnings] == [
            BEFORE_0
        ]

    def test_an_unchanged_component_keeps_nothing_more(self):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        read = list(doc.read_problems)
        tla.keep_read_problems(doc, FIRST)
        assert doc.read_problems == read

    def test_a_second_call_keeps_nothing_more(self):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        fixed_in_part(doc, level=1)
        kept = list(doc.read_problems)
        tla.keep_read_problems(doc, FIRST)
        assert doc.read_problems == kept

    def test_a_copy_made_before_the_call_keeps_what_was_read(self, tmp_path):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        copied = dataclasses.replace(doc)
        fixed_in_part(doc, level=1)
        assert [w.message for w in refused(copied, tmp_path)] == [BEFORE_0]

    def test_a_document_made_in_memory_has_nothing_to_keep(self, tmp_path):
        doc = tla.new_document()
        form = tla.new_id()
        component = tla.new_id()
        doc.timelines[form] = tla.Timeline(
            id=form,
            kind="hierarchy",
            ordinal=1,
            attrs={"height": 60},
            components={
                component: tla.Component(
                    id=component, kind="hierarchy", attrs=at_level(-1.0, 2.0, 0)
                )
            },
        )
        fixed_in_part(doc, component, form, level=1)
        assert [w.message for w in refused(doc, tmp_path)] == [BEFORE_0]

    def test_a_component_the_document_doesnt_have(self):
        doc = tla.loads(a_file(LEVEL_0_BEFORE_0))
        with pytest.raises(KeyError):
            tla.keep_read_problems(doc, SECOND)


# A time past the end that keep_read_problems keeps, judged at the length
# written (TimeLineAnnotator/project-management#614, option c, with no media
# length read; #659, option b, with one)

# A hierarchy from 10 to 40, with a post_end of 150.
TEN_TO_40 = hierarchies((FIRST, at_level(10.0, 40.0, 1, post_end=150.0)))
END_120_PAST_100 = "End time '120.0' is bigger than media time '100.0'"
POST_END_PAST = "post_end is outside media bounds."
READ_WITH = pytest.mark.parametrize(
    "read_with", [None, 100.0], ids=["read with no length", "read at 100"]
)


class TestKeptPastTheEndJudgedAtTheLengthWritten:
    """A time past the end that `tla.keep_read_problems` keeps is judged at
    the length the document has when it is written, not at the call (FR-054).
    In a document read with no media length, it stays old only while the
    component as it was read is past that length by the same rule
    (TimeLineAnnotator/project-management#614, option c); in one read with a
    length, only if the component was read past the end by the same rule
    (TimeLineAnnotator/project-management#659, option b)."""

    @pytest.mark.parametrize(
        "through", [30.0, None], ids=["through a length of 30", "at 100"]
    )
    def test_an_end_moved_past_the_length_written_is_refused(self, through, tmp_path):
        # Shortened, edited and kept, lengthened again: refused, as the same
        # edit made at 100 is. Its post_end, past 100 as read, is old.
        doc = tla.loads(a_file(TEN_TO_40))
        doc.media_length = 100.0 if through is None else through
        fixed_in_part(doc, end=120.0)
        doc.media_length = 100.0
        assert [w.message for w in refused(doc, tmp_path)] == [END_120_PAST_100]

    def test_one_read_past_the_length_written_is_written(self, tmp_path):
        # TiLiA gives a file read with no length its media's length; a person
        # then changes the level of a hierarchy past it.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(10.0, 150.0, 0)))))
        doc.media_length = 100.0
        fixed_in_part(doc, level=1)
        read = tla.read(written(doc, tmp_path))
        assert read.timelines[FORM].components[FIRST].attrs["level"] == 1
        assert [w.message for w in read.warnings] == [
            "End time '150.0' is bigger than media time '100.0'"
        ]

    @pytest.mark.parametrize("at_the_call", [None, 30.0, 50.0, 100.0, 200.0])
    @pytest.mark.parametrize("length", [30.0, 50.0, 100.0])
    @READ_WITH
    def test_the_length_at_the_call_doesnt_count(
        self, read_with, length, at_the_call, tmp_path
    ):
        # From 10 to 40 at level 0; the level fixed and the end moved to 60, at
        # one length or none, then written at another: as the same edit made
        # at the length written, nothing of it past the end at the call
        # included (TimeLineAnnotator/project-management#665, option b). Its
        # post_end, past the end at each length, is old. Its end past the end
        # is old only with no length read, at 30, which the hierarchy as it was
        # read is past by its end; at 100 its end is within it.
        refusal = {
            (None, 30.0): [],
            (None, 50.0): ["End time '60.0' is bigger than media time '50.0'"],
            (100.0, 30.0): ["End time '60.0' is bigger than media time '30.0'"],
            (100.0, 50.0): ["End time '60.0' is bigger than media time '50.0'"],
        }.get((read_with, length), [])
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 40.0, 0, post_end=150.0))),
                )
            )
        )
        doc.media_length = at_the_call
        fixed_in_part(doc, level=1, end=60.0)
        doc.media_length = length
        if refusal:
            assert [w.message for w in refused(doc, tmp_path)] == refusal
        else:
            written(doc, tmp_path)

    @pytest.mark.parametrize(
        "length_first", [False, True], ids=["edited, then shortened", "shortened first"]
    )
    def test_read_with_a_length_either_order_is_refused(self, length_first, tmp_path):
        # Read at 100 past the end by its post_end alone. The edit moves its
        # end within 100, and 50 puts it past: new, whichever came first
        # (TimeLineAnnotator/project-management#659, option b; #587, option b).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 40.0, 0, post_end=150.0))),
                )
            )
        )
        if length_first:
            doc.media_length = 50.0
        fixed_in_part(doc, level=1, end=60.0)
        doc.media_length = 50.0
        assert [w.message for w in refused(doc, tmp_path)] == [
            "End time '60.0' is bigger than media time '50.0'"
        ]

    @READ_WITH
    @pytest.mark.parametrize("call", [False, True], ids=["unchanged", "fixed in part"])
    def test_past_a_shorter_length_by_the_rule_it_was_read_past_it_by(
        self, call, read_with, tmp_path
    ):
        # From 10 to 150 at level 0: past 100 by its end, and past 5 by its
        # start too, which one rule checks. Unchanged, it is old by whichever
        # of its times (FR-054); fixed in part and kept, by the rule it was
        # read past the end by.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 150.0, 0))),
                )
            )
        )
        doc.media_length = 100.0
        if call:
            fixed_in_part(doc, level=1)
        doc.media_length = 5.0
        written(doc, tmp_path)

    @READ_WITH
    def test_unchanged_past_a_shorter_length_by_another_rule(self, read_with, tmp_path):
        # Past 100 by its post_end alone, and past 50 by its end too: old, by
        # whichever of its times (FR-054), with a length read or none.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))),
                )
            )
        )
        doc.media_length = 50.0
        written(doc, tmp_path)

    @pytest.mark.parametrize(
        "at_the_call", [None, 200.0], ids=["with no length", "with a longer one"]
    )
    @READ_WITH
    def test_a_call_with_nothing_past_the_end_keeps_its_state(
        self, read_with, at_the_call, tmp_path
    ):
        # The call keeps the component's state for its times past the end
        # whatever the length at the call, none included: written at 100, its
        # post_end, past 100 as read, is old, as for the call made at 100
        # (TimeLineAnnotator/project-management#665, option b).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 40.0, 0, post_end=150.0))),
                )
            )
        )
        doc.media_length = at_the_call
        fixed_in_part(doc, level=1)
        doc.media_length = 100.0
        read = tla.read(written(doc, tmp_path))
        assert [w.message for w in read.warnings] == [POST_END_PAST]

    def test_a_call_with_no_length_on_one_read_with_no_problem(self, tmp_path):
        # Read with no length and no problem, its times were never compared
        # with one: its state is kept with no length at the call too.
        doc = tla.loads(a_file(TEN_TO_40))
        fixed_in_part(doc, end=50.0)
        doc.media_length = 100.0
        read = tla.read(written(doc, tmp_path))
        assert [w.message for w in read.warnings] == [POST_END_PAST]

    @pytest.mark.parametrize("shorter", [False, True], ids=["at 100", "at 5"])
    def test_unchanged_read_past_the_end_it_keeps_nothing_more(self, shorter, tmp_path):
        # Read at 100 past the end by its end and its post_end: as it was read,
        # it is old by whichever of its times (FR-054), at 5 by its start too,
        # so the call has nothing to keep for them.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 150.0, 1, post_end=160.0))),
                )
            )
        )
        if shorter:
            doc.media_length = 5.0
        read = list(doc.read_problems)
        tla.keep_read_problems(doc, FIRST)
        assert doc.read_problems == read
        written(doc, tmp_path)

    def test_a_kept_state_taken_back_to_the_one_read(self, tmp_path):
        # Read at 100 past the end by its post_end alone; fixed in part and
        # kept. An edit of `tla.edits` that takes it back to the state it was
        # read in keeps that state too (`keep_old`): as it was read, it is old
        # by whichever of its times, its end past 50 included (FR-054).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(100.0),
                    hierarchies((FIRST, at_level(10.0, 90.0, 0, post_end=150.0))),
                )
            )
        )
        fixed_in_part(doc, level=1)
        kept = problems.states_of(doc, FORM, [FIRST])
        changed(doc, FIRST, level=0)
        problems.keep_old(doc, FORM, kept)
        doc.media_length = 50.0
        written(doc, tmp_path)

    @READ_WITH
    def test_without_the_call_its_state_isnt_kept(self, read_with, tmp_path):
        # The same component changed with no call: a time past the end is new
        # on a component changed since it was read (FR-054).
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 40.0, 1, post_end=150.0))),
                )
            )
        )
        changed(doc, FIRST, label="A")
        doc.media_length = 100.0
        assert [w.message for w in refused(doc, tmp_path)] == [POST_END_PAST]

    def test_set_back_as_it_was_read_it_is_old_by_whichever_of_its_times(
        self, tmp_path
    ):
        # As an undo gives it back: as read, not compared with any length.
        doc = tla.loads(a_file(TEN_TO_40))
        doc.media_length = 30.0
        fixed_in_part(doc, end=120.0)
        changed(doc, FIRST, end=40.0)
        doc.media_length = 20.0
        written(doc, tmp_path)


def old_file_with_no_length(*hierarchy_attrs):
    content = json.loads(old_file(*hierarchy_attrs))
    del content["media_metadata"]["media length"]
    return json.dumps(content, indent=2).encode("utf-8")


class TestPastAFirstLength:
    """`tla.past_a_first_length`: in a document read with no media length that
    has one now, each component's time past it that a write keeps as old,
    never having been compared with a length, as a warning, with its rule's
    own text (FR-054; TimeLineAnnotator/project-management#496, point 1,
    option B, and #614, option c)."""

    @pytest.mark.parametrize("kind", PAST_THE_END)
    def test_a_component_past_it_has_a_warning(self, kind, tmp_path):
        timeline, change = PAST_THE_END[kind]
        doc = tla.loads(a_file(change))
        doc.media_length = 100.0
        (warning,) = tla.past_a_first_length(doc)
        assert (warning.place, warning.timeline_id, warning.component_id) == (
            component_place(timeline, FIRST),
            timeline,
            FIRST,
        )
        # Its line in what a write would write, as a refusal gives it.
        assert warning.line == line_of(writer.checked_bytes(doc), FIRST)
        assert (warning.reason, warning.other_ids, warning.more) == (
            warning.message,
            (),
            0,
        )
        # The file written warns about it so too.
        assert tla.read(written(doc, tmp_path)).warnings == [warning]

    def test_each_rule_it_breaks_has_its_own(self):
        doc = tla.loads(
            a_file(hierarchies((FIRST, at_level(10.0, 90.0, 1, post_end=150.0))))
        )
        doc.media_length = 50.0
        assert [w.message for w in tla.past_a_first_length(doc)] == [
            "End time '90.0' is bigger than media time '50.0'",
            POST_END_PAST,
        ]

    def test_in_the_order_of_the_file(self):
        doc = tla.loads(
            a_file(
                together(
                    hierarchies((FIRST, at_level(140.0, 150.0, 1))),
                    markers((SECOND, {"time": 150.0})),
                )
            )
        )
        doc.media_length = 100.0
        assert [w.component_id for w in tla.past_a_first_length(doc)] == [
            w.component_id
            for w in tla.loads(writer.checked_bytes(doc)).warnings
            if w.component_id is not None
        ]

    def test_one_kept_past_it_after_an_edit_is_listed(self, tmp_path):
        # TiLiA's case: listed when the length is given, and after the edit.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(10.0, 150.0, 0)))))
        doc.media_length = 100.0
        listed = [w.message for w in tla.past_a_first_length(doc)]
        fixed_in_part(doc, level=1)
        assert (
            listed
            == [w.message for w in tla.past_a_first_length(doc)]
            == ["End time '150.0' is bigger than media time '100.0'"]
        )
        written(doc, tmp_path)

    def test_one_kept_before_the_length_is_given_is_listed(self, tmp_path):
        # A person fixes part of a component before the media reports its
        # length, as a YouTube player does a moment after the file opens:
        # listed and written as with the length first
        # (TimeLineAnnotator/project-management#665, option b).
        doc = tla.loads(
            a_file(hierarchies((FIRST, at_level(10.0, 150.0, 0, pre_start=-5.0))))
        )
        fixed_in_part(doc, level=1)
        doc.media_length = 100.0
        assert [w.message for w in tla.past_a_first_length(doc)] == [
            "End time '150.0' is bigger than media time '100.0'"
        ]
        read = tla.read(written(doc, tmp_path))
        assert sorted(w.message for w in read.warnings) == [
            "End time '150.0' is bigger than media time '100.0'",
            "pre_start is outside media bounds.",
        ]

    @pytest.mark.parametrize(
        "through", [None, 30.0], ids=["without the call", "through a length of 30"]
    )
    def test_what_a_write_refuses_isnt_listed(self, through, tmp_path):
        # The end moved past the length given since: without the call, both
        # of its times past the end are new; kept through a shorter length,
        # its post_end, past 100 as read, is old.
        doc = tla.loads(a_file(TEN_TO_40))
        if through is None:
            doc.media_length = 100.0
            changed(doc, FIRST, end=120.0)
        else:
            doc.media_length = through
            fixed_in_part(doc, end=120.0)
            doc.media_length = 100.0
        listed = [w.message for w in tla.past_a_first_length(doc)]
        refusal = [w.message for w in refused(doc, tmp_path)]
        if through is None:
            assert (listed, refusal) == ([], [END_120_PAST_100, POST_END_PAST])
        else:
            assert (listed, refusal) == ([POST_END_PAST], [END_120_PAST_100])

    @pytest.mark.parametrize(
        "read_with, length",
        [(100.0, 50.0), (None, None), (None, -5.0)],
        ids=["read with a length", "with no length now", "one that isn't one"],
    )
    def test_nothing_else_and_nothing_checked(self, read_with, length, monkeypatch):
        # Read with a length, its times were compared with it, and the reader
        # warned about those past it. With no length, nothing is past the end.
        # Found so without a check.
        doc = tla.loads(
            a_file(
                together(
                    with_media_length(read_with),
                    hierarchies((FIRST, at_level(10.0, 90.0, 1, post_end=150.0))),
                )
            )
        )
        doc.media_length = length
        monkeypatch.setattr(writer, "checked_bytes", None)  # any check fails
        assert tla.past_a_first_length(doc) == []

    def test_nothing_in_a_quarters_file(self):
        # FR-080: its times are in quarter notes, and a media length in seconds.
        def change(content):
            content["time_unit"] = "quarters"

        doc = tla.loads(a_file(together(change, markers((FIRST, {"time": 150.0})))))
        doc.media_length = 100.0
        assert tla.past_a_first_length(doc) == []

    def test_nothing_once_written_with_a_length(self, tmp_path):
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 1)))))
        doc.media_length = 100.0
        assert len(tla.past_a_first_length(doc)) == 1
        written(doc, tmp_path)
        assert tla.past_a_first_length(doc) == []

    def test_listed_once_written_with_no_length(self, tmp_path):
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 1)))))
        written(doc, tmp_path)
        doc.media_length = 100.0
        assert len(tla.past_a_first_length(doc)) == 1

    def test_an_old_file_names_the_document_s_places(self, tmp_path):
        doc = tla.loads(
            old_file_with_no_length({"start": 10.0, "end": 150.0, "level": 1})
        )
        assert doc.media_length is None
        (timeline,) = doc.timelines
        (component,) = doc.timelines[timeline].components
        doc.media_length = 100.0
        (warning,) = tla.past_a_first_length(doc)
        assert (warning.place, warning.line) == (
            component_place(timeline, component),
            line_of(writer.checked_bytes(doc), component),
        )
        assert tla.read(written(doc, tmp_path)).warnings == [warning]

    def test_it_changes_nothing(self):
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(10.0, 150.0, 0)))))
        doc.media_length = 100.0
        fixed_in_part(doc, level=1)
        before = copy.deepcopy(doc)
        tla.past_a_first_length(doc)
        assert doc == before
        assert doc.read_problems == before.read_problems
        assert doc.warnings == before.warnings
        assert dict(doc.read_unmeasured) == dict(before.read_unmeasured)
        assert doc.unmeasured_edits == before.unmeasured_edits

    def test_it_raises_what_write_raises(self, tmp_path):
        # A measure table that names no timeline: the reader refuses the
        # timeline.
        doc = tla.loads(a_file(hierarchies((FIRST, at_level(140.0, 150.0, 1)))))
        doc.media_length = 100.0
        doc.timelines[FORM].attrs["measure_table"] = tla.new_id()
        with pytest.raises(tla.UnreadableFile) as writing:
            tla.write(tmp_path / "piece.tla", doc)
        with pytest.raises(tla.UnreadableFile) as listing:
            tla.past_a_first_length(doc)
        assert (listing.value.place, listing.value.line, listing.value.message) == (
            writing.value.place,
            writing.value.line,
            writing.value.message,
        )


# The others a warning names, by their ids (TimeLineAnnotator/project-management#601)

# One hierarchy over thirteen that don't touch each other: it names the first
# ten, and "and 3 more"; each of the last three names it.
OVER_13 = [make_id(400 + n) for n in range(13)]
ONE_OVER_13 = hierarchies(
    (FIRST, at_level(0.0, 95.0, 1)),
    *((key, at_level(7.0 * n, 7.0 * n + 5.0, 1)) for n, key in enumerate(OVER_13)),
)
THREE_CROSSING = hierarchies(
    (FIRST, at_level(0.0, 2.0, 1)),
    (SECOND, at_level(1.0, 3.0, 1)),
    (THIRD, at_level(1.5, 4.0, 1)),
)
SAME_TIME = "There is already a {} component at the selected position."


def read_with_others(change):
    """The warnings of a file with `change` that name others."""
    return [w for w in tla.loads(a_file(change)).warnings if w.other_ids]


def refused_with_no_length_read(tmp_path):
    # Read with no media length, crossing in pairs; a length given since, and
    # the third changed: each refusal names the third alone.
    doc = tla.loads(a_file(THREE_CROSSING))
    doc.media_length = 100.0
    doc.timelines[FORM].components[THIRD].attrs["label"] = "A"
    return refused(doc, tmp_path)


class TestTheOthersAWarningNames:
    @pytest.mark.parametrize(
        "found, expected",
        [
            (
                lambda tmp_path: read_with_others(
                    TestPdfMarkers.pdf_markers(
                        (FIRST, {"time": 1.0, "page_number": 1}),
                        (SECOND, {"time": 1.0, "page_number": 2}),
                    )
                ),
                [(FIRST, SAME_TIME.format("PDF page marker"), ((PDF, SECOND),))],
            ),
            (
                lambda tmp_path: read_with_others(
                    harmony_timeline((FIRST, harmony(1.0)), (SECOND, harmony(1.0)))
                ),
                [(FIRST, SAME_TIME.format("harmony"), ((HARMONIES, SECOND),))],
            ),
            (
                lambda tmp_path: read_with_others(
                    harmony_timeline((FIRST, mode(1.0)), (SECOND, mode(1.0)))
                ),
                [(FIRST, SAME_TIME.format("mode"), ((HARMONIES, SECOND),))],
            ),
            (
                # A warning for each rule: at one place, and crossing.
                lambda tmp_path: read_with_others(
                    hierarchies(
                        (FIRST, at_level(0.0, 2.0, 1)),
                        (SECOND, at_level(0.0, 2.0, 1)),
                        (THIRD, at_level(0.0, 2.0, 1)),
                    )
                ),
                [
                    (
                        FIRST,
                        "There is already a hierarchy component at the selected"
                        " position.",
                        ((FORM, SECOND), (FORM, THIRD)),
                    ),
                    (FIRST, OVERLAP, ((FORM, SECOND), (FORM, THIRD))),
                    (
                        SECOND,
                        "There is already a hierarchy component at the selected"
                        " position.",
                        ((FORM, THIRD),),
                    ),
                    (SECOND, OVERLAP, ((FORM, THIRD),)),
                ],
            ),
            (
                refused_with_no_length_read,
                [
                    (FIRST, OVERLAP, ((FORM, THIRD),)),
                    (SECOND, OVERLAP, ((FORM, THIRD),)),
                ],
            ),
        ],
        ids=[
            "PDF markers at one time",
            "harmonies at one time",
            "modes at one time",
            "three hierarchies at one place",
            "a refusal after a length, read with none",
        ],
    )
    def test_their_ids(self, found, expected, tmp_path):
        warnings = found(tmp_path)
        assert [(w.component_id, w.reason, w.other_ids) for w in warnings] == expected
        assert all(w.more == 0 for w in warnings)

    def test_a_refusal_counts_only_the_others_that_changed(self, tmp_path):
        # The hierarchy names ten of the thirteen, and 3 more; one of the ten
        # changed, and the refusal names it alone, with no more
        # (FR-054: a refusal names the others that changed).
        doc = tla.loads(a_file(ONE_OVER_13))
        doc.timelines[FORM].components[OVER_13[2]].attrs["label"] = "A"
        (refusal,) = refused(doc, tmp_path)
        assert (refusal.component_id, refusal.other_ids, refusal.more) == (
            FIRST,
            ((FORM, OVER_13[2]),),
            0,
        )
        assert refusal.reason == OVERLAP
        assert refusal.message.endswith(
            f"(other component: line {line_of(writer.checked_bytes(doc), OVER_13[2])},"
            f" {component_place(FORM, OVER_13[2])})"
        )

    def test_one_that_changed_past_the_ten_named_is_refused(self, tmp_path):
        # Past the ten the hierarchy names, it names the hierarchy itself, and
        # that is what a refusal gives.
        doc = tla.loads(a_file(ONE_OVER_13))
        doc.timelines[FORM].components[OVER_13[11]].attrs["label"] = "A"
        assert [
            (w.component_id, w.other_ids, w.more) for w in refused(doc, tmp_path)
        ] == [(OVER_13[11], ((FORM, FIRST),), 0)]
