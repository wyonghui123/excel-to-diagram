# -*- coding: utf-8 -*-
"""
[DECORATIVE] v3.16: DB 损坏预防 3 大方案 - 端点
==========================================

提供 3 个端点 (admin only):
1. `_db_health`     - Pool 健康监控 (实时)
2. `db.backup`     - 立即备份
3. `db.recover`    - 从备份恢复 (谨慎!)

所有端点 admin only, 通过 existing g.current_user 检查。
"""
import os
import sys
from datetime import datetime
from typing import Any, Dict

from flask import Blueprint, jsonify, request

# [DECORATIVE] v3.16: 找项目根 (从 meta/api/ 跑时)
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(_HERE))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from flask import current_app, g  # noqa: E402

from meta.services.auth_middleware import get_current_user, is_admin  # noqa: E402
from meta.core import db_ops  # noqa: E402
from meta.core.datasource import get_platform_data_source  # noqa: E402
from meta.core.db_path import get_meta_db_path
from meta.api._response_contract import error_response, ok  # noqa: E402

db_admin_bp = Blueprint('db_admin', __name__, url_prefix='/api/v2/action')


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Helpers
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _ensure_current_user() -> dict:
    """[DECORATIVE] v3.16: 确保 g.current_user 已设置 (db_admin_bp 端点不走 execute_action)

    流程:
    1. 先看 g.current_user (可能在 middleware 中已设)
    2. 从 Authorization header / cookie 提取 token
    3. 验证 token, 设置 g.current_user
    """
    user = get_current_user()
    if user:
        return user

    from meta.services.auth_middleware import _extract_token
    from meta.services.token_service import TokenService
    from meta.services.token_blacklist_service import token_blacklist_service

    token = _extract_token()
    if not token:
        return None

    try:
        if token_blacklist_service.is_blacklisted(token):
            return None
    except Exception:
        return None

    user = TokenService.verify_token(token)
    if user:
        g.current_user = user
    return user


def _require_admin() -> bool:
    """检查当前用户是否 admin"""
    user = _ensure_current_user()
    if not user:
        return False
    return is_admin(user) or user.get('username') == 'admin'


def _get_db_path() -> str:
    """获取主 DB 路径"""
    return get_meta_db_path()


def _ops_provider(data_source=None):
    """按当前平台数据源方言解析运维 provider（能力差异由 provider 承载）。"""
    if data_source is None:
        try:
            data_source = get_platform_data_source()
        except Exception:
            data_source = None
    return db_ops.provider_for_dialect(getattr(data_source, 'dialect', None))


def _get_backup_dir() -> str:
    """获取 backup 目录"""
    backup_dir = os.path.join(_PROJECT_ROOT, 'meta', 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    return backup_dir


def _format_size(size_bytes: int) -> str:
    """格式化为可读 size"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024:
            return f'{size_bytes:.1f}{unit}'
        size_bytes /= 1024
    return f'{size_bytes:.1f}TB'


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 方案 1: Pool 健康监控
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@db_admin_bp.route('/_db_health', methods=['GET'])
def db_health():
    """[DECORATIVE] v3.16: DB Pool 健康监控 (admin only)

    返回:
    - pool_stats: 当前 pool 状态 (acquire/release/wait 等)
    - write_queue_stats: 写队列状态
    - integrity: DB 完整性（由 provider 提供）
    - wal_info: 日志/检查点状态（由 provider 提供）
    - db_size: 主 DB 文件大小
    - backup_count: 备份数量
    - last_backup: 最新备份时间
    - status: healthy / warning / critical
    """
    if not _require_admin():
        return error_response('您没有执行此操作的权限，需要管理员权限', code='E010', status=403)

    result = {
        'success': True,
        'data': {
            'pool_stats': {},
            'write_queue_stats': {},
            'integrity': 'unknown',
            'wal_info': {},
            'db_size': '0B',
            'disk_free': 'unknown',
            'backup_count': 0,
            'last_backup': None,
            'status': 'healthy',
            'checked_at': datetime.now().isoformat(),
        },
        'message': 'db_health OK',
    }

    # 1. 后端健康快照（差异由 ops provider 承载）
    provider = None
    snapshot = {}
    try:
        ds = get_platform_data_source()
        provider = _ops_provider(ds)
        snapshot = provider.maintenance_health_snapshot(
            data_source=ds, db_path=_get_db_path())
    except Exception as e:
        result['data']['status'] = 'critical'
        result['data']['pool_stats'] = {'error': str(e)}

    for key in ('pool_stats', 'write_queue_stats', 'integrity', 'wal_info', 'db_size'):
        if key in snapshot:
            result['data'][key] = snapshot[key]
    if snapshot.get('status'):
        result['data']['status'] = snapshot['status']

    # 2. Disk free
    try:
        import shutil
        usage = shutil.disk_usage(_PROJECT_ROOT)
        result['data']['disk_free'] = _format_size(usage.free)
    except Exception:
        pass

    # 3. Backup count + last backup（备份文件识别由 provider 声明）
    if provider is not None:
        try:
            backups = provider.list_backups(_get_backup_dir())
            result['data']['backup_count'] = len(backups)
            if backups:
                last = backups[0]
                result['data']['last_backup'] = {
                    'filename': last.get('filename'),
                    'size': last.get('size_label') or _format_size(last.get('size', 0)),
                    'mtime': last.get('mtime_iso') or datetime.fromtimestamp(
                        last.get('mtime', 0)).isoformat(),
                }
        except Exception:
            pass

    # 4. 状态决策
    pool = result['data']['pool_stats']
    if result['data']['status'] == 'critical':
        pass  # 已 critical
    elif pool.get('error_count', 0) > 10:
        result['data']['status'] = 'critical'
    elif pool.get('error_count', 0) > 0 or pool.get('acquire_timeout_count', 0) > 0:
        result['data']['status'] = 'warning'
    elif result['data']['backup_count'] == 0:
        result['data']['status'] = 'warning'  # 无备份 = 风险

    return jsonify(result)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 方案 2: 立即备份
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@db_admin_bp.route('/db.backup', methods=['POST'])
def db_backup():
    """[DECORATIVE] v3.16: 立即备份 (admin only)

    备份实现由 ops provider 提供（不支持的后端返回 501）。
    返回: filename, size, duration_ms
    """
    if not _require_admin():
        return error_response('您没有执行此操作的权限，需要管理员权限', code='E010', status=403)
    provider = _ops_provider()
    if not provider.maintenance_capabilities().get('backup'):
        return error_response(
            provider.maintenance_unsupported_message('backup'),
            code='E501', status=501)

    try:
        result = provider.backup(
            db_path=_get_db_path(),
            backup_dir=_get_backup_dir(),
        )
    except Exception as e:
        return error_response(f'备份失败: {e}', code='E030', status=500)
    if not result.get('success'):
        return error_response(
            f"备份失败: {result.get('error', 'unknown')}",
            code='E030',
            status=500,
        )

    return ok({
        'filename': result.get('filename'),
        'path': result.get('path'),
        'size': result.get('size'),
        'duration_ms': result.get('duration_ms'),
        'integrity': result.get('integrity'),
        'created_at': result.get('created_at'),
    }, message='backup created')


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 方案 3: 从备份恢复 (高危!)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@db_admin_bp.route('/db.recover', methods=['POST'])
def db_recover():
    """[DECORATIVE] v3.16: 从备份恢复 (admin only, 高危!)

    必填: backup_filename (来自 GET /api/v2/db/backups)
    可选: dry_run=true (仅检查, 不执行)
    """
    if not _require_admin():
        return error_response('您没有执行此操作的权限，需要管理员权限', code='E010', status=403)

    body = request.get_json(silent=True) or {}
    backup_filename = body.get('backup_filename')
    dry_run = body.get('dry_run', False)

    if not backup_filename:
        return error_response('backup_filename 必填', code='E001')
    provider = _ops_provider()
    if not provider.maintenance_capabilities().get('recover'):
        return error_response(
            provider.maintenance_unsupported_message('recover'),
            code='E501', status=501)

    backup_dir = _get_backup_dir()
    backup_path = os.path.join(backup_dir, backup_filename)

    if not os.path.exists(backup_path):
        return error_response(f'备份文件不存在: {backup_filename}', code='E030', status=404)

    # 验证备份完整性（由 provider 提供跨后端实现）
    try:
        verify = provider.verify_backup(backup_path)
        integrity = verify.get('integrity', 'unknown')
        if not verify.get('valid'):
            return error_response(f'备份 integrity_check 失败: {integrity}', code='E030')
    except Exception as e:
        return error_response(f'备份验证失败: {e}', code='E030', status=500)

    db_path = _get_db_path()
    if dry_run:
        return ok({
            'dry_run': True,
            'backup_filename': backup_filename,
            'integrity': integrity,
            'would_recover_to': db_path,
        }, message='dry run OK - 备份有效, 可执行实际恢复')

    try:
        result = provider.recover(db_path=db_path, backup_path=backup_path)
    except Exception as e:
        return error_response(f'恢复失败: {e}', code='E030', status=500)
    if not result.get('success'):
        return error_response(
            f"恢复失败: {result.get('error', 'unknown')}",
            code='E030',
            status=500,
        )

    recover_backup_name = os.path.basename(result.get('safety_path') or '')
    return ok({
        'recovered_from': backup_filename,
        'recovered_to': db_path,
        'previous_state_backup': recover_backup_name or None,
        'integrity_after': result.get('integrity_after', integrity),
    }, message='recovery completed - 之前状态已备份到 ' + recover_backup_name)
