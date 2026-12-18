"""Bind an externally built candidate to the caller's extension and release notes."""

import json
from pathlib import Path
import sys

from publish_release import release_notes


def check(directory):
    expected = json.loads(Path("extension/package.json").read_bytes())
    actual = json.loads(next(directory.glob("*.package.json")).read_bytes())
    if actual != expected:
        raise ValueError("Release manifest differs from extension/package.json")
    release_notes(expected["version"])


if __name__ == "__main__":
    check(Path(sys.argv[1]))
