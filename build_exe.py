"""
PyInstaller build script for DNF Desktop Studio.
Produces a fast-boot standalone Windows desktop folder distribution:
  dist/DNFDesktopStudio/DNFDesktopStudio.exe
with external editable config.json and pre-seeded studio.db right beside the exe.
"""

from __future__ import annotations

import shutil
import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_APP = ROOT / "dist" / "DNFDesktopStudio"


def build(*, public: bool = False) -> None:
    icon_path = ROOT / "assets" / "app_icon.ico"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "DNFDesktopStudio",
        "--collect-submodules",
        "zhconv",
        "--collect-data",
        "zhconv",
        "--hidden-import",
        "pymysql",
        "--hidden-import",
        "paramiko",
        "--hidden-import",
        "PIL",
        "--hidden-import",
        "PIL.Image",
    ]
    if icon_path.exists():
        cmd += ["--icon", str(icon_path)]
    conda_bin = Path(sys.base_prefix) / "Library" / "bin"
    if conda_bin.exists():
        for dll in (
            "sqlite3.dll", "ffi.dll", "ffi-8.dll", "ffi-7.dll",
            "libssl-3-x64.dll", "libcrypto-3-x64.dll",
            "libexpat.dll", "expat.dll", "liblzma.dll",
            "libmpdec-4.dll", "zstd.dll", "libzstd.dll",
            "libbz2.dll", "zlib.dll", "zlib1.dll",
        ):
            dp = conda_bin / dll
            if dp.exists():
                cmd += ["--add-binary", f"{dp};."]
    cmd.append(str(ROOT / "main.py"))

    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    # Public distributions contain an example configuration and no private catalog.
    config_source = ROOT / ("config.example.json" if public else "config.json")
    if not config_source.exists():
        config_source = ROOT / "config.example.json"
    if config_source.exists():
        shutil.copy2(config_source, DIST_APP / "config.json")
    else:
        from core.config import DEFAULT_CONFIG
        (DIST_APP / "config.json").write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    (DIST_APP / "data" / "icon_cache").mkdir(parents=True, exist_ok=True)
    (DIST_APP / "backups").mkdir(parents=True, exist_ok=True)
    if not public and (ROOT / "data" / "studio.db").exists():
        # A live WAL database cannot be copied safely as a single .db file.
        # SQLite's backup API includes committed WAL pages in one consistent snapshot.
        source = sqlite3.connect(f"{(ROOT / 'data' / 'studio.db').as_uri()}?mode=ro", uri=True)
        target = sqlite3.connect(str(DIST_APP / "data" / "studio.db"))
        try:
            source.backup(target)
            result = target.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                raise RuntimeError(f"Packaged catalog integrity check failed: {result}")
        finally:
            target.close()
            source.close()
    if icon_path.exists():
        (DIST_APP / "assets").mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon_path, DIST_APP / "assets" / "app_icon.ico")

    print("\nBUILD COMPLETE:", DIST_APP / "DNFDesktopStudio.exe")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build DNF Desktop Studio")
    parser.add_argument("--public", action="store_true", help="Use example config and exclude the private catalog")
    build(public=parser.parse_args().public)
