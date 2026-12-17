#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A9: 备份闭环公共逻辑（状态记录 / 告警评估 / 异地副本 / 调度校验）。

环境事实（备份目录、异地目录、状态目录、DB 路径）统一经
tools/lib/deploy_topology.py 读取（拓扑真源），不硬编码路径。

子命令:
    topology-env     输出 shell 可 eval 的拓扑变量
    scheduler-check  只读校验 cron 文件（权限 0644/root、语法、full+db 任务）
    scheduler-record 校验并写入 backup_scheduler_status.json
    record-backup    记录 backup_status.json（成功/失败、sha256、异地副本）
    offsite-copy     复制备份到异地目录并校验 sha256
    health           评估 backup_status.json，输出告警列表（无告警 exit 0）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from lib.deploy_topology import DeployTarget  # noqa: E402

DEFAULT_ENV = 'production'
FULL_MAX_AGE_SEC = 26 * 3600      # 超过 26h 无 full 备份 → 告警
HOURLY_MAX_AGE_SEC = 2 * 3600     # 超过 2h 无 db 备份 → 告警
CRON_EXPECTED_MODE = 0o644
CRON_FILE_DEFAULT = '/etc/cron.d/excel-to-diagram-backup'

_CRON_FIELD_RE = None


def utc_now(now: Optional[float] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(float(now), tz=timezone.utc)


def iso_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    s = str(value).strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    tmp.write_bytes(text.encode('utf-8'))
    os.replace(str(tmp), str(path))


def _read_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 损坏状态文件按空处理
        return {}


def resolve_state_path(env: str, kind: str, override: Optional[str] = None,
                       env_var: Optional[str] = None) -> Path:
    """状态文件路径：显式参数 > 环境变量 > 拓扑 paths.state_root 派生。"""
    if override:
        return Path(override)
    if env_var and os.environ.get(env_var):
        return Path(os.environ[env_var])
    t = DeployTarget.from_name(env)
    return Path(t.state_path(kind))


def topology_env(env: str = DEFAULT_ENV) -> Dict[str, str]:
    """经统一加载器取拓扑环境事实，返回 shell 变量映射。"""
    t = DeployTarget.from_name(env)
    paths = dict(getattr(t, 'paths', {}) or {})

    def _p(key: str) -> str:
        return str(paths.get(key) or '')

    return {
        'BACKUP_ENV': env,
        'TOPOLOGY_BACKUP_ROOT': _p('backup_root'),
        'TOPOLOGY_BACKUP_OFFSITE_ROOT': _p('backup_offsite_root'),
        'TOPOLOGY_STATE_ROOT': _p('state_root'),
        'TOPOLOGY_DB_PATH': str(t.db_path or t.database or ''),
        'TOPOLOGY_DATABASE': str(t.database or ''),
        'TOPOLOGY_BACKEND': str(t.backend or 'sqlite'),
    }


# ---------------------------------------------------------------------------
# 调度校验
# ---------------------------------------------------------------------------
def _is_valid_cron_field(field: str) -> bool:
    if not field:
        return False
    # 5 段 cron 字段允许数字、*、/、,、-
    for part in field.split(','):
        if not part:
            return False
        base = part.split('/')
        if len(base) > 2:
            return False
        if len(base) == 2 and not base[1].isdigit():
            return False
        rng = base[0].split('-')
        if len(rng) > 2:
            return False
        for token in rng:
            if token == '*':
                continue
            if not token.isdigit():
                return False
    return True


def parse_cron_content(text: str) -> Dict[str, Any]:
    """解析 cron.d 内容，返回 entries/errors。"""
    entries: List[Dict[str, str]] = []
    errors: List[str] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        # cron.d 环境变量/MAILTO 之类赋值行跳过
        if '=' in line and ' ' not in line.split('=', 1)[0]:
            continue
        tokens = line.split()
        if len(tokens) < 7:
            errors.append(f'cron 第 {lineno} 行字段数不足: {line[:80]}')
            continue
        schedule = tokens[:5]
        if not all(_is_valid_cron_field(f) for f in schedule):
            errors.append(f'cron 第 {lineno} 行 schedule 非法: {" ".join(schedule)}')
            continue
        user = tokens[5]
        command = ' '.join(tokens[6:])
        btype = ''
        if 'backup.sh' in command:
            if '--type full' in command or '-t full' in command:
                btype = 'full'
            elif '--type db' in command or '-t db' in command:
                btype = 'db'
            else:
                btype = 'other'
        elif 'recover_db.py' in command and '--drill' in command:
            btype = 'drill'
        entries.append({
            'line': str(lineno),
            'schedule': ' '.join(schedule),
            'user': user,
            'command': command,
            'type': btype,
        })
    return {'entries': entries, 'errors': errors}


def _file_mode(st: os.stat_result) -> int:
    return stat.S_IMODE(st.st_mode)


def check_scheduler(cron_file: Path = Path(CRON_FILE_DEFAULT),
                    require_root_owner: Optional[bool] = None) -> Dict[str, Any]:
    """校验 cron 安装生效（存在/权限 0644/root/语法/覆盖 full+db 任务）。"""
    path = Path(cron_file)
    result: Dict[str, Any] = {
        'ok': False,
        'cron_file': str(path),
        'exists': path.is_file(),
        'errors': [],
        'warnings': [],
        'entries': [],
        'full_jobs': 0,
        'db_jobs': 0,
        'drill_jobs': 0,
        'permissions': None,
        'owner_uid': None,
    }
    errors: List[str] = result['errors']
    warnings: List[str] = result['warnings']
    if not path.is_file():
        errors.append(f'cron 文件不存在: {path}')
        return result

    st = path.stat()
    mode = _file_mode(st)
    result['permissions'] = f'{mode:04o}'
    result['owner_uid'] = getattr(st, 'st_uid', None)
    if mode != CRON_EXPECTED_MODE:
        errors.append(f'cron 文件权限应为 0644，实际 {mode:04o}')

    if require_root_owner is None:
        require_root_owner = (hasattr(os, 'geteuid') and os.geteuid() == 0)
    if require_root_owner:
        uid = getattr(st, 'st_uid', None)
        if uid != 0:
            errors.append(f'cron 文件属主应为 root(uid=0)，实际 uid={uid}')
    elif hasattr(os, 'geteuid'):
        warnings.append('非 root 环境跳过属主校验（部署主机安装时应为 root）')

    parsed = parse_cron_content(path.read_text(encoding='utf-8', errors='replace'))
    errors.extend(parsed['errors'])
    entries = parsed['entries']
    result['entries'] = entries
    result['full_jobs'] = sum(1 for e in entries if e['type'] == 'full')
    result['db_jobs'] = sum(1 for e in entries if e['type'] == 'db')
    result['drill_jobs'] = sum(1 for e in entries if e['type'] == 'drill')
    if result['full_jobs'] < 1:
        errors.append('cron 缺少 full 备份任务（--type full）')
    if result['db_jobs'] < 1:
        errors.append('cron 缺少 db 备份任务（--type db）')
    if result['drill_jobs'] < 1:
        errors.append('cron 缺少周期恢复演练任务（recover_db.py --drill）')
    for e in entries:
        if e['user'] not in ('root', ''):
            warnings.append(f"cron 任务用户为 {e['user']}（非 root）")
    if not any('backup.sh' in e['command'] for e in entries):
        errors.append('cron 未引用 backup.sh')
    result['ok'] = not errors
    return result


def scheduler_status_path(env: str = DEFAULT_ENV, override: Optional[str] = None) -> Path:
    return resolve_state_path(env, 'backup_scheduler_status', override,
                              env_var='BACKUP_SCHEDULER_STATUS_PATH')


def record_scheduler_status(env: str = DEFAULT_ENV, cron_file: Path = Path(CRON_FILE_DEFAULT),
                            *, removed: bool = False, override: Optional[str] = None,
                            require_root_owner: Optional[bool] = None,
                            now: Optional[float] = None) -> Dict[str, Any]:
    check = check_scheduler(cron_file, require_root_owner=require_root_owner)
    dt = utc_now(now)
    data: Dict[str, Any] = {
        'schema_version': 1,
        'environment': env,
        'cron_file': str(cron_file),
        'installed_at': None if removed else iso_ts(dt),
        'last_checked_at': iso_ts(dt),
        'removed': bool(removed),
        'ok': bool(check['ok']) and not removed,
        'errors': list(check['errors']),
        'warnings': list(check['warnings']),
        'permissions': check['permissions'],
        'entries': check['entries'],
        'full_jobs': check['full_jobs'],
        'db_jobs': check['db_jobs'],
        'drill_jobs': check['drill_jobs'],
    }
    if removed:
        data['errors'] = data['errors'] or ['cron 任务已移除']
    out = scheduler_status_path(env, override)
    _atomic_write_json(out, data)
    data['status_path'] = str(out)
    return data


# ---------------------------------------------------------------------------
# 备份状态记录与健康评估
# ---------------------------------------------------------------------------
def backup_status_path(env: str = DEFAULT_ENV, override: Optional[str] = None) -> Path:
    return resolve_state_path(env, 'backup_status', override,
                              env_var='BACKUP_STATUS_PATH')


def record_backup(env: str = DEFAULT_ENV, backup_type: str = 'full', *,
                  result: str = 'success', artifact: Optional[str] = None,
                  offsite_artifact: Optional[str] = None, offsite_copied: bool = False,
                  offsite_root: Optional[str] = None, offsite_subdir: str = 'db',
                  backend: Optional[str] = None, retention_days: Optional[int] = None,
                  error: Optional[str] = None, override: Optional[str] = None,
                  now: Optional[float] = None) -> Dict[str, Any]:
    """读写 backup_status.json（成功/失败均记录，保留最近成功与失败历史）。"""
    if result not in ('success', 'failure'):
        raise ValueError(f'result 必须为 success/failure: {result}')
    path = backup_status_path(env, override)
    data = _read_json(path)
    dt = utc_now(now)
    now_iso = iso_ts(dt)

    data.setdefault('schema_version', 1)
    data['environment'] = env
    data['last_attempt_at'] = now_iso
    data['updated_at'] = now_iso
    data['last_type'] = backup_type
    if backend:
        data['backend'] = backend
    if retention_days is not None:
        data['retention'] = int(retention_days)

    if result == 'success':
        if not artifact:
            raise ValueError('成功记录必须提供 --artifact')
        art = Path(artifact)
        if not art.is_file():
            raise FileNotFoundError(f'备份产物不存在: {art}')
        sha = sha256_file(art)
        size = art.stat().st_size
        data['last_result'] = 'success'
        data['last_success_at'] = now_iso
        data['last_success_type'] = backup_type
        data['last_artifact'] = str(art)
        data['sha256'] = sha
        data['size_bytes'] = size
        data['consecutive_failures'] = 0
        data['last_error'] = None

        # 异地副本：未显式给出时，按拓扑异地根目录复制并校验 sha256
        if not offsite_artifact and offsite_root and not offsite_copied:
            off_res = copy_offsite(str(art), offsite_root, offsite_subdir, env)
            if off_res.get('ok'):
                offsite_artifact = off_res.get('dest')
                offsite_copied = True
            else:
                offsite_copied = False
                data['offsite_error'] = off_res.get('error') or 'offsite sha256 mismatch'
        elif offsite_root and not offsite_copied:
            off_res = copy_offsite(str(art), offsite_root, offsite_subdir, env)
            if off_res.get('ok'):
                offsite_artifact = off_res.get('dest')
                offsite_copied = True
            else:
                offsite_copied = False
                data['offsite_error'] = off_res.get('error') or 'offsite sha256 mismatch'

        data['offsite_copied'] = bool(offsite_copied)
        data['offsite_artifact'] = None
        data['offsite_sha256'] = None
        data['offsite_verified'] = False
        if offsite_artifact:
            off = Path(offsite_artifact)
            if off.is_file():
                off_sha = sha256_file(off)
                data['offsite_artifact'] = str(off)
                data['offsite_sha256'] = off_sha
                data['offsite_verified'] = (off_sha == sha)
                data['offsite_copied'] = bool(offsite_copied) and (off_sha == sha)
            else:
                data['offsite_verified'] = False
                data['offsite_copied'] = False
        if backup_type == 'full':
            data['last_full_success_at'] = now_iso
            data['last_full_artifact'] = str(art)
        if backup_type in ('full', 'db'):
            data['last_db_success_at'] = now_iso
            data['last_db_artifact'] = str(art)
    else:
        data['last_result'] = 'failure'
        data['last_failure_at'] = now_iso
        data['last_failure_type'] = backup_type
        data['last_error'] = error or 'unknown error'
        data['consecutive_failures'] = int(data.get('consecutive_failures') or 0) + 1

    _atomic_write_json(path, data)
    data['status_path'] = str(path)
    return data


def evaluate_backup_health(status: Optional[Dict[str, Any]], *,
                           now: Optional[float] = None,
                           full_max_age_sec: float = FULL_MAX_AGE_SEC,
                           hourly_max_age_sec: float = HOURLY_MAX_AGE_SEC) -> List[Dict[str, Any]]:
    """评估备份状态，返回告警列表（空 = 健康）。"""
    alerts: List[Dict[str, Any]] = []
    dt_now = utc_now(now)
    if not isinstance(status, dict) or not status:
        return [{
            'id': 'backup_status_missing',
            'severity': 'critical',
            'summary': '备份状态文件缺失或不可读',
            'detail': '未发现 backup_status.json，无法确认备份是否成功执行',
        }]

    last_success = parse_ts(status.get('last_success_at'))
    last_failure = parse_ts(status.get('last_failure_at'))

    if status.get('last_result') == 'failure':
        alerts.append({
            'id': 'backup_last_failed',
            'severity': 'critical',
            'summary': '最近一次备份失败',
            'detail': f"type={status.get('last_failure_type') or status.get('last_type')} "
                      f"error={status.get('last_error')} at={status.get('last_failure_at')} "
                      f"consecutive_failures={status.get('consecutive_failures', 1)}",
        })
    elif last_failure and (not last_success or last_failure > last_success):
        alerts.append({
            'id': 'backup_last_failed',
            'severity': 'critical',
            'summary': '最近一次备份失败（晚于最近成功）',
            'detail': f"error={status.get('last_error')} at={status.get('last_failure_at')}",
        })

    if not last_success:
        alerts.append({
            'id': 'backup_never_succeeded',
            'severity': 'critical',
            'summary': '尚无成功备份记录',
            'detail': 'backup_status.json 中缺少 last_success_at',
        })
        return alerts

    last_full = parse_ts(status.get('last_full_success_at')) or last_success
    full_age = (dt_now - last_full).total_seconds()
    if full_age > full_max_age_sec:
        alerts.append({
            'id': 'backup_full_stale',
            'severity': 'critical',
            'summary': f'超过 {int(full_max_age_sec // 3600)}h 无 full 备份',
            'detail': f"last_full_success_at={status.get('last_full_success_at') or status.get('last_success_at')} "
                      f"age_sec={int(full_age)}",
        })

    last_db = parse_ts(status.get('last_db_success_at')) or last_success
    db_age = (dt_now - last_db).total_seconds()
    if db_age > hourly_max_age_sec:
        alerts.append({
            'id': 'backup_db_stale',
            'severity': 'critical',
            'summary': f'超过 {int(hourly_max_age_sec // 3600)}h 无数据库备份',
            'detail': f"last_db_success_at={status.get('last_db_success_at') or status.get('last_success_at')} "
                      f"age_sec={int(db_age)}",
        })

    artifact_sha = status.get('sha256') or status.get('artifact_sha256')
    if not status.get('offsite_copied'):
        alerts.append({
            'id': 'backup_offsite_missing',
            'severity': 'warning',
            'summary': '缺少异地备份副本或校验未通过',
            'detail': f"offsite_copied={status.get('offsite_copied')} "
                      f"offsite_verified={status.get('offsite_verified')}",
        })
    else:
        off_sha = status.get('offsite_sha256')
        if off_sha != artifact_sha:
            alerts.append({
                'id': 'backup_offsite_sha_mismatch',
                'severity': 'critical',
                'summary': '异地备份副本 sha256 校验失败',
                'detail': f"sha256={artifact_sha} offsite_sha256={off_sha}",
            })
    return alerts


# ---------------------------------------------------------------------------
# 异地副本
# ---------------------------------------------------------------------------
def copy_offsite(source: str, dest_root: Optional[str] = None, subdir: str = 'db',
                 env: str = DEFAULT_ENV) -> Dict[str, Any]:
    """复制备份产物到异地目录并校验 sha256。"""
    src = Path(source)
    if not src.is_file():
        return {'ok': False, 'error': f'源文件不存在: {src}', 'source': str(src)}
    if not dest_root:
        t = DeployTarget.from_name(env)
        paths = dict(getattr(t, 'paths', {}) or {})
        dest_root = str(paths.get('backup_offsite_root') or '')
    if not dest_root:
        return {'ok': False, 'error': '未配置 paths.backup_offsite_root', 'source': str(src)}
    dest_dir = Path(dest_root) / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    tmp = dest_dir / (src.name + '.tmp')
    try:
        shutil.copy2(str(src), str(tmp))
        os.replace(str(tmp), str(dest))
        src_sha = sha256_file(src)
        dest_sha = sha256_file(dest)
        ok = src_sha == dest_sha
        if not ok:
            try:
                dest.unlink()
            except OSError:
                pass
        return {
            'ok': ok,
            'source': str(src),
            'dest': str(dest),
            'sha256': dest_sha,
            'source_sha256': src_sha,
            'size_bytes': dest.stat().st_size if dest.exists() else 0,
            'verified': ok,
        }
    except Exception as exc:  # noqa: BLE001
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return {'ok': False, 'error': str(exc), 'source': str(src), 'dest': str(dest)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='备份闭环公共逻辑')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_env = sub.add_parser('topology-env')
    p_env.add_argument('--env', default=DEFAULT_ENV)

    for name in ('scheduler-check', 'scheduler-record'):
        p = sub.add_parser(name)
        p.add_argument('--env', default=DEFAULT_ENV)
        p.add_argument('--cron-file', default=CRON_FILE_DEFAULT)
        p.add_argument('--status-path', default=None)
        p.add_argument('--require-root-owner', action='store_true')
        p.add_argument('--json', action='store_true')
        if name == 'scheduler-record':
            p.add_argument('--removed', action='store_true')

    p_rec = sub.add_parser('record-backup')
    p_rec.add_argument('--env', default=DEFAULT_ENV)
    p_rec.add_argument('--type', dest='backup_type', default='full')
    p_rec.add_argument('--result', choices=('success', 'failure'), default='success')
    p_rec.add_argument('--artifact', default=None)
    p_rec.add_argument('--offsite-artifact', default=None)
    p_rec.add_argument('--offsite-copied', action='store_true')
    p_rec.add_argument('--offsite-root', default=None)
    p_rec.add_argument('--offsite-subdir', default='db')
    p_rec.add_argument('--backend', default=None)
    p_rec.add_argument('--retention', type=int, default=None)
    p_rec.add_argument('--error', default=None)
    p_rec.add_argument('--status-path', default=None)
    p_rec.add_argument('--json', action='store_true')

    p_off = sub.add_parser('offsite-copy')
    p_off.add_argument('--env', default=DEFAULT_ENV)
    p_off.add_argument('--source', required=True)
    p_off.add_argument('--dest-root', default=None)
    p_off.add_argument('--subdir', default='db')
    p_off.add_argument('--json', action='store_true')

    p_health = sub.add_parser('health')
    p_health.add_argument('--env', default=DEFAULT_ENV)
    p_health.add_argument('--status-path', default=None)
    p_health.add_argument('--now', type=float, default=None)
    p_health.add_argument('--full-max-age-sec', type=float, default=FULL_MAX_AGE_SEC)
    p_health.add_argument('--hourly-max-age-sec', type=float, default=HOURLY_MAX_AGE_SEC)
    p_health.add_argument('--json', action='store_true')

    args = parser.parse_args(argv)

    try:
        if args.cmd == 'topology-env':
            for k, v in topology_env(args.env).items():
                print(f'{k}={shlex.quote(v)}')
            return 0

        if args.cmd == 'scheduler-check':
            res = check_scheduler(Path(args.cron_file),
                                  require_root_owner=args.require_root_owner if args.require_root_owner else None)
            if args.json:
                _print_json(res)
            elif res['ok']:
                print(f"[OK] cron 校验通过: {res['cron_file']} mode={res['permissions']} "
                      f"full_jobs={res['full_jobs']} db_jobs={res['db_jobs']}")
            else:
                for err in res['errors']:
                    print(f'[FAIL] {err}')
            return 0 if res['ok'] else 1

        if args.cmd == 'scheduler-record':
            res = record_scheduler_status(
                args.env, Path(args.cron_file), removed=args.removed,
                override=args.status_path,
                require_root_owner=args.require_root_owner if args.require_root_owner else None)
            if args.json:
                _print_json(res)
            elif res['ok']:
                print(f"[OK] 调度状态已记录: {res['status_path']}")
            elif args.removed:
                print(f"[OK] 调度任务移除已记录: {res['status_path']}")
            else:
                for err in res['errors']:
                    print(f'[FAIL] {err}')
            return 0 if (res['ok'] or args.removed) else 1

        if args.cmd == 'record-backup':
            data = record_backup(
                args.env, args.backup_type, result=args.result, artifact=args.artifact,
                offsite_artifact=args.offsite_artifact, offsite_copied=args.offsite_copied,
                offsite_root=args.offsite_root, offsite_subdir=args.offsite_subdir,
                backend=args.backend, retention_days=args.retention, error=args.error,
                override=args.status_path)
            if args.json:
                _print_json(data)
            else:
                print(f"[OK] backup_status 已记录: result={data.get('last_result')} "
                      f"type={args.backup_type} status={data.get('status_path')}")
            return 0

        if args.cmd == 'offsite-copy':
            res = copy_offsite(args.source, args.dest_root, args.subdir, args.env)
            if args.json:
                _print_json(res)
            elif res.get('ok'):
                print(f"[OK] 异地副本已校验: {res.get('dest')} sha256={res.get('sha256')}")
            else:
                print(f"[FAIL] 异地副本失败: {res.get('error') or 'sha256 mismatch'}")
            return 0 if res.get('ok') else 1

        if args.cmd == 'health':
            path = backup_status_path(args.env, args.status_path)
            status = _read_json(path)
            alerts = evaluate_backup_health(
                status, now=args.now, full_max_age_sec=args.full_max_age_sec,
                hourly_max_age_sec=args.hourly_max_age_sec)
            if args.json:
                _print_json({'ok': not alerts, 'status_path': str(path), 'alerts': alerts})
            elif alerts:
                for a in alerts:
                    print(f"[ALERT] {a['id']} ({a['severity']}): {a['summary']} - {a['detail']}")
            else:
                print(f'[OK] 备份状态健康: {path}')
            return 0 if not alerts else 1
    except Exception as exc:  # noqa: BLE001 - CLI 边界统一报错
        print(f'[FAIL] {exc}', file=sys.stderr)
        return 2
    return 2


if __name__ == '__main__':
    sys.exit(main())
