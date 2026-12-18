"""Materialize the public template only after the Builder commit exists."""

from pathlib import Path
import re
import sys

root, revision = Path(sys.argv[1]), sys.argv[2]
if not re.fullmatch("[0-9a-f]{40}", revision):
    raise ValueError("A full reviewed Builder SHA is required")
source = root / ".github/workflows/release-extension.yml.in"
target = source.with_suffix("")
with target.open("x", encoding="utf-8", newline="\n") as output:
    output.write(source.read_text(encoding="utf-8").replace("@BUILDER_SHA", "@" + revision))
source.unlink()
