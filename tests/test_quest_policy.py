"""Offline policy tests use synthetic scripts, never an installed game archive."""
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import quest_policy


def sections():
    return {"[type]": [(7, 1)], "[sub type]": [], "[int data]": [(2, 12)]}


class QuestPolicyTests(unittest.TestCase):
    def classify(self, data, kind="[meet npc]", subtype=""):
        return quest_policy.classify_quest_sections(
            data, lambda key: kind if key == "[type]" else subtype,
        )

    def test_only_simple_dialogue_is_allowed(self):
        self.assertTrue(self.classify(sections())[0])
        for kind in ("[seeking]", "[hunt monster]", "[custom quest]", "", "unknown"):
            with self.subTest(kind=kind):
                self.assertFalse(self.classify(sections(), kind)[0])

    def test_empty_required_items_never_proves_eligibility(self):
        self.assertFalse(self.classify({})[0])
        self.assertFalse(self.classify({"[int data]": []})[0])
        self.assertFalse(self.classify({"req_items": []})[0])

    def test_special_actions_and_unknown_fields_are_rejected_even_empty(self):
        for key in ("[depend give item]", "[effect after clear quest]", "[relation quest]",
                    "[job change quest]", "[grow number]", "[exception quest]",
                    "[collision quest]", "[mail title]", "[unknown future option]"):
            with self.subTest(key=key):
                self.assertFalse(self.classify({**sections(), key: []})[0])

    def test_extra_subtype_or_hidden_numeric_subtype_is_rejected(self):
        self.assertFalse(self.classify(sections(), subtype="special")[0])
        self.assertTrue(self.classify({**sections(), "[sub type]": [(2, -1)]})[0])
        for tokens in ([(2, 0)], [(2, -2)], [(7, 7)], [(2, -1.0)]):
            self.assertFalse(self.classify({**sections(), "[sub type]": tokens})[0])

    def test_requires_exactly_one_positive_integer_npc(self):
        for tokens in ([], [(2, 1), (2, 2)], [(4, 1.0)], [(2, True)], [(2, 0)],
                       [(2, -1)], [(2, 2**31)], [(2, "12")], [None], [()]):
            with self.subTest(tokens=tokens):
                self.assertFalse(self.classify({**sections(), "[int data]": tokens})[0])

    def test_ambiguous_type_tokens_are_rejected(self):
        for tokens in ([], [(2, 1)], [(7, 1), (7, 2)], [None]):
            self.assertFalse(self.classify({**sections(), "[type]": tokens})[0])

    def test_metadata_and_rewards_are_allowed_without_claiming_rewards(self):
        data = {**sections(), "[name]": [(7, 2)], "[pre required quest]": [(2, 4)],
                "[reward int data]": [(2, 99)], "[reward selection int data]": [(2, 3)]}
        self.assertTrue(self.classify(data)[0])


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.pvf"
        self.path.write_bytes(b"synthetic archive bytes")
        self.archive = Mock()
        self.archive.__enter__ = Mock(return_value=self.archive)
        self.archive.__exit__ = Mock(return_value=False)
        self.archive.parse_lst.return_value = [(8, "n_quest/a.qst"), (4, "n_quest/b.qst")]
        self.archive.read_file.return_value = b"\xb0\xd0" + bytes([5]) + struct.pack("<I", 1) + bytes([7]) + struct.pack("<I", 2)
        self.archive.get_str_ascii.return_value = "[type]"
        self.archive.parse_script_sections.return_value = sections()
        self.archive._first_ascii.side_effect = lambda _secs, key: "[meet npc]" if key == "[type]" else ""
        self.patcher = patch.object(quest_policy, "PvfArchive", return_value=self.archive)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_manifest_uses_real_index_and_has_only_public_ids_and_fingerprint(self):
        result = quest_policy.build_manifest(self.path)
        self.archive.parse_lst.assert_called_once_with("n_quest/quest.lst")
        self.assertEqual(result, {
            "schema": 1, "pvf_size": self.path.stat().st_size,
            "pvf_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
            "allowed_quest_ids": [4, 8],
        })
        self.assertNotIn(str(self.path), str(result))

    def test_missing_and_duplicate_index_are_rejected(self):
        for index in ([], [(8, "n_quest/a.qst"), (8, "n_quest/b.qst")],
                      [(True, "n_quest/a.qst")], [(0, "n_quest/a.qst")]):
            self.archive.parse_lst.return_value = index
            with self.subTest(index=index), self.assertRaises(ValueError):
                quest_policy.build_manifest(self.path)

    def test_path_traversal_and_wrong_directory_are_rejected(self):
        for path in ("n_quest/../a.qst", "/n_quest/a.qst", "other/a.qst", "n_quest/a.exe"):
            self.archive.parse_lst.return_value = [(8, path)]
            with self.subTest(path=path), self.assertRaises(ValueError):
                quest_policy.build_manifest(self.path)

    def test_unknown_tokens_and_malformed_or_duplicate_sections_cannot_be_hidden(self):
        header = bytes([5]) + struct.pack("<I", 1)
        for raw in (b"bad", b"\xb0\xd0\x02", b"\xb0\xd0" + bytes([255]) + b"\0"*4,
                    b"\xb0\xd0" + header + header):
            self.archive.read_file.return_value = raw
            with self.subTest(raw=raw):
                self.assertEqual(quest_policy.build_manifest(self.path)["allowed_quest_ids"], [])

    def test_changed_archive_is_rejected(self):
        def mutate(_index):
            self.path.write_bytes(b"replacement bytes with different length")
            return [(8, "n_quest/a.qst")]
        self.archive.parse_lst.side_effect = mutate
        with self.assertRaises(RuntimeError):
            quest_policy.build_manifest(self.path)


if __name__ == "__main__":
    unittest.main()
