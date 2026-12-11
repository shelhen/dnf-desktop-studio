"""
Runtime & PyInstaller-aware configuration management for DNF Desktop Studio.
Reads and persists config.json right alongside the app / executable so users
can install, move, and configure the GUI tool freely.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent

CONFIG_PATH = PROJECT_ROOT / "config.json"
DATA_DIR = PROJECT_ROOT / "data"
ICON_CACHE_DIR = DATA_DIR / "icon_cache"
BACKUP_DIR = PROJECT_ROOT / "backups"
SQLITE_PATH = DATA_DIR / "studio.db"
_config_lock = threading.RLock()

DATA_DIR.mkdir(parents=True, exist_ok=True)
ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG: Dict[str, Any] = {
    "server": {
        "host": "127.0.0.1",
        "mysql_port": 3306,
        "mysql_user": "game",
        "mysql_password": "",
        "ssh_port": 22,
        "ssh_user": "root",
        "ssh_password": "",
    },
    "paths": {
        "client_dir": "",
        "pvf_path": "",
        "imagepacks2_dir": "",
        "vmx_path": "",
        "vmrun_path": r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe",
        "launcher_name": "DOFLogin.exe",
    },
    "ui": {
        "theme": "fluent_dark",
        "last_account_uid": None,
        "last_charac_no": None,
    },
}


def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return json.loads(json.dumps(DEFAULT_CONFIG))
    with _config_lock:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    # Merge defaults for any missing keys
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    return merged


def save_config(cfg: Dict[str, Any]) -> None:
    with _config_lock:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        # Readers see the old or the complete new document, never half-written JSON.
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=CONFIG_PATH.parent,
                                             prefix=".config-", suffix=".tmp", delete=False) as f:
                tmp = f.name
                json.dump(cfg, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, CONFIG_PATH)
        finally:
            if tmp is not None and os.path.exists(tmp):
                os.unlink(tmp)
