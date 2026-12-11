import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config


class ConfigTests(unittest.TestCase):
    def test_public_defaults_have_no_credentials_or_player_identity(self):
        defaults = config.DEFAULT_CONFIG
        self.assertEqual(defaults["server"]["mysql_password"], "")
        self.assertEqual(defaults["server"]["ssh_password"], "")
        self.assertFalse(defaults["ui"]["last_account_uid"])
        self.assertFalse(defaults["ui"]["last_charac_no"])

    def test_failed_replace_preserves_old_document(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            with patch.object(config, "CONFIG_PATH", path):
                config.save_config({"ui": {"last_charac_no": 1}})
                before = path.read_bytes()
                with patch("core.config.os.replace", side_effect=OSError("locked")):
                    with self.assertRaises(OSError):
                        config.save_config({"ui": {"last_charac_no": 2}})
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(list(Path(temp).glob("*.tmp")), [])

    def test_unicode_and_missing_defaults_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(config, "CONFIG_PATH", Path(temp) / "config.json"):
                config.save_config({"paths": {"client_dir": "客户端"}, "ui": {"last_charac_no": 7}})
                loaded = config.load_config()
                self.assertEqual(loaded["paths"]["client_dir"], "客户端")
                self.assertEqual(loaded["ui"]["last_charac_no"], 7)
                self.assertIn("mysql_port", loaded["server"])
