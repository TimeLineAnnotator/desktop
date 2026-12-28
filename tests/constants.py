from pathlib import Path

EXAMPLE_MEDIA_PATH = str(
    (Path(__file__).parent / "resources" / "example.mp3").resolve()
).replace("\\", "/")
EXAMPLE_MEDIA_DURATION = 9.952
EXAMPLE_MEDIA_SCALE_FACTOR = EXAMPLE_MEDIA_DURATION / 100
EXAMPLE_PDF_PATH = str(
    (Path(__file__).parent / "resources" / "example.pdf").resolve()
).replace("\\", "/")
EXAMPLE_MUSICXML_PATH = str(
    (Path(__file__).parent / "resources" / "example.musicxml").resolve()
).replace("\\", "/")
EXAMPLE_MULTISTAFF_MUSICXML_PATH = str(
    (Path(__file__).parent / "resources" / "example_multistaff.musicxml").resolve()
).replace("\\", "/")
EXAMPLE_RESTS_ONLY_MUSICXML_PATH = str(
    (Path(__file__).parent / "resources" / "example_rests_only.musicxml").resolve()
).replace("\\", "/")
# Four measures of 4/4 after a measure 0 with no notes, so of no length.
EXAMPLE_EMPTY_MEASURE_ZERO_MUSICXML_PATH = str(
    (
        Path(__file__).parent
        / "resources"
        / "example_measure_zero_without_notes.musicxml"
    ).resolve()
).replace("\\", "/")
# Why "Add measure zero" refuses a measure zero of no length.
MEASURE_ZERO_OF_NO_LENGTH = (
    "Measure zero would have no length: it would start where the first measure"
    " starts."
)
EXAMPLE_YT_URL = "https://youtu.be/6TtjniGQqAc?si=KDINcHVRsl4cH8Rn"
