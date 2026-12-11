"""
DNF Script.pvf Binary Serializer, Staged Patch Manager, Fast Repacker, and Dual-Side Sync.

Verified mathematical spec against live Script.pvf:
- file_hash   = djb2(path_bytes + b'\x00')  [init=5381, h=(h*33+c)&0xFFFFFFFF]
- file_crc32  = pvf_crc32(padded_4b_data, init=file_hash)
- dir_crc32   = pvf_crc32(dir_tree_bytes, init=file_count)
- encrypt     = rol32(v, 6) ^ (crc ^ 0x81A79011)
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import paramiko
import zhconv

from .config import BACKUP_DIR, DATA_DIR, load_config
from .pvf_parser import PvfArchive, XOR_KEY, decrypt_pvf_bytes

WORKSPACE_DIR = DATA_DIR / "pvf_workspace"
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
STAGED_MANIFEST = WORKSPACE_DIR / "staged.json"

# Precompute standard CRC32 table (poly 0xEDB88320)
_CRC_TABLE: List[int] = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (0xEDB88320 ^ (_c >> 1)) if (_c & 1) else (_c >> 1)
    _CRC_TABLE.append(_c)


def pvf_crc32(data: bytes, init_val: int) -> int:
    crc = (~init_val) & 0xFFFFFFFF
    tbl = _CRC_TABLE
    for b in data:
        crc = tbl[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (~crc) & 0xFFFFFFFF


def pvf_filename_hash(path_bytes: bytes) -> int:
    h = 5381
    for b in path_bytes + b"\x00":
        h = ((h << 5) + h + b) & 0xFFFFFFFF
    return h


def encrypt_pvf_bytes(data: bytes, crc: int) -> bytes:
    """Pad to 4-byte boundary and encrypt using ROL32(6) ^ (crc ^ 0x81A79011)."""
    rem = len(data) % 4
    if rem:
        data = data + (b"\x00" * (4 - rem))
    n = len(data) // 4
    if n == 0:
        return b""
    key = (crc ^ XOR_KEY) & 0xFFFFFFFF
    vals = struct.unpack(f"<{n}I", data)
    out = [((((v << 6) & 0xFFFFFFFF) | (v >> 26)) ^ key) for v in vals]
    return struct.pack(f"<{n}I", *out)


def pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + (b"\x00" * (4 - rem))


# ==================== Binary Script (0xB0 0xD0) <-> Text ====================


class MutableStringTable:
    """Wraps a PVF stringtable.bin for lossless lookup and appending new strings."""

    def __init__(self, raw_bin: bytes):
        count = struct.unpack_from("<I", raw_bin, 0)[0]
        offsets = struct.unpack_from(f"<{count + 1}I", raw_bin, 4)
        self.strings: List[bytes] = [raw_bin[4 + offsets[i] : 4 + offsets[i + 1]] for i in range(count)]
        self._lookup: Dict[bytes, int] = {}
        for idx, b in enumerate(self.strings):
            if b not in self._lookup:
                self._lookup[b] = idx
        self.dirty = False

    def get_or_add(self, text: str, prefer_cp950: bool = True) -> int:
        """Encode text (converting to Traditional CP950 for DNF TW/85 client compatibility) and return index."""
        raw_bytes: bytes
        if all(ord(ch) < 128 for ch in text):
            raw_bytes = text.encode("ascii")
        elif prefer_cp950:
            trad = zhconv.convert(text, "zh-tw")
            try:
                raw_bytes = trad.encode("cp950")
            except Exception:
                raw_bytes = trad.encode("cp950", errors="replace")
        else:
            raw_bytes = text.encode("gb18030", errors="replace")

        idx = self._lookup.get(raw_bytes)
        if idx is not None:
            return idx
        idx = len(self.strings)
        self.strings.append(raw_bytes)
        self._lookup[raw_bytes] = idx
        self.dirty = True
        return idx

    def serialize(self) -> bytes:
        count = len(self.strings)
        header_size = 4 * (count + 1)
        offsets = [0] * (count + 1)
        cur = header_size
        for i, s in enumerate(self.strings):
            offsets[i] = cur
            cur += len(s)
        offsets[count] = cur
        parts = [struct.pack("<I", count), struct.pack(f"<{count + 1}I", *offsets)]
        parts.extend(self.strings)
        return b"".join(parts)


def binary_to_script_text(pvf: PvfArchive, raw: bytes) -> str:
    """Decompile binary DNF script (0xB0 0xD0) into readable, round-trip editable text."""
    if not raw or len(raw) < 2 or raw[:2] != b"\xb0\xd0":
        # Plaintext file (e.g. .nut)
        for enc in ("cp950", "utf-8", "gb18030", "cp949"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
        return raw.decode("utf-8", errors="replace")

    lines: List[str] = ["#PVF_File"]
    pos = 2
    n = len(raw)
    cur_tokens: List[str] = []

    def flush_tokens():
        if cur_tokens:
            lines.append("\t" + "\t".join(cur_tokens))
            cur_tokens.clear()

    while pos + 5 <= n:
        tag = raw[pos]
        val = struct.unpack_from("<I", raw, pos + 1)[0]
        pos += 5
        if tag == 5:
            flush_tokens()
            sec = pvf.get_str_ascii(val).strip()
            lines.append("")
            lines.append(sec)
        elif tag == 2:
            sval = struct.unpack("<i", struct.pack("<I", val))[0]
            cur_tokens.append(str(sval))
        elif tag == 4:
            fval = struct.unpack("<f", struct.pack("<I", val))[0]
            # Format float with explicit decimal so compiler knows it is float (tag 4)
            fs = f"{fval:.6g}"
            if "." not in fs and "e" not in fs.lower():
                fs += ".0"
            cur_tokens.append(fs)
        elif tag == 6:
            cur_tokens.append(f"`{pvf.get_str_ascii(val)}`")
        elif tag == 7:
            txt = pvf.get_str(val).replace("\r", "").replace("\n", "\\n")
            cur_tokens.append(f"`{txt}`")
        elif tag == 8:
            cur_tokens.append(f"<{pvf.get_str_ascii(val)}>")
        elif tag in (9, 10):
            # Extended string reference pair: keep verbatim as @tag:val
            cur_tokens.append(f"@{tag}:{val}")
        else:
            cur_tokens.append(f"@{tag}:{val}")

    flush_tokens()
    return "\n".join(lines).lstrip("\n") + "\n"


_TOKEN_RE = re.compile(r"`[^`]*`|<[^>]*>|@\d+:\d+|[^\s]+")


def script_text_to_binary(text: str, strtab: MutableStringTable) -> bytes:
    """Compile #PVF_File script text back into 0xB0 0xD0 binary DNF script format."""
    out = bytearray(b"\xb0\xd0")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        # Section header: line starts with [ and ends with ] and has no backticks
        if line.startswith("[") and line.endswith("]") and "`" not in line and "\t" not in line:
            idx = strtab.get_or_add(line, prefer_cp950=False)
            out.append(5)
            out.extend(struct.pack("<I", idx))
            continue

        for tok in _TOKEN_RE.findall(line):
            if tok.startswith("`") and tok.endswith("`"):
                inner = tok[1:-1].replace("\\n", "\n")
                # Section-like ASCII tokens in backticks like `[swordman]` -> tag 6 or 7
                idx = strtab.get_or_add(inner, prefer_cp950=True)
                out.append(7)
                out.extend(struct.pack("<I", idx))
            elif tok.startswith("<") and tok.endswith(">"):
                inner = tok[1:-1]
                idx = strtab.get_or_add(inner, prefer_cp950=False)
                out.append(8)
                out.extend(struct.pack("<I", idx))
            elif tok.startswith("@") and ":" in tok:
                t_s, v_s = tok[1:].split(":", 1)
                out.append(int(t_s) & 0xFF)
                out.extend(struct.pack("<I", int(v_s) & 0xFFFFFFFF))
            elif tok.startswith("[") and tok.endswith("]"):
                idx = strtab.get_or_add(tok, prefer_cp950=False)
                out.append(5)
                out.extend(struct.pack("<I", idx))
            else:
                # Try integer first, then float, else string
                if re.fullmatch(r"-?\d+", tok):
                    iv = int(tok)
                    out.append(2)
                    out.extend(struct.pack("<i", iv))
                elif re.fullmatch(r"[-+]?(?:(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)", tok):
                    fv = float(tok)
                    out.append(4)
                    out.extend(struct.pack("<f", fv))
                else:
                    idx = strtab.get_or_add(tok, prefer_cp950=True)
                    out.append(7)
                    out.extend(struct.pack("<I", idx))
    return bytes(out)


# ==================== Staged Patch Workspace ====================


def _load_staged_manifest() -> Dict[str, dict]:
    if not STAGED_MANIFEST.exists():
        return {}
    try:
        return json.loads(STAGED_MANIFEST.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_staged_manifest(data: Dict[str, dict]) -> None:
    STAGED_MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def stage_patch(
    pvf_path: str,
    content_text: str,
    patch_type: str,
    title: str,
    is_binary_script: bool = True,
    extra: Optional[Dict[str, Any]] = None,
) -> dict:
    norm = pvf_path.replace("\\", "/").lower().lstrip("/")
    manifest = _load_staged_manifest()
    safe_fname = re.sub(r"[^a-zA-Z0-9._-]", "_", norm)
    file_path = WORKSPACE_DIR / safe_fname
    file_path.write_text(content_text, encoding="utf-8")

    entry = {
        "pvf_path": norm,
        "patch_type": patch_type,
        "title": title,
        "is_binary_script": is_binary_script,
        "local_file": safe_fname,
        "extra": extra or {},
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    manifest[norm] = entry
    _save_staged_manifest(manifest)
    return entry


def list_staged_patches() -> List[dict]:
    manifest = _load_staged_manifest()
    return sorted(manifest.values(), key=lambda x: x.get("updated_at", ""), reverse=True)


def get_staged_content(pvf_path: str) -> Optional[str]:
    norm = pvf_path.replace("\\", "/").lower().lstrip("/")
    manifest = _load_staged_manifest()
    ent = manifest.get(norm)
    if not ent:
        return None
    fp = WORKSPACE_DIR / ent["local_file"]
    return fp.read_text(encoding="utf-8") if fp.exists() else None


def remove_staged_patch(pvf_path: str) -> bool:
    norm = pvf_path.replace("\\", "/").lower().lstrip("/")
    manifest = _load_staged_manifest()
    ent = manifest.pop(norm, None)
    if not ent:
        return False
    fp = WORKSPACE_DIR / ent["local_file"]
    if fp.exists():
        fp.unlink()
    _save_staged_manifest(manifest)
    return True


def clear_staged_patches() -> None:
    manifest = _load_staged_manifest()
    for ent in manifest.values():
        fp = WORKSPACE_DIR / ent["local_file"]
        if fp.exists():
            fp.unlink()
    _save_staged_manifest({})


# ==================== Fast PVF Repacker & Dual-Side Sync ====================

_publish_state: Dict[str, Any] = {
    "running": False,
    "stage": "idle",
    "progress": 0,
    "detail": "",
    "error": "",
}
_publish_lock = threading.Lock()


def get_publish_state() -> Dict[str, Any]:
    return dict(_publish_state)


def _append_lst_entries(raw_lst: bytes, new_pairs: List[Tuple[int, str]], strtab: MutableStringTable) -> bytes:
    """Append (id, rel_path) entries to a binary .lst file (0xB0 0xD0)."""
    out = bytearray(raw_lst if raw_lst and raw_lst[:2] == b"\xb0\xd0" else b"\xb0\xd0")
    for item_id, rel_path in new_pairs:
        out.append(2)
        out.extend(struct.pack("<i", int(item_id)))
        idx = strtab.get_or_add(rel_path, prefer_cp950=False)
        out.append(7)
        out.extend(struct.pack("<I", idx))
    return bytes(out)


def publish_staged_patches(
    sync_to_server: bool = True,
    restart_server: bool = True,
    on_done: Optional[Callable[[], None]] = None,
) -> None:
    with _publish_lock:
        if _publish_state["running"]:
            return
        _publish_state.update({"running": True, "stage": "init", "progress": 2, "detail": "检查待打包补丁...", "error": ""})

    t0 = time.time()
    try:
        staged = list_staged_patches()
        if not staged:
            raise ValueError("当前没有待打包的修改项（请先在装备或技能工坊点击「加入待发布队列」）")

        cfg = load_config()
        pvf_path = Path(cfg["paths"]["pvf_path"])
        if not pvf_path.exists():
            raise FileNotFoundError(f"未找到 Script.pvf: {pvf_path}")

        # 1. Auto-backup original Script.pvf
        _publish_state.update({"stage": "backup", "progress": 8, "detail": "正在自动备份当前 Script.pvf..."})
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak_path = BACKUP_DIR / f"Script_pre_patch_{ts}.pvf"
        shutil.copy2(pvf_path, bak_path)

        # 2. Read original header + dir tree + stringtable.bin
        _publish_state.update({"stage": "read", "progress": 18, "detail": "正在读取原 Script.pvf 目录树..."})
        with open(pvf_path, "rb") as rf:
            guid_len = struct.unpack("<I", rf.read(4))[0]
            guid_bytes = rf.read(guid_len)
            revision, dir_size, dir_crc, file_count = struct.unpack("<IIII", rf.read(16))
            enc_tree = rf.read(dir_size)
            data_base = 4 + guid_len + 16 + dir_size

        dec_tree = decrypt_pvf_bytes(enc_tree, dir_crc, dir_size)
        mv = memoryview(dec_tree)
        pos = 0
        # path -> (fhash, name_bytes, fsize, fcrc, foff)
        orig_entries: Dict[str, Tuple[int, bytes, int, int, int]] = {}
        for _ in range(file_count):
            fhash, nlen = struct.unpack_from("<II", mv, pos)
            pos += 8
            nbytes = bytes(mv[pos : pos + nlen])
            pos += nlen
            fsize, fcrc, foff = struct.unpack_from("<III", mv, pos)
            pos += 12
            key = nbytes.decode("cp949", errors="ignore").replace("\\", "/").lower().lstrip("/")
            orig_entries[key] = (fhash, nbytes, fsize, fcrc, foff)

        # Extract stringtable.bin
        st_ent = orig_entries.get("stringtable.bin")
        if not st_ent:
            raise RuntimeError("Script.pvf 缺少 stringtable.bin")
        with open(pvf_path, "rb") as rf:
            rf.seek(data_base + st_ent[4])
            st_enc = rf.read((st_ent[2] + 3) & ~3)
        st_raw = decrypt_pvf_bytes(st_enc, st_ent[3], st_ent[2])
        strtab = MutableStringTable(st_raw)

        # 3. Compile all staged patches into raw bytes
        _publish_state.update({"stage": "compile", "progress": 32, "detail": f"正在编译 {len(staged)} 个修改文件..."})
        # path -> raw_plain_bytes
        overrides: Dict[str, bytes] = {}
        new_eq_lst_pairs: List[Tuple[int, str]] = []

        for item in staged:
            norm = item["pvf_path"]
            text = (WORKSPACE_DIR / item["local_file"]).read_text(encoding="utf-8")
            if item.get("is_binary_script", True):
                overrides[norm] = script_text_to_binary(text, strtab)
            else:
                overrides[norm] = text.encode("cp950", errors="replace")

            if item.get("patch_type") == "equipment_new":
                eq_id = int(item.get("extra", {}).get("item_id", 0))
                if eq_id > 0:
                    rel_eq = norm[len("equipment/") :] if norm.startswith("equipment/") else norm
                    new_eq_lst_pairs.append((eq_id, rel_eq))

        # Patch equipment/equipment.lst if new equipments were created
        if new_eq_lst_pairs:
            eq_lst_ent = orig_entries["equipment/equipment.lst"]
            with open(pvf_path, "rb") as rf:
                rf.seek(data_base + eq_lst_ent[4])
                el_enc = rf.read((eq_lst_ent[2] + 3) & ~3)
            el_raw = decrypt_pvf_bytes(el_enc, eq_lst_ent[3], eq_lst_ent[2])
            overrides["equipment/equipment.lst"] = _append_lst_entries(el_raw, new_eq_lst_pairs, strtab)

        # Serialize updated stringtable.bin if new strings were added
        if strtab.dirty:
            overrides["stringtable.bin"] = strtab.serialize()

        # 4. Build new encrypted entries & sorted directory tree
        _publish_state.update({"stage": "repack", "progress": 48, "detail": "正在流式重组 504 MB Script.pvf（保持未改文件零重加密）..."})
        # Prepare metadata for all final files: list of (fhash, nbytes, fsize, fcrc, source_type, source_val)
        # source_type: 0 = original offset in pvf_path, 1 = pre-encrypted bytes in memory
        final_map: Dict[str, Tuple[int, bytes, int, int, int, Any]] = {}
        for key, (fhash, nbytes, fsize, fcrc, foff) in orig_entries.items():
            if key not in overrides:
                final_map[key] = (fhash, nbytes, fsize, fcrc, 0, foff)

        for key, plain_bytes in overrides.items():
            nbytes = key.encode("cp949")
            fhash = pvf_filename_hash(nbytes)
            padded = pad4(plain_bytes)
            fcrc = pvf_crc32(padded, fhash)
            enc_blob = encrypt_pvf_bytes(padded, fcrc)
            final_map[key] = (fhash, nbytes, len(plain_bytes), fcrc, 1, enc_blob)

        # Sort by file_hash ascending (DNF PVF binary search requirement!)
        sorted_entries = sorted(final_map.values(), key=lambda x: x[0])
        new_file_count = len(sorted_entries)

        # Assign new offsets & build plaintext directory tree
        tree_chunks: List[bytes] = []
        cur_off = 0
        for fhash, nbytes, fsize, fcrc, _stype, _sval in sorted_entries:
            tree_chunks.append(struct.pack("<II", fhash, len(nbytes)))
            tree_chunks.append(nbytes)
            tree_chunks.append(struct.pack("<III", fsize, fcrc, cur_off))
            cur_off += (fsize + 3) & ~3

        new_dec_tree = pad4(b"".join(tree_chunks))
        new_dir_size = len(new_dec_tree)
        new_dir_crc = pvf_crc32(new_dec_tree, new_file_count)
        new_enc_tree = encrypt_pvf_bytes(new_dec_tree, new_dir_crc)

        # Stream write to Script.pvf.tmp (load encrypted payload into RAM buffer for 10x faster repack)
        tmp_path = pvf_path.with_suffix(".pvf.tmp")
        with open(pvf_path, "rb") as rf:
            rf.seek(data_base)
            orig_payload = rf.read()
        mv_payload = memoryview(orig_payload)

        with open(tmp_path, "wb", buffering=8 * 1024 * 1024) as wf:
            wf.write(struct.pack("<I", guid_len))
            wf.write(guid_bytes)
            wf.write(struct.pack("<IIII", revision + 1, new_dir_size, new_dir_crc, new_file_count))
            wf.write(new_enc_tree)

            for idx, (fhash, nbytes, fsize, fcrc, stype, sval) in enumerate(sorted_entries):
                aligned = (fsize + 3) & ~3
                if stype == 0:
                    wf.write(mv_payload[sval : sval + aligned])
                else:
                    wf.write(sval)
                if idx % 150000 == 0:
                    pct = 50 + int(22 * idx / max(1, new_file_count))
                    _publish_state.update({"progress": pct, "detail": f"写入 PVF 数据块: {idx:,}/{new_file_count:,}..."})
        mv_payload.release()
        del orig_payload

        # Atomically replace client Script.pvf & update local server patch copy
        shutil.move(str(tmp_path), str(pvf_path))
        srv_copy = Path(cfg["paths"]["client_dir"]).parent / "服务端" / "服务端更新补丁" / "Script.pvf"
        if srv_copy.parent.exists():
            shutil.copy2(pvf_path, srv_copy)

        # 5. Upload via SFTP to CentOS VM
        if sync_to_server:
            _publish_state.update({"stage": "upload", "progress": 76, "detail": "正在通过 SFTP 同步新 Script.pvf 到 CentOS 虚拟机..."})
            scfg = cfg["server"]
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=scfg["host"],
                port=int(scfg["ssh_port"]),
                username=scfg["ssh_user"],
                password=scfg["ssh_password"],
                timeout=10,
            )
            try:
                sftp = client.open_sftp()
                sftp.put(str(pvf_path), "/home/neople/game/Script.pvf")
                sftp.close()
                client.exec_command("chmod 777 /home/neople/game/Script.pvf")
                if restart_server:
                    _publish_state.update({"stage": "restart", "progress": 90, "detail": "正在重启服务端 /root/run（约 40~60 秒后生效）..."})
                    client.exec_command("cd /root && nohup /bin/bash /root/run > /tmp/dnf_run.log 2>&1 < /dev/null &")
            finally:
                client.close()

        # Clear staged queue after successful publish
        clear_staged_patches()
        if on_done:
            try:
                on_done()
            except Exception:
                pass

        elapsed = time.time() - t0
        _publish_state.update(
            {
                "running": False,
                "stage": "done",
                "progress": 100,
                "detail": f"打包与双端同步完成！耗时 {elapsed:.1f}s（备份：{bak_path.name}，请重启客户端生效）",
                "error": "",
            }
        )
    except Exception as e:
        _publish_state.update({"running": False, "stage": "error", "detail": str(e), "error": str(e)})
