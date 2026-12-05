"""Tests for the local pygrep hooks in .pre-commit-config.yaml.

The repo-wide check also runs the hook's pattern over the source tree, so CI
(which runs pytest but not pre-commit) fails when a new hit lands.
"""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent


def _local_hook(hook_id: str) -> dict:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text())
    for repo in config["repos"]:
        if repo["repo"] != "local":
            continue
        for hook in repo["hooks"]:
            if hook["id"] == hook_id:
                return hook
    raise LookupError(hook_id)


LOOKUP = _local_hook("timeline-lookup-helpers")
# pygrep compiles the entry as bytes and searches each line on its own.
LOOKUP_PATTERN = re.compile(LOOKUP["entry"].encode())
LOOKUP_EXCLUDE = re.compile(LOOKUP["exclude"])


def _matches(line: str) -> bool:
    return LOOKUP_PATTERN.search(line.encode()) is not None


@pytest.mark.parametrize(
    "line",
    [
        "tls = [tl for tl in get(Get.TIMELINES) if isinstance(tl, BeatTimeline)]",
        "uis = [t for t in get(Get.TIMELINE_UIS) if isinstance(t, MarkerTimelineUI)]",
        "x = [tl for tl in tls.get_timelines() if isinstance(tl, RangeTimeline)]",
        "x = [t for t in self.tluis.get_timeline_uis() if isinstance(t, X)]",
        "x = [t for t in tluis if isinstance(t, PdfTimelineUI)][0]",
        "x = next(t for t in tluis if isinstance(t, RangeTimelineUI))",
        "x = {tl for tl in tls if isinstance(tl, BeatTimeline)}",
    ],
)
def test_lookup_flags_hand_rolled_filters(line):
    assert _matches(line)


@pytest.mark.parametrize(
    "line",
    [
        # the helpers themselves
        "x = tluis.get_timeline_uis_by_type(PdfTimeline)",
        "x = tls.get_timeline_by_attr('name', 'First')",
        # iterating without a filter, or filtering on something else
        "names = [t.get_data('name') for t in tluis]",
        "assert not any(isinstance(t, RangeTimeline) for t in tls.get_timelines())",
        "x = [c for c in tlui if isinstance(c, Marker)]",
        "x = [tl for tl in timelines if isinstance(tl, BeatTimeline)]",
        "x = [t for t in tluis if t.get_data('name') == 'First']",
    ],
)
def test_lookup_ignores_other_code(line):
    assert not _matches(line)


@pytest.mark.parametrize(
    "path, excluded",
    [
        ("tests/test_lint_hooks.py", True),
        ("tilia/ui/timelines/collection/collection.py", False),
        ("tilia/ui/windows/fill_beat_timeline.py", False),
    ],
)
def test_lookup_exempts_only_this_file(path, excluded):
    assert bool(LOOKUP_EXCLUDE.search(path)) is excluded


def test_lookup_has_no_hits_in_repo():
    # Same files pre-commit checks with `types: [python]`: tracked *.py files.
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.split("\0")
    hits = []
    for rel in filter(None, tracked):
        if LOOKUP_EXCLUDE.search(rel):
            continue
        for lineno, line in enumerate((ROOT / rel).read_bytes().splitlines(), 1):
            if LOOKUP_PATTERN.search(line):
                hits.append(f"{rel}:{lineno}: {line.decode().strip()}")
    assert not hits, LOOKUP["name"] + "\n" + "\n".join(hits)
