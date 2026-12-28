from functools import cache, lru_cache
from typing import Any, NamedTuple

import music21

from tilia.timelines.harmony.constants import (
    CADENTIAL_SIX_FOUR_TONE,
    INT_TO_NOTE_NAME,
    INT_TO_ROMAN,
    NOTE_NAME_TO_INT,
)
from tilia.timelines.harmony.validators import validate_applied_to, validate_quality
from tilia.ui.timelines.harmony.constants import QUALITY_TO_ABBREVIATION, Accidental
from tilia_core.rules import split_added_tone

# Stands in a label where TiLiA can't read what the file holds: a file can hold
# a value TiLiA doesn't know, as the reader keeps a component that breaks a rule.
UNREADABLE = "?"


def with_unknown(items: list[tuple[str, Any]], value: Any) -> list[tuple[str, Any]]:
    """An inspector's choices, and `value` when it isn't one of them, a value a
    file can hold that TiLiA can't read, as the file has it and marked
    "(unknown)", so that it stays until another is picked (Anne, 2026-11-13,
    TimeLineAnnotator/project-management#553 and #563)."""
    if any(data == value for _, data in items):
        return items
    return [*items, (f"{value} (unknown)", value)]


class _ScaleDegree(NamedTuple):
    step: str
    alter: float
    pitch_class: int


@cache
def _scale_degrees(tonic: str, mode: str) -> tuple[_ScaleDegree, ...]:
    """
    The steps, alterations and pitch classes of a key's scale, by tonic name
    and mode. music21 realizes `Key.pitches` anew on every read, which is most
    of a label's cost, so they are kept here, as values no caller can change.
    """
    return tuple(
        _ScaleDegree(p.step, p.alter, p.pitchClass)
        for p in music21.key.Key(tonic, mode=mode).pitches
    )


@lru_cache(maxsize=256)
def _chord_symbol(
    figure: str, inversion: int | None = None
) -> music21.harmony.ChordSymbol:
    """
    The chord symbol for a figure and inversion. Building one takes music21 a
    few milliseconds, and labels build the same few over and over: a chord's
    label in every key, or a label redrawn. The symbols are shared, so they are
    only read, and only in this module.
    """
    return music21.harmony.ChordSymbol(figure, inversion=inversion)


def _key_scale_degrees(key: music21.key.Key) -> tuple[_ScaleDegree, ...]:
    return _scale_degrees(key.tonic.name, key.mode)


def _handle_special_qualities(quality: str) -> str | None:
    match quality:
        case "Italian":
            return "It6+"
        case "French":
            return "Fr6+"
        case "German":
            return "Gr6+"
        case "Neapolitan":
            return "N6"


# Qualities whose notation is bespoke at every inversion and cannot be
# derived from chord structure.
QUALITY_TO_ROMAN_NUMERAL_SUFFIX = {
    "seventh-flat-five": ("7((b5))", None, None, None),
    "major-sixth": ("((6))", "6((4))", "64((2))", "7"),
    "minor-sixth": ("((6))", "6((4))", "64((2))", "7"),
    "suspended-second": ("52", "74", "54", None),
    "suspended-fourth": ("54", "52", "74", None),
    "suspended-fourth-seventh": ("74", "54", "52", None),
    "pedal": ("`p`e`d", None, None, None),
    "power": ("5", None, None, None),
    "Tristan": ("`t`r`i`s`t", None, None, None),
}

INT_TO_APPLIED_TO_SUFFIX = {
    0: "",
    1: "/II",
    2: "/III",
    3: "/IV",
    4: "/V",
    5: "/VI",
    6: "/VII",
}

_TRIAD_QUALITIES = frozenset({"major", "minor", "augmented", "diminished"})

# Derived from the static table so _get_chord_size skips them correctly.
_STATIC_QUALITIES = frozenset(QUALITY_TO_ROMAN_NUMERAL_SUFFIX)


def _get_inv_prefix(quality: str) -> str:
    """Return the quality prefix prepended to the inversion figured-bass string."""
    if quality.startswith("half-diminished"):
        return "o\\"
    if quality.startswith("diminished"):
        return "o"
    # Augmented 7th chords use no prefix in inversions (only at root position).
    if quality.startswith("augmented") and "seventh" not in quality:
        return "+"
    return ""


def _get_chord_size(quality: str) -> str | None:
    """Return chord-size category for dynamic dispatch; None means use the static table."""
    if quality in _STATIC_QUALITIES:
        return None
    if quality in _TRIAD_QUALITIES:
        return "triad"
    if "seventh" in quality:
        return "seventh"
    if "ninth" in quality:
        return "ninth"
    if "11th" in quality:
        return "eleventh"
    if "13th" in quality:
        return "thirteenth"
    return None


_EXTENSION_NUMBERS = {"seventh": 7, "ninth": 9, "eleventh": 11, "thirteenth": 13}

# MusAnalysis raises a lone "#" or "b" beside a figure, but reads two in a row
# as the accidentals of a two-figure stack and drops the second below the
# first. So a lone figure's double sharp is a raised x ("^x", as a numeral's is
# "`x"), and its double flat's two flats are kept apart by a zero-width
# non-joiner.
_LONE_FIGURE_ACCIDENTAL = {"#": "#", "##": "^x", "-": "b", "--": "b\u200cb"}


def _root_position_suffix(
    quality: str, note_name: str, key: music21.key.Key, applied_to: int
) -> str:
    """
    Compute the root-position suffix: the quality prefix, then the extension's
    number. As in the inversions' figures, the number stands for the interval
    the key gives, so it takes an accidental when the extension is not in the
    key: in C major, Cmaj7 is I7 and C7 is Ib7. Applied chords get no
    accidental, as their numeral gets no accidental prefix. Nor does a fully
    diminished seventh, whose ° already says its seventh is diminished: in
    C major, Bo7 is viio7.
    """
    if quality.startswith("half-diminished"):
        prefix = "o\\"
    elif quality.startswith("diminished"):
        prefix = "o"
    elif quality.startswith("augmented"):
        prefix = "+"
    else:
        prefix = ""

    size = _get_chord_size(quality)
    if size not in _EXTENSION_NUMBERS:
        return prefix

    number = _EXTENSION_NUMBERS[size]
    if applied_to or quality == "diminished-seventh":
        return prefix + str(number)

    sym = _chord_symbol(note_name + QUALITY_TO_ABBREVIATION[quality])
    figures = _get_figures(sym, key, quality)
    idx = _figure_index_for_pitch(figures, sym.getChordStep(number), sym.bass())
    modifier = figures[idx][1] if idx is not None else None
    accidental = _LONE_FIGURE_ACCIDENTAL.get(modifier, _fmt_mod(modifier))
    return prefix + accidental + str(number)


def format_added_tone(tone: str) -> str:
    """
    Write a quality's added tone in raised parentheses, as a seventh-flat-five
    writes its flat fifth: "((b9))". Return "" for no tone.
    """
    if not tone:
        return ""
    if tone == CADENTIAL_SIX_FOUR_TONE:
        # Raised parentheses hold one figure, so "((64))" leaves the 4 out.
        # MusAnalysis stacks the cadential six-four's 6 over its 4 in plain
        # parentheses, as "(64)".
        return f"({tone})"
    # In raised parentheses, MusAnalysis draws "11" over the closing
    # parenthesis. A zero-width non-joiner between the two 1s keeps them apart.
    return "((" + tone.replace("11", "1\u200c1") + "))"


def _fmt_mod(mod: str | None, none_str: str = "") -> str:
    return none_str if mod is None else mod.replace("-", "b")


def _figs_to_str(figures: list[tuple[int, str | None]]) -> str:
    # The "%" stack is a fixed three-slot construct: MusAnalysis pairs each of
    # three single-character accidental slots with one of three numbers, and
    # consumes "s" as a slot left blank. Any other shape overflows it — a
    # different figure count, or a double accidental needing two characters —
    # and the placeholders are then drawn as literal letters next to the
    # numeral. Those fall back to the inline form, which has no blank slot and
    # so must contribute nothing for an unaccidented figure.
    slots = [_fmt_mod(mod, "s") for _, mod in figures]
    nums = "".join(str(n) for n, _ in figures)
    if len(slots) == 3 and all(len(slot) == 1 for slot in slots):
        return "%" + "".join(slots) + nums
    return "".join(_fmt_mod(mod) for _, mod in figures) + nums


def _figure_index_for_pitch(
    figures: list[tuple[int, str | None]],
    pitch: music21.pitch.Pitch | None,
    bass: music21.pitch.Pitch,
) -> int | None:
    """Return index in figures for pitch above bass; None if pitch is None or == bass."""
    if pitch is None:
        return None
    interval = music21.interval.Interval(bass, pitch)
    generic = _to_ascending_generic(interval.generic.directed)
    if generic <= 1:
        return None
    for i, (num, _) in enumerate(figures):
        if num == generic:
            return i
    return None


def _to_ascending_generic(generic: int) -> int:
    """
    Normalise a directed generic interval to an ascending value in [1, 7].

    Negative (descending) intervals are converted to their ascending diatonic
    complement: a descending 3rd becomes an ascending 6th (3 + 6 = 9).
    Values outside [1, 7] — including those produced by the complement step —
    are then folded back into [1, 7] by modular reduction.  The result of 1
    indicates the bass pitch itself (unison or octave equivalent).
    """
    if generic < 0:
        generic = 8 - (-generic - 1) % 7
    return (generic - 1) % 7 + 1


def _raised_minor_tones(
    sym: music21.harmony.ChordSymbol, key: music21.key.Key, quality: str
) -> set[str]:
    """
    The names of the root, third and fifth that are the raised sixth or seventh
    of a minor key. The numeral's case and the chord's quality already say so.
    So does the ø of a half-diminished seventh, which says that its seventh is
    minor, as the ° of a fully diminished seventh says that its seventh is
    diminished: the seventh is included for that chord.
    """
    if key.mode != "minor":
        return set()
    key_pitches = _key_scale_degrees(key)
    natural = {p.step: p.alter for p in key_pitches[:7]}
    sixth_and_seventh = {key_pitches[5].step, key_pitches[6].step}
    tones = [sym.root(), sym.third, sym.fifth]
    if quality == "half-diminished-seventh":
        tones.append(sym.seventh)
    return {
        t.name
        for t in tones
        if t is not None
        and t.step in sixth_and_seventh
        and round(t.alter - natural[t.step]) == 1
    }


def _get_figures(
    sym: music21.harmony.ChordSymbol,
    key: music21.key.Key,
    quality: str,
) -> list[tuple[int, str | None]]:
    """
    Compute figured bass (interval, modifier) pairs for each non-bass chord
    tone, where the modifier reflects the deviation from the diatonic pitch at
    that scale degree above the bass in the given key. A root, third or fifth
    that is the raised sixth or seventh of a minor key has none, nor has a
    half-diminished seventh's seventh.
    """
    bass = sym.bass()
    key_pitches = _key_scale_degrees(key)
    key_steps = [p.step for p in key_pitches]
    try:
        bass_idx = key_steps.index(bass.step)
    except ValueError:
        bass_idx = None

    raised_tones = _raised_minor_tones(sym, key, quality)
    figures: list[tuple[int, str | None]] = []
    seen: set[int] = set()
    for pitch in sym.pitches:
        if pitch.step == bass.step:
            continue
        generic = _to_ascending_generic(
            music21.interval.Interval(bass, pitch).generic.directed
        )
        if generic <= 1 or generic in seen:
            continue
        seen.add(generic)
        if bass_idx is None:
            figures.append((generic, None))
        else:
            diatonic_idx = (bass_idx + generic - 1) % 7
            diff = round(pitch.alter - key_pitches[diatonic_idx].alter)
            if pitch.name in raised_tones:
                diff = 0  # the numeral's case or the quality symbol says so
            figures.append((generic, Accidental.get_from_int("music21", diff) or None))

    figures.sort(key=lambda x: -x[0])
    return figures


def _chord_fb(
    sym: music21.harmony.ChordSymbol,
    key: music21.key.Key,
    quality: str,
) -> str:
    """
    Universal figured bass for any chord at any inversion.
    Treats the chord as root + 3rd + 5th + extension; all intermediates (7th of
    9th chords, 7th+9th of 11th chords, etc.) are always implied and dropped
    unconditionally. Of the remaining figures, drops the diatonic 5th first; if
    the 5th is non-diatonic, drops the diatonic 3rd instead (only when the chord
    has an extension, so triads in 2nd inversion keep both 3rd and 5th).
    """
    figures = _get_figures(sym, key, quality)
    bass = sym.bass()
    size = _get_chord_size(quality)

    if quality == "diminished-seventh":
        # As in root position, the ° already says the seventh is diminished, so
        # its figure takes no accidental: in C major, Bo7's first inversion is
        # viio65.
        seventh_idx = _figure_index_for_pitch(figures, sym.seventh, bass)
        if seventh_idx is not None:
            figures[seventh_idx] = (figures[seventh_idx][0], None)

    # Drop intermediate extensions unconditionally (always implied by chord type).
    intermediates: list[music21.pitch.Pitch | None] = []
    if size in ("ninth", "eleventh", "thirteenth"):
        intermediates.append(sym.seventh)
    if size in ("eleventh", "thirteenth"):
        intermediates.append(sym.getChordStep(9))
    if size == "thirteenth":
        intermediates.append(sym.getChordStep(11))

    for pitch in intermediates:
        idx = _figure_index_for_pitch(figures, pitch, bass)
        if idx is not None:
            figures.pop(idx)

    # Drop 5th if diatonic; if the 5th is non-diatonic (must show it) or in the
    # bass, drop the diatonic 3rd instead — but only when the chord has an
    # extension (triads in 2nd inversion need both figures).
    fifth_idx = _figure_index_for_pitch(figures, sym.fifth, bass)
    if fifth_idx is not None and figures[fifth_idx][1] is None:
        figures.pop(fifth_idx)
    elif sym.seventh is not None:
        third_idx = _figure_index_for_pitch(figures, sym.third, bass)
        if third_idx is not None and figures[third_idx][1] is None:
            figures.pop(third_idx)

    return _figs_to_str(figures)


# The last inversion of each chord size, which puts its highest tone in the bass.
_LAST_INVERSION = {"triad": 2, "seventh": 3, "ninth": 4, "eleventh": 5, "thirteenth": 6}


def _compute_quality_suffix(
    quality: str,
    note_name: str,
    inversion: int,
    key: music21.key.Key,
) -> str | None:
    """
    The figures of the quality's chord in an inversion, or None past the
    chord's last one, which music21 can't build: the label is then the root
    position's. A slash chord whose bass isn't one of the chord's tones gets
    there, as music21 gives the bass's place in a stack of thirds: C9/F is 5,
    and C9/A 6.
    """
    size = _get_chord_size(quality)
    if inversion > _LAST_INVERSION[size]:
        return None
    abbrev = QUALITY_TO_ABBREVIATION[quality]
    sym = _chord_symbol(note_name + abbrev, inversion)
    return _get_inv_prefix(quality) + _chord_fb(sym, key, quality)


def _get_note_degree(key: music21.key.Key, note):
    steps = [p.step for p in _key_scale_degrees(key)]
    return (
        steps.index(note.step) + 1
    )  # +1 is needed because music21's degrees are 1-based


def _get_roman_numeral_accidental(
    key: music21.key.Key,
    note_step: int,
    note_accidental: int,
    is_lower_case: bool,
) -> float:
    tonic = INT_TO_NOTE_NAME[note_step]
    accidental_symbol = Accidental.get_from_int("music21", note_accidental)
    note = music21.note.Note(tonic + accidental_symbol)
    degree = _get_note_degree(key, note)

    if key.mode == "minor" and degree in (6, 7):
        # As in music21's RomanNumeral, the numeral's case chooses the degree
        # the accidental is measured from: vi and vii are the raised sixth and
        # seventh, VI and VII the natural ones. So a typed label gives back the
        # chord it labels.
        natural_alter = key.pitchFromDegree(degree).alter
        return note.pitch.alter - (natural_alter + (1 if is_lower_case else 0))

    is_diatonic = (note.step, note.pitch.pitchClass) in (
        (p.step, p.pitch_class) for p in _key_scale_degrees(key)
    )
    if is_diatonic:
        return 0

    key_degree_pitch = key.pitchFromDegree(degree)
    if key_degree_pitch is None:
        return 0
    key_degree_accidental = key_degree_pitch.alter
    return note.pitch.alter - key_degree_accidental


def to_roman_numeral(
    step: int,
    accidental: int,
    quality: str,
    key: music21.key.Key,
    applied_to: int,
    inversion: int,
) -> str:
    return _to_roman_numeral(
        step, accidental, quality, key.tonic.name, key.mode, applied_to, inversion
    )


@cache
def _key(tonic: str, mode: str) -> music21.key.Key:
    """A key, shared, so only read, and only in this module."""
    return music21.key.Key(tonic, mode=mode)


@lru_cache(maxsize=4096)
def _to_roman_numeral(
    step: int,
    accidental: int,
    quality: str,
    tonic: str,
    mode: str,
    applied_to: int,
    inversion: int,
) -> str:
    """
    A label depends on its key only through the key's tonic and mode, so labels
    are kept by those: a timeline draws the same labels again on every redraw.
    """
    key = _key(tonic, mode)
    known_quality = validate_quality(quality)
    if validate_applied_to(applied_to):
        applied_to_suffix = INT_TO_APPLIED_TO_SUFFIX[applied_to]
    else:
        # Left out of the numeral, and marked where it would be.
        applied_to, applied_to_suffix = 0, "/" + UNREADABLE
    # A quality with an added tone is written as its base quality, then the tone.
    quality, added_tone = split_added_tone(quality)
    if result := _handle_special_qualities(quality):
        return result

    key_step = NOTE_NAME_TO_INT[key.tonic.step]
    numeral = INT_TO_ROMAN[(step - key_step - applied_to) % 7]
    is_lower_case = quality.startswith(("minor", "diminished", "half-diminished"))
    if is_lower_case:
        numeral = numeral.lower()

    result_accidental = _get_roman_numeral_accidental(
        key, step, accidental, is_lower_case
    )
    # Applied chords require a different calculation of their prefixes.
    # For now, let's leave them without a prefix, as that will be,
    # by far, the most common correct prefix.
    result_prefix = (
        Accidental.get_from_int("musanalysis", round(result_accidental))
        if not applied_to
        else ""
    )

    if not known_quality:
        # The numeral and the mark, at every inversion, since the bass can't be
        # known (Anne, 2026-11-13, TimeLineAnnotator/project-management#553).
        return result_prefix + numeral + UNREADABLE + applied_to_suffix

    size = _get_chord_size(quality)
    if size is not None:
        note_name = INT_TO_NOTE_NAME[step] + Accidental.get_from_int(
            "music21", accidental
        )
        if inversion > 0:
            quality_suffix = _compute_quality_suffix(quality, note_name, inversion, key)
            if quality_suffix is None:
                quality_suffix = _root_position_suffix(
                    quality, note_name, key, applied_to
                )
        else:
            quality_suffix = _root_position_suffix(quality, note_name, key, applied_to)
    else:
        suffix_table = QUALITY_TO_ROMAN_NUMERAL_SUFFIX.get(quality)
        quality_suffix = (
            suffix_table[inversion]
            if suffix_table and inversion < len(suffix_table)
            else None
        )
        if quality_suffix is None:
            quality_suffix = (suffix_table[0] if suffix_table else "") or ""

    quality_suffix += format_added_tone(added_tone)

    if "11th" in quality:
        quality_suffix += "    "

    return result_prefix + numeral + quality_suffix + applied_to_suffix
