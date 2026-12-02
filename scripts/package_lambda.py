"""Build a clean AWS Lambda deployment zip (Python 3.12 x86_64) excluding secrets and tests."""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = PROJECT_ROOT / "build" / "lambda"
DIST_ZIP = PROJECT_ROOT / "dist" / "tmview-bridge.zip"
FORBIDDEN_TOP_LEVEL_DIRS = {".env", "tests", "fixtures", "scripts", "docs"}


def build_package() -> Path:
    """Install Linux Python 3.12 runtime dependencies and package src/ into a zip."""
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    DIST_ZIP.parent.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--no-cache-dir",
            "--platform",
            "manylinux2014_x86_64",
            "--implementation",
            "cp",
            "--python-version",
            "3.12",
            "--only-binary=:all:",
            "--target",
            str(BUILD_DIR),
            "-r",
            str(PROJECT_ROOT / "requirements.txt"),
        ],
        check=True,
    )

    shutil.copytree(
        PROJECT_ROOT / "src",
        BUILD_DIR / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )

    with zipfile.ZipFile(DIST_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(BUILD_DIR.rglob("*")):
            if not file_path.is_file():
                continue
            rel_path = file_path.relative_to(BUILD_DIR)
            if (
                rel_path.parts[0] in FORBIDDEN_TOP_LEVEL_DIRS
                or rel_path.name.startswith(".env")
                or rel_path.suffix == ".pdf"
            ):
                raise RuntimeError(f"Refusing to package excluded path: {rel_path}")
            archive.write(file_path, arcname=rel_path.as_posix())

    return DIST_ZIP


def main() -> int:
    zip_path = build_package()
    with zipfile.ZipFile(zip_path, "r") as archive:
        entries = archive.namelist()
    src_entries = [name for name in entries if name.startswith("src/")]
    print(f"Built {zip_path} ({zip_path.stat().st_size} bytes, {len(entries)} files)")
    print(f"Packaged src files ({len(src_entries)}): {', '.join(src_entries)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
