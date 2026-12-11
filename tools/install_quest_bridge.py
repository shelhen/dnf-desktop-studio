"""Install the single-quest DPX extension; never changes PVF or executes quests.

Uses the configured SSH credentials. Existing bridge and extension files are
backed up remotely before atomic replacements. Run from the project root.
"""
from __future__ import annotations

import hashlib
import json
import shlex
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core import ops_service
from core.config import load_config
from core.quest_policy import build_manifest

ROOT = Path(__file__).resolve().parents[1]
REMOTE_PVF = '/home/neople/game/Script.pvf'
REMOTE_BRIDGE = '/dp2/yebai/Work_Reload.lua'
REMOTE_MODULE = '/dp2/lua/desktop_studio/quest_step.lua'
REMOTE_POLICY = '/dp2/desktop_studio/quest_policy.json'
MARKER = '-- DESKTOP_STUDIO_QUEST_STEP_V1'
ANCHOR = '            local action = cmd.action or ""'
RELOAD_ANCHOR = '-- ============ WEBSTUDIO_LIVE_BRIDGE_START ============'
INTEGRATION = '''
            -- DESKTOP_STUDIO_QUEST_STEP_V1
            if action == "quest_step_preview" or action == "quest_step_complete"
                or action == "studio_capabilities" then
                local loaded, module = pcall(require, "desktop_studio.quest_step")
                if not loaded then
                    write_res({id=cid, ok=false, error="quest_extension_unavailable"})
                    return
                end
                local result = module.dispatch(cmd, {
                    json=_json, world=_world, game=game, quest=dpx.quest
                })
                write_res(result or {id=cid, ok=false, error="unsupported_action"})
                return
            end
'''


def integrate_bridge(raw: bytes) -> bytes:
    """Preserve source encoding and all existing native bridge implementation."""
    try:
        text = raw.decode('utf-8')
        encoding = 'utf-8'
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
        encoding = 'gb18030'
    if MARKER in text:
        return raw
    if text.count(ANCHOR) != 1:
        raise RuntimeError('无法唯一定位现有桥接入口，未修改服务端脚本。')
    newline = '\r\n' if '\r\n' in text else '\n'
    insertion = INTEGRATION.replace('\n', newline)
    if text.count(RELOAD_ANCHOR) != 1:
        raise RuntimeError('无法唯一定位热加载边界，未修改服务端脚本。')
    text = text.replace(RELOAD_ANCHOR, 'package.loaded["desktop_studio.quest_step"] = nil' + newline + RELOAD_ANCHOR, 1)
    return text.replace(ANCHOR, ANCHOR + insertion, 1).encode(encoding)


def _exec_checked(client, command: str, timeout: int = 60) -> str:
    _, out, err = client.exec_command(command, timeout=timeout)
    output = out.read().decode('utf-8', errors='replace')
    err.read()  # Do not reflect deployment diagnostics containing environment data.
    if out.channel.recv_exit_status() != 0:
        raise RuntimeError('服务端校验命令失败，未执行任务；请检查部署日志。')
    return output.strip()


def _is_current_deployment(capabilities: object, deployment_id: str) -> bool:
    return (isinstance(capabilities, dict) and capabilities.get('ok') is True
            and type(capabilities.get('protocol')) is int and capabilities['protocol'] == 1
            and capabilities.get('deployment_id') == deployment_id)


def _read_existing(sftp, path: str) -> bytes | None:
    try:
        with sftp.open(path, 'rb') as stream:
            return stream.read()
    except FileNotFoundError:
        return None


def _backup_file(sftp, path: str, backup_path: str) -> bytes | None:
    original = _read_existing(sftp, path)
    if original is not None:
        # A missing backup directory must abort, never masquerade as a missing
        # original: rollback would otherwise delete a pre-existing user file.
        with sftp.open(backup_path, 'wb') as stream:
            stream.write(original)
    return original


def _assert_remote_unchanged(sftp, previous: dict[str, bytes | None]) -> None:
    for path, expected in previous.items():
        if _read_existing(sftp, path) != expected:
            raise RuntimeError('远端文件在部署期间被修改，已停止替换；请核对并发编辑。')


def install() -> dict:
    config = load_config()
    print('正在只读校验本地 PVF 的普通对话任务条件…', flush=True)
    manifest = build_manifest(config['paths']['pvf_path'])
    if not manifest['allowed_quest_ids']:
        raise RuntimeError('没有可验证的普通对话任务，未安装。')
    source = (ROOT / 'server' / 'quest_step.lua').read_bytes()
    deployment_id = uuid.uuid4().hex
    marker = b"local DEPLOYMENT_ID = 'development'"
    if source.count(marker) != 1:
        raise RuntimeError('扩展部署标识模板无效，未安装。')
    module = source.replace(marker, ("local DEPLOYMENT_ID = '" + deployment_id + "'").encode('ascii'))
    changed = []
    previous = {}
    temps = []
    try:
        with ops_service._ssh_lock:
            client = ops_service._get_persistent_ssh()
            sftp = ops_service._get_persistent_sftp()
            digest = _exec_checked(client, 'sha256sum -- ' + shlex.quote(REMOTE_PVF), 90).split()[0]
            if digest != manifest['pvf_sha256']:
                raise RuntimeError('本地与服务端 PVF 校验值不同，未安装；不能用过期材料条件完成任务。')
            size, modified, inode = map(int, _exec_checked(client, "stat -c '%s %Y %i' -- " + shlex.quote(REMOTE_PVF)).split())
            manifest['server_pvf'] = {'path': REMOTE_PVF, 'size': size, 'modification': modified, 'ino': inode}
            with sftp.open(REMOTE_BRIDGE, 'rb') as stream:
                old_bridge = stream.read()
            bridge = integrate_bridge(old_bridge)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            backup = '/dp2/desktop_studio/backups/' + stamp
            for folder in ['/dp2/desktop_studio', '/dp2/desktop_studio/backups', backup,
                           '/dp2/desktop_studio/receipts', '/dp2/lua/desktop_studio']:
                try:
                    sftp.stat(folder)
                except FileNotFoundError:
                    sftp.mkdir(folder, mode=0o700)
                sftp.chmod(folder, 0o700)
            files = [(REMOTE_MODULE, module),
                     (REMOTE_POLICY, json.dumps(manifest, ensure_ascii=False).encode('utf-8')),
                     (REMOTE_BRIDGE, bridge)]
            for path, content in files:
                previous[path] = _backup_file(sftp, path, backup + '/' + Path(path).name)
                if path == REMOTE_BRIDGE and previous[path] != old_bridge:
                    raise RuntimeError('桥接脚本在部署期间被修改，未覆盖该编辑。')
                tmp = path + '.desktop-studio.tmp'
                temps.append(tmp)
                with sftp.open(tmp, 'wb') as stream:
                    stream.write(content)
                sftp.chmod(tmp, 0o600)
                if path == REMOTE_MODULE:
                    _exec_checked(client, 'luac -p -- ' + shlex.quote(tmp))
                elif path == REMOTE_BRIDGE:
                    # The system luac is 5.1, while the installed DP2 script
                    # uses Lua 5.3 operators. Validate our new block separately;
                    # preserve the existing script bytes and verify hot reload.
                    check = path + '.syntax.tmp'
                    temps.append(check)
                    with sftp.open(check, 'wb') as stream:
                        stream.write(('return function()\n' + INTEGRATION + '\nend').encode('utf-8'))
                    _exec_checked(client, 'luac -p -- ' + shlex.quote(check))
            # Recheck the resource after potentially long parsing/checksum work.
            latest = tuple(map(int, _exec_checked(client, "stat -c '%s %Y %i' -- " + shlex.quote(REMOTE_PVF)).split()))
            if latest != (size, modified, inode):
                raise RuntimeError('PVF 在部署期间发生变化，未启用新接口。')
            _assert_remote_unchanged(sftp, previous)
            for path, _ in files:
                sftp.posix_rename(path + '.desktop-studio.tmp', path)
                changed.append(path)
        # Hot reload is already provided by the user's Lua deployment (5 sec).
        # Only query capabilities; never select or mutate an actual quest here.
        deadline = time.monotonic() + 18
        capabilities = None
        while time.monotonic() < deadline:
            capabilities = ops_service.call_dp2_bridge({'action': 'studio_capabilities'}, timeout=2.0, retry=False)
            if _is_current_deployment(capabilities, deployment_id):
                break
            time.sleep(1)
        if not _is_current_deployment(capabilities, deployment_id) or not capabilities.get('quest_step'):
            raise RuntimeError('热加载能力验证未通过，正在恢复原有脚本。')
        return {'ok': True, 'allowed_quests': len(manifest['allowed_quest_ids']),
                'deployment_id': deployment_id,
                'module_sha256': hashlib.sha256(module).hexdigest(), 'backup': backup,
                'capabilities': capabilities, 'quest_mutations': 0, 'pvf_modified': False}
    except Exception:
        if changed:
            with ops_service._ssh_lock:
                sftp = ops_service._get_persistent_sftp()
                for path in reversed(changed):
                    raw = previous[path]
                    if raw is None:
                        sftp.remove(path)
                    else:
                        with sftp.open(path + '.restore.tmp', 'wb') as stream:
                            stream.write(raw)
                        sftp.posix_rename(path + '.restore.tmp', path)
        raise
    finally:
        with ops_service._ssh_lock:
            try:
                sftp = ops_service._get_persistent_sftp()
                for tmp in temps:
                    try:
                        sftp.remove(tmp)
                    except FileNotFoundError:
                        pass
            except Exception:
                pass
        ops_service.reset_connections()


if __name__ == '__main__':
    result = install()
    (ROOT / 'artifacts').mkdir(exist_ok=True)
    (ROOT / 'artifacts' / 'quest-bridge-install.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
