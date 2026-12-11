"""
Pure-Python DNF ImagePacks2 (.NPK / .img) icon extractor -> PNG cache.
Supports Neople Img File v2 (ARGB1555, ARGB4444, ARGB8888, LINK), v4 (palette), and v6 (multi-palette).
"""

from __future__ import annotations

import hashlib
import struct
import threading
import time
import os
import uuid
import zlib
from pathlib import Path
from typing import Dict, Optional, Tuple
from PIL import Image

from .npk_index_cache import archive_manifest, load_archive_index, manifest_key

NPK_MAGIC = b"NeoplePack_Bill\x00"
IMG_MAGIC = b"Neople Img File\x00"
NPK_NAME_KEY = b"puchikon@neople dungeon and fighter " + b"DNF" * 73 + b"\x00"
assert len(NPK_NAME_KEY) == 256


def _decrypt_npk_name(raw256: bytes) -> str:
    out = bytes(a ^ b for a, b in zip(raw256, NPK_NAME_KEY))
    end = out.find(0)
    if end != -1:
        out = out[:end]
    return out.decode("cp949", errors="ignore").replace("\\", "/").lower()


def _decode_pixels(fmt: int, data: bytes, w: int, h: int, palette: Optional[list] = None) -> Optional[Image.Image]:
    if w <= 0 or h <= 0 or w > 2048 or h > 2048:
        return None
    count = w * h
    if fmt == 0x0E:  # ARGB1555 (16-bit)
        if len(data) < count * 2:
            return None
        px = bytearray(count * 4)
        vals = struct.unpack_from(f"<{count}H", data, 0)
        for i, v in enumerate(vals):
            a = 255 if (v & 0x8000) else 0
            r = ((v >> 10) & 0x1F) * 255 // 31
            g = ((v >> 5) & 0x1F) * 255 // 31
            b = (v & 0x1F) * 255 // 31
            j = i * 4
            px[j] = r
            px[j + 1] = g
            px[j + 2] = b
            px[j + 3] = a
        return Image.frombytes("RGBA", (w, h), bytes(px))
    elif fmt == 0x0F:  # ARGB4444 (16-bit)
        if len(data) < count * 2:
            return None
        px = bytearray(count * 4)
        vals = struct.unpack_from(f"<{count}H", data, 0)
        for i, v in enumerate(vals):
            a = ((v >> 12) & 0xF) * 17
            r = ((v >> 8) & 0xF) * 17
            g = ((v >> 4) & 0xF) * 17
            b = (v & 0xF) * 17
            j = i * 4
            px[j] = r
            px[j + 1] = g
            px[j + 2] = b
            px[j + 3] = a
        return Image.frombytes("RGBA", (w, h), bytes(px))
    elif fmt == 0x10:  # ARGB8888 (BGRA order in DNF)
        if len(data) < count * 4:
            return None
        img = Image.frombytes("RGBA", (w, h), data[: count * 4], "raw", "BGRA")
        return img
    elif palette is not None and len(data) >= count:  # Indexed v4/v6
        px = bytearray(count * 4)
        plen = len(palette)
        for i in range(count):
            idx = data[i]
            if idx < plen:
                r, g, b, a = palette[idx]
                j = i * 4
                px[j] = r
                px[j + 1] = g
                px[j + 2] = b
                px[j + 3] = a
        return Image.frombytes("RGBA", (w, h), bytes(px))
    return None


def extract_img_frame_ex(
    img_bytes: bytes, frame_no: int, palette_idx: int = 0
) -> Optional[Tuple[Image.Image, int, int, int, int, int]]:
    """Extract a frame; malformed or truncated local resources produce no preview."""
    try:
        return _extract_img_frame_ex(img_bytes, frame_no, palette_idx)
    except (struct.error, ValueError, IndexError, OverflowError):
        return None


def _extract_img_frame_ex(img_bytes: bytes, frame_no: int, palette_idx: int = 0):
    if not img_bytes or len(img_bytes) < 32 or img_bytes[:16] != IMG_MAGIC:
        return None
    _index_size, _r1, version, count = struct.unpack_from("<IIII", img_bytes, 16)
    if count == 0 or count > len(img_bytes) // 8:
        return None
    if frame_no < 0 or frame_no >= count:
        frame_no = 0
    pos = 32
    palette = None

    if version == 4:
        pal_cnt = struct.unpack_from("<I", img_bytes, pos)[0]
        pos += 4
        palette = []
        for _ in range(pal_cnt):
            r, g, b, a = struct.unpack_from("<BBBB", img_bytes, pos)
            pos += 4
            palette.append((r, g, b, a))
    elif version == 6:
        pal_group_cnt = struct.unpack_from("<I", img_bytes, pos)[0]
        pos += 4
        pals = []
        for _ in range(pal_group_cnt):
            pal_cnt = struct.unpack_from("<I", img_bytes, pos)[0]
            pos += 4
            pal = []
            for _ in range(pal_cnt):
                r, g, b, a = struct.unpack_from("<BBBB", img_bytes, pos)
                pos += 4
                pal.append((r, g, b, a))
            pals.append(pal)
        if pals:
            palette = pals[palette_idx % len(pals)] if palette_idx >= 0 else pals[0]
    elif version != 2:
        return None

    headers = []
    cur_data_off = 0
    for _ in range(count):
        if pos + 8 > len(img_bytes):
            break
        fmt = struct.unpack_from("<I", img_bytes, pos)[0]
        pos += 4
        if fmt == 0x11:  # LINK
            link_idx = struct.unpack_from("<I", img_bytes, pos)[0]
            pos += 4
            headers.append(("LINK", link_idx, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        else:
            if pos + 32 > len(img_bytes):
                break
            comp, w, h, dsize, x, y, mw, mh = struct.unpack_from("<IIIIiiII", img_bytes, pos)
            pos += 32
            headers.append(("DATA", fmt, comp, w, h, dsize, cur_data_off, x, y, mw, mh))
            cur_data_off += dsize

    data_start = pos
    if frame_no >= len(headers):
        return None

    visited = set()
    idx = frame_no
    while idx < len(headers) and headers[idx][0] == "LINK":
        if idx in visited:
            return None
        visited.add(idx)
        idx = headers[idx][1]
    if idx >= len(headers) or headers[idx][0] != "DATA":
        return None

    _, fmt, comp, w, h, dsize, rel_off, x, y, mw, mh = headers[idx]
    if w <= 1 and h <= 1 and dsize <= 4:
        # Empty placeholder frame
        return (Image.new("RGBA", (1, 1), (0, 0, 0, 0)), x, y, mw, mh, count)

    raw_chunk = img_bytes[data_start + rel_off : data_start + rel_off + dsize]
    if comp == 6:
        try:
            raw_chunk = zlib.decompress(raw_chunk)
        except Exception:
            return None

    if version in (4, 6) and fmt == 0x0E:
        im = _decode_pixels(-1, raw_chunk, w, h, palette=palette)
    else:
        im = _decode_pixels(fmt, raw_chunk, w, h, palette=palette if version in (4, 6) else None)
    if im is None:
        return None
    return (im, x, y, mw, mh, count)


def extract_img_frame(img_bytes: bytes, frame_no: int) -> Optional[Image.Image]:
    res = extract_img_frame_ex(img_bytes, frame_no, palette_idx=0)
    return res[0] if res else None


class NpkIconResolver:
    """Lazy-indexed resolver for ImagePacks2 item icons -> cached PNG files."""

    def __init__(self, imagepacks2_dir: str | Path, cache_dir: str | Path):
        self.imagepacks2_dir = Path(imagepacks2_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # img_internal_path -> (npk_path, offset, size)
        self._img_index: Dict[str, Tuple[Path, int, int]] = {}
        self._indexed = False
        self._lock = threading.RLock()
        self._revision = "unindexed"
        self._last_check = 0.0
        self.index_cache_hit = False

    @property
    def cache_revision(self) -> str:
        # Read on the GUI thread: no filesystem scans here.
        return self._revision

    def build_index(self) -> int:
        """Refresh the manifest and reuse the persistent index where possible."""
        with self._lock:
            files, manifest = archive_manifest(
                self.imagepacks2_dir,
                lambda p: any(x in p.name.lower() for x in ("item", "avatar", "creature")) or p.name.startswith("!"),
            )
            revision = manifest_key(manifest)
            if self._indexed and revision == self._revision:
                self._last_check = time.monotonic()
                return len(self._img_index)
            self._img_index, self.index_cache_hit = load_archive_index(
                files, manifest, self.cache_dir / "npk_icon_index.json"
            )
            self._revision = revision
            self._indexed = True
            self._last_check = time.monotonic()
            return len(self._img_index)

    def get_icon_png_with_revision(self, icon_path: str, frame_no: int = 0):
        """Keep the resolved file and its source revision in one atomic snapshot."""
        with self._lock:
            path = self.get_icon_png(icon_path, frame_no)
            return path, self._revision

    def get_icon_png(self, icon_path: str, frame_no: int = 0) -> Optional[Path]:
        # Serialise first indexing and PNG writes shared by all worker batches.
        with self._lock:
            return self._get_icon_png(icon_path, frame_no)

    def _get_icon_png(self, icon_path: str, frame_no: int = 0) -> Optional[Path]:
        if not icon_path:
            return None
        if not self._indexed or time.monotonic() - self._last_check > 2:
            self.build_index()
        norm = icon_path.replace("\\", "/").lower().lstrip("/")
        if not norm.startswith("sprite/"):
            norm = "sprite/" + norm
        cache_key = hashlib.sha256(f"{self._revision}:{norm}#{frame_no}".encode("utf-8")).hexdigest()
        png_path = self.cache_dir / f"{cache_key}.png"
        if png_path.exists():
            return png_path
        entry = self._img_index.get(norm)
        if not entry:
            return None
        npk_path, off, sz = entry
        temp = png_path.with_name(png_path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with open(npk_path, "rb") as f:
                f.seek(off)
                img_bytes = f.read(sz)
            img = extract_img_frame(img_bytes, frame_no)
            if img is not None:
                img.save(temp, format="PNG")
                os.replace(temp, png_path)
                return png_path
        except Exception:
            return None
        finally:
            temp.unlink(missing_ok=True)
        return None
