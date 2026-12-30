import importlib.util
from pathlib import Path

import sstvmax

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_notes", ROOT / "packaging" / "release_notes.py")
release_notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_notes)

SAMPLE = """# What's new

## 1.1

- second

## 1.0

- first
"""


def test_picks_one_version():
    assert release_notes.notes("1.1", SAMPLE) == "- second"
    assert release_notes.notes("1.0", SAMPLE) == "- first"
    assert release_notes.notes("0.9", SAMPLE) == ""


def test_current_version_has_an_entry():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert release_notes.notes(sstvmax.__version__, text)
