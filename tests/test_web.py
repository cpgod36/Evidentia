"""Part 12 tests on the screens' own files (web/): what a person reads (12.T22) and what the build carries (12.T19).

The scans read the source the screens are built from, and the build in web/dist when there is one.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from evidentia.dossier import FORBIDDEN_TERMS

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
SOURCE_SUFFIXES = {".ts", ".tsx", ".html", ".css"}

# 12.T22: policy.forbidden_terms, and the two words the test names
SCREEN_WORDS = tuple(dict.fromkeys((*FORBIDDEN_TERMS, "ponzi", "lừa đảo")))
# 12.T19: keys, passwords and provider addresses; built from pieces so this file does not match its own scan
SECRETS = (r"sk-[A-Za-z0-9_\-]{16,}", r"AIza[0-9A-Za-z_\-]{30,}", r"(?i)api[_\-]?key\s*[:=]", r"(?i)passw(or)?d\s*[:=]\s*[\"'`][^\"'`]+",
           re.escape("generativelanguage" + ".googleapis.com"), re.escape("api" + ".anthropic.com"),
           re.escape("api" + ".openai.com"), re.escape("11434"))


def source_files() -> list[Path]:
    files = [p for p in (WEB / "src").rglob("*") if p.suffix in SOURCE_SUFFIXES]
    files += [WEB / "index.html", WEB / "vite.config.ts"]
    return sorted(p for p in files if p.is_file())


def built_files() -> list[Path]:
    dist = WEB / "dist"
    return sorted(p for p in dist.rglob("*") if p.suffix in {".js", ".css", ".html"}) if dist.is_dir() else []


def screen_words(text: str) -> list[str]:
    low = text.lower()
    return [w for w in SCREEN_WORDS if w.lower() in low]


def secrets(text: str) -> list[str]:
    return [p for p in SECRETS if re.search(p, text)]


def test_the_scans_have_files_to_read():
    names = {p.name for p in source_files()}
    assert {"App.tsx", "text.ts", "api.ts", "index.html"} <= names


def test_T22_no_forbidden_word_in_the_screens():
    found = {str(p.relative_to(ROOT)): w for p in source_files() if (w := screen_words(p.read_text(encoding="utf-8")))}
    assert found == {}


def test_T19_no_key_password_or_provider_address_in_the_screens_or_their_build():
    found = {str(p.relative_to(ROOT)): s for p in source_files() + built_files()
             if (s := secrets(p.read_text(encoding="utf-8", errors="replace")))}
    assert found == {}


def test_the_scans_flag_what_they_should():
    assert screen_words('const K1 = "Ponzi lãi tuần"') == ["ponzi"]
    assert screen_words("Hồ sơ Lừa đảo") == ["lừa đảo"]
    assert screen_words(f"x {FORBIDDEN_TERMS[0]} y") == [FORBIDDEN_TERMS[0]]
    assert screen_words("Bẫy lãi cao") == []
    assert secrets("const key = 'sk-" + "a" * 20 + "'") == [SECRETS[0]]
    assert secrets("fetch('https://api" + ".anthropic.com/v1')") == [SECRETS[5]]
    assert secrets("API_KEY = x") == [SECRETS[2]]
    assert secrets("const password = 'hunter2'") == [SECRETS[3]]
    assert secrets("{email:!0,password:!0,range:!0}") == []                     # the input types React knows
    assert secrets("http://127.0.0.1:" + "11434/api") == [SECRETS[7]]
    assert secrets('fetch("/api/world")') == []


def test_the_screens_own_tests_pass():
    """The screens' logic that is not drawing (which city cluster, which class) is tested in TypeScript with Node's
    own runner; this runs them with the rest."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine")
    files = sorted(str(p) for p in (WEB / "src").glob("*.test.ts"))
    assert files
    r = subprocess.run([node, "--test", *files], check=False, cwd=WEB, capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_G1_every_indicator_state_of_the_catalogue_has_a_name_on_the_dossier():
    """2.2: the indicator table shows Có / Không / Chưa đủ dữ liệu for the states the ledger writes; the states are
    read from the catalogue, not copied."""
    import yaml

    from evidentia.catalog import CATALOG_PATH, TypeParser

    raw = yaml.safe_load(Path(CATALOG_PATH).read_text(encoding="utf-8"))
    row = TypeParser(raw["types"]).parse("IndicatorRow")
    states = {name: t for name, t, _ in row.fields}["state"].args
    text = (WEB / "src" / "dossierText.ts").read_text(encoding="utf-8")
    block = re.search(r"export const STATE\b[^{]*\{(.*?)\};", text, re.DOTALL)
    assert block is not None
    named = set(re.findall(r"^\s*(\w+):", block.group(1), re.MULTILINE))
    assert states and set(states) <= named, sorted(set(states) - named)
