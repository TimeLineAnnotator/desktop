from pathlib import Path

import soundfile


def source_error(source_path: Path | str) -> str | None:
    """None if `source_path` is an audio file `export_audio` can read;
    otherwise why it isn't."""
    try:
        soundfile.info(str(source_path))
    except (soundfile.LibsndfileError, OSError) as e:
        return str(e)
    return None


def export_audio(
    source_path: Path | str,
    destination_path: Path,
    start_time: float,
    end_time: float,
) -> None:
    if isinstance(source_path, Path):
        source_path = source_path.resolve()

    # Decode only the requested frames, not the whole file: exporting several
    # segments would otherwise decode the source once per segment.
    with soundfile.SoundFile(source_path) as source:
        sample_rate = source.samplerate
        start = min(int(start_time * sample_rate), source.frames)
        stop = min(int(end_time * sample_rate), source.frames)
        source.seek(start)
        requested_section = source.read(max(stop - start, 0))

    soundfile.write(destination_path, requested_section, sample_rate)
