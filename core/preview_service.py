"""
DNF ImagePacks2 Real Sprite Animator & Character Dressing Room Service.
Composites real multi-layer .img sprites (body skin + avatars + weapons + weapon avatars + pets)
using exact PVF z-order & (x, y) frame anchors into crisp RGBA PNG animation frames.
"""

from __future__ import annotations

import base64
import io
import json
import re
import struct
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image

from . import db_local
from .config import DATA_DIR, load_config
from .npk_index_cache import archive_manifest, load_archive_index, manifest_key
from .npk_extractor import NPK_MAGIC, _decrypt_npk_name, extract_img_frame_ex

# All 11 DNF 85 jobs with their ImagePacks2 directory, sprite prefix, animation job keys, and standing frames
WARDROBE_JOBS: Dict[str, Dict[str, Any]] = {
    "swordman": {
        "label": "鬼剑士(男)",
        "group_name": "鬼剑士(男)",
        "weapon_group": "鬼剑士",
        "base_dir": "sprite/character/swordman/equipment/",
        "prefix": "sm_",
        "anim_keys": ["[swordman]"],
        "idle_frames": [176, 177, 178, 179],
    },
    "atswordman": {
        "label": "鬼剑士(女)",
        "group_name": "鬼剑士(女)",
        "weapon_group": "鬼剑士",
        "base_dir": "sprite/character/swordman/atequipment/",
        "prefix": "sg_",
        "anim_keys": ["[creator mage]", "[at swordman]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "fighter": {
        "label": "格斗家(女)",
        "group_name": "格斗家(女)",
        "weapon_group": "格斗家",
        "base_dir": "sprite/character/fighter/equipment/",
        "prefix": "ft_",
        "anim_keys": ["[fighter]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "atfighter": {
        "label": "格斗家(男)",
        "group_name": "格斗家(男)",
        "weapon_group": "格斗家",
        "base_dir": "sprite/character/fighter/atequipment/",
        "prefix": "fm_",
        "anim_keys": ["[at fighter]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "gunner": {
        "label": "神枪手(男)",
        "group_name": "神枪手(男)",
        "weapon_group": "神枪手",
        "base_dir": "sprite/character/gunner/equipment/",
        "prefix": "gn_",
        "anim_keys": ["[gunner]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "atgunner": {
        "label": "神枪手(女)",
        "group_name": "神枪手(女)",
        "weapon_group": "神枪手",
        "base_dir": "sprite/character/gunner/atequipment/",
        "prefix": "gg_",
        "anim_keys": ["[at gunner]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "mage": {
        "label": "魔法师(女)",
        "group_name": "魔法师(女)",
        "weapon_group": "魔法师",
        "base_dir": "sprite/character/mage/equipment/",
        "prefix": "mg_",
        "anim_keys": ["[mage]"],
        "idle_frames": [10, 11, 12, 13],
    },
    "atmage": {
        "label": "魔法师(男)",
        "group_name": "魔法师(男)",
        "weapon_group": "魔法师",
        "base_dir": "sprite/character/mage/atequipment/",
        "prefix": "mm_",
        "anim_keys": ["[at mage]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "priest": {
        "label": "圣职者(男)",
        "group_name": "圣职者(男)",
        "weapon_group": "圣职者",
        "base_dir": "sprite/character/priest/equipment/",
        "prefix": "pr_",
        "anim_keys": ["[priest]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "atpriest": {
        "label": "圣职者(女)",
        "group_name": "圣职者(女)",
        "weapon_group": "圣职者",
        "base_dir": "sprite/character/priest/atequipment/",
        "prefix": "pg_",
        "anim_keys": ["[demonic swordman]", "[at priest]"],
        "idle_frames": [0, 1, 2, 3],
    },
    "thief": {
        "label": "暗夜使者",
        "group_name": "暗夜使者",
        "weapon_group": "暗夜使者",
        "base_dir": "sprite/character/thief/equipment/",
        "prefix": "th_",
        "anim_keys": ["[thief]", "[theif]"],
        "idle_frames": [0, 1, 2, 3],
    },
}

AVATAR_PART_MAP = {
    "hat": "cap",
    "cap": "cap",
    "hair": "hair",
    "face": "face",
    "neck": "neck",
    "breast": "neck",
    "coat": "coat",
    "pants": "pants",
    "belt": "belt",
    "waist": "belt",
    "shoes": "shoes",
    "skin": "skin",
    "body": "skin",
}

ANIM_KEY_TO_JOB = {}
for _jk, _jv in WARDROBE_JOBS.items():
    for _ak in _jv["anim_keys"]:
        ANIM_KEY_TO_JOB[_ak] = _jk


class SpritePreviewService:
    def __init__(self):
        self._lock = threading.RLock()
        self._indexed = False
        # internal_img_path -> (npk_path, offset, size)
        self._img_index: Dict[str, Tuple[Path, int, int]] = {}
        # dir_prefix -> list of img paths (for fast variation lookup)
        self._dir_index: Dict[str, List[str]] = {}
        # Small LRU cache for rendered frame payloads
        self._render_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self._index_revision = ""
        self._last_check = 0.0
        self._invalidated = False
        self.index_cache_hit = False

    def invalidate(self) -> None:
        """Request refresh without blocking the GUI on an in-progress render."""
        self._invalidated = True

    def ensure_index(self) -> None:
        if not self._invalidated and self._indexed and time.monotonic() - self._last_check < 2:
            return
        with self._lock:
            if not self._invalidated and self._indexed and time.monotonic() - self._last_check < 2:
                return
            if self._invalidated:
                self._invalidated = False
                self._indexed = False
            ip2 = Path(load_config()["paths"]["imagepacks2_dir"])
            files, manifest = archive_manifest(
                ip2,
                lambda p: p.name.lower().startswith("sprite_character_")
                or "creature" in p.name.lower() or p.name.startswith("!"),
            )
            revision = manifest_key(manifest)
            if not self._indexed or revision != self._index_revision:
                idx, self.index_cache_hit = load_archive_index(files, manifest, DATA_DIR / "npk_preview_index.json")
                didx = {}
                for name in idx:
                    parent = name.rsplit("/", 1)[0] if "/" in name else ""
                    didx.setdefault(parent, []).append(name)
                self._img_index = idx
                self._dir_index = didx
                self._index_revision = revision
                self._render_cache.clear()
                self._indexed = True
            self._last_check = time.monotonic()

    def _read_img_bytes(self, img_path: str) -> Optional[bytes]:
        self.ensure_index()
        ent = self._img_index.get(img_path)
        if not ent:
            return None
        npk_path, off, sz = ent
        try:
            with open(npk_path, "rb") as f:
                f.seek(off)
                return f.read(sz)
        except Exception:
            return None

    def _get_default_skin_img(self, job_key: str) -> Optional[str]:
        self.ensure_index()
        jinfo = WARDROBE_JOBS[job_key]
        skin_dir = f"{jinfo['base_dir']}avatar/skin"
        pref = jinfo["prefix"]
        # Try 0000, 0001, 0002 first
        for code in ("0000", "0001", "0002", "0004", "0005", "0006", "0007"):
            cand = f"{skin_dir}/{pref}body{code}.img"
            if cand in self._img_index:
                return cand
        # Fallback: first body .img in skin_dir
        for p in sorted(self._dir_index.get(skin_dir, [])):
            if "body" in p and "mask" not in p:
                return p
        return None

    def _resolve_layer_img(
        self,
        job_key: str,
        kind: str,
        slot: str,
        layer_name: str,
        var_maj: int,
        var_min: int,
    ) -> Optional[Tuple[str, int]]:
        """Resolve a PVF layer_variation + variation into (img_path, palette_idx)."""
        self.ensure_index()
        jinfo = WARDROBE_JOBS[job_key]
        base_dir = jinfo["base_dir"]
        pref = jinfo["prefix"]

        code_full = f"{var_maj * 100 + var_min:04d}"
        code_base = f"{var_maj * 100:04d}"
        ln = layer_name.strip().lower()
        # Strip leading at_ / at prefix used by female/male alt jobs
        ln_clean = re.sub(r"^at_?", "", ln)

        if kind == "avatar" or "avatar" in slot:
            # Determine part folder & suffix (e.g. coat_a -> part=coat, suf=a; skin -> part=skin, suf='')
            m = re.match(r"^([a-z]+)_?([a-z]\d?)?$", ln_clean)
            raw_part = m.group(1) if m else ln_clean
            suf = (m.group(2) or "") if m else ""
            part = AVATAR_PART_MAP.get(raw_part, raw_part)
            if part == "skin":
                file_stem = "body"
                suf = ""
            else:
                file_stem = part

            adir = f"{base_dir}avatar/{part}"
            # 1. Exact code_full (v2/v4)
            cands = [
                (f"{adir}/{pref}{file_stem}{code_full}{suf}.img", 0),
                (f"{adir}/{pref}{file_stem}{code_base}{suf}.img", var_min),
            ]
            if suf:
                cands.append((f"{adir}/{pref}{file_stem}{code_full}.img", 0))
                cands.append((f"{adir}/{pref}{file_stem}{code_base}.img", var_min))
            for cp, pal in cands:
                if cp in self._img_index:
                    return (cp, pal)

            # 2. Scan directory for matching code_full or code_base + suffix
            dir_files = self._dir_index.get(adir, [])
            for code_try, pal in ((code_full, 0), (code_base, var_min)):
                for p in dir_files:
                    fname = p.rsplit("/", 1)[-1]
                    if "mask" in fname:
                        continue
                    if code_try in fname and (not suf or fname.endswith(f"{suf}.img")):
                        return (p, pal)
            return None

        # Weapon layer resolution (e.g. sswdc -> stem=sswd, suf=c; beamswdc1 -> stem=beamswd, suf=c1)
        m = re.match(r"^([a-z0-9_]+?)([a-dx]\d?)$", ln_clean)
        wstem = m.group(1).rstrip("_") if m else ln_clean
        wsuf = m.group(2) if m else ""

        wroot = f"{base_dir}weapon"
        # Search matching weapon directories under base_dir/weapon/*
        matched_dirs = [d for d in self._dir_index if d.startswith(wroot + "/")]
        # Prefer directory whose name matches wstem
        matched_dirs.sort(key=lambda d: (0 if wstem in d.rsplit("/", 1)[-1] else 1, d))

        for wd in matched_dirs:
            wfolder = wd.rsplit("/", 1)[-1]
            for stem_try in dict.fromkeys([wstem, wfolder, f"{pref}{wstem}", f"{pref}{wfolder}"]):
                for code_try, pal in ((code_full, 0), (code_base, var_min)):
                    c = f"{wd}/{stem_try}{code_try}{wsuf}.img"
                    if c in self._img_index:
                        return (c, pal)
        # Fallback: scan matched dirs for code_full + wsuf
        for wd in matched_dirs:
            for p in self._dir_index.get(wd, []):
                fname = p.rsplit("/", 1)[-1]
                if "mask" in fname:
                    continue
                if code_full in fname and (not wsuf or fname.endswith(f"{wsuf}.img")):
                    return (p, 0)
        for wd in matched_dirs:
            for p in self._dir_index.get(wd, []):
                fname = p.rsplit("/", 1)[-1]
                if "mask" in fname:
                    continue
                if code_base in fname and (not wsuf or fname.endswith(f"{wsuf}.img")):
                    return (p, var_min)
        return None

    def _collect_item_layers(self, job_key: str, item_row: dict) -> List[Tuple[int, str, int]]:
        """Return list of (z_order, img_path, palette_idx) for an item on job_key."""
        pjson = item_row.get("preview_json") or ""
        if not pjson:
            return []
        try:
            meta = json.loads(pjson)
        except Exception:
            return []
        if meta.get("kind") == "creature":
            return []

        jinfo = WARDROBE_JOBS[job_key]
        jobs_map = meta.get("jobs") or {}
        chosen = None
        for ak in jinfo["anim_keys"]:
            if ak in jobs_map:
                chosen = jobs_map[ak]
                break
        if not chosen:
            return []

        var = chosen.get("variation") or [0, 0]
        maj = int(var[0]) if len(var) >= 1 else 0
        mn = int(var[1]) if len(var) >= 2 else 0
        layers = chosen.get("layers") or []
        out: List[Tuple[int, str, int]] = []
        for z, lname in layers:
            res = self._resolve_layer_img(
                job_key=job_key,
                kind=meta.get("kind", "avatar"),
                slot=meta.get("slot", ""),
                layer_name=str(lname),
                var_maj=maj,
                var_min=mn,
            )
            if res:
                out.append((int(z), res[0], res[1]))
        return out

    def _composite_frames(
        self,
        layers: List[Tuple[int, str, int]],
        frame_indices: List[int],
        max_dim: int = 260,
    ) -> Dict[str, Any]:
        """Composite sorted (z, img_path, pal_idx) across frame_indices into crisp PNG base64 frames."""
        if not layers:
            return {"ok": False, "frames": [], "width": 0, "height": 0}

        # Pre-read .img bytes for each unique layer
        img_bytes_map: Dict[str, bytes] = {}
        for _, ip, _ in layers:
            if ip not in img_bytes_map:
                b = self._read_img_bytes(ip)
                if b:
                    img_bytes_map[ip] = b

        sorted_layers = sorted(layers, key=lambda x: x[0])
        decoded_per_frame: List[List[Tuple[Image.Image, int, int]]] = []
        min_x, min_y = 10**9, 10**9
        max_x, max_y = -10**9, -10**9

        for fno in frame_indices:
            flist: List[Tuple[Image.Image, int, int]] = []
            for _z, ip, pal in sorted_layers:
                raw = img_bytes_map.get(ip)
                if not raw:
                    continue
                ex = extract_img_frame_ex(raw, fno, palette_idx=pal)
                if not ex:
                    continue
                im, x, y, _mw, _mh, _cnt = ex
                if im.width <= 1 and im.height <= 1:
                    continue
                flist.append((im, x, y))
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x + im.width > max_x:
                    max_x = x + im.width
                if y + im.height > max_y:
                    max_y = y + im.height
            decoded_per_frame.append(flist)

        if min_x >= max_x or min_y >= max_y:
            return {"ok": False, "frames": [], "width": 0, "height": 0}

        pad = 10
        cw = min(max_dim * 2, (max_x - min_x) + pad * 2)
        ch = min(max_dim * 2, (max_y - min_y) + pad * 2)
        ox = pad - min_x
        oy = pad - min_y

        b64_frames: List[str] = []
        for flist in decoded_per_frame:
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            for im, x, y in flist:
                px = x + ox
                py = y + oy
                if px >= cw or py >= ch or px + im.width <= 0 or py + im.height <= 0:
                    continue
                # Alpha composite cleanly
                layer_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
                layer_img.paste(im, (px, py))
                canvas = Image.alpha_composite(canvas, layer_img)
            buf = io.BytesIO()
            canvas.save(buf, format="PNG")
            b64_frames.append("data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii"))

        return {
            "ok": True,
            "width": cw,
            "height": ch,
            "delay_ms": 190,
            "frames": b64_frames,
        }

    def render_wardrobe(self, job_key: str, item_ids: List[int], include_body: bool = True) -> Dict[str, Any]:
        with self._lock:
            return self._render_wardrobe(job_key, item_ids, include_body)

    def _render_wardrobe(
        self,
        job_key: str,
        item_ids: List[int],
        include_body: bool = True,
    ) -> Dict[str, Any]:
        self.ensure_index()
        if job_key not in WARDROBE_JOBS:
            job_key = "swordman"
        clean_ids = sorted({int(x) for x in item_ids if int(x) > 0})
        cache_key = f"w:{job_key}:{int(include_body)}:{','.join(map(str, clean_ids))}"
        if cache_key in self._render_cache:
            self._render_cache.move_to_end(cache_key)
            return deepcopy(self._render_cache[cache_key])

        layers: List[Tuple[int, str, int]] = []
        has_custom_skin = False
        matched_items: List[int] = []

        for iid in clean_ids:
            row = db_local.get_item_by_id(iid)
            if not row:
                continue
            item_layers = self._collect_item_layers(job_key, row)
            if item_layers:
                matched_items.append(iid)
                if "skin" in (row.get("subcategory") or "").lower() or "皮肤" in (row.get("subcategory") or ""):
                    has_custom_skin = True
                layers.extend(item_layers)

        if include_body and not has_custom_skin:
            skin_img = self._get_default_skin_img(job_key)
            if skin_img:
                layers.append((1000, skin_img, 0))

        jinfo = WARDROBE_JOBS[job_key]
        res = self._composite_frames(layers, jinfo["idle_frames"])
        res["job_key"] = job_key
        res["job_label"] = jinfo["label"]
        res["matched_items"] = matched_items
        res["layer_count"] = len(layers)

        self._render_cache[cache_key] = deepcopy(res)
        while len(self._render_cache) > 120:
            self._render_cache.popitem(last=False)
        return res

    def render_item_preview(self, item_id: int, job_key: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            return self._render_item_preview(item_id, job_key)

    def _render_item_preview(self, item_id: int, job_key: Optional[str] = None) -> Dict[str, Any]:
        row = db_local.get_item_by_id(item_id)
        if not row:
            return {"ok": False, "reason": "Item not found"}
        pjson = row.get("preview_json") or ""
        if not pjson:
            return {"ok": False, "reason": "No sprite preview available"}
        try:
            meta = json.loads(pjson)
        except Exception:
            return {"ok": False, "reason": "Invalid preview metadata"}

        self.ensure_index()
        if meta.get("kind") == "creature":
            cimg = (meta.get("img") or "").replace("\\", "/").lower().lstrip("/")
            if cimg and not cimg.startswith("sprite/"):
                cimg = "sprite/" + cimg
            target_img = cimg if cimg in self._img_index else None
            if not target_img and cimg:
                # Fuzzy search by basename in creature NPKs
                base = cimg.rsplit("/", 1)[-1]
                for k in self._img_index:
                    if k.endswith("/" + base):
                        target_img = k
                        break
            if not target_img:
                return {"ok": False, "reason": "Creature sprite not found in ImagePacks2"}
            raw = self._read_img_bytes(target_img)
            if not raw:
                return {"ok": False, "reason": "Failed to read creature sprite"}
            ex0 = extract_img_frame_ex(raw, 0)
            total_f = ex0[5] if ex0 else 1
            f_idxs = list(range(min(8, max(1, total_f))))
            res = self._composite_frames([(1000, target_img, 0)], f_idxs)
            res["kind"] = "creature"
            return res

        # Weapon or Avatar preview -> choose matching job
        jobs_map = meta.get("jobs") or {}
        target_job = job_key if (job_key in WARDROBE_JOBS) else None
        if not target_job:
            for ak in jobs_map:
                if ak in ANIM_KEY_TO_JOB:
                    target_job = ANIM_KEY_TO_JOB[ak]
                    break
        if not target_job:
            target_job = "swordman"

        res = self.render_wardrobe(target_job, [item_id], include_body=True)
        res["kind"] = meta.get("kind", "equipment")
        return res

    def list_jobs(self) -> List[Dict[str, str]]:
        return [
            {
                "key": k,
                "label": v["label"],
                "group_name": v["group_name"],
                "weapon_group": v["weapon_group"],
            }
            for k, v in WARDROBE_JOBS.items()
        ]


_preview_service = SpritePreviewService()


def get_preview_service() -> SpritePreviewService:
    return _preview_service
