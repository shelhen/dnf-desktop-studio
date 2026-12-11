"""Validated, disposable directory indexes for the local ImagePacks2 archives."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import uuid
from pathlib import Path
from typing import Callable


def archive_manifest(root: Path, include: Callable[[Path], bool]) -> tuple[list[Path], dict]:
    root = root.resolve()
    if not root.is_dir():
        return [], {"version": 1, "root": str(root), "directory_mtime": None, "files": []}
    files = sorted(
        (p for p in root.iterdir() if p.is_file() and p.suffix.lower() == ".npk" and include(p)),
        key=lambda p: (p.name.startswith("!"), p.name.lower()),
    )
    manifest = {"version": 1, "root": str(root), "directory_mtime": root.stat().st_mtime_ns,
                "files": [[p.name, p.stat().st_size, p.stat().st_mtime_ns] for p in files]}
    return files, manifest


def manifest_key(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()


def load_archive_index(files: list[Path], manifest: dict, cache_path: Path) -> tuple[dict, bool]:
    """Read a validated JSON cache or scan headers, preserving ! override priority."""
    from .npk_extractor import NPK_MAGIC, _decrypt_npk_name

    by_name = {p.name: p for p in files}
    sizes = {entry[0]: entry[1] for entry in manifest["files"]}
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if payload["manifest"] == manifest:
            result = {}
            for name, (archive, offset, size) in payload["entries"].items():
                if not isinstance(name, str) or not name.endswith(".img"):
                    raise ValueError("Invalid image entry")
                if archive not in by_name or not isinstance(offset, int) or not isinstance(size, int):
                    raise ValueError("Invalid archive entry")
                if offset < 20 or size < 0 or offset + size > sizes[archive]:
                    raise ValueError("Invalid archive bounds")
                result[name] = (by_name[archive], offset, size)
            return result, True
    except (OSError, ValueError, KeyError, TypeError):
        pass

    result = {}
    complete = True
    for path in files:
        try:
            with path.open("rb") as stream:
                if stream.read(16) != NPK_MAGIC:
                    continue
                count = struct.unpack("<I", stream.read(4))[0]
                if count > 60000 or 20 + count * 264 > sizes[path.name]:
                    continue
                for _ in range(count):
                    offset, size = struct.unpack("<II", stream.read(8))
                    raw = stream.read(256)
                    if len(raw) != 256:
                        raise ValueError("Truncated archive directory")
                    name = _decrypt_npk_name(raw)
                    if name.endswith(".img") and offset >= 20 + count * 264 and offset + size <= sizes[path.name]:
                        result[name] = (path, offset, size)
        except (OSError, ValueError, struct.error):
            complete = False

    # A locked / temporarily unreadable NPK must not poison the next startup cache.
    if complete:
        temp = cache_path.with_name(cache_path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            data = {"manifest": manifest,
                    "entries": {name: [p.name, off, size] for name, (p, off, size) in result.items()}}
            temp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(temp, cache_path)
        except OSError:
            pass  # Cache is optional, including in a read-only installation.
        finally:
            temp.unlink(missing_ok=True)
    return result, False
