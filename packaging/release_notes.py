"""Print the CHANGELOG.md entry for one version (used by the release job).

    python packaging/release_notes.py 0.5.1
"""
import sys
from pathlib import Path


def notes(version, text):
    out, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip() == version
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


if __name__ == "__main__":
    path = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    body = notes(sys.argv[1], path.read_text(encoding="utf-8"))
    if not body:
        sys.exit(f"CHANGELOG.md has no entry for {sys.argv[1]}")
    print(body)
