"""Repository rules that keep the UI design out of the repo: no design folder, no links to it, images only in web/."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_SUFFIXES = {".html", ".htm", ".css", ".tsx", ".jsx"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif"}
# built from pieces so this file does not match its own scan
DESIGN_LINKS = ("claude.ai" + "/artifact", "claude.ai" + "/code/artifact")


def tracked_files() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return sorted(p for p in out.decode("utf-8").split("\0") if p)


def design_files(paths: list[str]) -> list[str]:
    return [p for p in paths if p.split("/")[0] == "mo-phong"]


def misplaced_files(paths: list[str]) -> list[str]:
    return [p for p in paths
            if Path(p).suffix.lower() in FRONTEND_SUFFIXES | IMAGE_SUFFIXES and p.split("/")[0] != "web"]


def files_with_design_links(paths: list[str], read) -> list[str]:
    return [p for p in paths if any(link in read(p) for link in DESIGN_LINKS)]


def read_text(path: str) -> str:
    try:
        return (ROOT / path).read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        return ""


def test_AGENTS_2_4_no_design_folder_is_tracked():
    assert design_files(tracked_files()) == []


def test_AGENTS_2_4_frontend_and_image_files_live_only_in_web():
    assert misplaced_files(tracked_files()) == []


def test_AGENTS_2_4_no_tracked_file_links_to_the_design():
    assert files_with_design_links(tracked_files(), read_text) == []


def test_AGENTS_2_4_the_checks_flag_what_they_should():
    paths = ["mo-phong/Main.dc.html", "docs/a.md", "web/app.tsx", "docs/shot.PNG", "src/x.css", "web/logo.svg",
             "tests/test_x.py"]
    assert design_files(paths) == ["mo-phong/Main.dc.html"]
    assert misplaced_files(paths) == ["mo-phong/Main.dc.html", "docs/shot.PNG", "src/x.css"]
    texts = {"docs/a.md": "xem https://" + DESIGN_LINKS[0] + "/abc", "tests/test_x.py": DESIGN_LINKS[1]}
    assert files_with_design_links(paths, lambda p: texts.get(p, "")) == ["docs/a.md", "tests/test_x.py"]
