"""Generate Windows VSVersionInfo resource file for PyInstaller from poe2_companion.__version__."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT_PATH = ROOT / "poe2_companion" / "__init__.py"
CHANGELOG_PATH = ROOT / "CHANGELOG.md"
DEFAULT_OUT = ROOT / "build" / "version_info.txt"
GITHUB_REPO = "Gabbygamer1973/poe2-price-companion"

_VERSION_ASSIGN_RE = re.compile(r'^(__version__\s*=\s*")([^"]+)(")', re.MULTILINE)
_CHANGELOG_HDR_RE = re.compile(r"^##\s+\[?v?([^\]\s]+)\]?.*$", re.MULTILINE)


def read_version() -> str:
    text = INIT_PATH.read_text(encoding="utf-8")
    match = _VERSION_ASSIGN_RE.search(text)
    if not match:
        raise RuntimeError(f"Could not find __version__ in {INIT_PATH}")
    return match.group(2).strip()


def write_version(new_version: str) -> str:
    clean = new_version.strip().lstrip("vV")
    text = INIT_PATH.read_text(encoding="utf-8")
    updated, count = _VERSION_ASSIGN_RE.subn(rf"\g<1>{clean}\g<3>", text, count=1)
    if count != 1:
        raise RuntimeError(f"Could not update __version__ in {INIT_PATH}")
    INIT_PATH.write_text(updated, encoding="utf-8")
    return clean


def version_quad(version_str: str) -> tuple[int, int, int, int]:
    numeric = re.match(r"^\s*v?(\d+(?:\.\d+)*)", version_str or "")
    parts = [int(p) for p in numeric.group(1).split(".")] if numeric else [1, 0, 0]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])  # type: ignore[return-value]


def render_version_info(version_str: str) -> str:
    quad = version_quad(version_str)
    ver_str = version_str.lstrip("vV")
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={quad},
    prodvers={quad},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Gabbygamer1973'),
            StringStruct('FileDescription', 'PoE 2 Price Companion — ToS-safe Path of Exile 2 appraisal HUD'),
            StringStruct('FileVersion', '{ver_str}'),
            StringStruct('InternalName', 'PoE2PriceCompanion'),
            StringStruct('LegalCopyright', 'MIT License — Gabbygamer1973'),
            StringStruct('OriginalFilename', 'PoE2PriceCompanion.exe'),
            StringStruct('ProductName', 'PoE 2 Price Companion'),
            StringStruct('ProductVersion', '{ver_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def extract_changelog_notes(version_str: str, changelog_path: Path = CHANGELOG_PATH) -> str:
    """Extract the matching ## [X.Y.Z] section body from CHANGELOG.md, or empty string if absent."""
    if not changelog_path.exists():
        return ""
    target = version_str.strip().lstrip("vV")
    text = changelog_path.read_text(encoding="utf-8")
    matches = list(_CHANGELOG_HDR_RE.finditer(text))
    for idx, match in enumerate(matches):
        ver = match.group(1).strip().lstrip("vV")
        if ver == target:
            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            return text[start:end].strip()
    return ""


def _git_previous_tag(current_tag: str) -> str:
    try:
        out = subprocess.check_output(
            ["git", "tag", "--sort=-version:refname"],
            cwd=str(ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return ""
    tags = [t.strip() for t in out.splitlines() if t.strip()]
    if current_tag in tags:
        idx = tags.index(current_tag)
        return tags[idx + 1] if idx + 1 < len(tags) else ""
    return tags[0] if tags else ""


def build_release_notes(version_str: str, changelog_path: Path = CHANGELOG_PATH) -> str:
    """Build markdown release notes from CHANGELOG.md with automatic git-log fallback."""
    clean = version_str.strip().lstrip("vV")
    cur_tag = f"v{clean}"
    prev_tag = _git_previous_tag(cur_tag)

    section = extract_changelog_notes(clean, changelog_path)
    if not section:
        rev_range = f"{prev_tag}..HEAD" if prev_tag else "-n 10"
        cmd = ["git", "log"] + (
            [rev_range] if prev_tag else ["-n", "10"]
        ) + ["--no-merges", "--pretty=format:- %s"]
        try:
            commits = subprocess.check_output(
                cmd, cwd=str(ROOT), text=True, stderr=subprocess.DEVNULL
            ).strip()
        except Exception:
            commits = ""
        section = f"### What's Changed\n{commits}" if commits else f"Release {cur_tag}."

    footer = (
        f"\n\n---\n**Full Changelog:** https://github.com/{GITHUB_REPO}/compare/{prev_tag}...{cur_tag}"
        if prev_tag
        else ""
    )
    return section.strip() + footer + "\n"


def write_sha256(file_path: Path) -> Path:
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest().lower()
    out_path = file_path.with_name(f"{file_path.name}.sha256")
    out_path.write_text(f"{digest}  {file_path.name}\n", encoding="ascii")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync version, generate version info, and write SHA-256.")
    parser.add_argument("--set-version", help="Stamp __version__ in poe2_companion/__init__.py")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT, help="Path for version_info.txt")
    parser.add_argument("--print-version", action="store_true", help="Print resolved version to stdout")
    parser.add_argument("--sha256", type=Path, help="Compute and write a .sha256 checksum file for PATH")
    parser.add_argument("--release-notes", metavar="VERSION", help="Extract/build release notes for VERSION")
    parser.add_argument("--notes-output", type=Path, help="Write generated release notes to PATH")
    args = parser.parse_args()

    if args.release_notes:
        notes = build_release_notes(args.release_notes)
        if args.notes_output:
            args.notes_output.parent.mkdir(parents=True, exist_ok=True)
            args.notes_output.write_text(notes, encoding="utf-8")
        else:
            print(notes)
        return 0

    if args.sha256:
        out_path = write_sha256(args.sha256)
        print(out_path.read_text(encoding="ascii").strip())
        return 0

    version = write_version(args.set_version) if args.set_version else read_version()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_version_info(version), encoding="utf-8")

    if args.print_version:
        print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
