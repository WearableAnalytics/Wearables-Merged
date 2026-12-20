"""The VERSION file is X.Y: CI publishes the image as X.Y.<commits since VERSION changed>, and the image updater in
production only follows plain X.Y.Z tags."""

import re
from pathlib import Path

VERSION = Path(__file__).resolve().parents[1] / "VERSION"


def test_version_is_major_dot_minor():
    assert re.fullmatch(r"\d+\.\d+", VERSION.read_text().strip())
