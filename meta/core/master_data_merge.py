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
from typing import Any, Dict, Optional

from meta.core.collab_identity import (
    IdentityAliasConflict,
    LOCAL_SCOPE,
    resolve_uid_alias,
    retire_uid_alias,
    write_uid_alias,
)
from meta.core.event_names import PERSON_MERGED
from meta.core.event_outbox import (
    OUTBOX_TABLE,
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.coercion import now_iso

# 合并后物理状态（受既有 CHECK 闭集约束；语义上的 retired 由别名表达）
MERGED_STATUS = 'inactive'
EFFECTIVE_RETIRED = 'retired'
SOURCE_REQUIRED_STATUS = 'active'

#: [B1-0b 2026-12-23] 合并能力与引用迁移清单的唯一真源 = schema 声明
#: ``master_data_profile.merge``（party.yaml）；本模块只做解释器，不再维护常量。


def _merge_profile(meta_obj: Any) -> Dict[str, Any]:
    """读取 ``master_data_profile.merge`` 声明（缺失返回 ``{}``）。"""
    if meta_obj is None:
        return {}
    try:
        from meta.core.masterdata_registry import profile_of
        profile = profile_of(meta_obj)
    except Exception:  # noqa: BLE001 - 桩对象无 profile_of 兼容
        profile = getattr(meta_obj, 'master_data_profile', None) or {}
    merge = profile.get('merge') if isinstance(profile, dict) else None
    return dict(merge) if isinstance(merge, dict) else {}


def _reference_entries(merge_profile: Dict[str, Any],
                       key: str = 'references') -> list:
    """规整声明条目 → ``[(table, column, role), ...]``（role 可为空串）。"""
    entries = []
    for item in (merge_profile or {}).get(key) or []:
        if not isinstance(item, dict):
            continue
        table = str(item.get('table') or '').strip()
        column = str(item.get('column') or '').strip()
        if not table or not column:
            continue
        entries.append((table, column, str(item.get('role') or '').strip()))
    return entries


def _person_conflict_map(merge_profile: Dict[str, Any]) -> Dict[str, tuple]:
    """声明 person_conflict_keys → ``{table: (keys_tuple, reason)}``。"""
    result: Dict[str, tuple] = {}
    for item in (merge_profile or {}).get('person_conflict_keys') or []:
        if not isinstance(item, dict):
            continue
        table = str(item.get('table') or '').strip()
        keys = tuple(str(k) for k in (item.get('keys') or ()) if str(k).strip())
        if table and keys:
            result[table] = (keys, str(item.get('reason') or 'duplicate_row').strip())
    return result


def _party_merge_profile() -> Dict[str, Any]:
    """party 的 merge 声明（registry 未加载时直接读 schema 源文件）。"""
    meta = _registry_get('party')
    if meta is not None:
        profile = _merge_profile(meta)
        if profile:
            return profile
    try:
        from pathlib import Path
        from meta.core import yaml_compat as yaml
        path = Path(__file__).resolve().parents[1] / 'schemas' / 'party.yaml'
        with open(path, encoding='utf-8') as fh:
            data = yaml.safe_load(fh) or {}
        return _merge_profile(data)
    except Exception:  # noqa: BLE001
        return {}


def _forbidden_direct_tables() -> frozenset:
    """禁止直接合并的人员表（来自 party 声明）。"""
    return frozenset(str(t) for t in (
        _party_merge_profile().get('forbidden_direct_tables') or ())
        if str(t).strip())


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

    # spec §15.5：人员合并只能在 party 级执行；类型记录（employee /
    # external_worker）合并会丢失「同人双类型记录」事实，必须拒绝。
    if table in _forbidden_direct_tables():
        raise MergeError(
            'MERGE_PERSON_LEVEL_REQUIRED',
            '人员合并只允许 party 级，禁止直接合并 %s' % table, 409)

    # [B1-0b 2026-12-23] 合并资格由 master_data_profile.merge.enabled 声明决定
    merge_profile = _merge_profile(meta)
    if not merge_profile.get('enabled'):
        raise MergeError(
            'MERGE_OBJECT_UNSUPPORTED',
            '对象未声明合并能力: %s' % object_type, 409)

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

    _ensure_same_tenant(ds, table, source, target)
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
        # spec §15.5「源记录处置」：merged_into_party_id 为待评审新增列；
        # 列未落地时仍以 uid_alias 表达归并关系（不阻塞合并）。
        'merged_into_supported': (table == 'parties'
                                  and _column_present(ds, 'parties',
                                                      'merged_into_party_id')),
    }


def preview_merge(object_type: str, source_id: Any, target_id: Any, *,
                  data_source=None, meta_obj=None) -> Dict[str, Any]:
    """只读预览：返回计划 + 引用处理口径；零写入。"""
    ds = data_source or _default_data_source()
    plan = validate_merge(object_type, source_id, target_id,
                          data_source=ds, meta_obj=meta_obj)
    meta = meta_obj or _registry_get(object_type)
    merge_profile = _merge_profile(meta)
    migration = (_plan_party_references(ds, plan, merge_profile)
                 if _reference_entries(merge_profile)
                 else _empty_reference_plan())
    person_migration = (_plan_person_references(ds, plan, merge_profile)
                        if table_is_person_scope(plan)
                        and _reference_entries(merge_profile, 'person_references')
                        else _empty_reference_plan())
    return {
        'plan': plan,
        'references': {
            # 合并保留原行与 id，历史单据无需改写，故受影响引用改写数恒为 0。
            'history_rewrite': False,
            'rewritten_references': 0,
            'resolved_after_merge': plan['target_uid'],
            'note': 'historical rows keep original id/snapshot; reverse lookup via uid_alias',
            # 主数据子集（地址 / 税号 / 客商档案）需要迁移到主记录（可解释的差异来源）。
            'party_reference_migration': migration,
            # 人员域：联系 / 证件 / 家属 / 资质 / 不再录用 / 外部用工记录改挂主记录。
            'person_reference_migration': person_migration,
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

    # 别名就绪后再迁主数据子集：地址 / 税号 / 客商档案指向主记录；
    # 唯一键冲突的行保留在源记录（不物理删除、不改历史单据）。
    meta = meta_obj or _registry_get(fresh.get('object_type'))
    merge_profile = _merge_profile(meta)
    migration = (_migrate_party_references(ds, fresh, merge_profile)
                 if _reference_entries(merge_profile)
                 else _empty_reference_plan())
    person_migration = (_migrate_person_references(ds, fresh, merge_profile)
                        if table_is_person_scope(fresh)
                        and _reference_entries(merge_profile, 'person_references')
                        else _empty_reference_plan())
    # [B1-3d] 归并关系唯一载体 = collab_identity_alias；不再写 merged_into_party_id
    merged_into_recorded = False

    _write_audit_merge(ds, fresh['object_type'], source_id, actor,
                       old_status=SOURCE_REQUIRED_STATUS,
                       new_status=EFFECTIVE_RETIRED,
                       source_uid=source_uid, target_uid=target_uid,
                       action='MERGE', reason=plan.get('reason') or '')

    person_merged_event = (
        _emit_person_merged(ds, fresh, source_id, actor,
                            plan.get('reason') or '')
        if table_is_person_scope(fresh) else False)

    consistency = _verify_merge_consistency(ds, fresh, migration,
                                            person_migration, merge_profile)

    return {
        'new_status': EFFECTIVE_RETIRED,
        'physical_status': MERGED_STATUS,
        'object_type': fresh['object_type'],
        'source_id': source_id,
        'source_uid': source_uid,
        'target_id': fresh['target_id'],
        'target_uid': target_uid,
        'history_rewrite': False,
        'merged_into_recorded': merged_into_recorded,
        'person_merged_event': person_merged_event,
        'reference_migration': migration,
        'person_reference_migration': person_migration,
        'consistency': consistency,
    }


def execute_unmerge(object_type: str, source_id: Any, target_id: Any, *,
                    actor: str = '', reason: str = '',
                    data_source=None, meta_obj=None) -> Dict[str, Any]:
    """拆分：被合并方恢复 ``active``，别名置 ``retired``；不回滚已发生引用。

    [B1-3g] 契约不变：已迁移引用不回滚（仅租户作用域随 B1-3a fail-closed）。
    """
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


# ─────────────────────────────────────────────────────────────────────────────
# party 主数据子集引用迁移 / 合并后一致性（FR-005）
# ─────────────────────────────────────────────────────────────────────────────

def _empty_reference_plan() -> Dict[str, Any]:
    return {'tables': {}, 'total_rows': 0, 'migrated_rows': 0,
            'skipped_rows': 0, 'conflicts': [], 'target_id': None}


def table_is_person_scope(plan: Dict[str, Any]) -> bool:
    """人员域合并范围：party 物理表即人员/往来单位共用主记录。"""
    return str(plan.get('table') or '') == 'parties'


def _column_present(ds, table: str, column: str) -> bool:
    return _try_query(ds, 'SELECT {1} FROM {0} LIMIT 1'.format(table, column)) is not None


def _try_query(ds, sql: str, params=None):
    """表 / 列缺失时返回 ``None``（不同环境的迁移进度可能不一致）。"""
    try:
        return ds.query(sql, list(params or []))
    except Exception:
        return None


def _null_safe(col: str, value: Any):
    """可空列等值条件：None → IS NULL，否则 = ?（兼容 PG 不支持 ``IS ?``）。"""
    if value is None:
        return '{0} IS NULL'.format(col), []
    return '{0} = ?'.format(col), [value]


def _target_relation_id(ds, source_relation: Dict[str, Any], target_id: Any):
    """同角色 + 同法人域（le_org_id）的目标 party_relation id；不存在则 None。"""
    org_cond, org_params = _null_safe('le_org_id', source_relation.get('le_org_id'))
    rows = _try_query(
        ds,
        'SELECT id FROM party_relations WHERE party_id = ? AND role = ? '
        'AND ' + org_cond,
        [target_id, source_relation.get('role')] + org_params)
    return rows[0]['id'] if rows else None


def _detect_reference_conflict(ds, table: str, column: str, row: Dict[str, Any],
                               source_id: Any, target_id: Any) -> str:
    """返回冲突原因；空串表示可迁移。"""
    if column == 'relation_id':
        target_rel = _target_relation_id(ds, row, target_id)
        if target_rel is None:
            return 'target_relation_missing'
        hit = _try_query(
            ds, 'SELECT id FROM {0} WHERE relation_id = ?'.format(table),
            [target_rel])
        return 'target_account_exists' if hit else ''

    if table == 'party_addresses':
        a_cond, a_params = _null_safe('address_id', row.get('address_id'))
        r_cond, r_params = _null_safe('role', row.get('role'))
        hit = _try_query(
            ds,
            'SELECT id FROM party_addresses WHERE party_id = ? '
            'AND ' + a_cond + ' AND ' + r_cond,
            [target_id] + a_params + r_params)
        if hit:
            return 'duplicate_address_role'
        is_default = str(row.get('is_default') or '').lower() in ('1', 'true')
        if is_default and str(row.get('status') or 'active') == 'active':
            role_cond, role_params = _null_safe('role', row.get('role'))
            hit = _try_query(
                ds,
                "SELECT id FROM party_addresses WHERE party_id = ? AND "
                + role_cond + " AND is_default = 1 AND status = 'active'",
                [target_id] + role_params)
            if hit:
                return 'default_address_conflict'
        return ''

    if table == 'party_tax_registrations':
        c_cond, c_params = _null_safe('country_id', row.get('country_id'))
        t_cond, t_params = _null_safe('tax_type', row.get('tax_type'))
        n_cond, n_params = _null_safe(
            'registration_number', row.get('registration_number'))
        hit = _try_query(
            ds,
            'SELECT id FROM party_tax_registrations WHERE party_id = ? '
            'AND ' + c_cond + ' AND ' + t_cond + ' AND ' + n_cond,
            [target_id] + c_params + t_params + n_params)
        return 'duplicate_tax_registration' if hit else ''

    return ''


def _plan_party_references(ds, plan: Dict[str, Any],
                           merge_profile: Dict[str, Any]) -> Dict[str, Any]:
    """只读计算迁移行数与冲突（preview 与 approve 差异可解释）。"""
    result = _empty_reference_plan()
    result['target_id'] = plan.get('target_id')
    source_id = plan.get('source_id')
    target_id = plan.get('target_id')

    from meta.core.tenant_sql_guard import tenant_condition
    for table, column, role in _reference_entries(merge_profile):
        if not role and column == 'party_id':
            rows = _try_query(
                ds, 'SELECT * FROM {0} WHERE party_id = ?'.format(table),
                [source_id])
        else:
            a_clause, a_params = tenant_condition(
                table, ds, column_prefix='a.')
            r_clause, r_params = tenant_condition(
                'party_relations', ds, column_prefix='r.')
            extra = ''
            if a_clause:
                extra += ' AND ' + a_clause
            if r_clause:
                extra += ' AND ' + r_clause
            rows = _try_query(
                ds,
                'SELECT a.id, a.relation_id, r.role, r.le_org_id '
                'FROM {0} a JOIN party_relations r ON r.id = a.relation_id '
                'WHERE r.party_id = ? AND r.role = ?'.format(table) + extra,
                [source_id, role] + a_params + r_params)
        if rows is None:
            result['tables'][table] = {'count': 0, 'disposition': 'not_present'}
            continue

        result['tables'][table] = {'count': len(rows),
                                   'column': column,
                                   'disposition': 'migrate_to_target'}
        result['total_rows'] += len(rows)
        for row in rows:
            reason = _detect_reference_conflict(
                ds, table, column, row, source_id, target_id)
            if reason:
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'), 'reason': reason})
    return result


def _migrate_party_references(ds, plan: Dict[str, Any],
                              merge_profile: Dict[str, Any]) -> Dict[str, Any]:
    """迁移 party 主数据子集到主记录；冲突行保留在源记录并记账。"""
    result = _empty_reference_plan()
    result['target_id'] = plan.get('target_id')
    source_id = plan.get('source_id')
    target_id = plan.get('target_id')

    for table, column, role in _reference_entries(merge_profile):
        if not role and column == 'party_id':
            rows = _try_query(
                ds, 'SELECT * FROM {0} WHERE party_id = ?'.format(table),
                [source_id])
        else:
            rows = _try_query(
                ds,
                'SELECT a.id, a.relation_id, r.role, r.le_org_id '
                'FROM {0} a JOIN party_relations r ON r.id = a.relation_id '
                'WHERE r.party_id = ? AND r.role = ?'.format(table),
                [source_id, role])
        if rows is None:
            continue

        result['tables'][table] = {'migrated': 0, 'skipped': 0,
                                   'disposition': 'migrate_to_target'}
        for row in rows:
            reason = _detect_reference_conflict(
                ds, table, column, row, source_id, target_id)
            if not reason:
                new_ref = (target_id if column == 'party_id'
                           else _target_relation_id(ds, row, target_id))
                if new_ref is None:
                    reason = 'target_relation_missing'
            if reason:
                result['skipped_rows'] += 1
                result['tables'][table]['skipped'] += 1
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'), 'reason': reason})
                continue

            sql, params = _tenant_scoped(
                'UPDATE {0} SET {1} = ? WHERE id = ?'.format(table, column),
                [new_ref, row.get('id')], table, ds)
            try:
                ds.execute(sql, params)
            except Exception as e:  # noqa: BLE001 - 单行失败不阻断整体合并
                result['skipped_rows'] += 1
                result['tables'][table]['skipped'] += 1
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'),
                     'reason': 'update_failed: %s' % e})
                continue
            result['migrated_rows'] += 1
            result['tables'][table]['migrated'] += 1
    return result


# ─────────────────────────────────────────────────────────────────────────────
# 人员域引用迁移（spec §15.5 MergePerson）
# ─────────────────────────────────────────────────────────────────────────────

def _detect_person_conflict(ds, table: str, column: str,
                            row: Dict[str, Any], target_id: Any,
                            conflict_map: Optional[Dict[str, tuple]] = None) -> str:
    """目标 party 已有同一事实时返回冲突原因；空串表示可迁移。"""
    entry = (conflict_map or {}).get(table)
    if not entry:
        return ''
    keys, reason = entry
    if not keys or any(key not in row for key in keys):
        return ''
    conds, key_params = [], []
    for key in keys:
        cond, extra = _null_safe(key, row.get(key))
        conds.append(cond)
        key_params.extend(extra)
    condition = ' AND '.join(conds)
    params = [target_id] + key_params
    hit = _try_query(
        ds,
        'SELECT id FROM {0} WHERE {1} = ? AND {2}'.format(table, column, condition),
        params)
    return reason if hit else ''


def _profile_rows(ds, party_id: Any):
    sql, params = _tenant_scoped(
        'SELECT id FROM person_profiles WHERE party_id = ?', [party_id],
        'person_profiles', ds)
    return _try_query(ds, sql, params)


def _plan_person_references(ds, plan: Dict[str, Any],
                            merge_profile: Dict[str, Any]) -> Dict[str, Any]:
    """只读计算人员域迁移行数与冲突；表缺失时按 not_present 记账。"""
    conflict_map = _person_conflict_map(merge_profile)
    result = _empty_reference_plan()
    result['target_id'] = plan.get('target_id')
    source_id = plan.get('source_id')
    target_id = plan.get('target_id')

    profiles = _profile_rows(ds, source_id)
    target_profiles = _profile_rows(ds, target_id)
    if profiles is None:
        result['tables']['person_profiles'] = {'count': 0,
                                              'disposition': 'not_present'}
    elif not profiles:
        result['tables']['person_profiles'] = {'count': 0,
                                              'disposition': 'none'}
    elif target_profiles:
        # 目标已有 1:1 档案：源档案保留（历史），employee 改挂目标档案。
        emp_sql, emp_params = _tenant_scoped(
            'SELECT id FROM employees WHERE person_profile_id = ?',
            [profiles[0].get('id')], 'employees', ds)
        employees = _try_query(ds, emp_sql, emp_params)
        repointed = len(employees) if employees is not None else 0
        result['tables']['person_profiles'] = {
            'count': len(profiles), 'disposition': 'target_profile_exists',
            'employees_repointed': repointed}
        result['total_rows'] += repointed
    else:
        result['tables']['person_profiles'] = {
            'count': len(profiles), 'disposition': 'move_profile'}
        result['total_rows'] += len(profiles)

    for table, column, _role in _reference_entries(merge_profile, 'person_references'):
        rows = _try_query(
            ds, 'SELECT * FROM {0} WHERE {1} = ?'.format(table, column),
            [source_id])
        if rows is None:
            result['tables'].setdefault(table, {'count': 0,
                                                'disposition': 'not_present'})
            continue
        entry = result['tables'].setdefault(
            table, {'count': 0, 'columns': [],
                    'disposition': 'migrate_to_target'})
        entry['count'] += len(rows)
        entry['columns'].append(column)
        entry['disposition'] = 'migrate_to_target'
        result['total_rows'] += len(rows)
        for row in rows:
            reason = _detect_person_conflict(
                ds, table, column, row, target_id, conflict_map)
            if reason:
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'), 'reason': reason})
    return result


def _migrate_person_references(ds, plan: Dict[str, Any],
                               merge_profile: Dict[str, Any]) -> Dict[str, Any]:
    """人员域迁移：档案 / 联系 / 证件 / 家属 / 资质 / 不再录用 / 外部用工。"""
    conflict_map = _person_conflict_map(merge_profile)
    result = _empty_reference_plan()
    result['target_id'] = plan.get('target_id')
    source_id = plan.get('source_id')
    target_id = plan.get('target_id')

    profiles = _profile_rows(ds, source_id)
    target_profiles = _profile_rows(ds, target_id)
    if not profiles:
        result['tables']['person_profiles'] = {
            'migrated': 0, 'skipped': 0,
            'disposition': 'not_present' if profiles is None else 'none'}
    elif target_profiles:
        source_profile_id = profiles[0].get('id')
        kept = {'migrated': 0, 'skipped': 0,
                'disposition': 'target_profile_exists',
                'employees_repointed': 0}
        emp_sql, emp_params = _tenant_scoped(
            'SELECT id FROM employees WHERE person_profile_id = ?',
            [source_profile_id], 'employees', ds)
        employees = _try_query(ds, emp_sql, emp_params)
        for employee in employees or []:
            sql, params = _tenant_scoped(
                'UPDATE employees SET person_profile_id = ? WHERE id = ?',
                [target_profiles[0].get('id'), employee.get('id')],
                'employees', ds)
            try:
                ds.execute(sql, params)
                kept['employees_repointed'] += 1
                result['migrated_rows'] += 1
            except Exception as e:  # noqa: BLE001 - 单行失败不阻断合并
                kept['skipped'] += 1
                result['skipped_rows'] += 1
                result['conflicts'].append(
                    {'table': 'employees', 'id': employee.get('id'),
                     'reason': 'update_failed: %s' % e})
        result['tables']['person_profiles'] = kept
    else:
        moved = {'migrated': 0, 'skipped': 0, 'disposition': 'move_profile'}
        for profile in profiles:
            sql, params = _tenant_scoped(
                'UPDATE person_profiles SET party_id = ? WHERE id = ?',
                [target_id, profile.get('id')], 'person_profiles', ds)
            try:
                ds.execute(sql, params)
                moved['migrated'] += 1
                result['migrated_rows'] += 1
            except Exception as e:  # noqa: BLE001 - 单行失败不阻断合并
                moved['skipped'] += 1
                result['skipped_rows'] += 1
                result['conflicts'].append(
                    {'table': 'person_profiles', 'id': profile.get('id'),
                     'reason': 'update_failed: %s' % e})
        result['tables']['person_profiles'] = moved

    for table, column, _role in _reference_entries(merge_profile, 'person_references'):
        rows = _try_query(
            ds, 'SELECT * FROM {0} WHERE {1} = ?'.format(table, column),
            [source_id])
        if rows is None:
            continue
        entry = result['tables'].setdefault(
            table, {'migrated': 0, 'skipped': 0,
                    'disposition': 'migrate_to_target'})
        for row in rows:
            reason = _detect_person_conflict(
                ds, table, column, row, target_id, conflict_map)
            if reason:
                result['skipped_rows'] += 1
                entry['skipped'] += 1
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'), 'reason': reason})
                continue
            sql, params = _tenant_scoped(
                'UPDATE {0} SET {1} = ? WHERE id = ?'.format(table, column),
                [target_id, row.get('id')], table, ds)
            try:
                ds.execute(sql, params)
            except Exception as e:  # noqa: BLE001 - 单行失败不阻断整体合并
                result['skipped_rows'] += 1
                entry['skipped'] += 1
                result['conflicts'].append(
                    {'table': table, 'id': row.get('id'),
                     'reason': 'update_failed: %s' % e})
                continue
            result['migrated_rows'] += 1
            entry['migrated'] += 1
    return result


# ─────────────────────────────────────────────────────────────────────────────
# 合并后一致性（FR-005）
# ─────────────────────────────────────────────────────────────────────────────

def _verify_merge_consistency(ds, plan: Dict[str, Any],
                              migration: Dict[str, Any],
                              person_migration: Optional[Dict[str, Any]] = None,
                              merge_profile: Optional[Dict[str, Any]] = None
                              ) -> Dict[str, Any]:
    """合并后校验：关系唯一键 / 租户列 / 审计留痕。"""
    checks: Dict[str, Any] = {}
    issues = []
    ref_entries = _reference_entries(merge_profile or {})

    duplicates = 0
    relation_available = False
    for table in sorted({t for t, _c, role in ref_entries if role}):
        rows = _try_query(
            ds,
            'SELECT relation_id, COUNT(*) AS cnt FROM {0} '
            'GROUP BY relation_id HAVING COUNT(*) > 1'.format(table))
        if rows is None:
            continue
        relation_available = True
        duplicates += len(rows)
    checks['relation_unique'] = {'ok': duplicates == 0,
                                 'duplicates': duplicates,
                                 'available': relation_available}
    if duplicates:
        issues.append('relation_id 重复 %d 组' % duplicates)

    target = (_load_row(ds, plan.get('table'), plan.get('target_id'))
              if plan.get('table') else None)
    tenant_id = (target or {}).get('tenant_id')
    tenant_mismatch = 0
    tenant_available = False
    if tenant_id is not None:
        for table, column, _role in ref_entries:
            if column == 'party_id':
                cond = 'party_id = ?'
            else:
                cond = ('relation_id IN (SELECT id FROM party_relations '
                        'WHERE party_id = ?)')
            if _try_query(ds, 'SELECT tenant_id FROM {0} LIMIT 1'.format(table)) is None:
                continue  # 表缺失或没有 tenant_id 列
            tenant_available = True
            rows = _try_query(
                ds,
                'SELECT COUNT(*) AS cnt FROM {0} WHERE {1} '
                'AND tenant_id != ?'.format(table, cond),
                [plan.get('target_id'), tenant_id])
            if rows:
                tenant_mismatch += int(rows[0].get('cnt') or 0)
    checks['tenant_consistent'] = {'ok': tenant_mismatch == 0,
                                   'mismatch': tenant_mismatch,
                                   'available': tenant_available}
    if tenant_mismatch:
        issues.append('迁移后跨租户引用 %d 行' % tenant_mismatch)

    audit_sql, audit_params = _tenant_scoped(
        "SELECT COUNT(*) AS cnt FROM audit_logs WHERE action = 'MERGE' "
        "AND object_type = ? AND object_id = ?",
        [plan.get('object_type'), plan.get('source_id')], 'audit_logs', ds)
    audit_rows = _try_query(ds, audit_sql, audit_params)
    if audit_rows is None:
        checks['audit_trail'] = {'ok': True, 'available': False}
    else:
        audit_ok = int(audit_rows[0].get('cnt') or 0) > 0
        checks['audit_trail'] = {'ok': audit_ok, 'available': True}
        if not audit_ok:
            issues.append('缺少合并审计记录')

    person_migration = person_migration or _empty_reference_plan()
    profile_dups = _try_query(
        ds,
        'SELECT party_id, COUNT(*) AS cnt FROM person_profiles '
        'GROUP BY party_id HAVING COUNT(*) > 1')
    checks['person_profile_unique'] = {
        'ok': profile_dups is None or not profile_dups,
        'duplicates': 0 if profile_dups is None else len(profile_dups),
        'available': profile_dups is not None,
    }
    if profile_dups:
        issues.append('person_profiles 1:1 唯一键冲突 %d 组' % len(profile_dups))

    ok = all((not c.get('available', True)) or c.get('ok')
             for c in checks.values())
    return {'ok': ok, 'checks': checks, 'issues': issues,
            'target_id': plan.get('target_id'),
            'migrated_rows': migration.get('migrated_rows', 0),
            'skipped_rows': migration.get('skipped_rows', 0),
            'person_migrated_rows': person_migration.get('migrated_rows', 0),
            'person_skipped_rows': person_migration.get('skipped_rows', 0)}


def _load_row(ds, table: str, row_id: Any) -> Optional[Dict[str, Any]]:
    sql = 'SELECT * FROM {0} WHERE id = ?'.format(table)
    sql, params = _tenant_scoped(sql, [row_id], table, ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _update_status(ds, table: str, row_id: Any, status: str) -> None:
    sql = 'UPDATE {0} SET status = ? WHERE id = ?'.format(table)
    sql, params = _tenant_scoped(sql, [status, row_id], table, ds)
    ds.execute(sql, params)


def _tenant_scoped(sql, params, table, ds):
    """[B1-3a] 统一租户作用域；异常上抛（fail-closed，不再回退裸 SQL）。"""
    from meta.core.tenant_sql_guard import apply_tenant_scope
    return apply_tenant_scope(sql, params, table, data_source=ds)


def _ensure_same_tenant(ds, table: str, source: Dict[str, Any],
                        target: Dict[str, Any]) -> None:
    """[B1-3b] 同租户校验：租户表任一侧 tenant_id 为空 → 409（fail-closed）。"""
    from meta.core.tenant_sql_guard import has_tenant_column
    try:
        has_col = has_tenant_column(ds, table)
    except Exception:  # noqa: BLE001 - 旧库/桩库探针失败按无 tenant 列兼容
        has_col = False
    left = source.get('tenant_id')
    right = target.get('tenant_id')
    if has_col and (left is None or right is None):
        raise MergeError('MERGE_TENANT_UNRESOLVED',
                         '记录租户归属为空，禁止合并（先补齐 tenant_id）', 409)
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
    # [B1-3e] audit_logs 为租户表：INSERT 用 tenant_insert_parts 盖章
    from meta.core.tenant_sql_guard import tenant_insert_parts
    t_cols, t_vals = tenant_insert_parts(ds, 'audit_logs')
    ds.execute(
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data' + t_cols + ') '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?'
        + ', ?' * len(t_vals) + ')',
        ['business', 'INFO', object_type, object_id, action, 'status',
         old_status, new_status, user_id, str(actor or 'system'),
         now_iso(), action,
         json.dumps(extra, ensure_ascii=False)] + list(t_vals))


def _emit_person_merged(ds, plan: Dict[str, Any], source_id: Any,
                        actor: str, reason: str) -> bool:
    """人员合并事件（C8）：仅 person 域，且 outbox 表已就绪时写入。

    ``sqlite_master`` 探测保证历史测试/轻量数据源（无 outbox）不受影响。
    """
    try:
        exists = ds.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? "
            "LIMIT 1", (OUTBOX_TABLE,)).fetchone()
    except Exception:
        return False
    if not exists:
        return False

    target_id = plan.get('target_id')
    payload = {
        'source_party_id': source_id,
        'target_party_id': target_id,
        'source_uid': plan.get('source_uid'),
        'target_uid': plan.get('target_uid'),
        'reason': (reason or '')[:200],
        'actor': str(actor or 'system'),
    }
    enqueue_event(
        ds,
        PublisherContract(app_id='platform', name=PERSON_MERGED,
                          entity='party', trigger='command'),
        entity_id=source_id,
        payload=payload,
        transaction_id='merge_person:%s:%s' % (source_id, target_id),
        dedupe_key=build_dedupe_key(
            PERSON_MERGED, 'party', source_id, plan.get('target_uid')),
    )
    return True


def _registry_get(object_type: str):
    try:
        from meta.core.models import registry
        return registry.get(object_type)
    except Exception:
        return None


def _default_data_source():
    from meta.core.data_source_access import get_data_source
    try:
        return get_data_source()
    except Exception:
        return None
