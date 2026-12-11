"""
VMware VM control, SSH/DP2 server operations, MySQL/PVF snapshots, and client config editor.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import paramiko

from .config import BACKUP_DIR, load_config

_ssh_lock = threading.Lock()
_ssh_client: Optional[paramiko.SSHClient] = None
_sftp_client: Optional[paramiko.SFTPClient] = None
_status_cache: Dict[str, Any] = {"ts": 0.0, "data": None}
_status_lock = threading.Lock()


def reset_connections() -> None:
    """Discard cached status and warm SSH/SFTP sessions after configuration changes."""
    # Keep the same lock order as get_server_status (status, then SSH).
    with _status_lock:
        _status_cache.update(ts=0.0, data=None)
        with _ssh_lock:
            _close_persistent_ssh()


def _close_persistent_ssh() -> None:
    global _ssh_client, _sftp_client
    try:
        if _sftp_client is not None:
            _sftp_client.close()
    except Exception:
        pass
    try:
        if _ssh_client is not None:
            _ssh_client.close()
    except Exception:
        pass
    _sftp_client = None
    _ssh_client = None


def _get_persistent_ssh() -> paramiko.SSHClient:
    global _ssh_client, _sftp_client
    if _ssh_client is not None:
        tr = _ssh_client.get_transport()
        if tr is not None and tr.is_active():
            return _ssh_client
        _close_persistent_ssh()
    cfg = load_config()["server"]
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=cfg["host"],
            port=int(cfg["ssh_port"]),
            username=cfg["ssh_user"],
            password=cfg["ssh_password"],
            timeout=8,
            banner_timeout=8,
            auth_timeout=8,
        )
    except Exception:
        client.close()
        raise
    tr = client.get_transport()
    if tr is not None:
        tr.set_keepalive(20)
    _ssh_client = client
    _sftp_client = None
    return client


def _get_persistent_sftp() -> paramiko.SFTPClient:
    global _sftp_client
    client = _get_persistent_ssh()
    if _sftp_client is not None:
        try:
            ch = _sftp_client.get_channel()
            if ch is not None and not ch.closed:
                return _sftp_client
        except Exception:
            pass
    _sftp_client = client.open_sftp()
    return _sftp_client


def _ssh_exec(cmd: str, timeout: int = 20) -> str:
    with _ssh_lock:
        for attempt in range(2):
            try:
                client = _get_persistent_ssh()
                _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
                out = stdout.read().decode("utf-8", errors="replace")
                err = stderr.read().decode("utf-8", errors="replace")
                return (out + ("\n" + err if err else "")).strip()
            except Exception:
                _close_persistent_ssh()
                if attempt == 1:
                    raise
    return ""


def check_port(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def get_server_status(force: bool = False) -> Dict[str, Any]:
    # A slow/offline probe must not trigger overlapping SSH/vmrun work from
    # multiple tabs. Timestamp completed probes, not their start time.
    with _status_lock:
        now = time.monotonic()
        if not force and _status_cache["data"] is not None and (now - _status_cache["ts"]) < 4.0:
            return {**_status_cache["data"], "ports": dict(_status_cache["data"]["ports"])}
        res = _probe_server_status()
        _status_cache.update(ts=time.monotonic(), data=res)
        return {**res, "ports": dict(res["ports"])}


def _probe_server_status() -> Dict[str, Any]:
    cfg = load_config()
    host = cfg["server"]["host"]
    vmrun = cfg["paths"]["vmrun_path"]
    vmx = cfg["paths"]["vmx_path"]

    vm_running = False
    try:
        r = subprocess.run([vmrun, "list"], capture_output=True, text=True, timeout=5)
        wanted_vmx = str(Path(vmx)).replace("/", "\\").casefold()
        vm_running = any(line.strip().replace("/", "\\").casefold() == wanted_vmx for line in r.stdout.splitlines())
    except Exception:
        pass

    port_numbers = {
        "ssh_22": int(cfg["server"]["ssh_port"]),
        "mysql_3306": int(cfg["server"]["mysql_port"]),
        "bridge_7000": 7000,
        "channel_7001": 7001,
        "cain01_10011": 10011,
        "cain05_10056": 10056,
    }
    with ThreadPoolExecutor(max_workers=len(port_numbers), thread_name_prefix="status-port") as executor:
        checks = {key: executor.submit(check_port, host, port) for key, port in port_numbers.items()}
        ports = {key: future.result() for key, future in checks.items()}

    mem_info = ""
    df_procs = 0
    if ports["ssh_22"]:
        try:
            raw = _ssh_exec("free -h | grep -E 'Mem|Swap'; echo '---'; ps -ef | grep -E 'df_' | grep -v grep | wc -l")
            parts = raw.split("---")
            mem_info = parts[0].strip()
            df_procs = int(parts[1].strip()) if len(parts) > 1 and parts[1].strip().isdigit() else 0
        except Exception:
            pass

    res = {
        "host": host,
        "vm_running": vm_running,
        "ports": ports,
        "df_processes": df_procs,
        "memory": mem_info,
    }
    return res


def vm_control(action: str) -> str:
    cfg = load_config()["paths"]
    vmrun = cfg["vmrun_path"]
    vmx = cfg["vmx_path"]
    if action == "start":
        r = subprocess.run([vmrun, "-T", "ws", "start", vmx, "nogui"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or r.stderr.strip() or "虚拟机已启动（后台模式）"
    if action == "suspend":
        r = subprocess.run([vmrun, "-T", "ws", "suspend", vmx], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or r.stderr.strip() or "虚拟机已挂起"
    if action == "stop":
        r = subprocess.run([vmrun, "-T", "ws", "stop", vmx, "soft"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() or r.stderr.strip() or "已发送软关机信号"
    raise ValueError(f"Unsupported vm action: {action}")


def server_control(action: str) -> str:
    if action == "restart_dnf":
        _ssh_exec("cd /root && nohup /bin/bash /root/run > /tmp/dnf_run.log 2>&1 < /dev/null &")
        return "已触发 /root/run 重启全部游戏服务（约 40~60 秒后频道就绪）"
    if action == "stop_dnf":
        return _ssh_exec("cd /root && ./stop") or "已停止 DNF 服务端进程"
    if action == "tail_log":
        return _ssh_exec("tail -n 60 /tmp/dnf_run.log")
    raise ValueError(f"Unsupported server action: {action}")


def fetch_dp2_item_handlers() -> Dict[int, str]:
    """Read /dp2/yebai/Work_Reload.lua from the VM to auto-discover server-specific DP2 vouchers."""
    result: Dict[int, str] = {}
    try:
        txt = _ssh_exec("cat /dp2/yebai/Work_Reload.lua 2>/dev/null")
        lines = txt.splitlines()
        last_comment = ""
        for line in lines:
            s = line.strip()
            if s.startswith("--"):
                c = s.lstrip("-").strip()
                if c and len(c) < 60:
                    last_comment = c
            m = re.match(r"item_handler\[(\d+)\]\s*=", s)
            if m:
                iid = int(m.group(1))
                label = last_comment or f"DP2 特色道具 #{iid}"
                result[iid] = label[:45]
                last_comment = ""
    except Exception:
        pass
    return result


def _mysql_option_value(value: str) -> str:
    """Quote an option-file value, never a shell argument or SQL literal."""
    if "\x00" in value:
        raise ValueError("MySQL 连接配置含不支持的控制字符。")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    for original, replacement in (("\b", r"\b"), ("\t", r"\t"), ("\n", r"\n"), ("\r", r"\r")):
        escaped = escaped.replace(original, replacement)
    return '"' + escaped + '"'


def _mysql_backup_options(server: Dict[str, Any]) -> bytes:
    user = str(server.get("mysql_user") or "")
    host = str(server.get("host") or "")
    if not user or not host:
        raise ValueError("请先配置 MySQL 地址与用户名，再创建备份。")
    try:
        port = int(server.get("mysql_port", 3306))
    except (TypeError, ValueError):
        raise ValueError("MySQL 端口配置无效。") from None
    if not 1 <= port <= 65535:
        raise ValueError("MySQL 端口配置无效。")
    values = {"host": host, "port": str(port), "user": user,
              "password": str(server.get("mysql_password") or "")}
    return ("[client]\n" + "".join(f"{key}={_mysql_option_value(value)}\n" for key, value in values.items())).encode("utf-8")


# No configuration values are interpolated into this shell command. MySQL
# receives its credentials through stdin -> a private, short-lived option file.
_MYSQL_BACKUP_COMMAND = (
    "umask 077; "
    "defaults_file=$(mktemp /tmp/dnf-studio-mysql.XXXXXX) || exit 71; "
    "trap 'rm -f -- \"$defaults_file\"' EXIT HUP INT TERM; "
    "chmod 600 \"$defaults_file\" || exit 72; "
    "cat > \"$defaults_file\" || exit 73; "
    "mysqldump --defaults-file=\"$defaults_file\" --default-character-set=latin1 "
    "--databases d_taiwan taiwan_billing taiwan_cain taiwan_cain_2nd"
)


def _create_mysql_backup(server: Dict[str, Any], out_file: Path) -> Dict[str, Any]:
    options = _mysql_backup_options(server)
    temp = out_file.with_suffix(".sql.tmp")

    def copy_dump(stream) -> int:
        # Preserve latin1-stored UTF-8/binary bytes without a lossy decode cycle.
        with temp.open("xb") as output:
            shutil.copyfileobj(stream, output, length=1024 * 1024)
            return output.tell()

    def drain_errors(stream) -> bool:
        # Do not store or surface remote text: it can contain connection details.
        warnings = False
        while stream.read(65536):
            warnings = True
        return warnings

    try:
        try:
            with _ssh_lock:
                streams = ()
                channel = None
                try:
                    client = _get_persistent_ssh()
                    streams = client.exec_command(_MYSQL_BACKUP_COMMAND, timeout=90)
                    stdin, stdout, stderr = streams
                    channel = stdout.channel
                    stdin.write(options)
                    stdin.flush()
                    stdin.channel.shutdown_write()
                    deadline = time.monotonic() + 90
                    # Drain both SSH windows concurrently; neither stderr nor a
                    # large SQL dump may block the other stream or exit status.
                    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="mysql-backup") as executor:
                        try:
                            dump_future = executor.submit(copy_dump, stdout)
                            error_future = executor.submit(drain_errors, stderr)
                            status_future = executor.submit(channel.recv_exit_status)
                            size = dump_future.result(timeout=max(.01, deadline - time.monotonic()))
                            warnings = error_future.result(timeout=max(.01, deadline - time.monotonic()))
                            exit_code = status_future.result(timeout=max(.01, deadline - time.monotonic()))
                        finally:
                            # Also unblock stream readers before executor joins
                            # if a read fails or the overall deadline expires.
                            channel.close()
                finally:
                    if channel is not None:
                        channel.close()
                    for stream in streams:
                        try:
                            stream.close()
                        except Exception:
                            pass
        except Exception:
            raise RuntimeError("MySQL 备份未完成，未生成有效备份。请检查 SSH、数据库配置和备份目录。") from None
        if exit_code != 0:
            raise RuntimeError(f"MySQL 备份失败（退出码 {exit_code}），未生成有效备份。请检查数据库连接和权限。")
        if size == 0:
            raise RuntimeError("MySQL 备份返回空内容，未生成有效备份。")
        os.replace(temp, out_file)
        return {"file": out_file.name, "size_mb": round(size / 1048576, 2),
                "exit_code": exit_code, "has_warnings": warnings}
    finally:
        temp.unlink(missing_ok=True)


def create_backup(target: str) -> Dict[str, Any]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    cfg = load_config()
    if target == "mysql":
        precise_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out_file = BACKUP_DIR / f"mysql_cain_{precise_ts}.sql"
        return _create_mysql_backup(cfg["server"], out_file)
    if target == "pvf":
        src = Path(cfg["paths"]["pvf_path"])
        out_file = BACKUP_DIR / f"Script_{ts}.pvf"
        shutil.copy2(src, out_file)
        return {"file": out_file.name, "size_mb": round(out_file.stat().st_size / 1048576, 2)}
    raise ValueError("Unknown backup target")


def list_backups() -> List[Dict[str, Any]]:
    items = []
    for p in sorted(BACKUP_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file():
            items.append(
                {
                    "name": p.name,
                    "size_mb": round(p.stat().st_size / 1048576, 2),
                    "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
    return items


def read_client_configs() -> Dict[str, str]:
    cdir = Path(load_config()["paths"]["client_dir"])
    out: Dict[str, str] = {}
    for fname, enc in [
        ("DNF.toml", "utf-8"),
        ("DLConfig.ini", "gbk"),
        ("HUD.ini", "gbk"),
        ("exslotequemblem.ini", "gbk"),
    ]:
        p = cdir / fname
        if p.exists():
            out[fname] = p.read_text(encoding=enc, errors="replace")
    return out


def save_client_config(filename: str, content: str) -> None:
    allowed = {
        "DNF.toml": "utf-8",
        "DLConfig.ini": "gbk",
        "HUD.ini": "gbk",
        "exslotequemblem.ini": "gbk",
    }
    if filename not in allowed:
        raise ValueError("Unsupported config file")
    cdir = Path(load_config()["paths"]["client_dir"])
    (cdir / filename).write_text(content, encoding=allowed[filename])


def launch_client_launcher() -> str:
    cdir = Path(load_config()["paths"]["client_dir"])
    exe = cdir / "DOFLogin.exe"
    if not exe.exists():
        raise FileNotFoundError(f"未找到登录器: {exe}")
    subprocess.Popen([str(exe)], cwd=str(cdir))
    return "已启动本机登录器 DOFLogin.exe"


def call_dp2_bridge(payload: Dict[str, Any], timeout: float = 4.0, *, retry: bool = True) -> Optional[Dict[str, Any]]:
    """Send a live command to the DP2 Lua bridge running inside df_game_r using persistent SSH/SFTP."""
    # Older Lua JSON encoders use limited decimal precision. Keep at most ten
    # digits on the wire; mutation idempotency uses a separate full UUID.
    cmd_id = uuid.uuid4().int & ((1 << 31) - 1)
    body = {**payload, "id": cmd_id}
    attempts = 2 if retry and payload.get("action") in {"quest_list", "check_item", "studio_capabilities"} else 1
    with _ssh_lock:
        for attempt in range(attempts):
            try:
                sftp = _get_persistent_sftp()
                try:
                    sftp.remove("/tmp/webstudio_res.json")
                except Exception:
                    pass
                with sftp.open("/tmp/webstudio_cmd.json.tmp", "w") as f:
                    f.write(json.dumps(body, ensure_ascii=False))
                sftp.rename("/tmp/webstudio_cmd.json.tmp", "/tmp/webstudio_cmd.json")

                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    time.sleep(0.05)
                    try:
                        with sftp.open("/tmp/webstudio_res.json", "r") as rf:
                            raw = rf.read().decode("utf-8", errors="replace")
                        res = json.loads(raw)
                        if res.get("id") == cmd_id:
                            return res
                    except FileNotFoundError:
                        continue
                    except Exception:
                        continue
                return None
            except Exception:
                _close_persistent_ssh()
                if attempt == attempts - 1:
                    return None
    return None
