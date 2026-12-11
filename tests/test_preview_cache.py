"""Synthetic local archives only; no game files or remote services are used."""
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.npk_extractor import IMG_MAGIC, NPK_MAGIC, NPK_NAME_KEY, NpkIconResolver, extract_img_frame_ex
from core.npk_index_cache import archive_manifest, load_archive_index
from core.preview_service import SpritePreviewService


def image_bytes(color=b"\x00\x00\xff\xff"):
    pixels = color * 4
    return IMG_MAGIC + struct.pack("<IIII", 36, 0, 2, 1) + struct.pack("<IIIIIiiII", 0x10, 0, 2, 2, len(pixels), 0, 0, 2, 2) + pixels


def archive(path, name="sprite/item/test.img", payload=None):
    payload = image_bytes() if payload is None else payload
    clear = name.encode("cp949").ljust(256, b"\0")
    encrypted = bytes(a ^ b for a, b in zip(clear, NPK_NAME_KEY))
    path.write_bytes(NPK_MAGIC + struct.pack("<I", 1) + struct.pack("<II", 284, len(payload)) + encrypted + payload)


class NpkCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "packs"
        self.root.mkdir()
        self.cache = Path(self.temp.name) / "cache"
        self.npk = self.root / "sprite_item_test.npk"
        archive(self.npk)

    def test_persistent_hit_and_corrupt_cache_recovery(self):
        first = NpkIconResolver(self.root, self.cache)
        self.assertEqual(first.build_index(), 1)
        self.assertFalse(first.index_cache_hit)
        second = NpkIconResolver(self.root, self.cache)
        self.assertEqual(second.build_index(), 1)
        self.assertTrue(second.index_cache_hit)
        (self.cache / "npk_icon_index.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(NpkIconResolver(self.root, self.cache).build_index(), 1)

    def test_override_priority_and_unique_index(self):
        override = self.root / "!patch.npk"
        archive(override)
        files, manifest = archive_manifest(self.root, lambda _: True)
        index, _ = load_archive_index(files, manifest, self.cache / "index.json")
        self.assertEqual(len(index), 1)
        self.assertEqual(index["sprite/item/test.img"][0], override.resolve())

    def test_changed_archive_invalidates_even_when_directory_mtime_unchanged(self):
        resolver = NpkIconResolver(self.root, self.cache)
        old_png = resolver.get_icon_png("item/test.img")
        self.assertTrue(old_png.is_file())
        old_dir = self.root.stat()
        old_file = self.npk.stat()
        archive(self.npk, payload=image_bytes(b"\xff\x00\x00\xff"))
        os.utime(self.npk, ns=(old_file.st_atime_ns, old_file.st_mtime_ns + 1000000))
        os.utime(self.root, ns=(old_dir.st_atime_ns, old_dir.st_mtime_ns))
        resolver._last_check = 0
        new_png = resolver.get_icon_png("item/test.img")
        self.assertNotEqual(old_png, new_png)
        self.assertNotEqual(old_png.read_bytes(), new_png.read_bytes())

    def test_cache_bounds_are_validated(self):
        resolver = NpkIconResolver(self.root, self.cache)
        resolver.build_index()
        path = self.cache / "npk_icon_index.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["entries"]["sprite/item/test.img"][1] = 9999999
        path.write_text(json.dumps(payload), encoding="utf-8")
        rebuilt = NpkIconResolver(self.root, self.cache)
        self.assertEqual(rebuilt.build_index(), 1)
        self.assertFalse(rebuilt.index_cache_hit)

    def test_missing_directory_recovers_when_created(self):
        missing = self.root / "new"
        resolver = NpkIconResolver(missing, self.cache)
        self.assertEqual(resolver.build_index(), 0)
        missing.mkdir()
        archive(missing / "sprite_item_new.npk")
        self.assertEqual(resolver.build_index(), 1)

    def test_truncated_images_do_not_raise(self):
        self.assertIsNone(extract_img_frame_ex(IMG_MAGIC + struct.pack("<IIII", 0, 0, 4, 1), 0))


class PreviewCacheTests(unittest.TestCase):
    def test_preview_persists_and_configuration_change_invalidates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first_dir, second_dir = root / "one", root / "two"
            first_dir.mkdir()
            second_dir.mkdir()
            archive(first_dir / "sprite_character_test.npk", "sprite/character/test.img")
            archive(second_dir / "sprite_character_test.npk", "sprite/character/new.img")
            config = {"paths": {"imagepacks2_dir": str(first_dir)}}
            with patch("core.preview_service.DATA_DIR", root / "data"), patch("core.preview_service.load_config", return_value=config):
                first = SpritePreviewService()
                first.ensure_index()
                second = SpritePreviewService()
                second.ensure_index()
                self.assertTrue(second.index_cache_hit)
                config["paths"]["imagepacks2_dir"] = str(second_dir)
                second.invalidate()
                second.ensure_index()
                self.assertNotIn("sprite/character/test.img", second._img_index)
                self.assertIn("sprite/character/new.img", second._img_index)

    def test_render_cache_is_lru_and_returns_independent_payloads(self):
        service = SpritePreviewService()
        with patch.object(service, "ensure_index"), patch.object(service, "_get_default_skin_img", return_value=None), patch.object(service, "_composite_frames", return_value={"ok": True, "frames": ["frame"]}), patch("core.preview_service.db_local.get_item_by_id", return_value=None):
            first = service.render_wardrobe("swordman", [1])
            first["frames"].append("modified")
            self.assertEqual(service.render_wardrobe("swordman", [1])["frames"], ["frame"])
            for item_id in range(2, 121):
                service.render_wardrobe("swordman", [item_id])
            service.render_wardrobe("swordman", [1])
            service.render_wardrobe("swordman", [121])
            self.assertEqual(len(service._render_cache), 120)
            self.assertIn("w:swordman:1:1", service._render_cache)
            self.assertNotIn("w:swordman:1:2", service._render_cache)


if __name__ == "__main__":
    unittest.main()
