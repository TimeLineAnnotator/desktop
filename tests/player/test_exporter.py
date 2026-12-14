import pytest
import soundfile

from tilia.media import exporter


@pytest.mark.parametrize("filename", ["example.wav", "example.ogg", "example.mp3"])
def test_exports_the_same_frames_as_slicing_the_whole_file(
    resources, tmp_path, filename
):
    source = resources / filename
    destination = tmp_path / "out.wav"

    exporter.export_audio(source, destination, start_time=1.5, end_time=4)

    # What exporting did when it decoded the whole file and sliced it.
    array, sample_rate = soundfile.read(source)
    expected_path = tmp_path / "expected.wav"
    soundfile.write(
        expected_path,
        array[int(1.5 * sample_rate) : int(4 * sample_rate)],
        sample_rate,
    )
    exported, exported_rate = soundfile.read(destination)
    expected, expected_rate = soundfile.read(expected_path)
    assert exported_rate == expected_rate
    assert exported.shape == expected.shape
    if filename.endswith(".mp3"):
        # Seeking in an MP3 decodes the frames with float noise (< 1e-6), which
        # can flip the last bit of a 16-bit sample, so allow that much.
        assert exported == pytest.approx(expected, abs=1 / 2**15)
    else:
        assert (exported == expected).all()


def test_segment_past_the_end_is_cut_at_the_end(resources, tmp_path):
    source = resources / "example.wav"
    destination = tmp_path / "out.wav"
    duration = soundfile.info(source).duration

    exporter.export_audio(
        source, destination, start_time=duration - 1, end_time=duration + 5
    )

    assert soundfile.info(destination).duration == pytest.approx(1, abs=0.01)


def test_source_error_is_none_for_readable_audio(resources):
    assert exporter.source_error(resources / "example.wav") is None


def test_source_error_says_why_source_is_unreadable(tmp_path):
    source = tmp_path / "broken.wav"
    source.write_bytes(b"not audio")

    assert exporter.source_error(source)
    assert exporter.source_error(tmp_path / "missing.wav")
