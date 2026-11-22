# -*- coding: utf-8 -*-
"""主数据整单合并 / 拆分（MDM-P1 FR-7）。

契约（spec §4.7 / §14）：
- 整单合并：主记录保留，被合并方进入 ``retired`` 语义；
- 被合并方原 ``uid`` 写入 ``collab_identity_alias``（``uid_alias``），反查指向主记录；
- 历史单据行**不改写**，引用通过原行/别名继续可解析；
- 拆分：被合并方恢复 ``active``，别名置 ``retired``；已发生引用不回滚。

物理状态说明：``parties.status`` / ``items.status`` 的 CHECK 闭集不含 ``retired``
（``parties: active/inactive``；``items: draft/active/frozen/inactive``），因此合并时
落 ``inactive``，对外以别名存在表达 ``retired``（``effective_status``）。

只读写业务表的状态列与别名表；不修改主记录业务字段、不改历史单据。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.collab_identity import (
    IdentityAliasConflict,
    LOCAL_SCOPE,
    resolve_uid_alias,
    retire_uid_alias,
    write_uid_alias,
)

# 合并后物理状态（受既有 CHECK 闭集约束；语义上的 retired 由别名表达）
MERGED_STATUS = 'inactive'
EFFECTIVE_RETIRED = 'retired'
SOURCE_REQUIRED_STATUS = 'active'


class MergeError(Exception):
    """合并校验/执行失败。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def validate_merge(object_type: str, source_id: Any, target_id: Any, *,
                   data_source=None, meta_obj=None) -> Dict[str, Any]:
    """合并前校验；返回不可变计划（不做任何写入）。"""
    ds = data_source or _default_data_source()
    if ds is None:
        raise MergeError('MERGE_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    meta = meta_obj or _registry_get(object_type)
    if meta is None:
        raise MergeError('MERGE_OBJECT_UNKNOWN', '对象不存在: %s' % object_type, 404)
    table = getattr(meta, 'table_name', None)
    if not table:
        raise MergeError('MERGE_OBJECT_UNSUPPORTED', '对象缺少物理表: %s' % object_type)

    if source_id in (None, '') or target_id in (None, ''):
        raise MergeError('MERGE_ARGUMENT_MISSING', 'source_id / target_id 不能为空')
    if str(source_id) == str(target_id):
        raise MergeError('MERGE_SELF_REFERENCE', '不能合并到自身')

    source = _load_row(ds, table, source_id)
    target = _load_row(ds, table, target_id)
    if source is None:
        raise MergeError('MERGE_SOURCE_NOT_FOUND', '被合并记录不存在', 404)
    if target is None:
        raise MergeError('MERGE_TARGET_NOT_FOUND', '主记录不存在', 404)

    source_uid = str(source.get('uid') or '').strip()
    target_uid = str(target.get('uid') or '').strip()
    if not source_uid or not target_uid:
        raise MergeError('MERGE_UID_MISSING', '被合并方/主记录缺少 uid')

    _ensure_same_tenant(source, target)
    _ensure_status_supported(source)
    _ensure_status_supported(target)

    # 先判别名：已被合并过的记录优先报「已别名」，比状态更精确。
    if resolve_uid_alias(ds, source_uid):
        raise MergeError('MERGE_SOURCE_ALREADY_ALIASED', '被合并方已是其他记录的别名')
    if resolve_uid_alias(ds, target_uid):
        raise MergeError('MERGE_TARGET_IS_ALIAS', '主记录本身是别名，禁止作为合并目标')

    if str(source.get('status') or '') != SOURCE_REQUIRED_STATUS:
        raise MergeError(
            'MERGE_SOURCE_STATUS_INVALID',
            '仅允许合并 active 记录（当前 %s）' % source.get('status'))
    if str(target.get('status') or '') != SOURCE_REQUIRED_STATUS:
        raise MergeError(
            'MERGE_TARGET_STATUS_INVALID',
            '主记录必须为 active（当前 %s）' % target.get('status'))

    return {
        'object_type': object_type,
        'table': table,
        'source_id': source_id,
        'source_uid': source_uid,
        'source_status': str(source.get('status') or ''),
        'target_id': target_id,
        'target_uid': target_uid,
        'target_status': str(target.get('status') or ''),
        'physical_status': MERGED_STATUS,
        'effective_status': EFFECTIVE_RETIRED,
        'history_rewrite': False,
    }


def preview_merge(object_type: str, source_id: Any, target_id: Any, *,
                  data_source=None, meta_obj=None) -> Dict[str, Any]:
    """只读预览：返回计划 + 引用处理口径；零写入。"""
    plan = validate_merge(object_type, source_id, target_id,
                          data_source=data_source, meta_obj=meta_obj)
    return {
        'plan': plan,
        'references': {
            # 合并保留原行与 id，历史单据无需改写，故受影响引用改写数恒为 0。
            'history_rewrite': False,
            'rewritten_references': 0,
            'resolved_after_merge': plan['target_uid'],
            'note': 'historical rows keep original id/snapshot; reverse lookup via uid_alias',
        },
    }


def execute_merge(plan: Dict[str, Any], actor: str = '',
                  data_source=None, meta_obj=None) -> Dict[str, Any]:
    """执行合并（审批通过后调用）。

    - 被合并方物理状态 → ``inactive``（语义 ``retired``）；
    - 写入 ``uid_alias``：源 uid → 主 uid；
    - 审计留痕；任何失败回滚状态。
    """
    if not isinstance(plan, dict) or not plan.get('object_type'):
        raise MergeError('MERGE_PLAN_INVALID', '合并计划无效')
    ds = data_source or _default_data_source()
    if ds is None:
        raise MergeError('MERGE_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    # 执行前重新校验，防止计划过期（审批在途期间记录被改动）。
    fresh = validate_merge(plan['object_type'], plan.get('source_id'),
                           plan.get('target_id'), data_source=ds,
                           meta_obj=meta_obj)
    table = fresh['table']
    source_id = fresh['source_id']
    source_uid = fresh['source_uid']
    target_uid = fresh['target_uid']

    _update_status(ds, table, source_id, MERGED_STATUS)
    try:
        write_uid_alias(
            ds, alias_uid=source_uid, canonical_uid=target_uid,
            object_type=fresh['object_type'], scope=LOCAL_SCOPE,
            reason=plan.get('reason') or '')
    except IdentityAliasConflict as e:
        # 别名冲突：把状态恢复，避免「已停用但无别名」的半成品。
        _update_status(ds, table, source_id, SOURCE_REQUIRED_STATUS)
        raise MergeError('MERGE_ALIAS_CONFLICT', str(e), 409)
    except Exception:
        _update_status(ds, table, source_id, SOURCE_REQUIRED_STATUS)
        raise

    _write_audit_merge(ds, fresh['object_type'], source_id, actor,
                       old_status=SOURCE_REQUIRED_STATUS,
                       new_status=EFFECTIVE_RETIRED,
                       source_uid=source_uid, target_uid=target_uid,
                       action='MERGE', reason=plan.get('reason') or '')

    return {
        'new_status': EFFECTIVE_RETIRED,
        'physical_status': MERGED_STATUS,
        'object_type': fresh['object_type'],
        'source_id': source_id,
        'source_uid': source_uid,
        'target_id': fresh['target_id'],
        'target_uid': target_uid,
        'history_rewrite': False,
    }


def execute_unmerge(object_type: str, source_id: Any, target_id: Any, *,
                    actor: str = '', reason: str = '',
                    data_source=None, meta_obj=None) -> Dict[str, Any]:
    """拆分：被合并方恢复 ``active``，别名置 ``retired``；不回滚已发生引用。"""
    ds = data_source or _default_data_source()
    if ds is None:
        raise MergeError('MERGE_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    meta = meta_obj or _registry_get(object_type)
    if meta is None:
        raise MergeError('MERGE_OBJECT_UNKNOWN', '对象不存在: %s' % object_type, 404)
    table = getattr(meta, 'table_name', None)
    if not table:
        raise MergeError('MERGE_OBJECT_UNSUPPORTED', '对象缺少物理表: %s' % object_type)

    source = _load_row(ds, table, source_id)
    target = _load_row(ds, table, target_id)
    if source is None or target is None:
        raise MergeError('MERGE_RECORD_NOT_FOUND', '源记录或主记录不存在', 404)

    source_uid = str(source.get('uid') or '').strip()
    target_uid = str(target.get('uid') or '').strip()
    if not source_uid or not target_uid:
        raise MergeError('MERGE_UID_MISSING', '记录缺少 uid')
    if resolve_uid_alias(ds, source_uid) != target_uid:
        raise MergeError('MERGE_ALIAS_NOT_FOUND', '未找到对应的合并别名', 409)

    _update_status(ds, table, source_id, SOURCE_REQUIRED_STATUS)
    retire_uid_alias(ds, source_uid, target_uid)

    _write_audit_merge(ds, object_type, source_id, actor,
                       old_status=EFFECTIVE_RETIRED,
                       new_status=SOURCE_REQUIRED_STATUS,
                       source_uid=source_uid, target_uid=target_uid,
                       action='UNMERGE', reason=reason)

    return {
        'new_status': SOURCE_REQUIRED_STATUS,
        'object_type': object_type,
        'source_id': source_id,
        'source_uid': source_uid,
        'target_id': target_id,
        'target_uid': target_uid,
        'history_rewrite': False,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 内部工具
# ─────────────────────────────────────────────────────────────────────────────

def record_rejection(plan: Dict[str, Any], actor: str = '',
                     reason: str = '', data_source=None) -> Dict[str, Any]:
    """拒绝路径：只写审计，不改任何业务表。"""
    ds = data_source or _default_data_source()
    if ds is None:
        raise MergeError('MERGE_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)
    plan = plan or {}
    _write_audit_merge(
        ds, str(plan.get('object_type') or ''), plan.get('source_id'), actor,
        old_status=str(plan.get('source_status') or SOURCE_REQUIRED_STATUS),
        new_status=str(plan.get('source_status') or SOURCE_REQUIRED_STATUS),
        source_uid=str(plan.get('source_uid') or ''),
        target_uid=str(plan.get('target_uid') or ''),
        action='MERGE_REJECT', reason=reason)
    return {'new_status': 'rejected',
            'object_type': plan.get('object_type'),
            'source_id': plan.get('source_id')}


def _load_row(ds, table: str, row_id: Any) -> Optional[Dict[str, Any]]:
    sql = 'SELECT * FROM {0} WHERE id = ?'.format(table)
    sql, params = _scope(sql, [row_id], table, ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _update_status(ds, table: str, row_id: Any, status: str) -> None:
    sql = 'UPDATE {0} SET status = ? WHERE id = ?'.format(table)
    sql, params = _scope(sql, [status, row_id], table, ds)
    ds.execute(sql, params)


def _scope(sql, params, table, ds):
    try:
        from meta.core.tenant_sql_guard import apply_tenant_scope
        return apply_tenant_scope(sql, params, table, data_source=ds)
    except Exception:
        return sql, list(params)


def _ensure_same_tenant(source: Dict[str, Any], target: Dict[str, Any]) -> None:
    left = source.get('tenant_id')
    right = target.get('tenant_id')
    if left is not None and right is not None and str(left) != str(right):
        raise MergeError('MERGE_TENANT_MISMATCH', '不能跨租户合并', 403)


def _ensure_status_supported(row: Dict[str, Any]) -> None:
    if 'status' not in row:
        raise MergeError('MERGE_STATUS_UNSUPPORTED', '对象缺少 status 列，暂不支持合并')


def _write_audit_merge(ds, object_type: str, object_id: Any, actor: str, *,
                       old_status: str, new_status: str, source_uid: str,
                       target_uid: str, action: str, reason: str) -> None:
    extra = {
        'source_uid': source_uid,
        'target_uid': target_uid,
        'reason': (reason or '')[:200],
        'history_rewrite': False,
    }
    user_id = actor if isinstance(actor, int) else None
    ds.execute(
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['business', 'INFO', object_type, object_id, action, 'status',
         old_status, new_status, user_id, str(actor or 'system'),
         datetime.now().isoformat(timespec='seconds'), action,
         json.dumps(extra, ensure_ascii=False)])


def _registry_get(object_type: str):
    try:
        from meta.core.models import registry
        return registry.get(object_type)
    except Exception:
        return None


def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:
        return None
